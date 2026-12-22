# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

PLATFORM_CENTER_FEATURE = 'platform_center.enabled'


class LiwanPlatformCenterFeatureRegistry(models.AbstractModel):
    _inherit = 'liwan.feature.registry'

    @api.model
    def _liwan_feature_definitions(self):
        # Registered closed: a database whose policy never turns the key on answers every route 403 feature_not_included.
        return super()._liwan_feature_definitions() + (
            {
                'key': 'platform_center.enabled',
                'type': 'boolean',
                'owner': 'liwan_platform_center',
                'module': 'liwan_platform_center',
            },
        )

    @api.model
    def _liwan_module_definitions(self):
        return super()._liwan_module_definitions() + (
            {'id': 'liwan_platform_center'},
        )
