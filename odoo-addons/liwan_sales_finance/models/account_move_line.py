# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    def _liwan_kept_taxes(self):
        """Also the taxes of the order lines this line invoices.

        ``liwan_orders`` lets a confirmed order line keep the tax it was issued with when its establishment leaves
        the VAT registration, and stock copies that tax to the invoice line (``sale.order.line._prepare_invoice_line``,
        sale/models/sale_order_line.py:1544): the invoice of that order, staff-made or made when a payment settles,
        states what the order sold. The order lines are read as the ledger holds them (``account.move._liwan_ledger``):
        a caller who does not read the sale would find no line and lose a tax the line keeps.
        """
        ledger_line = self.with_env(self.move_id._liwan_ledger().env)
        return super()._liwan_kept_taxes() | ledger_line.sale_line_ids.tax_ids
