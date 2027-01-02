# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The file of a received message: the event stores the provider's reference, and this cron downloads the file.

A message waits for its file while `media_fetch_next_at` is set. The download runs outside the event, so a slow or failing
provider never delays or fails the delivery, and a file is given up only when the provider refuses it or its attempts end.
"""
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError

from .batch import is_conflict, process_each
from .constants import BACKOFF_MINUTES, MEDIA_BATCH, MEDIA_CRON
from .message import ERROR_TEXT_LENGTH
from odoo.addons.liwan_inbox.adapters import errors, tiktok, twilio, whatsapp
from odoo.addons.liwan_platform.models.entitlement_service import (
    INBOUND_MEDIA_CONTEXT,
    INBOUND_MEDIA_TOKEN,
)


class LiwanInboxMessageMediaFetch(models.Model):
    """The file of a customer's message, or of an echo of a message sent outside LiwanOS."""
    _inherit = 'liwan.inbox.message'

    # What the provider said about the file, kept until the fetch ends: the stored attachment holds the same facts.
    media_filename = fields.Char(copy=False)
    media_mimetype = fields.Char(copy=False)
    media_fetch_attempts = fields.Integer(default=0, copy=False)
    # Set while the file is still to be fetched: the time of the next attempt.
    media_fetch_next_at = fields.Datetime(copy=False, index='btree_not_null')

    def _liwan_expect_media(self, media_id, filename=None, mimetype=None):
        """Keep the provider's reference to this message's file and wake the cron that fetches it."""
        self.ensure_one()
        self.write({
            'media_id': media_id, 'media_filename': filename, 'media_mimetype': mimetype,
            'media_fetch_next_at': fields.Datetime.now(),
        })
        self._liwan_wake_media()

    @api.model
    def _liwan_wake_media(self, at=None):
        """Ask the media cron to run now, or at ``at``, instead of at its next scheduled run."""
        self.env['ir.cron'].browse(self.env['ir.model.data']._xmlid_to_res_id(MEDIA_CRON))._trigger(at)

    @api.model
    def _liwan_run_media_fetch(self):
        """Fetch a batch of the files that are due, committing after each one.

        Receiving goes on for an unpaid or expired tenant, so this cron does not ask `_liwan_may_act_outward`.
        """
        if self._liwan_media_suspended():
            return
        due = self.search([
            *self._liwan_open_channel_domain(), ('media_fetch_next_at', '<=', fields.Datetime.now()),
        ], order='media_fetch_next_at, id', limit=MEDIA_BATCH)
        drained = process_each(due, lambda message: message._liwan_fetch_media(), self._liwan_media_error)
        if drained and len(due) == MEDIA_BATCH:
            self._liwan_wake_media()

    @api.model
    def _liwan_media_suspended(self):
        """Whether the vendor suspended the tenant: no credential can be read then, so the files wait instead of failing."""
        return self.env['liwan.entitlement.service']._liwan_effective_state() == 'suspended'

    def _liwan_fetch_media(self):
        """Fetch and store this message's file; one that was erased, or whose channel closed during the run, is left alone."""
        if not self.exists() or not self.media_fetch_next_at or self._liwan_media_suspended() or self._liwan_channel_closed():
            return
        try:
            media = self._liwan_download_media()
        except errors.ProviderError as error:
            self._liwan_media_failed(str(error), error.retryable)
        except UserError as error:
            self._liwan_media_failed(str(error), retryable=False)
        else:
            self._liwan_store_media(media)

    def _liwan_download_media(self):
        conversation = self.conversation_id
        channel = conversation.channel_id
        if channel.kind == 'tiktok':
            return tiktok.fetch_media(
                channel._liwan_credentials(), conversation.provider_conversation_id, self.provider_message_id,
                self.media_id, tiktok.MEDIA_TYPES[self.kind],
            )
        if channel._liwan_is_twilio():
            return twilio.fetch_media(channel._liwan_twilio_access(), self.media_id, self.kind, self.media_mimetype)
        return whatsapp.fetch_media(channel._liwan_credentials(), self.media_id)

    def _liwan_store_media(self, media):
        """Attach the file, whatever the tenant's state and storage limit.

        A file the store refuses is raised to the batch, which counts a retryable attempt: the provider still has it.
        """
        self.env['ir.attachment'].with_context(**{INBOUND_MEDIA_CONTEXT: INBOUND_MEDIA_TOKEN}).create({
            'name': self.media_filename or self.kind, 'raw': media.content, 'mimetype': media.mimetype,
            'type': 'binary', 'res_model': self._name, 'res_id': self.id,
        })
        self._liwan_end_media_fetch(error=False)

    def _liwan_media_failed(self, text, retryable):
        """Wait for the next attempt; only a fetch that is given up shows its error."""
        if self._liwan_signal_gave_up('media_fetch_attempts', 'media_fetch_next_at', retryable):
            self._liwan_end_media_fetch(error=text[:ERROR_TEXT_LENGTH])
        else:
            self._liwan_wake_media(self.media_fetch_next_at)

    def _liwan_end_media_fetch(self, error):
        self.write({
            'media_filename': False, 'media_mimetype': False, 'media_fetch_attempts': 0, 'media_fetch_next_at': False,
            'error': error,
        })
        self.conversation_id._liwan_notify_bus()

    @api.model
    def _liwan_media_error(self, message, error):
        """An error outside the provider contract is one retryable attempt.

        A conflict means the message was written during the download (read, erased). This transaction can no longer write
        it, so no attempt is counted and a run a minute later reads it again.
        """
        if is_conflict(error):
            self._liwan_wake_media(fields.Datetime.now() + timedelta(minutes=BACKOFF_MINUTES[0]))
        else:
            message._liwan_media_failed(f'unexpected error: {type(error).__name__}', retryable=True)
