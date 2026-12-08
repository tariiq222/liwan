# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The shared-relay bindings still to remove after a TikTok channel is deleted (D13).

A row commits or rolls back with the deletion, so the relay is never called for a channel that still exists, nor
inside the deleting transaction. A failed removal keeps its row, with the count and the reason, for a later run.
"""
import logging
from datetime import timedelta

from odoo import api, fields, models

from .batch import process_each
from .channel_tiktok import _liwan_tiktok_relay_answer, _liwan_tiktok_relay_config
from .constants import MAX_ATTEMPTS, TIKTOK_RELAY_CRON

_logger = logging.getLogger(__name__)

# The relay's answer when another active tenant holds the account: this tenant has no binding left to remove.
TENANT_CONFLICT = 409
# After `MAX_ATTEMPTS` failures a removal is tried this rarely, so a broken relay is not hammered.
SLOW_RETRY = timedelta(days=1)


class LiwanInboxTikTokUnbind(models.Model):
    """One relay binding waiting to be removed."""
    _name = 'liwan.inbox.tiktok.unbind'
    _description = 'Customer Messages TikTok relay unbinding'
    # The relay knows the tenant (its database), never a company.
    _liwan_scope = 'tenant'

    open_id = fields.Char(required=True, index=True)
    attempts = fields.Integer(default=0)
    error = fields.Char()
    next_attempt_at = fields.Datetime()

    @api.model
    def _liwan_queue(self, open_ids):
        """Queue the removal of each account's binding and wake the cron; without a relay there is nothing to remove."""
        if not open_ids or _liwan_tiktok_relay_config() is None:
            return
        self.create([{'open_id': open_id} for open_id in open_ids])
        self.env['ir.cron'].browse(self.env['ir.model.data']._xmlid_to_res_id(TIKTOK_RELAY_CRON))._trigger()

    @api.model
    def _liwan_run_unbinds(self):
        """Remove every due binding, committing after each; the least tried go first."""
        if _liwan_tiktok_relay_config() is None:
            return
        due = self.search(
            ['|', ('next_attempt_at', '=', False), ('next_attempt_at', '<=', fields.Datetime.now())], order='attempts, id',
        )
        removed = []
        process_each(
            due, lambda row: row._liwan_unbind(removed),
            lambda row, error: row._liwan_record_failure(type(error).__name__),
        )
        # A channel committed while its account was being removed is only visible after the commit above: bind it again.
        self.env['liwan.inbox.channel']._liwan_tiktok_channels_of(removed).write({'tiktok_bound': False})

    def _liwan_unbind(self, removed):
        """Remove this binding unless the account has a channel again; `removed` collects what the relay dropped."""
        self.ensure_one()
        # A reconnect of the same account deletes this row before it binds: the lock keeps the two calls apart.
        if not self.try_lock_for_update():
            return
        # A channel being created holds a key lock on its connection until it commits, so the row waits for it; one
        # created during the call waits for this lock, so its bind follows the removal.
        connections = self.env['liwan.integration.connection'].search([
            ('provider', '=', 'tiktok'), ('external_id', '=', self.open_id),
        ])
        if len(connections.try_lock_for_update()) != len(connections):
            return
        if self.env['liwan.inbox.channel']._liwan_tiktok_channels_of([self.open_id]):
            self.unlink()
            return
        answer = _liwan_tiktok_relay_answer(self.env.cr.dbname, f'unbinding {self.id}', 'DELETE', self.open_id)
        if answer is None:
            self._liwan_record_failure('unreachable')
        elif answer.ok:
            removed.append(self.open_id)
            self.unlink()
        elif answer.status_code == TENANT_CONFLICT:
            self.unlink()
        else:
            self._liwan_record_failure(f'HTTP {answer.status_code}')

    def _liwan_record_failure(self, reason):
        """Count one failed attempt; the one that exhausts the quick retries is reported once to the operator."""
        attempts = self.attempts + 1
        self.write({
            'attempts': attempts, 'error': reason,
            'next_attempt_at': fields.Datetime.now() + SLOW_RETRY if attempts >= MAX_ATTEMPTS else False,
        })
        # The channel is gone, so there is no manager bell to ring: the relay's operator reads the error log.
        level = logging.ERROR if attempts == MAX_ATTEMPTS else logging.WARNING
        _logger.log(level, 'tiktok relay unbinding %s failed (attempt %s): %s', self.id, attempts, reason)
