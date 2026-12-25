# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import ValidationError
from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_hr.models.access_service import (
    EMPLOYEE_HR_PERMISSIONS,
    EXPENSE_PERMISSIONS,
    HR_PERMISSION_DEPENDENCIES,
    HR_PERMISSIONS,
    PAYROLL_OFFBOARDING_PERMISSIONS,
    PAYROLL_PERMISSIONS,
    PRIVATE_HR_PERMISSIONS,
)

# The five HR areas added over ready-made engines: capability -> (group xmlid suffix
# under ``liwan_hr.``, the stock group that group implies or None).
HR_AREA_GROUPS = {
    'hr.recruitment.read': ('group_cap_hr_recruitment_read', None),
    'hr.recruitment.manage': (
        'group_cap_hr_recruitment_manage', 'hr_recruitment.group_hr_recruitment_user',
    ),
    'hr.shifts.read': ('group_cap_hr_shifts_read', None),
    'hr.shifts.manage': ('group_cap_hr_shifts_manage', None),
    'hr.onboarding.read': ('group_cap_hr_onboarding_read', None),
    'hr.onboarding.manage': ('group_cap_hr_onboarding_manage', None),
    'hr.offboarding.read': ('group_cap_hr_offboarding_read', None),
    'hr.offboarding.manage': ('group_cap_hr_offboarding_manage', None),
    'hr.assets.read': ('group_cap_hr_assets_read', None),
    'hr.assets.manage': ('group_cap_hr_assets_manage', 'maintenance.group_equipment_manager'),
    'hr.warnings.read': ('group_cap_hr_warnings_read', None),
    'hr.warnings.manage': ('group_cap_hr_warnings_manage', None),
    'hr.insurance.read': ('group_cap_hr_insurance_read', None),
    'hr.insurance.manage': ('group_cap_hr_insurance_manage', None),
}
HR_AREA_PERMISSIONS = frozenset(HR_AREA_GROUPS)
HR_AREA_DEPENDENCIES = {
    'hr.recruitment.read': frozenset(),
    'hr.recruitment.manage': frozenset({'hr.recruitment.read'}),
    'hr.shifts.read': frozenset({'hr.employees.read'}),
    'hr.shifts.manage': frozenset({'hr.shifts.read', 'hr.employees.manage'}),
    'hr.onboarding.read': frozenset({'hr.employees.read'}),
    'hr.onboarding.manage': frozenset({'hr.onboarding.read', 'hr.employees.manage'}),
    'hr.offboarding.read': frozenset({'hr.employees.read'}),
    'hr.offboarding.manage': frozenset({'hr.offboarding.read', 'hr.employees.manage'}),
    'hr.assets.read': frozenset({'hr.employees.read'}),
    'hr.assets.manage': frozenset({'hr.assets.read'}),
    'hr.warnings.read': frozenset({'hr.employees.read'}),
    'hr.warnings.manage': frozenset({'hr.warnings.read'}),
    'hr.insurance.read': frozenset({'hr.employees.read'}),
    'hr.insurance.manage': frozenset({'hr.insurance.read'}),
}
# The three area capabilities whose engine writes hr.version or the employee record (a shift
# assignment, the plan launch follower write, the departure wizard). They require
# hr.employees.manage, whose group already implies hr.group_hr_user, so their own groups
# must imply nothing at all.
EMPLOYEES_MANAGE_AREAS = frozenset({'hr.shifts.manage', 'hr.onboarding.manage', 'hr.offboarding.manage'})
HR_AREA_FEATURES = (
    'hr.recruitment', 'hr.shifts', 'hr.onboarding', 'hr.offboarding', 'hr.assets', 'hr.warnings', 'hr.insurance',
)
# No capability group may open these, in this version or through a future engine link.
FORBIDDEN_IMPLICATIONS = (
    'hr.group_hr_user',
    'hr.group_hr_manager',
    'hr_holidays.group_hr_holidays_user',
)
EMPLOYEE_HR_KEYS = frozenset({
    'hr.employees.read', 'hr.departments.read', 'hr.leave.read', 'hr.leave.request',
})


