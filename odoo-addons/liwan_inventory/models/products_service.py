# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class LiwanInventoryProductsService(models.AbstractModel):
    """The products of a tenant with Inventory: its stock is kept per product, so the products routes open with it."""
    _inherit = 'liwan.products.service'

    @api.model
    def _liwan_products_feature_keys(self):
        return (*super()._liwan_products_feature_keys(), 'inventory.enabled')
