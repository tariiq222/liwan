# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_products.models.access_service import (
    PRODUCTS_MANAGE,
    PRODUCTS_PRICES_MANAGE,
    PRODUCTS_READ,
)


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestProductsVendorSupport(TransactionCase):
    """liwan_products grants vendor support nothing itself: an application that prices products does."""

    def test_vendor_support_holds_the_product_keys_its_applications_grant(self):
        service = self.env['liwan.access.service']
        owned = {key for key, item in service._liwan_capability_map().items() if item['owner'] == 'liwan_products'}
        self.assertTrue(owned)
        support = new_test_user(self.env, login='products_support_live', groups='liwan_core.group_vendor_support')
        held = service.with_user(support)._liwan_capability_keys(support) & owned
        pricing = {PRODUCTS_READ, PRODUCTS_MANAGE, PRODUCTS_PRICES_MANAGE}
        # Appointments is one such application; it is not a dependency of this addon.
        if self.env.ref('liwan_appointments.role_appointments_manager', raise_if_not_found=False):
            self.assertEqual(held, pricing)
        else:
            self.assertLessEqual(held, pricing)
