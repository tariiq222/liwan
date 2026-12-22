# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

READ = 'subscriptions.read'
MANAGE = 'subscriptions.manage'
ACTIVATE = 'subscriptions.activate'
END = 'subscriptions.end'
SETTINGS_MANAGE = 'subscriptions.settings.manage'

PERMISSIONS = frozenset({READ, MANAGE, ACTIVATE, END, SETTINGS_MANAGE})
PERMISSION_DEPENDENCIES = {key: {READ} for key in (MANAGE, ACTIVATE, END, SETTINGS_MANAGE)}


class LiwanSubscriptionsAccessService(models.AbstractModel):
    _inherit = 'liwan.access.service'

    @api.model
    def _liwan_capability_definitions(self):
        return super()._liwan_capability_definitions() + tuple(
            {'key': key, 'owner': 'liwan_subscriptions'} for key in sorted(PERMISSIONS)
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
        role_xmlid = 'liwan_subscriptions.role_subscriptions_manager'
        grants[role_xmlid] = grants.get(role_xmlid, set()) | PERMISSIONS
        return grants

    @api.model
    def _liwan_legacy_capability_keys(self, user):
        keys = super()._liwan_legacy_capability_keys(user)
        if user.has_group('liwan_subscriptions.group_subscriptions_manager'):
            keys |= PERMISSIONS
        return keys

    @api.model
    def _liwan_legacy_admin_roles(self):
        return [*super()._liwan_legacy_admin_roles(), 'subscriptions_manager']
