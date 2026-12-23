# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .access_service import MANAGE, READ


class LiwanSubscriptionsProductsService(models.AbstractModel):
    _inherit = 'liwan.products.service'

    @api.model
    def _liwan_products_feature_keys(self):
        """The products routes are open to a tenant with Subscriptions."""
        return (*super()._liwan_products_feature_keys(), 'subscriptions.enabled')

    @api.model
    def _liwan_products_pick_capabilities(self):
        """Whoever writes the lines of a subscription picks its products."""
        return (*super()._liwan_products_pick_capabilities(), MANAGE)

    @api.model
    def _liwan_products_price_capabilities(self):
        """Whoever reads a subscription sees the price of its lines."""
        return (*super()._liwan_products_price_capabilities(), READ)
