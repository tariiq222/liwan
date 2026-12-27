# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_meetings.models.meeting_access_service import (
    EMPLOYEE_MEETINGS_PERMISSIONS,
    MEETINGS_PERMISSIONS,
)

RULES = (
    'rule_meeting_capability_scope', 'rule_resolution_capability_scope',
    'rule_meeting_series_capability_scope', 'rule_meeting_event_current_company',
    'rule_meeting_minutes_version_current_company',
    'rule_meeting_editors_write', 'rule_meeting_managers_write',
    'rule_resolution_editors_write', 'rule_resolution_managers_write',
)
# (read, write, create, unlink) per capability group on each meeting model.
# Only the manage group holds unlink, and only on minutes: the `unlink` override lets a manager delete a draft
# (a confirmed meeting is cancelled, finalized minutes are immutable). Resolutions go with their meeting.
ACL = {
    'liwan_meeting_minute': {
        'group_cap_meetings_read': (True, True, True, False),
        'group_cap_meetings_manage': (True, True, True, True),
    },
    'liwan_meeting_resolution': {
        'group_cap_meetings_read': (True, True, True, False),
        'group_cap_meetings_manage': (True, True, True, False),
    },
}


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestMeetingsAccessComposition(TransactionCase):
    """liwan_meetings owns the four meetings.* capabilities, their groups and
    record rules (spec R2); it runs at install, so it also proves the hooks
    work without liwan_pmo or liwan_hr."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env['liwan.access.service']
        cls.Permission = cls.env['liwan.access.permission']
        cls.company = cls.env.company

    def _keys(self, role_xmlid):
        return set(self.env.ref(role_xmlid).permission_ids.mapped('key'))

    def test_meetings_own_four_capabilities_and_their_groups(self):
        catalog = self.service._liwan_capability_map()
        self.assertEqual({key for key, item in catalog.items() if item['owner'] == 'liwan_meetings'}, set(MEETINGS_PERMISSIONS))
        permissions = self.Permission.search([('key', 'in', sorted(MEETINGS_PERMISSIONS))])
        self.assertEqual(len(permissions), 4)
        xmlids = permissions.get_external_id()
        for permission in permissions:
            self.assertTrue(xmlids[permission.id].startswith('liwan_meetings.permission_'), permission.key)
            self.assertTrue(permission.group_xmlid.startswith('liwan_meetings.group_cap_'), permission.key)
            self.assertTrue(self.env.ref(permission.group_xmlid, raise_if_not_found=False), permission.key)
        self.assertEqual(
            {permission.key: set(permission.dependency_ids.mapped('key')) for permission in permissions if permission.dependency_ids},
            {'meetings.create': {'meetings.read'}, 'meetings.manage': {'meetings.read'}, 'meetings.settings.manage': {'meetings.read'}},
        )

    def test_core_roles_get_their_meeting_grants(self):
        self.assertEqual(self._keys('liwan_core.role_employee') & MEETINGS_PERMISSIONS, set(EMPLOYEE_MEETINGS_PERMISSIONS))
        self.assertIn('meetings.read', self._keys('liwan_core.role_employee'))
        self.assertNotIn('meetings.create', self._keys('liwan_core.role_employee'))
        self.assertTrue(self._keys('liwan_core.role_system_admin') >= MEETINGS_PERMISSIONS)
        self.assertEqual(self._keys('liwan_core.role_vendor_support') & MEETINGS_PERMISSIONS, set(MEETINGS_PERMISSIONS))

    def test_core_groups_reach_meetings_and_the_rules_are_active(self):
        manage = self.env.ref('liwan_meetings.group_cap_meetings_manage')
        self.assertIn(manage, self.env.ref('liwan_core.group_access_admin').all_implied_ids)
        support = self.env.ref('liwan_core.group_vendor_support')
        permissions = self.Permission.search([('key', 'in', sorted(MEETINGS_PERMISSIONS))])
        self.assertEqual(
            {xmlid for xmlid in support.implied_ids.get_external_id().values() if xmlid.startswith('liwan_meetings.')},
            set(permissions.mapped('group_xmlid')),
        )
        for model, groups in ACL.items():
            model_id = self.env.ref(f'liwan_meetings.model_{model}').id
            for group_name, perms in groups.items():
                group = self.env.ref(f'liwan_meetings.{group_name}')
                access = self.env['ir.model.access'].search([('model_id', '=', model_id), ('group_id', '=', group.id)])
                self.assertEqual(len(access), 1, (model, group_name))
                self.assertEqual(
                    (access.perm_read, access.perm_write, access.perm_create, access.perm_unlink),
                    perms, (model, group_name),
                )
        for name in RULES:
            self.assertTrue(self.env.ref(f'liwan_meetings.{name}').active, name)

    def test_meeting_grants_are_repaired_additively_and_idempotently(self):
        roles = {key: self.env.ref(f'liwan_core.role_{key}') for key in ('employee', 'system_admin', 'vendor_support')}
        expected = {
            'employee': {'meetings.read'},
            'system_admin': set(MEETINGS_PERMISSIONS),
            'vendor_support': set(MEETINGS_PERMISSIONS),
        }
        meetings = self.Permission.search([('key', 'in', sorted(MEETINGS_PERMISSIONS))])
        for role in roles.values():
            role.write({'permission_ids': [Command.unlink(permission.id) for permission in meetings]})
        other_before = {key: set(role.permission_ids.mapped('key')) for key, role in roles.items()}
        custom = self.env['liwan.access.role'].create({
            'name_ar': 'دور اختبار الترحيل', 'name_en': 'Migration test role', 'type': 'custom',
            'company_id': self.company.id,
            'permission_ids': [Command.link(self.env.ref('liwan_meetings.permission_meetings_read').id)],
        })
        custom_keys, custom_version = set(custom.permission_ids.mapped('key')), custom.version

        self.assertTrue(self.service._liwan_repair_builtin_role_grants())
        for key, role in roles.items():
            keys = set(role.permission_ids.mapped('key'))
            self.assertEqual(keys & MEETINGS_PERMISSIONS, expected[key], key)
            self.assertEqual(keys - MEETINGS_PERMISSIONS, other_before[key], key)
        self.assertEqual(set(custom.permission_ids.mapped('key')), custom_keys)
        self.assertEqual(custom.version, custom_version)

        versions = {key: role.version for key, role in roles.items()}
        self.assertTrue(self.service._liwan_repair_builtin_role_grants())
        self.assertEqual({key: role.version for key, role in roles.items()}, versions)


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestMeetingsLegacyAccess(TransactionCase):
    """User fixtures run after the complete installed registry is loaded."""

    def test_legacy_groups_still_grant_meeting_capabilities(self):
        service = self.env['liwan.access.service']
        access_admin = new_test_user(self.env, login='meet_comp_access_admin', groups='liwan_core.group_access_admin')
        employee = new_test_user(self.env, login='meet_comp_employee', groups='liwan_core.group_employee')
        self.assertTrue(service._liwan_capability_keys(access_admin) >= MEETINGS_PERMISSIONS)
        self.assertIn('meetings.read', service._liwan_capability_keys(employee))
        self.assertNotIn('meetings.create', service._liwan_capability_keys(employee))
