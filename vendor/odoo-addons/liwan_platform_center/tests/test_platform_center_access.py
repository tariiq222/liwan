# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import ADMIN_ROLE_XMLID, PLATFORM_API_CAPABILITIES, PlatformCenterCase
from odoo.addons.liwan_platform_center.models.access_service import CAPABILITY_KEYS

ALL_KEYS = {f'platform_center.{name}' for name in PLATFORM_API_CAPABILITIES}
SUPPORT_KEY = 'platform_center.workspaces.support.enter'
ADMIN_KEYS = ALL_KEYS - {SUPPORT_KEY}


@tagged('post_install', '-at_install', 'liwan')
class TestPlatformCenterAccess(PlatformCenterCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.center_admin = cls.make_person('pc_center_admin', role_xmlids=[ADMIN_ROLE_XMLID])
        cls.system_admin = cls.make_person(
            'pc_system_admin', role_xmlids=['liwan_core.role_system_admin'],
            groups='liwan_core.group_employee,liwan_core.group_access_admin',
        )
        cls.legacy_admin = cls.make_person(
            'pc_legacy_admin', groups='liwan_core.group_employee,liwan_core.group_customer_admin,base.group_system',
        )
        cls.plain_employee = cls.make_person('pc_plain_employee', role_xmlids=['liwan_core.role_employee'])

    def test_the_constant_is_the_platform_api_list(self):
        self.assertEqual(tuple(CAPABILITY_KEYS), PLATFORM_API_CAPABILITIES)
        self.assertEqual(len(PLATFORM_API_CAPABILITIES), 12)

    def test_each_capability_is_in_the_catalog_owned_by_the_addon(self):
        catalog = {entry['key']: entry for entry in self.service._liwan_capability_definitions()}
        for name in PLATFORM_API_CAPABILITIES:
            key = f'platform_center.{name}'
            self.assertEqual(catalog[key]['owner'], 'liwan_platform_center', key)
        self.assertEqual({key for key in catalog if key.startswith('platform_center.')}, ALL_KEYS)

    def test_each_capability_has_its_row_and_group(self):
        permissions = self.env['liwan.access.permission'].search([('domain', '=', 'platform_center')])
        self.assertEqual({permission.key for permission in permissions}, ALL_KEYS)
        for permission in permissions:
            self.assertTrue(permission.sensitive, permission.key)
            self.assertTrue(permission.custom_role_allowed, permission.key)
            self.assertTrue(permission.name_ar and permission.name_en, permission.key)
            self.assertTrue(self.env.ref(permission.group_xmlid), permission.key)
            self.assertTrue(permission.group_xmlid.startswith('liwan_platform_center.group_cap_'), permission.key)

    def test_acting_on_a_workspace_needs_reading_it(self):
        dependencies = self.service._liwan_permission_dependencies()
        for name in ('workspaces.suspend', 'workspaces.deletion.withdraw', 'workspaces.admin_contact.manage', 'workspaces.support.enter'):
            self.assertEqual(dependencies[f'platform_center.{name}'], {'platform_center.workspaces.read'}, name)

    def test_starting_a_backup_needs_reading_the_workspace_and_its_backups(self):
        dependencies = self.service._liwan_permission_dependencies()
        self.assertEqual(
            dependencies['platform_center.backups.start'],
            {'platform_center.workspaces.read', 'platform_center.backups.read'},
        )

    def test_no_capability_depends_on_the_admin_contact(self):
        for key, required in self.service._liwan_permission_dependencies().items():
            self.assertNotIn('platform_center.workspaces.admin_contact.manage', required, key)
        permission = self.env.ref('liwan_platform_center.permission_platform_center_workspaces_admin_contact_manage')
        self.assertFalse(self.env['liwan.access.permission'].search([('dependency_ids', 'in', permission.ids)]))
        every_other = self.make_person('pc_every_other', extra_keys=ALL_KEYS - {permission.key})
        self.assertEqual(self.held_center_keys(every_other), ALL_KEYS - {permission.key})

    def test_the_administrator_holds_its_existing_grants_without_support_entry(self):
        role = self.env.ref(ADMIN_ROLE_XMLID)
        self.assertEqual(role.type, 'built_in')
        self.assertEqual({permission.key for permission in role.permission_ids}, ADMIN_KEYS)
        self.assertEqual(self.held_center_keys(self.center_admin), ADMIN_KEYS)

    def test_no_other_role_holds_one(self):
        roles = self.env['liwan.access.role'].search([('id', '!=', self.env.ref(ADMIN_ROLE_XMLID).id)])
        self.assertTrue(roles)
        for role in roles:
            self.assertFalse(ALL_KEYS & {permission.key for permission in role.permission_ids}, role.key)

    def test_no_built_in_role_grants_one_through_the_composed_grants(self):
        grants = self.service._liwan_builtin_role_grants()
        for role_xmlid, keys in grants.items():
            if role_xmlid != ADMIN_ROLE_XMLID:
                self.assertFalse(ALL_KEYS & keys, role_xmlid)
            self.assertNotIn(SUPPORT_KEY, keys, role_xmlid)
        self.assertEqual(grants[ADMIN_ROLE_XMLID] & ALL_KEYS, ADMIN_KEYS)

    def test_no_legacy_group_or_administrator_role_implies_one(self):
        self.assertNotIn('platform_center_admin', self.service._liwan_legacy_admin_roles())
        for user in (self.system_admin, self.legacy_admin, self.plain_employee):
            self.assertFalse(self.held_center_keys(user), user.login)
            self.assertFalse(ALL_KEYS & self.service._liwan_legacy_capability_keys(user), user.login)

    def test_vendor_support_holds_none(self):
        support = self.make_person('pc_vendor_support', groups='liwan_core.group_employee,liwan_core.group_vendor_support')
        self.assertFalse(self.held_center_keys(support))

    def test_every_assignable_built_in_role_leaves_the_platform_grants_unheld(self):
        built_in = self.env['liwan.access.role'].search([
            ('type', '=', 'built_in'), ('assignable', '=', True), ('id', '!=', self.env.ref(ADMIN_ROLE_XMLID).id),
        ])
        self.assertTrue(built_in)
        for role in built_in:
            user = self.make_person(f'pc_role_{role.key}'[:60])
            self.service._liwan_replace_assignments(user, [{'role_id': role.id, 'company_id': self.company.id}])
            self.assertFalse(self.held_center_keys(user), role.key)

    def test_support_entry_is_not_implied_by_any_administrator_or_support_group(self):
        support_group = self.env.ref('liwan_platform_center.group_cap_platform_center_workspaces_support_enter')
        for user in (self.center_admin, self.system_admin, self.legacy_admin, self.plain_employee):
            self.assertNotIn(SUPPORT_KEY, self.held_center_keys(user), user.login)
            self.assertNotIn(support_group, user.all_group_ids, user.login)
        for group in self.env['res.groups'].search([('id', '!=', support_group.id)]):
            self.assertNotIn(support_group, group.all_implied_ids, group.name)

    def test_explicit_support_role_is_revoked_on_the_next_capability_read(self):
        person = self.make_person('pc_explicit_support', extra_keys=[SUPPORT_KEY, 'platform_center.workspaces.read'])
        self.assertTrue(self.service._liwan_has_capability(person, SUPPORT_KEY))
        self.assertEqual(self.held_center_keys(person), {SUPPORT_KEY, 'platform_center.workspaces.read'})
        self.service._liwan_replace_assignments(person, [])
        self.assertFalse(self.service._liwan_has_capability(person, SUPPORT_KEY))
        self.assertFalse(self.held_center_keys(person))

    def test_a_support_role_cannot_omit_its_workspace_read_dependency(self):
        with self.assertRaisesRegex(ValidationError, 'missing_dependency'), self.env.cr.savepoint():
            self.make_person('pc_support_without_read', extra_keys=[SUPPORT_KEY])

    def test_branch_inheritance_keeps_workspace_read_but_cannot_supply_support_entry(self):
        # Inheritance accepts company-independent built-in roles only. This test-only
        # role exposes support to that path without changing any product role's grants.
        permissions = self.env['liwan.access.permission'].search([
            ('key', 'in', [SUPPORT_KEY, 'platform_center.workspaces.read']),
        ])
        role = self.env['liwan.access.role'].create({
            'key': 'pc_inheritance_probe', 'name_ar': 'اختبار وراثة الدعم', 'type': 'built_in',
            'permission_ids': [(6, 0, permissions.ids)],
        })
        person = self.make_person('pc_support_parent')
        self.service._liwan_replace_assignments(person, [{'role_id': role.id, 'company_id': self.company.id}])
        self.assertTrue(self.service._liwan_has_capability(person, SUPPORT_KEY, company=self.company))
        branch = self.env['res.company'].create({'name': 'Support grant branch', 'parent_id': self.company.id})
        person.write({'company_ids': [(4, branch.id)]})
        self.env.user.write({'company_ids': [(4, branch.id)]})
        self.service._liwan_update_branch_policy(self.service._liwan_branch_policy()['version'], 'inherited', [
            {'id': branch.id, 'inherit': True, 'role_ids': role.ids},
        ])
        self.assertIn(SUPPORT_KEY, {key for _, key in self.service._liwan_inherited_grants(person, branch)})
        self.assertTrue(self.service._liwan_has_capability(person, 'platform_center.workspaces.read', company=branch))
        self.assertFalse(self.service._liwan_has_capability(person, SUPPORT_KEY, company=branch))
        self.env['liwan.access.assignment'].create({'user_id': person.id, 'company_id': branch.id, 'role_id': role.id})
        self.assertTrue(self.service._liwan_has_capability(person, SUPPORT_KEY, company=branch))

    def test_root_also_needs_an_explicit_support_assignment(self):
        root = self.env.ref('base.user_root')
        self.assertEqual(self.held_center_keys(root), ADMIN_KEYS)
        permission = self.env.ref('liwan_platform_center.permission_platform_center_workspaces_support_enter')
        role = self.env['liwan.access.role'].create({
            'key': 'pc_root_support', 'name_ar': 'دعم صريح', 'name_en': 'Explicit support', 'type': 'custom',
            'permission_ids': [(6, 0, (permission | self.env.ref('liwan_platform_center.permission_platform_center_workspaces_read')).ids)],
        })
        system_role = self.env.ref('liwan_core.role_system_admin')
        self.service._liwan_replace_assignments(root, [
            {'role_id': system_role.id, 'company_id': self.company.id},
            {'role_id': role.id, 'company_id': self.company.id},
        ])
        self.assertEqual(self.held_center_keys(root), ALL_KEYS)
        self.service._liwan_replace_assignments(root, [{'role_id': system_role.id, 'company_id': self.company.id}])
        self.assertEqual(self.held_center_keys(root), ADMIN_KEYS)
