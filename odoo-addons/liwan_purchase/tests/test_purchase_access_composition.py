# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_purchase.models.access_service import (
    BUYER_PERMISSIONS,
    PERMISSION_DEPENDENCIES,
    PERMISSIONS,
    RECEIVER_PERMISSIONS,
)

FIVE = {
    'purchase.orders.read', 'purchase.orders.manage', 'purchase.orders.approve', 'purchase.receipts.manage',
    'purchase.settings.manage',
}
SENSITIVE = FIVE - {'purchase.orders.read'}


@tagged('liwan', 'liwan_access')
class TestPurchaseAccessComposition(TransactionCase):
    """liwan_purchase owns its capabilities, groups and roles (spec R2) and runs at install."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env['liwan.access.service']
        cls.Permission = cls.env['liwan.access.permission']

    def _keys(self, role_xmlid):
        return set(self.env.ref(role_xmlid).permission_ids.mapped('key'))

    def _group(self, key):
        return self.env.ref(self.Permission.search([('key', '=', key)]).group_xmlid)

    def _implied(self, key):
        return set(self._group(key).implied_ids.get_external_id().values())

    def test_owns_exactly_five_capabilities_and_their_groups(self):
        self.assertEqual(set(PERMISSIONS), FIVE)
        catalog = self.service._liwan_capability_map()
        self.assertEqual({key for key, item in catalog.items() if item['owner'] == 'liwan_purchase'}, FIVE)
        permissions = self.Permission.search([('key', 'in', sorted(FIVE))])
        self.assertEqual(len(permissions), len(FIVE))
        for permission in permissions:
            self.assertTrue(permission.group_xmlid.startswith('liwan_purchase.group_cap_purchase_'), permission.key)
            self.assertTrue(self.env.ref(permission.group_xmlid, raise_if_not_found=False), permission.key)

    def test_the_three_roles_hold_exactly_their_capabilities(self):
        for xmlid, key, expected in (
            ('liwan_purchase.role_purchase_buyer', 'purchase_buyer', {'purchase.orders.read', 'purchase.orders.manage'}),
            ('liwan_purchase.role_purchase_receiver', 'purchase_receiver', {'purchase.orders.read', 'purchase.receipts.manage'}),
            ('liwan_purchase.role_purchase_manager', 'purchase_manager', FIVE),
        ):
            role = self.env.ref(xmlid)
            self.assertEqual((role.key, role.type, role.protected), (key, 'built_in', True))
            self.assertEqual(self.env['liwan.access.role'].search_count([('key', '=', key)]), 1)
            self.assertEqual(self._keys(xmlid), expected)
        self.assertEqual(set(BUYER_PERMISSIONS), self._keys('liwan_purchase.role_purchase_buyer'))
        self.assertEqual(set(RECEIVER_PERMISSIONS), self._keys('liwan_purchase.role_purchase_receiver'))

    def test_no_purchase_capability_reaches_the_employee_or_support_role(self):
        self.assertFalse(self._keys('liwan_core.role_employee') & FIVE)
        self.assertFalse(self._keys('liwan_core.role_vendor_support') & FIVE)

    def test_every_write_capability_requires_read_and_read_requires_nothing(self):
        for key in FIVE - {'purchase.orders.read'}:
            permission = self.Permission.search([('key', '=', key)])
            self.assertEqual(permission.dependency_ids.mapped('key'), ['purchase.orders.read'], key)
        self.assertFalse(self.Permission.search([('key', '=', 'purchase.orders.read')]).dependency_ids)
        self.assertEqual(set(PERMISSION_DEPENDENCIES), FIVE - {'purchase.orders.read'})

    def test_every_capability_but_read_is_sensitive(self):
        sensitive = {
            permission.key: permission.sensitive for permission in self.Permission.search([('key', 'in', sorted(FIVE))])
        }
        self.assertEqual(sensitive, {key: key in SENSITIVE for key in FIVE})

    def test_read_implies_the_purchase_user_group_and_receiving_implies_read_and_the_stock_user_group(self):
        self.assertEqual(self._implied('purchase.orders.read'), {'purchase.group_purchase_user'})
        self.assertEqual(
            self._implied('purchase.receipts.manage'),
            {'liwan_purchase.group_cap_purchase_orders_read', 'stock.group_stock_user'},
        )
        for key in ('purchase.orders.manage', 'purchase.orders.approve', 'purchase.settings.manage'):
            self.assertFalse(self._implied(key), key)

    def test_a_manager_capability_user_holds_no_stock_or_purchase_administrator_group(self):
        user = new_test_user(self.env, login='purchase_comp_manager', groups='liwan_purchase.group_cap_purchase_orders_manage')
        self.assertFalse(user.has_group('purchase.group_purchase_manager'))
        self.assertFalse(user.has_group('stock.group_stock_manager'))

    def test_the_support_account_does_not_hold_the_purchase_administrator_group(self):
        administrators = self.env.ref('purchase.group_purchase_manager').user_ids
        self.assertNotIn(self.env.ref('base.user_admin'), administrators)

    def test_legacy_admin_roles_include_the_manager_role(self):
        self.assertIn('purchase_manager', self.service._liwan_legacy_admin_roles())

    def test_the_settings_group_writes_the_settings_and_every_user_reads_them(self):
        Settings = self.env['liwan.purchase.settings']
        settings_user = new_test_user(self.env, login='purchase_comp_settings', groups='liwan_purchase.group_cap_purchase_settings_manage')
        employee = new_test_user(self.env, login='purchase_comp_employee', groups='liwan_core.group_employee')
        self.assertTrue(Settings.with_user(settings_user).has_access('write'))
        self.assertTrue(Settings.with_user(employee).has_access('read'))
        self.assertFalse(Settings.with_user(employee).has_access('write'))
        for operation in ('create', 'unlink'):
            self.assertFalse(Settings.with_user(settings_user).has_access(operation), operation)
