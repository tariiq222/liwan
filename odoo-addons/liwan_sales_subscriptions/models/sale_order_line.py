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
