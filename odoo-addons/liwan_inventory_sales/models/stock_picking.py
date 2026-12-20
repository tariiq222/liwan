# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    def button_validate(self):
        """Ask the order of each outgoing delivery whether it may leave now (``_liwan_delivery_hold``); a hold is a 422."""
        for picking in self:
            if picking.picking_type_code == 'outgoing' and picking.sale_id:
                picking.sale_id._liwan_delivery_hold()
        return super().button_validate()
