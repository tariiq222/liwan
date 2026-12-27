# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

STOCK_READ = 'inventory.stock.read'
STOCK_MANAGE = 'inventory.stock.manage'
SETTINGS_MANAGE = 'inventory.settings.manage'

KEEPER_PERMISSIONS = frozenset({STOCK_READ, STOCK_MANAGE})
PERMISSIONS = KEEPER_PERMISSIONS | {SETTINGS_MANAGE}
PERMISSION_DEPENDENCIES = {key: {STOCK_READ} for key in (STOCK_MANAGE, SETTINGS_MANAGE)}


class LiwanInventoryAccessService(models.AbstractModel):
    _inherit = 'liwan.access.service'

    @api.model
    def _liwan_capability_definitions(self):
        return super()._liwan_capability_definitions() + tuple(
            {'key': key, 'owner': 'liwan_inventory'} for key in sorted(PERMISSIONS)
        )

    @api.model
    def _liwan_permission_dependencies(self):
        dependencies = super()._liwan_permission_dependencies()
        for key, required in PERMISSION_DEPENDENCIES.items():
            dependencies[key] = dependencies.get(key, set()) | required
        return dependencies

    @api.model
    def _liwan_builtin_role_grants(self):
        grants = super()._liwan_builtin_role_grants()
        for role_xmlid, keys in (
            ('liwan_inventory.role_inventory_keeper', KEEPER_PERMISSIONS),
            ('liwan_inventory.role_inventory_manager', PERMISSIONS),
            ('liwan_core.role_vendor_support', PERMISSIONS),
        ):
            grants[role_xmlid] = grants.get(role_xmlid, set()) | keys
        return grants

    @api.model
    def _liwan_legacy_admin_roles(self):
        return [*super()._liwan_legacy_admin_roles(), 'inventory_manager']
