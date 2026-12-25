# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_api.tests.support_settings import (
    SupportApprovalAsserts,
    allow_support_approvals,
)
from odoo.addons.liwan_products.models.access_service import (
    PRODUCTS_MANAGE,
    PRODUCTS_PRICES_MANAGE,
    PRODUCTS_READ,
)


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestProductsVendorSupport(SupportApprovalAsserts, TransactionCase):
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

    def test_support_changes_no_protected_setting_while_the_switch_is_off(self):
        """No application gives support the key of these settings today, so the ORM is the only way to them."""
        support = new_test_user(self.env, login='products_support_sharing', groups='liwan_core.group_vendor_support')
        settings = self.env['liwan.products.settings']._liwan_current()
        other = 'branch' if settings.sharing == 'establishment' else 'establishment'
        as_support = settings.with_env(self.env(user=support.id, su=True))
        self.assert_approval_refused_in_orm(lambda: as_support.write({'sharing': other}))
        as_support.write({'sharing': settings.sharing, 'revision': settings.revision + 1})
        self.assertFalse(self.support_entries())
        allow_support_approvals(self.env)
        as_support.write({'sharing': other})
        self.assertEqual((settings.sharing, len(self.support_entries())), (other, 1))
