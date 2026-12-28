# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

# The one mapping between the platform API's capability names (PLATFORM_CAPABILITIES in
# packages/commercial-contracts/src/platform/index.ts, in that order) and the keys of this database's catalog.
# The keys are literals so tools/route_gate_policy.py reads them from the route's `requires_capability`.
CAPABILITY_NAMESPACE = 'platform_center'
PLATFORM_CAPABILITY_KEYS = (
    'platform_center.workspaces.read',
    'platform_center.workspaces.suspend',
    'platform_center.workspaces.deletion.withdraw',
    'platform_center.workspaces.admin_contact.manage',
    'platform_center.workspaces.support.enter',
    'platform_center.operations.manage',
    'platform_center.releases.read',
    'platform_center.backups.read',
    'platform_center.backups.start',
    'platform_center.health.read',
    'platform_center.ai_provider.manage',
    'platform_center.audit.read',
)
CAPABILITY_KEYS = {key.removeprefix(f'{CAPABILITY_NAMESPACE}.'): key for key in PLATFORM_CAPABILITY_KEYS}
SUPPORT_CAPABILITY_KEY = CAPABILITY_KEYS['workspaces.support.enter']
# Acting on a workspace needs seeing it, and starting a backup needs seeing the backups.
# The rest stand alone: the control plane checks each name itself.
PERMISSION_DEPENDENCIES = {
    CAPABILITY_KEYS['workspaces.suspend']: {CAPABILITY_KEYS['workspaces.read']},
    CAPABILITY_KEYS['workspaces.deletion.withdraw']: {CAPABILITY_KEYS['workspaces.read']},
    CAPABILITY_KEYS['workspaces.admin_contact.manage']: {CAPABILITY_KEYS['workspaces.read']},
    SUPPORT_CAPABILITY_KEY: {CAPABILITY_KEYS['workspaces.read']},
    CAPABILITY_KEYS['backups.start']: {CAPABILITY_KEYS['workspaces.read'], CAPABILITY_KEYS['backups.read']},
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
        # Preserve the administrator's eleven grants. Support entry always needs its own explicit assignment.
        grants = super()._liwan_builtin_role_grants()
        grants[ADMIN_ROLE] = grants.get(ADMIN_ROLE, set()) | (set(CAPABILITY_KEYS.values()) - {SUPPORT_CAPABILITY_KEY})
        return grants

    @api.model
    def _liwan_compute_capability_keys(self, user, company):
        keys = super()._liwan_compute_capability_keys(user, company)
        # Root's catalog bypass and inherited branch grants do not authorize a support visit.
        # Reuse the owning access service's explicit company assignments; all other policies stay unchanged.
        if SUPPORT_CAPABILITY_KEY in keys and not any(
            key == SUPPORT_CAPABILITY_KEY for _, key in self._liwan_assignment_grants(user, company)
        ):
            keys.remove(SUPPORT_CAPABILITY_KEY)
        return keys
