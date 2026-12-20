# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_inventory.models.access_service import (
    KEEPER_PERMISSIONS,
    PERMISSION_DEPENDENCIES,
    PERMISSIONS,
)

THREE = {'inventory.stock.read', 'inventory.stock.manage', 'inventory.settings.manage'}
SALES_ORDER_MODELS = ('sale.order', 'sale.order.line')


@tagged('liwan', 'liwan_access')
class TestInventoryAccessComposition(TransactionCase):
    """liwan_inventory owns its capabilities, groups and roles (spec R2) and runs at install."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env['liwan.access.service']
        cls.Permission = cls.env['liwan.access.permission']

    def _keys(self, role_xmlid):
        return set(self.env.ref(role_xmlid).permission_ids.mapped('key'))

    def _group(self, key):
        return self.env.ref(self.Permission.search([('key', '=', key)]).group_xmlid)

    def test_owns_exactly_three_capabilities_and_their_groups(self):
        self.assertEqual(set(PERMISSIONS), THREE)
        catalog = self.service._liwan_capability_map()
        self.assertEqual({key for key, item in catalog.items() if item['owner'] == 'liwan_inventory'}, THREE)
        permissions = self.Permission.search([('key', 'in', sorted(THREE))])
        self.assertEqual(len(permissions), len(THREE))
        for permission in permissions:
            self.assertTrue(permission.group_xmlid.startswith('liwan_inventory.group_cap_inventory_'), permission.key)
            self.assertTrue(self.env.ref(permission.group_xmlid, raise_if_not_found=False), permission.key)

    def test_the_two_roles_hold_exactly_their_capabilities(self):
        for xmlid, key, expected in (
            ('liwan_inventory.role_inventory_keeper', 'inventory_keeper', {'inventory.stock.read', 'inventory.stock.manage'}),
            ('liwan_inventory.role_inventory_manager', 'inventory_manager', THREE),
        ):
            role = self.env.ref(xmlid)
            self.assertEqual((role.key, role.type, role.protected), (key, 'built_in', True))
            self.assertEqual(self.env['liwan.access.role'].search_count([('key', '=', key)]), 1)
            self.assertEqual(self._keys(xmlid), expected)
        self.assertEqual(set(KEEPER_PERMISSIONS), self._keys('liwan_inventory.role_inventory_keeper'))

    def test_no_inventory_capability_reaches_the_employee_or_support_role(self):
        self.assertFalse(self._keys('liwan_core.role_employee') & THREE)
        self.assertFalse(self._keys('liwan_core.role_vendor_support') & THREE)

    def test_manage_and_settings_require_read(self):
        for key in ('inventory.stock.manage', 'inventory.settings.manage'):
            permission = self.Permission.search([('key', '=', key)])
            self.assertEqual(permission.dependency_ids.mapped('key'), ['inventory.stock.read'], key)
        self.assertFalse(self.Permission.search([('key', '=', 'inventory.stock.read')]).dependency_ids)
        self.assertEqual(set(PERMISSION_DEPENDENCIES), {'inventory.stock.manage', 'inventory.settings.manage'})

    def test_the_two_write_capabilities_are_sensitive_and_read_is_not(self):
        sensitive = {
            permission.key: permission.sensitive for permission in self.Permission.search([('key', 'in', sorted(THREE))])
        }
        self.assertEqual(sensitive, {
            'inventory.stock.read': False, 'inventory.stock.manage': True, 'inventory.settings.manage': True,
        })

    def test_only_the_manage_group_implies_a_stock_group(self):
        implied = {
            key: set(self._group(key).implied_ids.get_external_id().values()) for key in THREE
        }
        self.assertEqual(implied['inventory.stock.manage'], {'stock.group_stock_user'})
        for key in THREE - {'inventory.stock.manage'}:
            self.assertFalse(implied[key], key)

    def test_the_support_account_does_not_hold_the_stock_administrator_group(self):
        # The bridge liwan_api_stock owns the unlinking: it is installed whenever liwan_api and stock are.
        self.assertEqual(self.env['ir.module.module']._get('liwan_api_stock').state, 'installed')
        administrators = self.env.ref('stock.group_stock_manager').user_ids
        self.assertNotIn(self.env.ref('base.user_admin'), administrators)

    def test_the_read_group_reads_transfers_moves_and_scrap_and_writes_nothing(self):
        user = new_test_user(self.env, login='inventory_comp_reader', groups='liwan_inventory.group_cap_inventory_stock_read')
        for model in ('stock.picking', 'stock.move', 'stock.scrap'):
            with self.subTest(model=model):
                self.assertTrue(self.env[model].with_user(user).has_access('read'))
                for operation in ('write', 'create', 'unlink'):
                    self.assertFalse(self.env[model].with_user(user).has_access(operation), operation)

    def test_the_manage_group_creates_and_writes_locations_and_cannot_delete_them(self):
        user = new_test_user(self.env, login='inventory_comp_keeper', groups='liwan_inventory.group_cap_inventory_stock_manage')
        Location = self.env['stock.location'].with_user(user)
        self.assertTrue(Location.has_access('create'))
        self.assertTrue(Location.has_access('write'))
        self.assertFalse(Location.has_access('unlink'))

    def test_the_manage_group_may_delete_a_move_at_the_acl_layer(self):
        user = new_test_user(self.env, login='inventory_comp_unlink', groups='liwan_inventory.group_cap_inventory_stock_manage')
        self.assertTrue(self.env['stock.move'].with_user(user).has_access('unlink'))

    def test_the_settings_group_writes_the_settings_and_every_user_reads_them(self):
        Settings = self.env['liwan.inventory.settings']
        settings_user = new_test_user(self.env, login='inventory_comp_settings', groups='liwan_inventory.group_cap_inventory_settings_manage')
        employee = new_test_user(self.env, login='inventory_comp_employee', groups='liwan_core.group_employee')
        self.assertTrue(Settings.with_user(settings_user).has_access('write'))
        self.assertTrue(Settings.with_user(employee).has_access('read'))
        self.assertFalse(Settings.with_user(employee).has_access('write'))
        for operation in ('create', 'unlink'):
            self.assertFalse(Settings.with_user(settings_user).has_access(operation), operation)

    def test_the_read_group_reads_no_sale_order(self):
        user = new_test_user(self.env, login='inventory_comp_sales', groups='liwan_inventory.group_cap_inventory_stock_read')
        for model in SALES_ORDER_MODELS:
            self.assertFalse(self.env[model].with_user(user).has_access('read'), model)

    def test_legacy_admin_roles_include_the_manager_role(self):
        self.assertIn('inventory_manager', self.service._liwan_legacy_admin_roles())
