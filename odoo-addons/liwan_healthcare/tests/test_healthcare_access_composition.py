# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError
from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged

# The approved catalog, dependencies and role matrix, written out here on purpose: a change of the addon's constants must
# change this test too.
DEPENDENCIES = {
    'healthcare.patients.read': set(),
    'healthcare.patients.manage': {'healthcare.patients.read'},
    'healthcare.encounters.manage': {'healthcare.patients.read'},
    'healthcare.records.read': {'healthcare.patients.read'},
    'healthcare.records.write': {'healthcare.records.read'},
    'healthcare.records.confidential': {'healthcare.records.read'},
    'healthcare.records.break_glass': {'healthcare.patients.read'},
    'healthcare.records.export': {'healthcare.records.read'},
    'healthcare.prescriptions.sign': {'healthcare.records.write'},
    'healthcare.audit.read': set(),
    'healthcare.settings.manage': set(),
}
ROLES = {
    'healthcare_reception': {
        'healthcare.patients.read', 'healthcare.patients.manage', 'healthcare.encounters.manage',
    },
    'healthcare_practitioner': {
        'healthcare.patients.read', 'healthcare.encounters.manage', 'healthcare.records.read', 'healthcare.records.write',
        'healthcare.records.confidential', 'healthcare.records.break_glass',
    },
    'healthcare_prescriber': {
        'healthcare.patients.read', 'healthcare.encounters.manage', 'healthcare.records.read', 'healthcare.records.write',
        'healthcare.records.confidential', 'healthcare.records.break_glass', 'healthcare.prescriptions.sign',
    },
    'healthcare_nursing': {
        'healthcare.patients.read', 'healthcare.encounters.manage', 'healthcare.records.read', 'healthcare.records.write',
        'healthcare.records.break_glass',
    },
    'healthcare_records_officer': {
        'healthcare.patients.read', 'healthcare.records.read', 'healthcare.records.export',
        'healthcare.records.break_glass', 'healthcare.audit.read',
    },
    'healthcare_manager': {'healthcare.settings.manage', 'healthcare.audit.read', 'healthcare.patients.read'},
}
PREFIX = 'healthcare.'
CLINICAL_PREFIXES = ('healthcare.records.', 'healthcare.prescriptions.')


