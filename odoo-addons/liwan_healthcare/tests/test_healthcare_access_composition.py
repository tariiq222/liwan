# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

from .common import ROLES, HealthcareBranchFixture

# The approved catalog and dependencies, written out here on purpose: a change of the addon's constants must change this
# test too.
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
class TestHealthcareBranchStrictness(HealthcareBranchFixture, TransactionCase):
    """The two stricter branch scopes: clinical content has its own switch beside the rest of the application."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.prescriber_role = cls.env.ref('liwan_healthcare.role_healthcare_prescriber')
        cls.prescriber = cls._member('hc_strict_prescriber', cls.prescriber_role)

    def _branch_keys(self, user=None):
        return healthcare_keys(self.service._liwan_capability_keys(user or self.clinician, company=self.branch))

    def _open_records(self):
        manager = self._service(self.manager).with_context(allowed_company_ids=self.parent.ids)
        manager._liwan_set_branch_strict('healthcare_records', False)

    def _set_policy(self, mode, changes):
        admin = self._service(self.admin)
        return admin._liwan_update_branch_policy(admin._liwan_branch_policy()['version'], mode, changes)

    def _effective_keys(self, user):
        """What USER may really do in the branch from a session of the parent, whose policy decides."""
        service = self._service(user)
        return healthcare_keys(service._liwan_effective_capability_keys(service.env.user, self.branch))

    def test_without_a_choice_the_branch_inherits_both_roles_but_no_clinical_content(self):
        self.assertEqual(self._branch_keys(), {
            'healthcare.patients.read', 'healthcare.encounters.manage', 'healthcare.settings.manage', 'healthcare.audit.read',
        })

    def test_the_central_preset_and_a_written_rule_inherit_no_clinical_content(self):
        kept = {'healthcare.patients.read', 'healthcare.encounters.manage'}
        admin = self._service(self.admin)
        policies = {
            'preset': lambda: admin._liwan_apply_branch_preset(admin._liwan_branch_policy_version(), 'central_branches'),
            'written rule': lambda: self._set_policy('inherited', [
                {'id': self.branch.id, 'inherit': True, 'role_ids': self.prescriber_role.ids},
            ]),
        }
        for label, apply in policies.items():
            with self.subTest(label):
                policy = apply()
                self.assertEqual(policy['mode'], 'inherited')
                self.assertIn(self.prescriber_role.id, policy['branches'][0]['role_ids'])
                self.assertIn('healthcare_records', policy['strict_scopes'])
                self.assertEqual(self._branch_keys(self.prescriber), kept)
                self.assertEqual(self._effective_keys(self.prescriber), kept)

    def test_the_records_switch_opens_and_closes_all_clinical_content_prescriptions_included(self):
        closed = self._branch_keys()
        self._open_records()
        opened = self._branch_keys()
        self.assertEqual(opened, ROLES['healthcare_prescriber'] | ROLES['healthcare_manager'])
        self.assertIn('healthcare.prescriptions.sign', opened)
        self.service._liwan_set_branch_strict('healthcare_records', True)
        self.assertEqual(self._branch_keys(), closed)

    def test_the_application_switch_leaves_the_clinical_content_to_its_own(self):
        self._open_records()
        before = self._branch_keys()
        self.service._liwan_set_branch_strict('healthcare', True)
        self.assertEqual(self._branch_keys(), {key for key in before if key.startswith(CLINICAL_PREFIXES)})

    def test_both_switches_keep_everything_out(self):
        self.service._liwan_set_branch_strict('healthcare', True)
        self.assertEqual(self._branch_keys(), set())

    def test_nobody_without_the_settings_capability_in_the_company_changes_either(self):
        access_role = self.env['liwan.access.role'].create({
            'key': 'hc_access_administrator', 'type': 'built_in', 'name_ar': 'مسؤول الصلاحيات فقط',
            'permission_ids': self.env['liwan.access.permission'].search([
                ('key', 'in', ['access.users.read', 'access.users.assign_roles', 'access.roles.read']),
            ]).ids,
        })
        users = {
            'system administrator': self.admin,
            'access administrator': self._member('hc_access_administrator', access_role),
            'manager of the branch only': self._member(
                'hc_branch_only_manager', self.env.ref('liwan_healthcare.role_healthcare_manager'), granted_in=self.branch),
        }
        before = self._branch_keys()
        for label, user in users.items():
            for scope in ('healthcare', 'healthcare_records'):
                for enabled in (True, False):
                    with self.subTest(label, scope=scope, enabled=enabled), self.assertRaises(AccessError):
                        self._service(user)._liwan_set_branch_strict(scope, enabled)
        self.assertFalse(self.env['liwan.access.branch.strict'].search([('scope', 'in', ['healthcare', 'healthcare_records'])]))
        self.assertEqual(self._branch_keys(), before)

    def test_a_role_assigned_in_the_branch_keeps_its_clinical_content_there(self):
        assigned = self._member('hc_branch_prescriber', self.prescriber_role, granted_in=self.branch)
        self.assertEqual(self._effective_keys(assigned), ROLES['healthcare_prescriber'])

    def test_the_other_modes_ignore_the_switch(self):
        """They inherit nothing: the parent's prescriber has no key in the branch, the branch's own follows the mode alone."""
        assigned = self._member('hc_branch_prescriber', self.prescriber_role, granted_in=self.branch)
        expected = {'delegated': ROLES['healthcare_prescriber'], 'isolated': set()}

        def check(records):
            for mode, keys in expected.items():
                with self.subTest(records=records, mode=mode):
                    self._set_policy(mode, [])
                    self.assertEqual(self._effective_keys(assigned), keys)
                    self.assertEqual(self._effective_keys(self.prescriber), set())
                    own_session = self._service(assigned).with_context(allowed_company_ids=self.branch.ids)
                    self.assertEqual(
                        healthcare_keys(own_session._liwan_capability_keys(assigned, company=self.branch)),
                        ROLES['healthcare_prescriber'],
                    )

        check('strict by default')
        self._open_records()
        check('opened')
