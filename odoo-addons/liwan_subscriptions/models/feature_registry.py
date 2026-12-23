# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class LiwanSubscriptionsFeatureRegistry(models.AbstractModel):
    _inherit = 'liwan.feature.registry'

    @api.model
    def _liwan_feature_definitions(self):
        return super()._liwan_feature_definitions() + (
            {
                'key': 'subscriptions.enabled',
                'type': 'boolean',
                'owner': 'liwan_subscriptions',
                'module': 'liwan_subscriptions',
            },
        )

    @api.model
    def _liwan_module_definitions(self):
        return super()._liwan_module_definitions() + (
            {'id': 'liwan_subscriptions'},
        )
