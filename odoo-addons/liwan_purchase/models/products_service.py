# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .access_service import ORDERS_MANAGE


class LiwanPurchaseProductsService(models.AbstractModel):
    _inherit = 'liwan.products.service'

    @api.model
    def _liwan_products_feature_keys(self):
        """The products routes are open to a tenant with Purchasing."""
        return (*super()._liwan_products_feature_keys(), 'purchase.enabled')

    @api.model
    def _liwan_products_pick_capabilities(self):
        """Whoever writes a purchase order picks its products."""
        return (*super()._liwan_products_pick_capabilities(), ORDERS_MANAGE)
