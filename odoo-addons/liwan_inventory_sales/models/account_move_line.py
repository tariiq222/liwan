# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    def _liwan_ledger_lines(self):
        """The lines of these that have sale lines, as the ledger holds them, whatever the caller reads in Sales.

        ``stock_account`` asks a posted sales document for the delivery moves of its lines and the COGS already booked
        for their sale lines, and ``sale_stock`` answers by reading ``sale.order.line``. Sales shows a salesperson only
        their own order lines (``liwan_sales/security/sales_rules.xml``), so a finance poster would be refused with a
        403 on posting what another seller sold, whether or not deliveries are on now (a done delivery outlives a
        switch back to none). The four reads below therefore run elevated, and only ``stock.move`` ids, lines of the
        caller's own ledger and numbers leave them. A line without a sale line stays in the caller's environment.

        The relation is read afresh: its cache is shared by every environment of the transaction and holds what the
        first reader was allowed to see, so a poster who read it first would leave the ledger an empty list.
        """
        ledger = self.sudo()
        ledger.invalidate_recordset(['sale_line_ids'])
        return ledger.filtered('sale_line_ids')

    def _get_sale_stock_move(self):
        """The delivery moves of the sale lines behind these lines, as moves of the caller's environment."""
        moves = super(AccountMoveLine, self._liwan_ledger_lines())._get_sale_stock_move()
        return self.env['stock.move'].browse(moves.ids)

    def _get_cogs_qty(self):
        return super(AccountMoveLine, self._liwan_ledger_lines() or self)._get_cogs_qty()

    def _get_posted_cogs_value(self):
        return super(AccountMoveLine, self._liwan_ledger_lines() or self)._get_posted_cogs_value()

    def _get_lines_from_original_invoice(self):
        original = super(AccountMoveLine, self._liwan_ledger_lines() or self)._get_lines_from_original_invoice()
        return self.browse(original.ids)
