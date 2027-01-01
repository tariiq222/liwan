# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from odoo.addons.liwan_subscriptions.models.access_service import MANAGE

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
    def _liwan_registry_reader_capabilities(self):
        # The module card of a customer shows the labels, presets and switch-off warnings to whoever changes the modules.
        return (*super()._liwan_registry_reader_capabilities(), MANAGE)

    @api.model
    def _liwan_module_definitions(self):
        return super()._liwan_module_definitions() + (
            {'id': 'liwan_platform_center'},
        )
