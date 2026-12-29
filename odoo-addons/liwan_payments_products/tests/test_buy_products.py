# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_products.tests.common import ProductsCase


@tagged('post_install', '-at_install', 'liwan')
class TestBuyLinkProducts(ProductsCase):
    def setUp(self):
        self.actual_product_features = type(self.env['liwan.products.service'])._liwan_products_feature_keys
        super().setUp()
        set_probe_feature(self, key='payments.buy_links')
        self.products = self.env['liwan.products.service'].with_user(self.root_staff).with_company(self.root_company)
        self.product = self.products._liwan_create({'name': 'Buyable consultation', 'type': 'service', 'list_price': 100})
        self.service = self.env['liwan.payments.service'].with_user(self.root_staff).with_company(self.root_company)

    def test_picker_returns_only_owning_service_products_and_template_ids(self):
        variant = self.service._liwan_buy_product(self.product.id)
        self.assertEqual(variant.product_tmpl_id, self.product)
        rows, total = self.service._liwan_buy_product_options('Buyable consultation', 10, 0)
        self.assertEqual((rows.ids, total), ([self.product.id], 1))
        no_picker = self.env['liwan.payments.service'].with_user(self.nobody).with_company(self.branch_a)
        with self.assertRaises(LiwanAccessRule):
            no_picker._liwan_buy_product_options('', 10, 0)

    def test_optional_feature_is_required_without_granting_picker_authority(self):
        self.assertIn('payments.buy_links', self.actual_product_features(self.env['liwan.products.service']))
        set_probe_feature(self, key='payments.buy_links', enabled=False)
        with self.assertRaises(LiwanAccessRule):
            self.service._liwan_buy_product_options('', 10, 0)
        self.env['liwan.entitlement.service'].require('payments.enabled')

    def test_public_eligibility_rechecks_owning_product_and_company(self):
        service = self.env['liwan.payments.service'].with_company(self.root_company)
        self.assertTrue(service._liwan_buy_product_eligible(self.root_company, self.product.product_variant_id))
        stock = self.env['product.product'].create({'name': 'Stock internal item', 'type': 'service'})
        self.assertFalse(service._liwan_buy_product_eligible(self.root_company, stock))
        self.products._liwan_archive(self.product)
        self.assertFalse(service._liwan_buy_product_eligible(self.root_company, self.product.product_variant_id))
        with self.assertRaises(LiwanAccessRule):
            service._liwan_buy_product(self.product.id)
