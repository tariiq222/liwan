# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_helpdesk.tests.common import FEATURE, set_feature
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

ROLE = 'helpdesk_manager'


@tagged('liwan', 'liwan_access', 'post_install', '-at_install')
class TestHelpdeskAdminRole(LiwanApiCase):
    """The first tenant administrator of a tenant with the Support Desk holds its manager role."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env['liwan.access.service']
        cls.entitlements = cls.env['liwan.entitlement.service'].sudo()
        cls.profile = cls.env.ref('liwan_platform.tenant_profile')
        cls.company = cls.profile.root_company_id
        cls.founder = new_test_user(
            cls.env, login='helpdesk_founder', groups='liwan_core.group_employee', company_id=cls.company.id,
        )

    def _grant(self, roles_before):
        return self.profile.with_context(**{OPERATOR_CONTEXT: True})._liwan_grant_opened_admin_roles(
            'helpdesk_founder', roles_before,
        )

    def _assignments(self):
        return self.env['liwan.access.assignment'].search([
            ('user_id', '=', self.founder.id), ('company_id', '=', self.company.id), ('role_id.key', '=', ROLE),
        ])

    def test_administrator_roles_include_helpdesk_manager(self):
        self.assertIn(ROLE, self.service._liwan_legacy_admin_roles())

    def test_closed_support_desk_grants_no_role(self):
        set_feature(self, FEATURE, False)
        self.assertNotIn(ROLE, self.entitlements._liwan_entitled_admin_roles())
        self.assertNotIn(ROLE, self._grant([]))
        self.assertFalse(self._assignments())

    def test_opening_the_support_desk_grants_the_role_once(self):
        set_feature(self, FEATURE, False)
        before = self.entitlements._liwan_entitled_admin_roles()
        set_feature(self, FEATURE, True)
        self.assertIn(ROLE, self._grant(before))
        self._grant(before)
        self.assertEqual(len(self._assignments()), 1)
        self.assertIn('helpdesk.tickets.read', self.service._liwan_capability_keys(self.founder, company=self.company))

    def test_system_admin_holds_no_support_desk_capability(self):
        self.assertFalse(
            {key for key in self.service._liwan_builtin_role_grants()['liwan_core.role_system_admin']
             if key.startswith('helpdesk.')},
        )
