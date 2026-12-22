# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

# The one mapping between the platform API's capability names (PLATFORM_CAPABILITIES in
# packages/commercial-contracts/src/platform/index.ts, in that order) and the keys of this database's catalog.
CAPABILITY_NAMESPACE = 'platform_center'
PLATFORM_CAPABILITIES = (
    'workspaces.read',
    'workspaces.suspend',
    'workspaces.deletion.withdraw',
    'operations.manage',
    'releases.read',
    'backups.read',
    'health.read',
    'ai_provider.manage',
    'audit.read',
)
CAPABILITY_KEYS = {name: f'{CAPABILITY_NAMESPACE}.{name}' for name in PLATFORM_CAPABILITIES}
# Acting on a workspace needs seeing it. The rest stand alone: the control plane checks each name itself.
PERMISSION_DEPENDENCIES = {
    CAPABILITY_KEYS['workspaces.suspend']: {CAPABILITY_KEYS['workspaces.read']},
    CAPABILITY_KEYS['workspaces.deletion.withdraw']: {CAPABILITY_KEYS['workspaces.read']},
}
ADMIN_ROLE = 'liwan_platform_center.role_platform_center_admin'


class LiwanPlatformCenterAccessService(models.AbstractModel):
    _inherit = 'liwan.access.service'

    @api.model
    def _liwan_capability_definitions(self):
        return super()._liwan_capability_definitions() + tuple(
            {'key': key, 'owner': 'liwan_platform_center'} for key in CAPABILITY_KEYS.values()
        )

    @api.model
    def _liwan_permission_dependencies(self):
        dependencies = super()._liwan_permission_dependencies()
        for key, required in PERMISSION_DEPENDENCIES.items():
            dependencies[key] = dependencies.get(key, set()) | required
        return dependencies

    @api.model
    def _liwan_builtin_role_grants(self):
        # Only this role holds the nine. No other role, legacy group or administrator role is extended with them.
        grants = super()._liwan_builtin_role_grants()
        grants[ADMIN_ROLE] = grants.get(ADMIN_ROLE, set()) | set(CAPABILITY_KEYS.values())
        return grants
