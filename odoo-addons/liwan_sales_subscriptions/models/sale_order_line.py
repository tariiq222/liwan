# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    # The price of one unit for one cycle, tax exclusive, that the subscription takes (0 without subscription terms).
    # Computed elevated: a branch session cannot read the taxes of its root company.
    liwan_subscription_price = fields.Monetary(compute='_compute_liwan_subscription_price', compute_sudo=True)

    @api.depends(
        'order_id.liwan_subscription_cycle', 'order_id.amount_total', 'order_id.order_line.price_subtotal',
        'order_id.order_line.product_uom_qty', 'order_id.order_line.tax_ids',
    )
    def _compute_liwan_subscription_price(self):
        prices = {}
        for order in self.order_id.filtered('liwan_subscription_cycle'):
            prices.update(order._liwan_subscription_prices())
        for line in self:
            line.liwan_subscription_price = prices.get(line, 0.0)

    def _liwan_subscription_billed(self):
        """The lines Subscriptions bills, so Sales has nothing to invoice on them."""
        return self.filtered(lambda line: line.order_id.liwan_subscription_cycle)

    @api.depends('order_id.liwan_subscription_cycle')
    def _compute_qty_to_invoice(self):
        super()._compute_qty_to_invoice()
        self._liwan_subscription_billed().qty_to_invoice = 0.0

    @api.depends('order_id.liwan_subscription_cycle')
    def _compute_untaxed_amount_to_invoice(self):
        super()._compute_untaxed_amount_to_invoice()
        self._liwan_subscription_billed().untaxed_amount_to_invoice = 0.0

    @api.depends('order_id.liwan_subscription_cycle')
    def _compute_amount_to_invoice(self):
        super()._compute_amount_to_invoice()
        self._liwan_subscription_billed().amount_to_invoice = 0.0
