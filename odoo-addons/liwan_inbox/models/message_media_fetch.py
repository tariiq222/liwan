# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The file of a received message: the event stores the provider's reference, and this cron downloads the file.

A message waits for its file while `media_fetch_next_at` is set. The download runs outside the event, so a slow or failing
provider never delays or fails the delivery, and a file is given up only when the provider refuses it or its attempts end.
While the channel's own account is disabled or refused, its files wait with no attempt counted.
"""
import logging
from dataclasses import dataclass, field

from odoo import api, fields, models
from odoo.exceptions import UserError

from .batch import process_each
from .constants import MEDIA_BATCH, MEDIA_CRON
from .message import ERROR_TEXT_LENGTH
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_inbox.adapters import errors, tiktok, twilio, whatsapp
from odoo.addons.liwan_platform.models.entitlement_service import (
    INBOUND_MEDIA_CONTEXT,
    INBOUND_MEDIA_TOKEN,
)

_logger = logging.getLogger(__name__)


@dataclass
class MediaRun:
    """What one run of the cron keeps in memory."""
    # The channels whose account was refused: each is asked once a run, and its other files wait.
    refused: set[int] = field(default_factory=set)
    # The last message the provider was asked about and its answer, a file or a `ProviderError`. One at a time: a file is large.
    message_id: int | None = None
    answer: object = None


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
        """Fetch the files that are due, newest message first, committing after each one.

        Receiving goes on for an unpaid or expired tenant, so this cron does not ask `_liwan_may_act_outward`. A message written
        during its download (read, erased) loses a database conflict: only the store is replayed, and nothing is counted. One that
        still loses stays due, so another run is asked for at once.
        """
        if self._liwan_media_suspended():
            return
        run, seen = MediaRun(), self.browse()
        while due := self._liwan_due_media(run, seen):
            if not process_each(due, lambda message: message._liwan_fetch_media(run), self._liwan_media_error, replay_conflicts=True):
                return  # out of time: the cron runs again by itself
            seen |= due
        if seen and self._liwan_due_media(run, self.browse()):
            self._liwan_wake_media()

    @api.model
    def _liwan_due_media(self, run, seen):
        """The next batch of messages whose file is due, without those the run has `seen`. An import queues weeks of history at once, so the newest goes first."""
        return self.search([
            *self._liwan_open_channel_domain(), ('media_fetch_next_at', '<=', fields.Datetime.now()),
            ('conversation_id.channel_id.connection_id.state', '!=', 'disabled'),
            ('conversation_id.channel_id', 'not in', list(run.refused)), ('id', 'not in', seen.ids),
        ], order='date desc, id desc', limit=MEDIA_BATCH)

    @api.model
    def _liwan_media_suspended(self):
        """Whether the vendor suspended the tenant: no credential can be read then, so the files wait instead of failing."""
        return self.env['liwan.entitlement.service']._liwan_effective_state() == 'suspended'

    def _liwan_media_held(self, run):
        """Whether this file waits: its channel closed or its account was refused or disabled. A batch is read once, so each
        row asks again."""
        channel = self.conversation_id.channel_id
        return (
            channel.id in run.refused or self._liwan_media_suspended() or self._liwan_channel_closed()
            or channel.connection_id.state == 'disabled'
        )

    def _liwan_fetch_media(self, run):
        """Fetch and store this message's file; one that was erased, or that has to wait, is left alone.

        The provider is asked once: a replay after a conflict finds its answer in `run`.
        """
        if not self.exists() or not self.media_fetch_next_at or self._liwan_media_held(run):
            return
        if run.message_id != self.id:
            run.message_id, run.answer = self.id, self._liwan_ask_provider()
        answer = run.answer
        if not isinstance(answer, errors.ProviderError):
            self._liwan_store_media(answer)
        elif answer.unauthorized:
            channel = self.conversation_id.channel_id
            run.refused.add(channel.id)
            _logger.info('the files of channel %s wait: its account must be connected again', channel.id)
        else:
            # Repeating a read is harmless, so an answer that never arrived is asked for again.
            self._liwan_media_failed(str(answer), answer.retryable or answer.unconfirmed)

    def _liwan_ask_provider(self):
        """The file as the provider gives it, or the `ProviderError` that says why not.

        Credentials that cannot be had are the account's trouble, not the file's, except in a demo, which never has any.
        """
        channel = self.conversation_id.channel_id
        try:
            credentials = channel._liwan_twilio_access() if channel._liwan_is_twilio() else channel._liwan_credentials()
        except (errors.ProviderError, UserError) as error:
            if isinstance(error, errors.ProviderError) and error.retryable:
                return error
            unauthorized = self.env['liwan.entitlement.service']._liwan_external_comms_allowed()
            return errors.ProviderError(str(error), retryable=False, unauthorized=unauthorized)
        try:
            return self._liwan_download_media(credentials)
        except errors.ProviderError as error:
            return error

    def _liwan_download_media(self, credentials):
        conversation = self.conversation_id
        if conversation.channel_id.kind == 'tiktok':
            return tiktok.fetch_media(
                credentials, conversation.provider_conversation_id, self.provider_message_id, self.media_id,
                tiktok.MEDIA_TYPES[self.kind],
            )
        if conversation.channel_id._liwan_is_twilio():
            return twilio.fetch_media(credentials, self.media_id, self.kind, self.media_mimetype)
        return whatsapp.fetch_media(credentials, self.media_id)

    def _liwan_store_media(self, media):
        """Attach the file. A customer's file is stored whatever the tenant's state and storage limit.

        A customer's file the store refuses is raised to the batch, which counts a retryable attempt: the provider still has it.
        The file of an echo is the tenant's own, so the ordinary storage rules apply and their refusal is final.
        """
        received = self.direction == 'in'
        context = {INBOUND_MEDIA_CONTEXT: INBOUND_MEDIA_TOKEN} if received else {}
        try:
            with self.env.cr.savepoint():
                self.env['ir.attachment'].with_context(**context).create({
                    'name': self.media_filename or self.kind, 'raw': media.content, 'mimetype': media.mimetype,
                    'type': 'binary', 'res_model': self._name, 'res_id': self.id,
                })
        except LiwanAccessRule as error:
            if received:
                raise
            self._liwan_media_failed(error.message, retryable=False)
        else:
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
        """An error outside the provider contract is one retryable attempt."""
        message._liwan_media_failed(f'unexpected error: {type(error).__name__}', retryable=True)


class LiwanInboxChannelMediaFetch(models.Model):
    """A channel that works again fetches the files that waited for its account."""
    _inherit = 'liwan.inbox.channel'

    def write(self, vals):
        result = super().write(vals)
        if vals.get('state') == 'connected' or 'connection_id' in vals:
            self.env['liwan.inbox.message']._liwan_wake_media()
        return result
