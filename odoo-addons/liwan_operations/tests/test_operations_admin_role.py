# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_approval_service.models.access_service import (
    MANAGER_PERMISSIONS,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

ROLE = 'operations_manager'


@tagged('liwan', 'liwan_access', 'post_install', '-at_install')
class TestOperationsAdminRole(LiwanApiCase):
    """Operations is part of the base every plan includes, so the first tenant administrator manages it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env['liwan.access.service']
        cls.tenant_profile = cls.env.ref('liwan_platform.tenant_profile')
        cls.company = cls.tenant_profile.root_company_id
        cls.founder = new_test_user(
            cls.env, login='operations_founder', groups='liwan_core.group_employee', company_id=cls.company.id,
        )

    def _grant(self, roles_before):
        return self.tenant_profile.with_context(**{OPERATOR_CONTEXT: True})._liwan_grant_opened_admin_roles(
            'operations_founder', roles_before,
        )

    def _assignments(self):
        return self.env['liwan.access.assignment'].search([
            ('user_id', '=', self.founder.id), ('company_id', '=', self.company.id), ('role_id.key', '=', ROLE),
        ])

    def test_every_policy_opens_the_operations_manager_role(self):
        self.assertIn(ROLE, self.service._liwan_legacy_admin_roles())
        self.assertIn(ROLE, self.env['liwan.entitlement.service'].sudo()._liwan_entitled_admin_roles())

    def test_provisioning_grants_the_role_once(self):
        self.assertIn(ROLE, self._grant([]))
        self._grant([])
        self.assertEqual(len(self._assignments()), 1)
        self.assertLessEqual(MANAGER_PERMISSIONS, self.service._liwan_capability_keys(self.founder, company=self.company))

    def test_a_policy_change_does_not_grant_the_role_again(self):
        before = self.env['liwan.entitlement.service'].sudo()._liwan_entitled_admin_roles()
        self.assertEqual(self._grant(before), [])
        self.assertFalse(self._assignments())

    def test_system_admin_holds_no_operations_management_capability(self):
        system_admin = self.service._liwan_builtin_role_grants()['liwan_core.role_system_admin']
        self.assertFalse(system_admin & {'operations.monitoring.read', 'operations.processes.manage'})
