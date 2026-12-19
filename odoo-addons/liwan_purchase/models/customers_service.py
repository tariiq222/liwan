# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .access_service import ORDERS_MANAGE


class LiwanPurchaseCustomersService(models.AbstractModel):
    _inherit = 'liwan.customers.service'

    @api.model
    def _liwan_customers_feature_keys(self):
        """The customer pick route is open to a tenant with Purchasing."""
        return (*super()._liwan_customers_feature_keys(), 'purchase.enabled')

    @api.model
    def _liwan_customers_pick_capabilities(self):
        """Whoever writes a purchase order picks its vendor."""
        return (*super()._liwan_customers_pick_capabilities(), ORDERS_MANAGE)