def healthcare_keys(keys):
    return {key for key in keys if key.startswith(PREFIX)}


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestHealthcareAccessComposition(TransactionCase):
    """liwan_healthcare owns its capabilities, groups and roles (spec R2), and nobody else holds one of them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env['liwan.access.service']
        cls.permissions = cls.env['liwan.access.permission'].search([('key', '=like', f'{PREFIX}%')])

    def _user(self, login, groups='base.group_user', role=None):
        user = new_test_user(self.env, login=login, groups=groups)
        if role:
            self.env['liwan.access.assignment'].create({
                'user_id': user.id, 'company_id': self.env.company.id, 'role_id': self.env.ref(role).id,
            })
        return user

    def _capability_groups(self):
        return self.env['res.groups'].union(*(self.env.ref(permission.group_xmlid) for permission in self.permissions))

    def test_the_catalog_holds_exactly_the_core_capabilities(self):
        catalog = self.service._liwan_capability_map()
        self.assertEqual({key for key, item in catalog.items() if item['owner'] == 'liwan_healthcare'}, set(DEPENDENCIES))
        self.assertEqual(healthcare_keys(catalog), set(DEPENDENCIES))
        self.assertEqual(set(self.permissions.mapped('key')), set(DEPENDENCIES))

    def test_each_permission_has_its_own_group_that_implies_nothing_and_both_labels(self):
        self.assertEqual(len(self._capability_groups()), len(DEPENDENCIES))
        for permission in self.permissions:
            with self.subTest(permission.key):
                self.assertEqual(
                    permission.group_xmlid, f"liwan_healthcare.group_cap_{permission.key.replace('.', '_')}",
                )
                self.assertFalse(self.env.ref(permission.group_xmlid).implied_ids)
                self.assertEqual(permission.key, f'{permission.domain}.{permission.resource}.{permission.action}')
                self.assertTrue(permission.sensitive)
                for name in ('name_ar', 'name_en', 'description_ar', 'description_en'):
                    self.assertTrue(permission[name], name)

    def test_the_dependencies_are_the_approved_ones(self):
        self.assertEqual({item.key: set(item.dependency_ids.mapped('key')) for item in self.permissions}, DEPENDENCIES)

    def test_each_built_in_role_holds_exactly_its_set(self):
        roles = self.env['liwan.access.role'].search([('key', '=like', 'healthcare%')])
        self.assertEqual(set(roles.mapped('key')), set(ROLES))
        for role in roles:
            with self.subTest(role.key):
                self.assertEqual(role, self.env.ref(f'liwan_healthcare.role_{role.key}'))
                self.assertEqual((role.type, role.protected, role.assignable), ('built_in', True, True))
                self.assertEqual(set(role.permission_ids.mapped('key')), ROLES[role.key])

    def test_a_user_with_a_role_holds_exactly_its_set(self):
        for key, expected in ROLES.items():
            with self.subTest(key):
                user = self._user(f'{key}_user', role=f'liwan_healthcare.role_{key}')
                self.assertEqual(self.service._liwan_capability_keys(user), expected)

    def test_no_other_role_and_no_grant_holds_a_healthcare_capability(self):
        others = self.env['liwan.access.role'].with_context(active_test=False).search([('key', 'not in', list(ROLES))])
        self.assertLessEqual({'employee', 'system_admin', 'vendor_support'}, set(others.mapped('key')))
        self.assertEqual({role.key for role in others if healthcare_keys(role.permission_ids.mapped('key'))}, set())
        granted = {xmlid for xmlid, keys in self.service._liwan_builtin_role_grants().items() if healthcare_keys(keys)}
        self.assertEqual(granted, {f'liwan_healthcare.role_{key}' for key in ROLES})
        self.assertFalse(set(self.service._liwan_legacy_admin_roles()) & set(ROLES))

    def test_the_administrator_the_vendor_and_the_employee_hold_nothing(self):
        users = {
            'system admin role': self._user('hc_admin', role='liwan_core.role_system_admin'),
            'employee role': self._user('hc_employee', role='liwan_core.role_employee'),
            'legacy administrator': self._user('hc_legacy_admin', groups='liwan_core.group_customer_admin'),
            'legacy employee': self._user('hc_legacy_employee', groups='liwan_core.group_employee'),
            'vendor support': self._user('hc_support', groups='liwan_core.group_vendor_support'),
            'stock administrator': self._user('hc_stock_admin', groups='base.group_system'),
        }
        groups = self._capability_groups()
        for label, user in users.items():
            with self.subTest(label):
                self.assertEqual(healthcare_keys(self.service._liwan_capability_keys(user)), set())
                self.assertFalse(user.all_group_ids & groups)


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestHealthcareBranchStrictness(TransactionCase):
    """The two stricter branch scopes: clinical content has its own switch beside the rest of the application."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.parent = cls.env.company
        cls.branch = cls.env['res.company'].create({'name': 'Healthcare branch', 'parent_id': cls.parent.id})
        inherited = cls.env.ref('liwan_healthcare.role_healthcare_prescriber') | cls.env.ref('liwan_healthcare.role_healthcare_manager')
        admin_role = cls.env.ref('liwan_core.role_system_admin')
        cls.clinician = cls._member('hc_strict_clinician', inherited)
        cls.admin = cls._member('hc_strict_admin', admin_role)
        setup = cls._service(cls.admin)
        setup._liwan_update_branch_policy(setup._liwan_branch_policy()['version'], 'inherited', [
            {'id': cls.branch.id, 'inherit': True, 'role_ids': inherited.ids},
        ])
        cls.service = cls._service(cls.clinician)

    @classmethod
    def _member(cls, login, roles):
        user = new_test_user(
            cls.env, login=login, groups='base.group_user', company_id=cls.parent.id,
            company_ids=[Command.set((cls.parent | cls.branch).ids)],
        )
        cls.env['liwan.access.assignment'].create([
            {'user_id': user.id, 'company_id': cls.parent.id, 'role_id': role.id} for role in roles
        ])
        return user

    @classmethod
    def _service(cls, user):
        return cls.env['liwan.access.service'].with_user(user).with_context(
            allowed_company_ids=[cls.parent.id, cls.branch.id],
        )

    def _branch_keys(self):
        return healthcare_keys(self.service._liwan_capability_keys(self.clinician, company=self.branch))

    def test_without_a_switch_the_branch_inherits_both_roles(self):
        self.assertEqual(self._branch_keys(), ROLES['healthcare_prescriber'] | ROLES['healthcare_manager'])

    def test_the_records_switch_keeps_all_clinical_content_out_prescriptions_included(self):
        self.assertIn('healthcare.prescriptions.sign', self._branch_keys())
        self.service._liwan_set_branch_strict('healthcare_records', True)
        after = self._branch_keys()
        self.assertNotIn('healthcare.prescriptions.sign', after)
        self.assertEqual(after, {
            'healthcare.patients.read', 'healthcare.encounters.manage', 'healthcare.settings.manage', 'healthcare.audit.read',
        })

    def test_the_application_switch_leaves_the_clinical_content_to_its_own(self):
        before = self._branch_keys()
        self.service._liwan_set_branch_strict('healthcare', True)
        self.assertEqual(self._branch_keys(), {key for key in before if key.startswith(CLINICAL_PREFIXES)})

    def test_both_switches_keep_everything_out(self):
        self.service._liwan_set_branch_strict('healthcare', True)
        self.service._liwan_set_branch_strict('healthcare_records', True)
        self.assertEqual(self._branch_keys(), set())

    def test_an_administrator_without_the_settings_capability_changes_neither(self):
        service = self._service(self.admin)
        for scope in ('healthcare', 'healthcare_records'):
            with self.subTest(scope), self.assertRaises(AccessError):
                service._liwan_set_branch_strict(scope, True)
        self.assertEqual(self._branch_keys(), ROLES['healthcare_prescriber'] | ROLES['healthcare_manager'])
