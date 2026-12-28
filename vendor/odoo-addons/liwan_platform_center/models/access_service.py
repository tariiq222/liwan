# Part of Odoo. See LICENSE file for full copyright and licensing details.
import hashlib
import json

from odoo import api, models
from odoo.exceptions import AccessError

from odoo.addons.liwan_platform_center.models.feature_registry import (
    PLATFORM_CENTER_FEATURE,
)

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
PRINCIPAL_UNAVAILABLE = 'support_principal_unavailable'


class LiwanPlatformCenterAccessService(models.AbstractModel):
    _inherit = 'liwan.access.service'

    @api.model
    def _liwan_support_principal(self):
        """Current staff identity and live direct-grant evidence, never an arbitrary user's identity."""
        user, company = self.env.user, self.env.company
        entitlements = self.env['liwan.entitlement.service']
        profile = entitlements._liwan_profile()
        if (
            not user.active or user.share or user._is_public()
            or self._liwan_is_vendor_support(user)
            or entitlements._liwan_actor_read_only(user)
            or company.liwan_read_only
            or company != profile.root_company_id
            or profile.commercial_mode != 'saas'
            or not entitlements._liwan_may_act_outward()
        ):
            raise AccessError(PRINCIPAL_UNAVAILABLE)
        entitlements.require(PLATFORM_CENTER_FEATURE)
        required = {SUPPORT_CAPABILITY_KEY, CAPABILITY_KEYS['workspaces.read']}
        for key in required:
            self._liwan_require_capability(key)
        # The support capability conveys proof of its own assignments, not the access.users.read /
        # access.roles.read capabilities enforced by the assignment and role models' read hooks.
        assignments = self.env['liwan.access.assignment'].sudo().search([
            ('user_id', '=', user.id), ('company_id', '=', company.id),
            ('role_id.active', '=', True), ('role_id.assignable', '=', True),
            '|', ('role_id.company_id', '=', False), ('role_id.company_id', '=', company.id),
        ])
        grants = assignments.filtered(lambda item: required.intersection(item.role_id.permission_ids.mapped('key')))
        direct = set(grants.role_id.permission_ids.mapped('key'))
        if not required <= direct or 'hr.employee' not in self.env.registry:
            raise AccessError(PRINCIPAL_UNAVAILABLE)
        # HR's read hooks require hr.employees.read. Only this staff member's exact active company
        # record is read, after both grants, without exposing the HR directory or private fields.
        employee = self.env['hr.employee'].sudo().with_context(active_test=False).search([
            ('user_id', '=', user.id), ('company_id', '=', company.id),
        ], limit=2)
        if len(employee) != 1 or not employee.active or not (employee.name or '').strip():
            raise AccessError(PRINCIPAL_UNAVAILABLE)
        # Existing assignment writers atomically bump this user's access version, including a
        # same-row rebind and restoration. Role versions also advance on every permission edit.
        # Unrelated employees' assignments do not change this evidence; timestamps are unnecessary.
        evidence = {
            'actor_subject': user.liwan_platform_actor_subject,
            'actor_user_id': user.id,
            'company_id': company.id,
            'user_version': user.liwan_access_version,
            'session_version': user.liwan_session_version,
            'assignments': sorted((item.id, item.role_id.id, item.role_id.version) for item in grants),
        }
        fingerprint = hashlib.sha256(json.dumps(evidence, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        return {
            'actor_user_id': user.id,
            'actor_subject': user.liwan_platform_actor_subject,
            'employee_name': employee.name,
            'staff_grant': fingerprint,
        }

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
