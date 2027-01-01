# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util
from pathlib import Path

from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged

MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.20.1' / 'end-first-administrator-employee.py'
BEFORE = '19.0.1.20.0'


def load_migration():
    spec = importlib.util.spec_from_file_location('end_first_administrator_employee', MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestFirstAdministratorEmployee(TransactionCase):
    """An administrator provisioned before the employee role was part of provisioning gets it at the upgrade."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.migration = load_migration()
        cls.tenant_profile = cls.env.ref('liwan_platform.tenant_profile')
        cls.tenant_profile._liwan_initialize_legacy_policy(cls.env['liwan.feature.registry']._liwan_installed_module_ids())
        cls.company = cls.tenant_profile.root_company_id
        cls.entitlements = cls.env['liwan.entitlement.service']
        cls.admin = cls.env.ref('base.user_admin')
        cls.support = cls.env.ref('liwan_core.group_vendor_support')
        # The state shared provisioning left: the customer's own administrator, with the roles its plan opened then.
        cls.admin.write({'group_ids': [Command.unlink(cls.support.id)]})
        cls.env['liwan.access.assignment'].search([('user_id', '=', cls.admin.id)]).unlink()
        roles = cls.env['liwan.access.role'].search([
            ('key', 'in', [key for key in cls.entitlements._liwan_entitled_admin_roles() if key != 'employee']),
        ])
        cls.env['liwan.access.assignment'].create([
            {'user_id': cls.admin.id, 'role_id': role.id, 'company_id': cls.company.id} for role in roles
        ])

    def _held(self, user):
        return self.env['liwan.access.assignment'].search([
            ('user_id', '=', user.id), ('company_id', '=', self.company.id),
        ]).mapped('role_id.key')

    def test_the_first_administrator_gets_the_role_once_and_passes_the_provisioning_read_back(self):
        other = new_test_user(self.env, login='second_admin', groups='base.group_user')
        self.env['liwan.access.assignment'].create({
            'user_id': other.id, 'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': self.company.id,
        })
        before = self._held(self.admin)
        self.assertNotIn('employee', before)
        for _run in range(2):
            self.migration.migrate(self.env.cr, BEFORE)
            self.assertEqual(sorted(self._held(self.admin)), sorted([*before, 'employee']))
        # What tools/shared_saas_lifecycle/odoo_effect.py compares when it reads a provisioned workspace back.
        self.assertLessEqual(set(self.entitlements._liwan_entitled_admin_roles()), set(self._held(self.admin)))
        self.assertEqual(self._held(other), ['system_admin'])

    def test_a_fresh_install_changes_nothing(self):
        before = self._held(self.admin)
        self.migration.migrate(self.env.cr, None)
        self.assertEqual(self._held(self.admin), before)

    def test_vendor_support_a_stopped_account_and_a_former_administrator_are_left_alone(self):
        system_admin = self.env['liwan.access.assignment'].search([
            ('user_id', '=', self.admin.id), ('role_id.key', '=', 'system_admin'),
        ])
        for name, prepare in (
            ('vendor support', lambda: self.admin.write({'group_ids': [Command.link(self.support.id)]})),
            ('stopped', lambda: self.admin.write({'active': False})),
            ('former administrator', system_admin.unlink),
        ):
            with self.subTest(name), self.env.cr.savepoint() as savepoint:
                prepare()
                self.migration.migrate(self.env.cr, BEFORE)
                self.assertNotIn('employee', self._held(self.admin))
                savepoint.close(rollback=True)
                self.env.invalidate_all()
