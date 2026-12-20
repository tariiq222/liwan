# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

# The negative quants a refusal lists.
LISTED_REFUSALS = 50


class StockMove(models.Model):
    _inherit = 'stock.move'

    def _action_done(self, cancel_backorder=False):
        """Refuse a completed move that leaves a storable product below zero in an internal location, when the tenant
        blocks negative stock (``liwan.inventory.settings``).

        Done here, after ``super()``, because every way stock leaves a location ends in this method (a transfer, a scrap, a
        stock count, a sale or purchase chain) and what counts is the quantity the whole batch leaves: an outflow and an
        inflow of one call that cancel out pass. The check is per quant (product, location, lot). The refusal is an
        exception, so the caller's transaction rolls the whole move back. Receipts and other inflows are never refused.
        """
        done = super()._action_done(cancel_backorder=cancel_backorder)
        if self.env['liwan.inventory.settings']._liwan_current().negative_stock == 'block':
            done.filtered(lambda move: move.state == 'done')._liwan_refuse_negative_stock()
        return done

    def _liwan_refuse_negative_stock(self):
        """422 ``negative_stock`` listing the quants these done moves took below zero, if any."""
        lines = self.move_line_ids.filtered(
            lambda line: line.product_id.is_storable and line.location_id.usage == 'internal' and line.quantity > 0,
        )
        if not lines:
            return
        drawn = {(line.product_id, line.location_id, line.lot_id) for line in lines}
        quants = self.env['stock.quant'].search([
            ('product_id', 'in', lines.product_id.ids),
            ('location_id', 'in', lines.location_id.ids),
        ])
        totals = {}
        for quant in quants:
            key = (quant.product_id, quant.location_id, quant.lot_id)
            if key in drawn:
                totals[key] = totals.get(key, 0.0) + quant.quantity
        refused = [
            (product, location, quantity) for (product, location, _lot), quantity in totals.items()
            if product.uom_id.compare(quantity, 0.0) < 0
        ]
        if refused:
            code = 'negative_stock'
            raise LiwanAccessRule(
                code, 'the move would leave a product below zero in a location', status=422,
                details={'items': [
                    {
                        'product': {'id': product.id, 'name': product.display_name},
                        'location': {'id': location.id, 'name': location.display_name},
                        'quantity_after': quantity,
                    }
                    for product, location, quantity in refused[:LISTED_REFUSALS]
                ]},
            )
