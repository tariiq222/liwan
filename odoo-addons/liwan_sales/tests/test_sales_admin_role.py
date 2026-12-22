# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

KEPT_LIMITS = ('users.limit', 'storage.limit_mb', 'branches.extra_limit')
ROLE = 'sales_manager'


@tagged('liwan', 'liwan_access', 'post_install', '-at_install')
class TestSalesAdminRole(LiwanApiCase):
    """The first tenant administrator of a tenant with Sales holds the Sales manager role, like every other application."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env['liwan.access.service']
        cls.entitlements = cls.env['liwan.entitlement.service'].sudo()
        cls.tenant_profile = cls.env.ref('liwan_platform.tenant_profile')
        cls.tenant_profile._liwan_initialize_legacy_policy(cls.env['liwan.feature.registry']._liwan_installed_module_ids())
        cls.company = cls.tenant_profile.root_company_id
        cls.founder = new_test_user(
            cls.env, login='sales_founder', groups='liwan_core.group_employee', company_id=cls.company.id,
        )
        cls.env['liwan.access.assignment'].create({
            'user_id': cls.founder.id, 'role_id': cls.env.ref('liwan_core.role_system_admin').id,
            'company_id': cls.company.id,
        })

    def _operator(self):
        return self.tenant_profile.with_context(**{OPERATOR_CONTEXT: True})

    def _set_sales(self, enabled):
        closed = self.entitlements._liwan_close_unlisted_features(
            {key: value for key, value in self.tenant_profile.features.items() if key in KEPT_LIMITS},
        )
        self._operator().write({'features': {**closed, 'sales.enabled': enabled}})

    def _assignments(self, user):
        return self.env['liwan.access.assignment'].search([
            ('user_id', '=', user.id), ('company_id', '=', self.company.id), ('role_id.key', '=', ROLE),
        ])

    def _keys(self, user):
        return self.service._liwan_capability_keys(user, company=self.company)

    def test_administrator_roles_include_sales_manager(self):
        self.assertIn(ROLE, self.service._liwan_legacy_admin_roles())

    def test_system_admin_alone_holds_no_sales_capability(self):
        self._set_sales(True)
        self.assertFalse(
            {key for key in self.service._liwan_builtin_role_grants()['liwan_core.role_system_admin']
             if key.startswith('sales.')},
        )
        self.assertFalse({key for key in self._keys(self.founder) if key.startswith('sales.')})

    def test_provisioning_grants_the_role_only_when_sales_is_in_the_plan(self):
        self._set_sales(False)
        self.assertNotIn(ROLE, self.entitlements._liwan_entitled_admin_roles())
        self.assertNotIn(ROLE, self._operator()._liwan_grant_opened_admin_roles('sales_founder', []))
        self.assertFalse(self._assignments(self.founder))
        self._set_sales(True)
        self.assertIn(ROLE, self.entitlements._liwan_entitled_admin_roles())
        self.assertIn(ROLE, self._operator()._liwan_grant_opened_admin_roles('sales_founder', []))
        self.assertEqual(len(self._assignments(self.founder)), 1)
        self.assertIn('sales.read', self._keys(self.founder))

    def test_opening_sales_later_grants_the_role_once(self):
        self._set_sales(False)
        before = self.entitlements._liwan_entitled_admin_roles()
        self._set_sales(True)
        self._operator()._liwan_grant_opened_admin_roles('sales_founder', before)
        self._operator()._liwan_grant_opened_admin_roles('sales_founder', before)
        self.assertEqual(len(self._assignments(self.founder)), 1)

    def test_a_removed_role_stays_removed_while_the_plan_keeps_sales(self):
        self._set_sales(True)
        self._operator()._liwan_grant_opened_admin_roles('sales_founder', [])
        # An ordinary assignment: the founder drops it through the same service every role change uses.
        self.service.with_user(self.founder).with_company(self.company)._liwan_replace_assignments(self.founder, [{
            'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': self.company.id,
        }])
        self.assertFalse(self._assignments(self.founder))
        self.assertNotIn('sales.read', self._keys(self.founder))
        # A later policy change that leaves Sales open opens nothing new, so nothing is granted again.
        before = self.entitlements._liwan_entitled_admin_roles()
        self.assertEqual(self._operator()._liwan_grant_opened_admin_roles('sales_founder', before), [])
        self.assertFalse(self._assignments(self.founder))

    def test_losing_sales_keeps_the_assignment(self):
        self._set_sales(True)
        self._operator()._liwan_grant_opened_admin_roles('sales_founder', [])
        before = self.entitlements._liwan_entitled_admin_roles()
        self._set_sales(False)
        self.assertEqual(self._operator()._liwan_grant_opened_admin_roles('sales_founder', before), [])
        self.assertEqual(len(self._assignments(self.founder)), 1)
