# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class LiwanPurchaseFeatureRegistry(models.AbstractModel):
    _inherit = 'liwan.feature.registry'

    @api.model
    def _liwan_feature_definitions(self):
        return super()._liwan_feature_definitions() + (
            {
                'key': 'purchase.enabled',
                'type': 'boolean',
                'owner': 'liwan_purchase',
                'module': 'liwan_purchase',
            },
        )

    @api.model
    def _liwan_module_definitions(self):
        return super()._liwan_module_definitions() + (
            {'id': 'liwan_purchase'},
        )
