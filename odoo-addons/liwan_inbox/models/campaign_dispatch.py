# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The campaign dispatcher (cron): freezes the audience, then turns pending recipients into queued template messages."""
import logging
import re
from functools import partial

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Domain

from .batch import is_conflict, process_each
from .campaign_constants import (
    DISPATCH_ATTEMPTS,
    ERROR_HANDLING,
    HEADER_PROBE_SETTLE,
    MEDIA_MAX_AGE_DAYS,
    PREPARE_FAILURES,
    WHATSAPP_ADDRESS_DIGITS,
)
from .constants import (
    CAMPAIGN_IN_FLIGHT,
    CAMPAIGNS_FEATURE,
    SNAPSHOT_CHUNK,
    WHATSAPP_FEATURE,
)
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_inbox.adapters import errors, whatsapp

_logger = logging.getLogger(__name__)
ADDRESS = re.compile(r'^\d{%d,%d}$' % WHATSAPP_ADDRESS_DIGITS)
ACCOUNT_BLOCKED = ('restricted', 'disabled')


class LiwanInboxCampaignDispatch(models.Model):
    _inherit = 'liwan.inbox.campaign'

    @api.model
    def _liwan_run_campaigns(self):
        """Start due campaigns, free the paused ones' queued messages, then advance every running campaign by one step."""
        entitlement = self.env['liwan.entitlement.service']
        # Campaigns are WhatsApp sends: without the channel module they wait, and none is failed.
        if not (entitlement._liwan_feature_write(CAMPAIGNS_FEATURE) and entitlement._liwan_feature_write(WHATSAPP_FEATURE)):
            return
        self._liwan_release_inactive()
        self.search([('state', '=', 'scheduled'), ('scheduled_at', '<=', fields.Datetime.now())]).write({'state': 'running'})
        run = {'used': {}}
        for campaign in self.search([('state', '=', 'running')], order='launched_at, id'):
            try:
                with self.env.cr.savepoint():
                    selected, media_id = campaign._liwan_prepare(run)
            except Exception as error:  # noqa: BLE001 - one campaign's failure must not stop the others
                if is_conflict(error):
                    _logger.warning('campaign %s lost a conflict and waits for the next run: %s', campaign.id, type(error).__name__)
                    self.env['ir.cron']._commit_progress()  # the next campaign starts on a fresh snapshot
                else:
                    campaign._liwan_prepare_failed(error)
                continue
            if campaign.prepare_failures:
                campaign.prepare_failures = 0
            if selected:
                process_each(
                    selected, partial(campaign._liwan_dispatch_one, media_id=media_id), self._liwan_dispatch_failed,
                    replay_conflicts=True,
                )
                self.env['liwan.inbox.message']._liwan_wake_outbox()
            campaign._liwan_finish_if_done()

    @api.model
    def _liwan_release_inactive(self):
        """Delete the never-sent, queued messages of paused and cancelled campaigns, so their recipients are pending again and uncounted.

        A message that still holds a send marker may already be at the provider (a worker died mid-send); it stays for
        the outbox's interrupted-send settlement, which marks it unconfirmed and fails its recipient instead of resending.
        """
        inactive = self.search([('state', 'in', ('paused', 'cancelled'))])
        queued = self.env['liwan.inbox.message'].search([
            ('campaign_id', 'in', inactive.ids), ('delivery_state', '=', 'queued'),
            ('provider_message_id', '=', False), ('send_token', '=', False),
        ])._liwan_lock_available()  # a message the outbox is sending right now stays; the next run reaches it
        recipients = queued.campaign_recipient_ids
        queued.unlink()
        recipients._liwan_reset()  # a recipient given back is pending again and not counted against the monthly limit

    def _liwan_prepare_failed(self, error):
        """Count an unexpected failure of a dispatcher step; the campaign pauses after a few in a row instead of failing forever."""
        failures = self.prepare_failures + 1
        _logger.warning('campaign %s could not advance (%s in a row): %s', self.id, failures, type(error).__name__)
        self.prepare_failures = failures
        if failures >= PREPARE_FAILURES:
            self.prepare_failures = 0
            self._liwan_pause('token', self.env._('The campaign could not advance: %(error)s', error=type(error).__name__))

    def _liwan_prepare(self, run):
        """Guards, snapshot step and budget of one running campaign: (the recipients to queue now, the header media id)."""
        self.ensure_one()
        none = (self.env['liwan.inbox.campaign.recipient'], None)
        if not self._liwan_pause_if_blocked():
            return none
        if not self.snapshot_done:
            self._liwan_snapshot_step()
        return (self._liwan_select_batch(run) if self.snapshot_done else None) or none

    def _liwan_pause_if_blocked(self):
        """True when the campaign may send now; otherwise pauses it with the reason, or holds it for this run.

        A channel that no longer holds its number pauses the campaign. One that holds it while its last health check or
        its account is in `error` only holds it: the campaign stays running and advances again on the run after a
        passing check.
        """
        self.ensure_one()
        problem = self._liwan_template_problem()
        route = self.channel_id._liwan_route()
        if problem:
            self._liwan_pause('template_unavailable', problem)
        elif self.channel_id.state == 'disabled':
            self._liwan_pause('channel_disabled')
        elif self.channel_id.account_state in ACCOUNT_BLOCKED:
            self._liwan_pause('account_restricted', self.env._('The WhatsApp account is %(state)s.', state=self.channel_id.account_state))
        elif not route.send:
            self._liwan_pause('token', self.env._('The channel is not connected.'))
        else:
            return route.campaigns
        return False

    # snapshot

    def _liwan_snapshot_step(self):
        """Freeze the next chunk of the audience as recipients; the campaign is ready to send when no contact is left."""
        self.ensure_one()
        Recipient = self.env['liwan.inbox.campaign.recipient']
        self.env.flush_all()
        self.env.cr.execute('SELECT COALESCE(MAX(contact_id), 0) FROM liwan_inbox_campaign_recipient WHERE campaign_id = %s', [self.id])
        last = self.env.cr.fetchone()[0]
        contacts = self.env['liwan.inbox.contact'].search(
            self.audience_id._liwan_contact_domain() & Domain('id', '>', last),
            order='id', limit=SNAPSHOT_CHUNK,
        )
        if not contacts:
            self.snapshot_done = True
            return
        policy = self.env['liwan.inbox.settings']._get_for_company(self.company_id).consent_policy
        Recipient.create([self._liwan_recipient_values(contact, policy) for contact in contacts])
        if len(contacts) < SNAPSHOT_CHUNK:
            self.snapshot_done = True
        else:
            self._liwan_wake()

    def _liwan_recipient_values(self, contact, policy):
        identity = contact.identity_ids.filtered(lambda row: row.channel_kind == 'whatsapp')[:1]
        address = identity.address or False
        values = {'campaign_id': self.id, 'contact_id': contact.id, 'address': address}
        reason = self._liwan_skip_reason(contact, address, policy)
        if reason:
            values['skip_reason'] = reason
        return values

    def _liwan_skip_reason(self, contact, address, policy):
        """Why `contact` is not messaged (None when they are): number, consent under the policy, parameters."""
        if not address or not ADDRESS.match(address):
            return 'invalid_number'
        if contact.marketing_consent == 'opted_out':
            return 'opted_out'
        if policy == 'opted_in_only' and contact.marketing_consent != 'opted_in':
            return 'no_consent'
        if self._liwan_resolve(contact) is None:
            return 'missing_param'
        return None

    # sending

    def _liwan_select_batch(self, run):
        """(pending recipients to queue now, header media id), or None when nothing may be sent this run."""
        self.ensure_one()
        settings = self.env['liwan.inbox.settings']._get_for_company(self.company_id)
        if self.send_within_hours and not settings._liwan_is_open(fields.Datetime.now()):
            return None
        Recipient = self.env['liwan.inbox.campaign.recipient']
        budget = CAMPAIGN_IN_FLIGHT - Recipient.search_count([('campaign_id', '=', self.id), ('state', '=', 'queued')])
        if self.daily_cap:
            budget = min(budget, self.daily_cap - self._liwan_dispatched_24h())
        messages_room, recipients_room = self._liwan_limit_rooms()
        for reason, room in (('messages_limit', messages_room), ('recipients_limit', recipients_room)):
            if room is None:
                continue
            if room <= 0:
                if Recipient.search_count([('campaign_id', '=', self.id), ('state', '=', 'pending')], limit=1):
                    self._liwan_pause(reason)
                    self._liwan_release_inactive()
                return None
            budget = min(budget, room)
        if self.header_failures and not self._liwan_header_settled():
            budget = min(budget, 1)  # Meta refused an upload of the header file: one recipient per run tries the next one
        if budget <= 0:
            return None
        pending = Recipient.search([('campaign_id', '=', self.id), ('state', '=', 'pending')], order='id', limit=budget)
        selected = self._liwan_within_tier(pending, run)
        if not selected:
            return None
        try:
            return selected, self._liwan_header_media()
        except errors.ProviderError as error:
            if not error.retryable:
                self._liwan_upload_failed(error)
            return None

    def _liwan_header_settled(self):
        """Whether a message carrying the current upload of the header file stayed `sent` long enough to trust the upload.

        Without it a channel whose delivery statuses never arrive would stay at one recipient per run. `write_date` is at
        or after the send; a message Meta holds for a quality check has not been processed yet and proves nothing.
        """
        self.ensure_one()
        return bool(self.header_media_id) and bool(self.env['liwan.inbox.message'].search_count([
            ('campaign_id', '=', self.id), ('media_id', '=', self.header_media_id), ('delivery_state', '=', 'sent'),
            ('held_for_quality', '=', False), ('write_date', '<=', fields.Datetime.now() - HEADER_PROBE_SETTLE),
        ], limit=1))

    def _liwan_upload_failed(self, error):
        """Pause for the reason Meta refused the upload of the header file.

        A refusal always names a code. An answer that did not arrive or could not be read names none and says nothing about
        the file: it is raised, so the step is tried again and counted like any other (`_liwan_prepare_failed`).

        Only a refusal of the file itself logs the provider's text, which the pause does not keep; the text of a refused
        account or token may repeat the secret.
        """
        handling = ERROR_HANDLING.get(error.code)
        reason = (handling and handling.pause) or ('token' if error.unauthorized else None)
        if not reason and error.code is not None:
            _logger.warning('campaign %s had its header file refused by Meta (%s): %s', self.id, error.code, error)
            self._liwan_pause('header_media')  # no detail: the page then tells the manager to upload another file
            return
        _logger.warning('campaign %s could not upload its header file: %s (%s)', self.id, type(error).__name__, error.code)
        if not reason:
            raise error
        self._liwan_pause(reason, str(error))

    def _liwan_within_tier(self, pending, run):
        """The pending recipients that fit the messaging limit's remaining budget (shared by the channels of one business account)."""
        channel = self.channel_id
        account_id = channel.connection_id.external_id
        if account_id not in run['used']:
            run['used'][account_id] = channel._liwan_used_addresses()
        used = run['used'][account_id]
        cap = channel._liwan_tier_cap()
        selected = self.env['liwan.inbox.campaign.recipient']
        for recipient in pending:
            if recipient.address not in used:
                if cap is not None and len(used) >= cap:
                    break
                used.add(recipient.address)
            selected |= recipient
        return selected

    def _liwan_header_media(self):
        """The WhatsApp media id of the campaign's header file, uploaded once (None for a template without a media header)."""
        self.ensure_one()
        if self.channel_id._liwan_is_twilio() or self.template_id.header_type not in ('image', 'video', 'document'):
            return None
        stale = self.header_media_uploaded_at and self.header_media_uploaded_at < fields.Datetime.now() - relativedelta(days=MEDIA_MAX_AGE_DAYS)
        if not self.header_media_id or stale:
            attachment = self.header_attachment_id
            self.write({
                'header_media_id': whatsapp.upload_media(
                    self.channel_id._liwan_credentials(), attachment.name, attachment.mimetype, attachment.raw,
                ),
                'header_media_uploaded_at': fields.Datetime.now(),
            })
        return self.header_media_id

    def _liwan_consent_skip(self, contact):
        policy = self.env['liwan.inbox.settings']._get_for_company(self.company_id).consent_policy
        if contact.marketing_consent == 'opted_out':
            return 'opted_out'
        return 'no_consent' if policy == 'opted_in_only' and contact.marketing_consent != 'opted_in' else None

    def _liwan_dispatch_one(self, recipient, media_id=None):
        """Queue the template message of one recipient (re-checking consent and parameters at the last moment)."""
        contact = recipient.contact_id
        reason = self._liwan_consent_skip(contact)
        resolved = None if reason else self._liwan_resolve(contact)
        if reason or resolved is None:
            recipient.skip_reason = reason or 'missing_param'
            return
        message = self._liwan_queue(self._liwan_conversation(contact, recipient.address), resolved, media_id)
        message.campaign_id = self
        recipient.write({'message_id': message.id, 'dispatched_at': fields.Datetime.now()})
        recipient._liwan_sync_outcome()

    def _liwan_queue(self, conversation, resolved, media_id=None, wake=False):
        """Queue the campaign template for `conversation`; the message is automated, so it has no author and ends no customer wait."""
        body, header, buttons = resolved
        if self.template_id.header_type in ('image', 'video', 'document'):
            header = {'attachment': self.header_attachment_id}
        return self.env['liwan.inbox.message']._liwan_queue_template(
            conversation, self.template_id, body, header, buttons,
            extra={'automated': True, 'author_id': False, 'media_id': media_id or False}, wake=wake,
        )

    def _liwan_conversation(self, contact, address):
        """The contact's open conversation on the channel, or a new one that starts resolved (out of the agents' open queue)."""
        Identity = self.env['liwan.inbox.contact.identity']
        identity = Identity.search([
            ('company_id', '=', self.company_id.id), ('channel_kind', '=', self.channel_id.kind), ('address', '=', address),
        ], limit=1) or Identity.create({
            'company_id': self.company_id.id, 'contact_id': contact.id, 'channel_kind': self.channel_id.kind, 'address': address,
        })
        Conversation = self.env['liwan.inbox.conversation']
        return Conversation.search([
            ('channel_id', '=', self.channel_id.id), ('identity_id', '=', identity.id), ('state', '!=', 'closed'),
        ], limit=1) or Conversation.create({
            'company_id': self.company_id.id, 'channel_id': self.channel_id.id, 'contact_id': identity.contact_id.id,
            'identity_id': identity.id, 'team_id': self.channel_id._liwan_receiving_team().id, 'state': 'resolved',
        })

    @api.model
    def _liwan_dispatch_failed(self, recipient, error):
        """A recipient the engine refuses (a closed conversation, a bad value) is skipped; an unknown error is retried a few times.

        A limit reached mid-batch leaves the recipient pending: the next run pauses the campaign on it.
        """
        _logger.warning('recipient %s was not queued: %s', recipient.id, type(error).__name__)
        if isinstance(error, LiwanAccessRule):
            return
        if isinstance(error, (UserError, ValidationError)):
            recipient.skip_reason = 'invalid_number'
            return
        recipient.dispatch_attempts += 1
        if recipient.dispatch_attempts >= DISPATCH_ATTEMPTS:
            recipient.skip_reason = 'invalid_number'

    def _liwan_finish_if_done(self):
        self.ensure_one()
        if self.state == 'running' and self.snapshot_done and not self.env['liwan.inbox.campaign.recipient'].search_count([
            ('campaign_id', '=', self.id), ('state', 'in', ('pending', 'queued')),
        ], limit=1):
            self.write({'state': 'done', 'completed_at': fields.Datetime.now()})

    # test send

    def _liwan_send_test(self, contact):
        """Send the campaign's template once to `contact` (an agent's check, not a recipient); returns the queued message."""
        self.ensure_one()
        if contact.company_id != self.company_id:
            raise ValidationError(self.env._('The contact belongs to another company.'))
        problem = self._liwan_template_problem() or self._liwan_params_problem()
        if problem:
            raise ValidationError(problem)
        if not self.channel_id._liwan_route().send:
            raise ValidationError(self.env._('The channel is not connected.'))
        identity = contact.identity_ids.filtered(lambda row: row.channel_kind == 'whatsapp')[:1]
        if not identity:
            raise ValidationError(self.env._('The contact has no WhatsApp number.'))
        if self._liwan_consent_skip(contact):
            raise ValidationError(self.env._('The contact has not agreed to marketing messages under the consent policy.'))
        resolved = self._liwan_resolve(contact)
        if resolved is None:
            raise ValidationError(self.env._('A placeholder has no value for this contact.'))
        media_id = self._liwan_header_media()
        return self._liwan_queue(self._liwan_conversation(contact, identity.address), resolved, media_id, wake=True)
