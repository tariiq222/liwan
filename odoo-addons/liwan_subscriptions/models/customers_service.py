# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .access_service import MANAGE


class LiwanSubscriptionsCustomersService(models.AbstractModel):
    _inherit = 'liwan.customers.service'

    @api.model
    def _liwan_customers_feature_keys(self):
        """The customer pick route is open to a tenant with Subscriptions."""
        return (*super()._liwan_customers_feature_keys(), 'subscriptions.enabled')

    @api.model
    def _liwan_customers_pick_capabilities(self):
        """Whoever creates a subscription picks its customer."""
        return (*super()._liwan_customers_pick_capabilities(), MANAGE)