@tagged('liwan', 'liwan_access')
class TestHrAccessComposition(TransactionCase):
    """liwan_hr owns its capabilities, groups and role (spec R2); it runs at install,
    so it also proves liwan_hr needs no other application."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env['liwan.access.service']
        cls.Permission = cls.env['liwan.access.permission']

    def _keys(self, role_xmlid):
        return set(self.env.ref(role_xmlid).permission_ids.mapped('key'))

    def _group(self, key):
        return self.env.ref(f'liwan_hr.{HR_AREA_GROUPS[key][0]}')

    def test_hr_owns_its_twenty_five_capabilities_and_their_groups(self):
        catalog = self.service._liwan_capability_map()
        owned = HR_PERMISSIONS | PRIVATE_HR_PERMISSIONS
        self.assertEqual((len(HR_PERMISSIONS), len(PRIVATE_HR_PERMISSIONS), len(owned)), (21, 4, 25))
        self.assertLessEqual(HR_AREA_PERMISSIONS, owned)
        self.assertEqual({key for key, item in catalog.items() if item['owner'] == 'liwan_hr'}, set(owned) | PAYROLL_PERMISSIONS | EXPENSE_PERMISSIONS)
        permissions = self.Permission.search([('key', 'in', sorted(owned))])
        self.assertEqual(len(permissions), 25)
        xmlids = permissions.get_external_id()
        for permission in permissions:
            self.assertTrue(xmlids[permission.id].startswith('liwan_hr.permission_hr_'), permission.key)
            self.assertTrue(permission.group_xmlid.startswith('liwan_hr.group_cap_hr_'), permission.key)
            self.assertTrue(self.env.ref(permission.group_xmlid, raise_if_not_found=False), permission.key)

    def test_hr_manager_role_is_unique_and_owned_by_liwan_hr(self):
        role = self.env.ref('liwan_hr.role_hr_manager')
        self.assertEqual((role.key, role.type, role.protected), ('hr_manager', 'built_in', True))
        self.assertEqual(self.env['liwan.access.role'].search_count([('key', '=', 'hr_manager')]), 1)
        self.assertFalse(self.env.ref('liwan_core.role_hr_manager', raise_if_not_found=False))
        self.assertFalse(self.env.ref('liwan_core.group_hr_manager', raise_if_not_found=False))
        self.assertEqual(self._keys('liwan_hr.role_hr_manager') & set(HR_PERMISSIONS | PRIVATE_HR_PERMISSIONS), set(HR_PERMISSIONS | PRIVATE_HR_PERMISSIONS))
        self.assertTrue(self._keys('liwan_core.role_employee') >= EMPLOYEE_HR_PERMISSIONS)

    def test_hr_area_capabilities_reach_the_hr_manager_and_not_the_employee(self):
        self.assertEqual(self._keys('liwan_hr.role_hr_manager') & HR_AREA_PERMISSIONS, HR_AREA_PERMISSIONS)
        self.assertFalse(self._keys('liwan_core.role_employee') & HR_AREA_PERMISSIONS)

    def test_vendor_support_holds_every_hr_capability_but_claiming_expenses(self):
        owned = {key for key, item in self.service._liwan_capability_map().items() if item['owner'] == 'liwan_hr'}
        expected = owned - {'hr.expenses.submit'}
        self.assertLessEqual(PAYROLL_PERMISSIONS | PRIVATE_HR_PERMISSIONS, expected)
        grants = self.service._liwan_builtin_role_grants()['liwan_core.role_vendor_support']
        self.assertEqual(grants & owned, expected)
        self.assertIn('operations.requests.read', grants)
        self.assertEqual(self._keys('liwan_core.role_vendor_support') & owned, expected)
        vendor = self.env.ref('liwan_core.group_vendor_support')
        implied = {
            permission.key for permission in self.Permission.search([('key', 'in', sorted(owned))])
            if self.env.ref(permission.group_xmlid) in vendor.implied_ids
        }
        self.assertEqual(implied, expected)

    def test_vendor_support_reaches_no_manager_group_and_no_payroll_engine_group(self):
        implied = self.env.ref('liwan_core.group_vendor_support').all_implied_ids
        for xmlid in (
            'liwan_core.group_employee', 'liwan_hr.group_hr_manager', 'hr.group_hr_manager',
            'hr_holidays.group_hr_holidays_manager', 'hr_recruitment.group_hr_recruitment_manager',
            'payroll.group_payroll_user', 'payroll.group_payroll_manager',
        ):
            self.assertNotIn(self.env.ref(xmlid), implied, xmlid)

    def test_payroll_offboarding_officer_settles_a_leaver_and_nothing_wider(self):
        role = self.env.ref('liwan_hr.role_payroll_offboarding_officer')
        self.assertEqual((role.key, role.type, role.protected), ('payroll_offboarding_officer', 'built_in', True))
        keys = self._keys('liwan_hr.role_payroll_offboarding_officer')
        self.assertEqual(keys, set(PAYROLL_OFFBOARDING_PERMISSIONS))
        # Both halves of the settlement page, and no configuration, audit, HR write or accounting right.
        self.assertLessEqual({'hr.offboarding.read', 'hr.payroll.read', 'hr.payroll.manage', 'hr.payroll.approve'}, keys)
        self.assertFalse(keys & {'hr.payroll.config', 'hr.payroll.audit.read', 'hr.employees.manage', 'hr.offboarding.manage'})
        self.assertFalse({key for key in keys if key.startswith('finance.')})

    def test_employee_role_keeps_its_four_hr_capabilities(self):
        self.assertEqual(EMPLOYEE_HR_PERMISSIONS, EMPLOYEE_HR_KEYS)
        self.assertLessEqual(EMPLOYEE_HR_PERMISSIONS, HR_PERMISSIONS)
        self.assertFalse(EMPLOYEE_HR_PERMISSIONS & HR_AREA_PERMISSIONS)
        self.assertEqual(self._keys('liwan_core.role_employee') & set(HR_PERMISSIONS), set(EMPLOYEE_HR_PERMISSIONS))

    def test_hr_area_groups_imply_only_their_stated_engine_group(self):
        forbidden = [self.env.ref(xmlid) for xmlid in FORBIDDEN_IMPLICATIONS]
        for key, (_, stock_xmlid) in sorted(HR_AREA_GROUPS.items()):
            group = self._group(key)
            implied = group.all_implied_ids
            for blocked in forbidden:
                self.assertNotIn(blocked, implied, f'{key} implies {blocked.name}')
            self.assertFalse(implied.filtered(lambda item: 'payroll' in item.name.lower()), key)
            if stock_xmlid:
                self.assertEqual(group.implied_ids, self.env.ref(stock_xmlid), key)
            else:
                self.assertFalse(group.implied_ids, key)

    def test_hr_user_is_reached_only_through_employee_management(self):
        for key in sorted(EMPLOYEES_MANAGE_AREAS):
            self.assertIn('hr.employees.manage', HR_AREA_DEPENDENCIES[key], key)
        area_manager = new_test_user(
            self.env, login='hr_comp_area_manager',
            groups='liwan_hr.group_cap_hr_shifts_manage,liwan_hr.group_cap_hr_offboarding_manage',
        )
        self.assertFalse(area_manager.has_group('hr.group_hr_user'))
        employees_manager = new_test_user(
            self.env, login='hr_comp_employees_manager',
            groups='liwan_hr.group_cap_hr_employees_manage',
        )
        self.assertTrue(employees_manager.has_group('hr.group_hr_user'))

    def test_hr_area_capability_dependencies(self):
        for key, required in sorted(HR_AREA_DEPENDENCIES.items()):
            self.assertEqual(HR_PERMISSION_DEPENDENCIES[key], set(required), key)
            permission = self.Permission.search([('key', '=', key)])
            self.assertEqual(set(permission.dependency_ids.mapped('key')), set(required), key)
        self.assertEqual(set(HR_AREA_DEPENDENCIES), HR_AREA_PERMISSIONS)

    def test_hr_area_sub_features_are_registered_by_liwan_hr(self):
        features = self.env['liwan.feature.registry']._liwan_feature_map()
        self.assertEqual(features['hr.enabled']['owner'], 'liwan_hr')
        for key in HR_AREA_FEATURES:
            self.assertIn(key, features)
            self.assertEqual(features[key]['type'], 'boolean')
            self.assertEqual(features[key]['owner'], 'liwan_hr')
            self.assertEqual(features[key]['module'], 'liwan_hr')

    def test_hr_links_reach_core_groups_and_rules(self):
        rule = self.env.ref('liwan_core.rule_access_users_company')
        self.assertIn(self.env.ref('liwan_hr.group_cap_hr_employees_archive'), rule.groups)
        self.assertIn(
            self.env.ref('hr.group_hr_user'),
            self.env.ref('liwan_hr.group_cap_hr_employees_manage').all_implied_ids,
        )
        self.assertNotIn(
            self.env.ref('hr.group_hr_manager'),
            self.env.ref('liwan_hr.group_cap_hr_employees_manage').all_implied_ids,
        )

    def test_dependencies_actor_keys_and_legacy_roles_include_hr(self):
        manage = self.Permission.search([('key', '=', 'hr.employees.manage')])
        self.assertEqual(manage.dependency_ids.mapped('key'), ['hr.employees.read'])
        with self.assertRaisesRegex(ValidationError, 'missing_dependency'):
            self.env['liwan.access.role'].create({
                'name_ar': 'ناقص', 'type': 'custom',
                'permission_ids': [Command.set(manage.ids)],
            })
        self.assertIn('hr.employees.archive', self.service._liwan_customer_actor_keys())
        self.assertIn('hr_manager', self.service._liwan_legacy_admin_roles())

    def test_legacy_hr_groups_still_grant_hr_capabilities(self):
        liwan_group = new_test_user(self.env, login='hr_comp_liwan_group', groups='liwan_hr.group_hr_manager')
        odoo_group = new_test_user(self.env, login='hr_comp_odoo_group', groups='base.group_user,hr.group_hr_manager')
        employee = new_test_user(self.env, login='hr_comp_employee', groups='liwan_core.group_employee')
        self.assertTrue(self.service._liwan_capability_keys(liwan_group) >= HR_PERMISSIONS - {'hr.leave.config'})
        self.assertNotIn('hr.leave.config', self.service._liwan_capability_keys(liwan_group))
        self.assertTrue(self.service._liwan_capability_keys(odoo_group) >= HR_PERMISSIONS - {'hr.leave.config'})
        self.assertNotIn('hr.leave.config', self.service._liwan_capability_keys(odoo_group))
        self.assertTrue(self.service._liwan_capability_keys(employee) >= EMPLOYEE_HR_PERMISSIONS)
        # Warnings and insurance are private: no legacy group opens them, only the HR manager role does.
        for user in (liwan_group, odoo_group):
            self.assertFalse(self.service._liwan_capability_keys(user) & PRIVATE_HR_PERMISSIONS)

    def test_repair_relinks_a_missing_hr_grant(self):
        role = self.env.ref('liwan_hr.role_hr_manager')
        archive = self.Permission.search([('key', '=', 'hr.employees.archive')])
        role.write({'permission_ids': [Command.unlink(archive.id)]})
        self.assertNotIn(archive, role.permission_ids)
        self.assertTrue(self.service._liwan_repair_builtin_role_grants())
        self.assertIn(archive, role.permission_ids)
