# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_inventory.models.access_service import (
    EMPLOYEE_PERMISSIONS,
    PERMISSIONS,
)


@tagged('liwan', 'liwan_access')
class TestInventoryAccessComposition(TransactionCase):
    """liwan_inventory owns its capabilities, groups and role (spec R2) and runs at install."""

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
            {key for key, item in catalog.items() if item['owner'] == 'liwan_inventory'},
            set(PERMISSIONS),
        )
        permissions = self.Permission.search([('key', 'in', sorted(PERMISSIONS))])
        self.assertEqual(len(permissions), len(PERMISSIONS))
        for permission in permissions:
            self.assertTrue(permission.group_xmlid.startswith('liwan_inventory.group_cap_inventory_'), permission.key)
            self.assertTrue(self.env.ref(permission.group_xmlid, raise_if_not_found=False), permission.key)

    def test_manager_role_is_unique_and_owned_by_the_addon(self):
        role = self.env.ref('liwan_inventory.role_inventory_manager')
        self.assertEqual((role.key, role.type, role.protected), ('inventory_manager', 'built_in', True))
        self.assertEqual(self.env['liwan.access.role'].search_count([('key', '=', 'inventory_manager')]), 1)
        self.assertEqual(self._keys('liwan_inventory.role_inventory_manager'), set(PERMISSIONS))
        self.assertTrue(self._keys('liwan_core.role_employee') >= EMPLOYEE_PERMISSIONS)
        self.assertFalse(self._keys('liwan_core.role_vendor_support') & PERMISSIONS)

    def test_manage_depends_on_read(self):
        manage = self.Permission.search([('key', '=', 'inventory.records.manage')])
        self.assertEqual(manage.dependency_ids.mapped('key'), ['inventory.records.read'])

    def test_legacy_groups_still_grant_capabilities(self):
        manager = new_test_user(self.env, login='inventory_comp_manager', groups='liwan_inventory.group_inventory_manager')
        employee = new_test_user(self.env, login='inventory_comp_employee', groups='liwan_core.group_employee')
        self.assertTrue(self.service._liwan_capability_keys(manager) >= PERMISSIONS)
        self.assertTrue(self.service._liwan_capability_keys(employee) >= EMPLOYEE_PERMISSIONS)
