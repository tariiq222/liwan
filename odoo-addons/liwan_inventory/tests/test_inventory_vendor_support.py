# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.exceptions import AccessDenied
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_inventory.models.access_service import PERMISSIONS
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

SUPPORT_PASSWORD = 'inventory_support_pass_123'
SUPPORT_GROUPS = {
    'liwan_inventory.group_cap_inventory_stock_read',
    'liwan_inventory.group_cap_inventory_stock_manage',
    'liwan_inventory.group_cap_inventory_settings_manage',
}


@tagged('post_install', '-at_install', 'liwan')
class TestInventoryVendorSupport(LiwanApiCase):
    """Vendor support administers Inventory while the tenant keeps support access enabled."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.set_support_access(True)
        cls.support = new_test_user(
            cls.env, login='inventory_support_live', password=SUPPORT_PASSWORD,
            groups='liwan_core.group_vendor_support', company_id=cls.env.company.id,
            company_ids=[Command.set(cls.env.company.ids)],
        )

    @classmethod
    def set_support_access(cls, enabled):
        cls.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': enabled})

    def test_the_role_holds_exactly_the_inventory_keys(self):
        service = self.env['liwan.access.service']
        owned = {key for key, item in service._liwan_capability_map().items() if item['owner'] == 'liwan_inventory'}
        self.assertEqual(service._liwan_capability_keys(self.support) & owned, set(PERMISSIONS))

    def test_the_group_implies_exactly_the_matching_capability_groups(self):
        implied = self.env.ref('liwan_core.group_vendor_support').implied_ids.get_external_id().values()
        self.assertEqual({xmlid for xmlid in implied if xmlid.startswith('liwan_inventory.group_cap_inventory_')}, SUPPORT_GROUPS)

    def test_support_manages_the_stock_and_the_settings(self):
        self.assertTrue(self.env['stock.location'].with_user(self.support).has_access('create'))
        self.assertTrue(self.env['liwan.inventory.settings'].with_user(self.support).has_access('write'))
        self.assertFalse(self.support.has_group('stock.group_stock_manager'))

    def test_without_support_access_the_login_is_refused(self):
        self.set_support_access(False)
        with self.assertRaises(AccessDenied):
            self.authenticate(self.support.login, SUPPORT_PASSWORD)
