# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The automatic messages of a TikTok account held back while the TikTok module is off.

TikTok sends the welcome, the suggested questions and the chat prompts by itself, so switching the module off does not
stop them. One row per channel and type carries the stop, and later the restore, to TikTok. The tenant's own switches are
never touched: they say what comes back.
"""
import logging
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError

from .batch import process_each
from .channel_tiktok import PROVIDER_TYPES
from .constants import (
    BACKOFF_MINUTES,
    MAX_ATTEMPTS,
    TIKTOK_FEATURE,
    TIKTOK_PAUSE_CRON,
)
from odoo.addons.liwan_inbox.adapters import errors, tiktok

_logger = logging.getLogger(__name__)

# After `MAX_ATTEMPTS` failures a call is tried this rarely: TikTok keeps refusing it until someone acts.
SLOW_RETRY = timedelta(days=1)
ERROR_TEXT_LENGTH = 200
# The values of a row whose next call is a first attempt, or that needs none.
NO_FAILURE = {'attempts': 0, 'error': False, 'next_attempt_at': False}


class LiwanInboxTikTokPause(models.Model):
    """One automatic message type of a TikTok channel that is being stopped, is stopped, or is being restored."""
    _name = 'liwan.inbox.tiktok.pause'
    _description = 'Customer Messages TikTok automatic message pause'
    _liwan_scope = 'company'

    channel_id = fields.Many2one('liwan.inbox.channel', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one('res.company', related='channel_id.owner_company_id', store=True, index=True)
    auto_type = fields.Selection(
        [('welcome', 'Welcome'), ('question', 'Suggested questions'), ('prompt', 'Chat prompts')], required=True,
    )
    state = fields.Selection(
        [('stopping', 'Stopping'), ('stopped', 'Stopped'), ('restoring', 'Restoring')], required=True, default='stopping',
    )
    attempts = fields.Integer(default=0)
    error = fields.Char()
    next_attempt_at = fields.Datetime()

    _channel_type_unique = models.Constraint(
        'UNIQUE(channel_id, auto_type)', 'This automatic message of the channel is already paused.',
    )

    @api.model
    def _liwan_should_stop(self):
        """Whether TikTok's automatic messages are held back: the policy decides, never an unpaid or expired lifecycle."""
        return not self.env['liwan.entitlement.service']._liwan_feature_included(TIKTOK_FEATURE)

    @api.model
    def _liwan_wake(self):
        """Ask the pause cron to run now instead of at its next scheduled run."""
        self.env['ir.cron'].browse(self.env['ir.model.data']._xmlid_to_res_id(TIKTOK_PAUSE_CRON))._trigger()

    @api.model
    def _liwan_run_pauses(self):
        """Cron: bring every pause in line with the module, then make the due calls, committing after each."""
        if not self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            return
        if self._liwan_should_stop():
            self._liwan_queue_stops()
        else:
            self._liwan_queue_restores()
        due = self.search([
            ('state', '!=', 'stopped'),
            '|', ('next_attempt_at', '=', False), ('next_attempt_at', '<=', fields.Datetime.now()),
        ], order='attempts, id')
        process_each(due, lambda pause: pause._liwan_call(), lambda pause, error: pause._liwan_record_failure(error))

    @api.model
    def _liwan_queue_stops(self):
        """Queue the stop of every type TikTok may still send, and of every restore the module overtook."""
        self.search([('state', '=', 'restoring')]).write({'state': 'stopping', **NO_FAILURE})
        self.create([
            {'channel_id': channel.id, 'auto_type': auto_type}
            for channel in self.env['liwan.inbox.channel'].search([('kind', '=', 'tiktok')])
            for auto_type in channel._liwan_tiktok_held_types()
            if auto_type not in channel.tiktok_pause_ids.mapped('auto_type')
        ])

    @api.model
    def _liwan_queue_restores(self):
        """Queue the restore of every pause the tenant still wants, and drop the others."""
        pauses = self.search([('state', '!=', 'restoring')])
        wanted = pauses.filtered(lambda pause: pause.channel_id._liwan_tiktok_wants(pause.auto_type))
        (pauses - wanted).unlink()
        wanted.write({'state': 'restoring', **NO_FAILURE})

    @api.model
    def _liwan_keep(self, pauses):
        """Store what a refused deletion left switched off at TikTok (`TikTokStopRefused.pauses`); the cron restores it."""
        for values in pauses:
            self.search([('channel_id', '=', values['channel_id']), ('auto_type', '=', values['auto_type'])]).unlink()
        if self.create(pauses):
            self._liwan_wake()

    def _liwan_call(self):
        """Make this row's call to TikTok, unless the module or the administrator changed it during the run."""
        self.ensure_one()
        if not self.try_lock_for_update() or (self.state == 'stopping') != self._liwan_should_stop():
            return
        if self.state == 'stopping':
            self._liwan_stop()
        elif self.env['liwan.entitlement.service']._liwan_may_act_outward():
            self._liwan_restore()

    def _liwan_stop(self):
        channel = self.channel_id
        tiktok.set_auto_message_status(channel._liwan_credentials(closing=True), PROVIDER_TYPES[self.auto_type], False)
        if self.auto_type in channel._liwan_tiktok_held_types():
            # Also for items pushed while the tenant has their switch off: the row is what keeps the next run from calling again.
            self.write({'state': 'stopped', **NO_FAILURE})
        else:
            self.unlink()

    def _liwan_restore(self):
        channel = self.channel_id
        if channel._liwan_tiktok_wants(self.auto_type):
            try:
                channel._liwan_tiktok_enable(self.auto_type)
            except errors.ProviderError as error:
                if not (error.retryable or error.unconfirmed):
                    raise
                # TikTok may have enabled the type, which disables its items: those queued again stay queued, because the
                # next run finds the type enabled and would not queue them.
                self._liwan_record_failure(error)
                return
        self.unlink()

    def _liwan_record_failure(self, error):
        """Count one failed call and keep its reason for the administrator; the quick retries are followed by a daily one."""
        attempts = self.attempts + 1
        reason = str(error) if isinstance(error, (errors.ProviderError, UserError)) else type(error).__name__
        delay = SLOW_RETRY if attempts >= MAX_ATTEMPTS else timedelta(minutes=BACKOFF_MINUTES[attempts - 1])
        self.write({
            'attempts': attempts, 'error': reason[:ERROR_TEXT_LENGTH], 'next_attempt_at': fields.Datetime.now() + delay,
        })
        level = logging.ERROR if attempts == MAX_ATTEMPTS else logging.WARNING
        _logger.log(level, 'tiktok pause %s (%s) failed (attempt %s): %s', self.id, self.state, attempts, type(error).__name__)
