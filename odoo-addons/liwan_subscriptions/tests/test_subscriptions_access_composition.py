# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_subscriptions.models.access_service import (
    MANAGE,
    PERMISSIONS,
    READ,
)


@tagged('liwan', 'liwan_access')
class TestSubscriptionsAccessComposition(TransactionCase):
    """liwan_subscriptions owns its capabilities, groups and role (spec R2) and runs at install."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env['liwan.access.service']
        cls.Permission = cls.env['liwan.access.permission']

    def _keys(self, role_xmlid):
        return set(self.env.ref(role_xmlid).permission_ids.mapped('key'))

    def test_owns_its_capabilities_and_their_groups(self):
        catalog = self.service._liwan_capability_map()
        self.assertEqual(
            {key for key, item in catalog.items() if item['owner'] == 'liwan_subscriptions'},
            set(PERMISSIONS),
        )
        permissions = self.Permission.search([('key', 'in', sorted(PERMISSIONS))])
        self.assertEqual(len(permissions), len(PERMISSIONS))
        for permission in permissions:
            self.assertTrue(permission.group_xmlid.startswith('liwan_subscriptions.group_cap_subscriptions_'), permission.key)
            self.assertTrue(self.env.ref(permission.group_xmlid, raise_if_not_found=False), permission.key)

    def test_the_sensitive_capabilities(self):
        sensitive = {permission.key for permission in self.Permission.search([('key', 'in', sorted(PERMISSIONS))]) if permission.sensitive}
        self.assertEqual(sensitive, {'subscriptions.activate', 'subscriptions.end', 'subscriptions.settings.manage'})

    def test_manager_role_is_unique_and_owned_by_the_addon(self):
        role = self.env.ref('liwan_subscriptions.role_subscriptions_manager')
        self.assertEqual((role.key, role.type, role.protected), ('subscriptions_manager', 'built_in', True))
        self.assertEqual(self.env['liwan.access.role'].search_count([('key', '=', 'subscriptions_manager')]), 1)
        self.assertEqual(self._keys('liwan_subscriptions.role_subscriptions_manager'), set(PERMISSIONS))
        self.assertFalse(self._keys('liwan_core.role_employee') & PERMISSIONS)
        self.assertFalse(self._keys('liwan_core.role_vendor_support') & PERMISSIONS)

    def test_every_other_capability_depends_on_read(self):
        for key in PERMISSIONS - {READ}:
            permission = self.Permission.search([('key', '=', key)])
            self.assertEqual(permission.dependency_ids.mapped('key'), [READ], key)

    def test_legacy_group_still_grants_the_capabilities(self):
        manager = new_test_user(self.env, login='subscriptions_comp_manager', groups='liwan_subscriptions.group_subscriptions_manager')
        employee = new_test_user(self.env, login='subscriptions_comp_employee', groups='liwan_core.group_employee')
        self.assertTrue(self.service._liwan_capability_keys(manager) >= PERMISSIONS)
        self.assertFalse(self.service._liwan_capability_keys(employee) & PERMISSIONS)

    def test_the_write_capabilities_imply_the_billing_group_and_read_does_not(self):
        billing = self.env.ref('liwan_subscriptions.group_subscriptions_billing')
        implied = {
            key: billing in self.env.ref(f'liwan_subscriptions.group_cap_{key.replace(".", "_")}').all_implied_ids
            for key in sorted(PERMISSIONS)
        }
        self.assertEqual(
            implied,
            {
                READ: False, MANAGE: True, 'subscriptions.activate': True, 'subscriptions.end': True,
                'subscriptions.settings.manage': False,
            },
        )
