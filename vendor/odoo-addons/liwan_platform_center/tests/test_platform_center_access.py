# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import ADMIN_ROLE_XMLID, PLATFORM_API_CAPABILITIES, PlatformCenterCase
from odoo.addons.liwan_platform_center.models.access_service import CAPABILITY_KEYS

ELEVEN_KEYS = {f'platform_center.{name}' for name in PLATFORM_API_CAPABILITIES}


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
        self.assertEqual(len(PLATFORM_API_CAPABILITIES), 11)

    def test_each_capability_is_in_the_catalog_owned_by_the_addon(self):
        catalog = {entry['key']: entry for entry in self.service._liwan_capability_definitions()}
        for name in PLATFORM_API_CAPABILITIES:
            key = f'platform_center.{name}'
            self.assertEqual(catalog[key]['owner'], 'liwan_platform_center', key)
        self.assertEqual({key for key in catalog if key.startswith('platform_center.')}, ELEVEN_KEYS)

    def test_each_capability_has_its_row_and_group(self):
        permissions = self.env['liwan.access.permission'].search([('domain', '=', 'platform_center')])
        self.assertEqual({permission.key for permission in permissions}, ELEVEN_KEYS)
        for permission in permissions:
            self.assertTrue(permission.sensitive, permission.key)
            self.assertTrue(permission.custom_role_allowed, permission.key)
            self.assertTrue(permission.name_ar and permission.name_en, permission.key)
            self.assertTrue(self.env.ref(permission.group_xmlid), permission.key)
            self.assertTrue(permission.group_xmlid.startswith('liwan_platform_center.group_cap_'), permission.key)

    def test_acting_on_a_workspace_needs_reading_it(self):
        dependencies = self.service._liwan_permission_dependencies()
        for name in ('workspaces.suspend', 'workspaces.deletion.withdraw', 'workspaces.admin_contact.manage'):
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
        every_other = self.make_person('pc_every_other', extra_keys=ELEVEN_KEYS - {permission.key})
        self.assertEqual(self.held_center_keys(every_other), ELEVEN_KEYS - {permission.key})

    def test_the_role_holds_exactly_the_eleven(self):
        role = self.env.ref(ADMIN_ROLE_XMLID)
        self.assertEqual(role.type, 'built_in')
        self.assertEqual({permission.key for permission in role.permission_ids}, ELEVEN_KEYS)
        self.assertEqual(self.held_center_keys(self.center_admin), ELEVEN_KEYS)

    def test_no_other_role_holds_one(self):
        roles = self.env['liwan.access.role'].search([('id', '!=', self.env.ref(ADMIN_ROLE_XMLID).id)])
        self.assertTrue(roles)
        for role in roles:
            self.assertFalse(ELEVEN_KEYS & {permission.key for permission in role.permission_ids}, role.key)

    def test_no_built_in_role_grants_one_through_the_composed_grants(self):
        grants = self.service._liwan_builtin_role_grants()
        for role_xmlid, keys in grants.items():
            if role_xmlid != ADMIN_ROLE_XMLID:
                self.assertFalse(ELEVEN_KEYS & keys, role_xmlid)
        self.assertEqual(grants[ADMIN_ROLE_XMLID] & ELEVEN_KEYS, ELEVEN_KEYS)

    def test_no_legacy_group_or_administrator_role_implies_one(self):
        self.assertNotIn('platform_center_admin', self.service._liwan_legacy_admin_roles())
        for user in (self.system_admin, self.legacy_admin, self.plain_employee):
            self.assertFalse(self.held_center_keys(user), user.login)
            self.assertFalse(ELEVEN_KEYS & self.service._liwan_legacy_capability_keys(user), user.login)

    def test_vendor_support_holds_none(self):
        support = self.make_person('pc_vendor_support', groups='liwan_core.group_employee,liwan_core.group_vendor_support')
        self.assertFalse(self.held_center_keys(support))

    def test_every_assignable_built_in_role_leaves_the_eleven_unheld(self):
        built_in = self.env['liwan.access.role'].search([
            ('type', '=', 'built_in'), ('assignable', '=', True), ('id', '!=', self.env.ref(ADMIN_ROLE_XMLID).id),
        ])
        self.assertTrue(built_in)
        for role in built_in:
            user = self.make_person(f'pc_role_{role.key}'[:60])
            self.service._liwan_replace_assignments(user, [{'role_id': role.id, 'company_id': self.company.id}])
            self.assertFalse(self.held_center_keys(user), role.key)
