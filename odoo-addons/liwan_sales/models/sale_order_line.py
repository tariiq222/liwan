# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class SaleOrderLine(models.Model):
    """Nothing is left to invoice on the lines of an order that is billed elsewhere."""
    _inherit = 'sale.order.line'

    @api.depends('order_id.liwan_billed_elsewhere')
    def _compute_qty_to_invoice(self):
        super()._compute_qty_to_invoice()
        self.filtered('order_id.liwan_billed_elsewhere').qty_to_invoice = 0.0

    @api.depends('order_id.liwan_billed_elsewhere')
    def _compute_untaxed_amount_to_invoice(self):
        super()._compute_untaxed_amount_to_invoice()
        self.filtered('order_id.liwan_billed_elsewhere').untaxed_amount_to_invoice = 0.0

    @api.depends('order_id.liwan_billed_elsewhere')
    def _compute_amount_to_invoice(self):
        super()._compute_amount_to_invoice()
        self.filtered('order_id.liwan_billed_elsewhere').amount_to_invoice = 0.0
