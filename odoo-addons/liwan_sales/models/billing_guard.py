# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2.errors import UniqueViolation

from odoo import api, fields, models
from odoo.exceptions import ConcurrencyError
from odoo.tools import SQL


class LiwanSalesBillingGuard(models.Model):
    """One row per order, written by every billing decision on it so that concurrent decisions serialize.

    The billing plan locks the order row, but a lock does not refresh a REPEATABLE READ snapshot: a transaction that
    started before another one's invoice committed still reads the old figures. The write on this row makes it fail
    serialization, and Odoo runs it again on what the first one committed. The row is LiwanOS's own, so a caller who
    may bill an order they cannot write (stock's personal rule on ``sale.order``) writes it too.
    """
    _name = 'liwan.sales.billing.guard'
    _description = 'Sales billing guard'
    # A lock row per order with no business data: the order carries the company.
    _liwan_scope = 'global'

    order_id = fields.Many2one('sale.order', required=True, index=True, ondelete='cascade')

    _order_unique = models.Constraint('UNIQUE(order_id)', 'an order has one billing guard')

    @api.model
    def _liwan_touch(self, orders):
        """Write the guard row of each of ``orders`` (created when missing), in order-id order so writes never
        deadlock. A transaction whose snapshot is older than another's committed write fails serialization here."""
        guards = self.search([('order_id', 'in', orders.ids)])
        for order in orders - guards.order_id:
            try:
                with self.env.cr.savepoint():
                    guards |= self.create({'order_id': order.id})
            except UniqueViolation as error:
                # Committed by a concurrent transaction after this snapshot: only a retry can see it.
                message = 'concurrent sales billing guard creation; retry transaction'
                raise ConcurrencyError(message) from error
        for guard in guards.sorted(lambda guard: guard.order_id.id):
            self.env.cr.execute(SQL(
                "UPDATE %s SET write_date = CURRENT_TIMESTAMP AT TIME ZONE 'UTC' WHERE id = %s",
                SQL.identifier(self._table), guard.id,
            ))
        guards.invalidate_recordset(['write_date'])
