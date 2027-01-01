# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The TikTok account behind one `liwan.inbox.channel` of kind `tiktok`.

The channel serves one TikTok connection of the integrations service. Its `external_id` is the
business account's own `open_id`, which every webhook delivery names as `user_openid`; the tokens, their
refresh and the operator's app keys belong to the service.
"""
import logging
import os
from urllib.parse import quote

import requests

from odoo import api, fields, models

from .batch import process_each
from .channel import INVALID
from .constants import TIKTOK_FEATURE
from .tiktok_shortcut import AUDIT_STATUSES, AUTO_TYPES, ENABLED_FIELDS
from .tiktok_sync import ACTIVE_STATES
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_inbox.adapters import errors, tiktok
from odoo.addons.liwan_integrations_sa.models.errors import ReconnectRequired
from odoo.addons.liwan_integrations_sa.providers import errors as integration_errors
from odoo.addons.liwan_integrations_sa.providers import tiktok as integration_tiktok

_logger = logging.getLogger(__name__)

RELAY_TIMEOUT_SECONDS = 5
RELAY_TOKEN_HEADER = 'X-Liwan-Proxy-Token'
WELCOME_TYPE = 'WELCOME_MESSAGE'
# The automatic messages TikTok sends by itself, in the order the administrator sees them: TikTok's own type of each, and
# the channel switch that holds the tenant's choice.
PROVIDER_TYPES = {'welcome': WELCOME_TYPE, **AUTO_TYPES}
SWITCH_FIELDS = {'welcome': 'welcome_enabled', **ENABLED_FIELDS}


class TikTokStopRefused(LiwanAccessRule):
    """TikTok kept a channel from being deleted; `pauses` holds the rows (`liwan.inbox.tiktok.pause` values) of what it may have
    switched off before, so that the kept channel gets it back."""

    def __init__(self, refusal, pauses):
        super().__init__(refusal.code, refusal.message, refusal.field, refusal.status, refusal.details)
        self.pauses = pauses


def _liwan_tiktok_relay_config():
    """The shared relay's base URL and its own token from the operator environment, or None (D13).

    The URL is operator configuration: without it the tenant keeps its own direct webhook (the
    `non_saas` topology) and no relay call is made. It is never a condition on the customer type (R6).
    """
    url = (os.environ.get('LIWAN_TIKTOK_RELAY_URL') or '').strip().rstrip('/')
    if not url:
        return None
    # The relay's own token: the guard's LIWAN_SHARED_PROXY_TOKEN never reaches Odoo.
    token = (os.environ.get('LIWAN_TIKTOK_RELAY_TOKEN') or '').strip()
    if not token:
        _logger.warning('LIWAN_TIKTOK_RELAY_URL is set without LIWAN_TIKTOK_RELAY_TOKEN; the relay stays unused')
        return None
    return url, token


def _liwan_tiktok_relay_answer(dbname, subject, method, open_id):
    """The shared relay's answer to one binding call, or None when this deployment runs no relay.

    Both the bind and the unbind name this tenant, because the relay token alone proves no
    tenant: the relay removes a binding only for the tenant that owns it. A binding never makes a
    connect or a delete fail: the failure is logged against `subject` without the token, and the
    cron retries it.
    """
    config = _liwan_tiktok_relay_config()
    if config is None:
        return None
    url, token = config
    try:
        return requests.request(
            method,
            f'{url}/internal/tiktok/bindings/{quote(open_id, safe="")}',
            # The shared registry knows this tenant by the database identifier, its only identity here.
            json={'tenant_id': dbname},
            headers={RELAY_TOKEN_HEADER: token},
            timeout=RELAY_TIMEOUT_SECONDS,
        )
    except requests.RequestException as error:
        _logger.warning('tiktok relay %s failed for %s: %s', method, subject, type(error).__name__)
        return None


class LiwanInboxChannel(models.Model):
    _inherit = 'liwan.inbox.channel'

    # The account's own welcome message (D10): TikTok holds its content and its audit status.
    tiktok_welcome_id = fields.Char(copy=False)
    tiktok_welcome_audit = fields.Selection(
        [('reviewing', 'Reviewing'), ('approved', 'Approved'), ('rejected', 'Rejected')], copy=False,
    )
    # Whether the shared relay holds this account's binding (D13); only the shared SaaS topology has one.
    tiktok_bound = fields.Boolean(default=False, copy=False)
    # Suggested questions and chat prompts (D10): LiwanOS holds the items and mirrors them to TikTok.
    tiktok_questions_enabled = fields.Boolean(default=False, copy=False)
    tiktok_prompts_enabled = fields.Boolean(default=False, copy=False)
    tiktok_shortcut_ids = fields.One2many('liwan.inbox.tiktok.shortcut', 'channel_id')
    # The automatic messages being stopped or restored at TikTok; the switches above stay the tenant's choice.
    tiktok_pause_ids = fields.One2many('liwan.inbox.tiktok.pause', 'channel_id')

    # One TikTok account is one channel: the webhook is routed by the account alone.
    _tiktok_connection_unique = models.UniqueIndex(
        "(connection_id) WHERE kind = 'tiktok'", 'This TikTok business account is already connected to a channel.',
    )

    def _liwan_tiktok_lock(self):
        """Serialize the history-import queueing of one channel across requests on its row (a LiwanOS table)."""
        self.ensure_one()
        self.env.cr.execute('SELECT id FROM liwan_inbox_channel WHERE id = %s FOR UPDATE', [self.id])

    def _liwan_tiktok_test_connection(self):
        """The connection test of a TikTok channel: read the business profile, then mark it connected or error.

        A disabled channel that fails stays disabled, so a failed activation never resumes its traffic.
        """
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                credentials = self._liwan_credentials()
                integration_tiktok.probe(credentials.business_id, {'access_token': credentials.access_token})
        except (errors.ProviderError, integration_errors.ProviderError) as error:
            self.write({'state': 'disabled' if self.state == 'disabled' else 'error', 'last_error': str(error)})
        else:
            self.write({'state': 'connected', 'last_error': False})

    # relay binding (D13)

    def _liwan_tiktok_bind(self):
        """Register the account with the shared relay; `tiktok_bound` records whether it succeeded."""
        self.ensure_one()
        self.env['liwan.entitlement.service']._liwan_require_external_comms()
        open_id = self.connection_id.external_id
        # A queued removal of this account is obsolete. Dropping it before the call keeps the cron from undoing the bind.
        self.env['liwan.inbox.tiktok.unbind'].search([('open_id', '=', open_id)]).unlink()
        answer = _liwan_tiktok_relay_answer(self.env.cr.dbname, f'channel {self.id}', 'PUT', open_id)
        if answer is None:
            return False
        if not answer.ok:
            _logger.warning('tiktok relay refused the binding of channel %s: HTTP %s', self.id, answer.status_code)
            return False
        self.tiktok_bound = True
        return True

    def unlink(self):
        """Deleting a channel queues the removal of its relay routing; a refused deletion queues nothing."""
        open_ids = self.filtered(lambda channel: channel.kind == 'tiktok').mapped('connection_id.external_id')
        result = super().unlink()
        self.env['liwan.inbox.tiktok.unbind']._liwan_queue(open_ids)
        return result

    @api.ondelete(at_uninstall=False)
    def _liwan_tiktok_stop_before_delete(self):
        """Switch off what TikTok sends by itself for the channels: without the row LiwanOS could no longer stop it.

        The ORM asks this after every local refusal (the checks of `unlink`, the approval fence, the access rights) and
        before the rows go, so a deletion refused here changes nothing at TikTok. A refusal of TikTok, or a failure that may
        pass, keeps the channel, and `TikTokStopRefused` names what TikTok may have switched off. An account LiwanOS cannot
        speak for any more (disabled, or to be connected again) does not keep it; on a marked account only a definite refusal
        proves that, never an outage or an unconfirmed answer.

        The pauses go first: a restore the cron is making ends before this stops the same type, and none starts after it.
        """
        self.tiktok_pause_ids.unlink()
        if not self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            return
        pauses = []
        for channel in self.filtered(lambda channel: channel.kind == 'tiktok' and channel.connection_id.state != 'disabled'):
            lost = channel.connection_id.state == 'error'
            try:
                for auto_type in channel._liwan_tiktok_held_types():
                    channel._liwan_tiktok_switch(auto_type, False)
                    pauses.append({'channel_id': channel.id, 'auto_type': auto_type, 'state': 'stopped'})
            except ReconnectRequired:
                _logger.info('tiktok channel %s is deleted without its account: it must be connected again', channel.id)
            except LiwanAccessRule as refusal:
                cause = refusal.__cause__
                uncertain = isinstance(cause, errors.ProviderError) and (cause.retryable or cause.unconfirmed)
                if uncertain:
                    # TikTok may have carried the call out: the restore reads its status first, so a needless one changes nothing.
                    pauses.append({'channel_id': channel.id, 'auto_type': auto_type, 'state': 'restoring'})
                if uncertain or not lost or not isinstance(cause, errors.ProviderError):
                    raise TikTokStopRefused(refusal, pauses) from refusal
                _logger.info('tiktok channel %s is deleted although its marked account refused the call', channel.id)

    @api.model
    def _liwan_tiktok_channels_of(self, open_ids):
        """The TikTok channels of these business accounts, whatever their state."""
        return self.search([('kind', '=', 'tiktok'), ('connection_id.external_id', 'in', open_ids)])

    @api.model
    def _liwan_retry_tiktok_bindings(self):
        """The cron step: remove the queued bindings, then register every active account the relay does not hold yet."""
        entitlement = self.env['liwan.entitlement.service']
        # A demo calls no relay, not even to remove a binding; an unpaid tenant still removes its own.
        if not entitlement._liwan_external_comms_allowed():
            return
        self.env['liwan.inbox.tiktok.unbind']._liwan_run_unbinds()
        if not (entitlement._liwan_may_act_outward() and entitlement._liwan_feature_write(TIKTOK_FEATURE)):
            return
        channels = self.search([
            ('kind', '=', 'tiktok'), ('state', 'in', ('connected', 'error')), ('tiktok_bound', '=', False),
        ])
        # The same cron deadline as the removals above; `process_each` itself logs a bind that raises.
        process_each(channels, lambda channel: channel._liwan_tiktok_bind(), lambda channel, error: None)

    # history import (D11)

    def _liwan_tiktok_active_sync(self):
        """The channel's unfinished history import, if any: one runs at a time."""
        self.ensure_one()
        return self.env['liwan.inbox.tiktok.sync'].search([
            ('channel_id', '=', self.id), ('state', 'in', ACTIVE_STATES),
        ], limit=1)

    def _liwan_tiktok_queue_sync(self):
        """Queue one history import; a second request while one runs is 422 `inbox_tiktok_sync_running`."""
        self.ensure_one()
        # The row lock makes the "none is active" answer and the create one step under two concurrent requests.
        self._liwan_tiktok_lock()
        if self._liwan_tiktok_active_sync():
            raise LiwanAccessRule(
                INVALID, self.env._('A history import of this TikTok account is already running.'),
                details={'reason': 'inbox_tiktok_sync_running'},
            )
        sync = self.env['liwan.inbox.tiktok.sync'].create({
            'channel_id': self.id, 'owner_company_id': self.owner_company_id.id,
        })
        sync._liwan_wake_sync()
        return sync

    def _liwan_tiktok_queue_first_sync(self):
        """Queue the account's history import after a connect; an account that already imported one adds nothing.

        A job that failed did not import, so reconnecting the account starts the import again.
        """
        self.ensure_one()
        sync = self.env['liwan.inbox.tiktok.sync']
        if sync.search_count([('channel_id', '=', self.id), ('state', '!=', 'failed')]):
            return sync
        return self._liwan_tiktok_queue_sync()

    # automation

    def write(self, vals):
        """Switch the account's own welcome off at TikTok when the welcome is disabled here, and on again with it (D10).

        Only a real change of the switch counts: the automation form sends the stored value back with every save. While the
        TikTok module is off the welcome can still be switched off, so that it does not come back with the module; switching it
        on is refused.
        """
        switched = self.browse()
        if 'welcome_enabled' in vals:
            switched = self.filtered(lambda channel: channel.kind == 'tiktok' and channel.welcome_enabled != vals['welcome_enabled'])
        if switched and vals['welcome_enabled'] and self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            self._liwan_require_kind('tiktok')
        held = switched.filtered('tiktok_welcome_id')
        result = super().write(vals)
        for channel in switched.filtered(lambda channel: not channel.welcome_enabled):
            channel._liwan_tiktok_push_welcome()
        # An update of the item does not switch its type on again. The pause cron does, after this change is committed: the same
        # request may still push a new text that TikTok refuses, and a call without an answer is made again.
        resumed = held.filtered('welcome_enabled')
        if resumed and self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            self.env['liwan.inbox.tiktok.pause']._liwan_replace([
                {'channel_id': channel.id, 'auto_type': 'welcome', 'state': 'restoring'} for channel in resumed
            ])
        return result

    def _liwan_set_auto_message(self, purpose, content):
        """Store the welcome record and mirror it to TikTok; the away and rule replies stay LiwanOS's own.

        A disabled welcome keeps the stored content but reaches TikTok only when it is enabled again: the
        account's own item stays disabled (or does not exist yet), so there is nothing to create or update.
        While the TikTok module is off, sending the stored welcome back changes nothing and calls nobody; a new text is refused.
        """
        stored = self._liwan_auto_message(purpose).body
        super()._liwan_set_auto_message(purpose, content)
        if self.kind != 'tiktok' or purpose != 'welcome' or not self.welcome_enabled:
            return
        if self.kind not in self._liwan_open_kinds() and self._liwan_auto_message(purpose).body == stored:
            return
        self._liwan_tiktok_push_welcome()

    def _liwan_tiktok_push_welcome(self):
        """Push the welcome record to TikTok's own WELCOME_MESSAGE (D10); LiwanOS never sends that message itself.

        While the TikTok module is off only switching the welcome off passes: the credentials of any other change are refused.
        """
        self.ensure_one()
        if not self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            return  # A demo keeps the welcome row only: plain writes push it and must not fail.
        if not self.welcome_enabled and not self.tiktok_welcome_id:
            return  # TikTok holds no welcome to switch off.
        if not self.welcome_enabled:
            self._liwan_tiktok_switch_off('welcome')
            return
        credentials = self._liwan_credentials()
        try:
            welcome = self._liwan_auto_message('welcome')
            if not welcome:
                if self.tiktok_welcome_id:
                    tiktok.delete_auto_message(credentials, WELCOME_TYPE, self.tiktok_welcome_id)
                    self.write({'tiktok_welcome_id': False, 'tiktok_welcome_audit': False})
                return
            content = {'welcome_message': {'content': welcome.body}}
            if self.tiktok_welcome_id:
                tiktok.update_auto_message(credentials, WELCOME_TYPE, self.tiktok_welcome_id, content)
            else:
                self.tiktok_welcome_id = tiktok.create_auto_message(credentials, WELCOME_TYPE, content)
        except errors.ProviderError as error:
            raise self._liwan_tiktok_refusal(error) from error
        self.tiktok_welcome_audit = 'reviewing'

    def _liwan_tiktok_refusal(self, error):
        return LiwanAccessRule(
            INVALID, self.env._('TikTok refused the change: %(error)s', error=str(error)),
            details={'reason': 'inbox_tiktok_auto_message_refused'},
        )

    def _liwan_tiktok_switch(self, auto_type, enabled):
        """Switch one automatic message type of the account; switching off works with the TikTok module off too."""
        try:
            tiktok.set_auto_message_status(self._liwan_credentials(closing=not enabled), PROVIDER_TYPES[auto_type], enabled)
        except errors.ProviderError as error:
            raise self._liwan_tiktok_refusal(error) from error

    def _liwan_tiktok_switch_off(self, auto_type):
        """The tenant's own switch-off of one type, which ends its pause: nothing comes back with the module.

        The pause goes first, so a cron run that is working on it finishes before this call to TikTok.
        """
        self.tiktok_pause_ids.filtered(lambda pause: pause.auto_type == auto_type).unlink()
        self._liwan_tiktok_switch(auto_type, False)

    def _liwan_tiktok_enable(self, auto_type):
        """Switch one type on at TikTok unless it is on there already; raises the provider's own error.

        The items are queued again before the call: a conflict with another writer must surface while TikTok has not yet
        disabled them.
        """
        self.ensure_one()
        credentials = self._liwan_credentials()
        enabled, _audits = self._liwan_tiktok_auto_messages(credentials, PROVIDER_TYPES[auto_type])
        if enabled:
            return
        if auto_type in AUTO_TYPES:
            self._liwan_tiktok_requeue(auto_type)
        tiktok.set_auto_message_status(credentials, PROVIDER_TYPES[auto_type], True)

    def _liwan_tiktok_held_types(self):
        """The automatic message types TikTok may still send for the channel: it holds an item of the type, or has it switched on.

        A welcome switched off here is off there too, unlike an item pushed while its kind was never switched from here.
        """
        self.ensure_one()
        held = ['welcome'] if self.tiktok_welcome_id and self.welcome_enabled else []
        pushed = set(self.tiktok_shortcut_ids.filtered('provider_id').mapped('kind'))
        return held + [kind for kind in AUTO_TYPES if kind in pushed or self[ENABLED_FIELDS[kind]]]

    def _liwan_tiktok_wants(self, auto_type):
        """Whether the tenant has one type switched on and TikTok has something to send for it."""
        return self[SWITCH_FIELDS[auto_type]] and auto_type in self._liwan_tiktok_held_types()

    def _liwan_tiktok_shown_pauses(self):
        """The pauses the administrator sees, in the order of the types; a stopped type the tenant has off is no news."""
        self.ensure_one()
        order = list(PROVIDER_TYPES)
        return self.tiktok_pause_ids.filtered(
            lambda pause: pause.state != 'stopped' or self[SWITCH_FIELDS[pause.auto_type]],
        ).sorted(lambda pause: order.index(pause.auto_type))

    def _liwan_tiktok_set_enabled(self, kind, enabled):
        """Switch one kind of automatic message on or off; enabling recreates every stored item."""
        self.ensure_one()
        if enabled:
            self._liwan_tiktok_switch(kind, True)
            self._liwan_tiktok_requeue(kind)
        else:
            self._liwan_tiktok_switch_off(kind)
        self.write({ENABLED_FIELDS[kind]: enabled})

    def _liwan_tiktok_requeue(self, kind):
        """Queue every stored item of one kind to be created again at TikTok.

        TikTok disables every existing item of the kind when the kind is enabled, so the stored items are
        created again (a new provider id) instead of being updated: they are queued and the cron pushes them.
        """
        shortcuts = self.tiktok_shortcut_ids.filtered(lambda shortcut: shortcut.kind == kind)
        shortcuts.write({'provider_id': False})
        shortcuts._liwan_queue_push()
        shortcuts.flush_recordset()

    def _liwan_tiktok_refresh_audit(self):
        """Read TikTok's audit answer and enabled status back for the welcome, the questions and the prompts.

        A paused type is off at TikTok because LiwanOS stopped it, so its status never replaces the tenant's switch.
        """
        self.ensure_one()
        paused = set(self.tiktok_pause_ids.mapped('auto_type'))
        credentials = self._liwan_credentials()
        if self.tiktok_welcome_id:
            _enabled, audits = self._liwan_tiktok_auto_messages(credentials, WELCOME_TYPE)
            self.tiktok_welcome_audit = audits.get(self.tiktok_welcome_id) or self.tiktok_welcome_audit
        for kind, auto_type in AUTO_TYPES.items():
            shortcuts = self.tiktok_shortcut_ids.filtered(
                lambda shortcut: shortcut.kind == kind and shortcut.provider_id,
            )
            if not shortcuts and not self[ENABLED_FIELDS[kind]]:
                continue
            enabled, audits = self._liwan_tiktok_auto_messages(credentials, auto_type)
            if kind not in paused:
                self[ENABLED_FIELDS[kind]] = enabled
            for shortcut in shortcuts:
                audit = audits.get(shortcut.provider_id)
                if audit:
                    shortcut.audit = audit

    def _liwan_tiktok_auto_messages(self, credentials, auto_type):
        """(whether TikTok has this kind enabled, {auto message id: audit status})."""
        status, items = tiktok.get_auto_messages(credentials, auto_type)
        audits = {
            item.get('auto_message_id'): AUDIT_STATUSES.get(str(item.get('audit_status') or '').upper())
            for item in items
        }
        return status == 'ENABLE', audits
