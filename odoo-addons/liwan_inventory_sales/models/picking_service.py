# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class LiwanInventoryPickingService(models.AbstractModel):
    _inherit = 'liwan.inventory.picking.service'

    @api.model
    def _liwan_picking_source(self, picking):
        """The sale order of a delivery, named by its origin: a keeper without Sales read gets no 403, because only the
        order's id (a number, read from the picking's own link) and the origin text the picking holds are answered.
        The order's own fields are never read here."""
        if picking.picking_type_code == 'outgoing' and picking.sale_id:
            return {'kind': 'sale_order', 'id': picking.sale_id.id, 'name': picking.origin or ''}
        return super()._liwan_picking_source(picking)
