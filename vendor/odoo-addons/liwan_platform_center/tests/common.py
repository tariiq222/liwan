# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import new_test_user

from odoo.addons.liwan_api.tests.common import OPERATOR_CONTEXT, LiwanApiCase
from odoo.addons.liwan_platform_center.models.feature_registry import (
    PLATFORM_CENTER_FEATURE,
)

CAPABILITIES_PATH = '/api/v1/platform-center/capabilities'
HOLDER_PASSWORD = 'platform_center_holder_pass_123'
# The Platform API's capability names, in its order: PLATFORM_CAPABILITIES in
# packages/commercial-contracts/src/platform/index.ts (branch control-platform-api). A change there is a change here.
PLATFORM_API_CAPABILITIES = (
    'workspaces.read', 'workspaces.suspend', 'workspaces.deletion.withdraw', 'workspaces.admin_contact.manage',
    'workspaces.support.enter',
    'operations.manage', 'releases.read', 'backups.read', 'backups.start',
    'health.read', 'ai_provider.manage', 'audit.read',
)
ADMIN_ROLE_XMLID = 'liwan_platform_center.role_platform_center_admin'


def switch_center_feature(case, enabled):
    """Turn the platform center feature on or off in the tenant policy, the way the operator writes it."""
    profile = case.env.ref('liwan_platform.tenant_profile')
    profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
        'features': {**(profile.features or {}), PLATFORM_CENTER_FEATURE: enabled},
    })


class PlatformCenterCase(LiwanApiCase):
    """The shared liwan_api fixture plus the helpers to hold the center capabilities through a role."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.service = cls.env['liwan.access.service']

    @classmethod
    def make_person(cls, login, role_xmlids=(), extra_keys=(), groups='liwan_core.group_employee'):
        """A user holding the named built-in roles and, when ``extra_keys`` is set, one custom role with those keys."""
        user = new_test_user(cls.env, login=login, password=HOLDER_PASSWORD, name=login, groups=groups)
        assignments = [{'role_id': cls.env.ref(xmlid).id, 'company_id': cls.company.id} for xmlid in role_xmlids]
        if extra_keys:
            custom = cls.env['liwan.access.role'].create({
                'key': f'{login}_role', 'name_ar': login, 'name_en': login, 'type': 'custom',
                'permission_ids': [(6, 0, cls.env['liwan.access.permission'].search([('key', 'in', list(extra_keys))]).ids)],
            })
            assignments.append({'role_id': custom.id, 'company_id': cls.company.id})
        if assignments:
            cls.service._liwan_replace_assignments(user, assignments)
        return user

    def held_center_keys(self, user):
        return {key for key in self.service._liwan_capability_keys(user, company=self.company) if key.startswith('platform_center.')}

    def read_as(self, user):
        self.authenticate(user.login, HOLDER_PASSWORD)
        return self.api('GET', CAPABILITIES_PATH)
