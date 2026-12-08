# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The shared-relay bindings still to remove after a TikTok channel is deleted (D13).

A row commits or rolls back with the deletion, so the relay is never called for a channel that still exists, nor
inside the deleting transaction. A failed removal keeps its row, with the count and the reason, for the next run.
"""
import logging

from odoo import api, fields, models

from .batch import process_each
from .channel_tiktok import _liwan_tiktok_relay_answer, _liwan_tiktok_relay_config
from .constants import TIKTOK_RELAY_CRON

_logger = logging.getLogger(__name__)

# The relay's answer when another active tenant holds the account: this tenant has no binding left to remove.
TENANT_CONFLICT = 409


class LiwanInboxTikTokUnbind(models.Model):
    """One relay binding waiting to be removed."""
    _name = 'liwan.inbox.tiktok.unbind'
    _description = 'Customer Messages TikTok relay unbinding'
    # The relay knows the tenant (its database), never a company.
    _liwan_scope = 'tenant'

    open_id = fields.Char(required=True, index=True)
    attempts = fields.Integer(default=0)
    error = fields.Char()

    @api.model
    def _liwan_queue(self, open_ids):
        """Queue the removal of each account's binding and wake the cron; without a relay there is nothing to remove."""
        if not open_ids or _liwan_tiktok_relay_config() is None:
            return
        self.create([{'open_id': open_id} for open_id in open_ids])
        self.env['ir.cron'].browse(self.env['ir.model.data']._xmlid_to_res_id(TIKTOK_RELAY_CRON))._trigger()

    @api.model
    def _liwan_run_unbinds(self):
        """Remove every queued binding, committing after each; the least tried go first."""
        if _liwan_tiktok_relay_config() is None:
            return
        process_each(
            self.search([], order='attempts, id'), lambda row: row._liwan_unbind(),
            lambda row, error: row._liwan_record_failure(type(error).__name__),
        )

    def _liwan_unbind(self):
        self.ensure_one()
        # A reconnect of the same account deletes this row before it binds: the lock keeps the two calls apart.
        if not self.try_lock_for_update():
            return
        answer = _liwan_tiktok_relay_answer(self.env.cr.dbname, f'unbinding {self.id}', 'DELETE', self.open_id)
        if answer is None:
            self._liwan_record_failure('unreachable')
        elif answer.ok or answer.status_code == TENANT_CONFLICT:
            self.unlink()
        else:
            self._liwan_record_failure(f'HTTP {answer.status_code}')

    def _liwan_record_failure(self, reason):
        self.write({'attempts': self.attempts + 1, 'error': reason})
        _logger.warning('tiktok relay unbinding %s failed (attempt %s): %s', self.id, self.attempts, reason)
