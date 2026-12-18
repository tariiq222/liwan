# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    def _action_launch_stock_rule(self, *, previous_product_uom_qty=False):
        """Create no delivery for a confirmed sale unless the tenant's deliveries are on (``liwan.inventory.settings``).

        Stock's ``sale_stock`` makes a delivery transfer for every goods line and reads the delivered quantity from its
        moves, so installing it would give every tenant a delivery per sale and a delivered quantity stuck at zero.
        Called from the line's create and write and from the order's confirmation; it runs on a single path.
        """
        if not self.env['liwan.inventory.settings']._liwan_delivery_pickings_enabled():
            return True
        return super()._action_launch_stock_rule(previous_product_uom_qty=previous_product_uom_qty)
