# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The product code (stock ``default_code``): its wire form and its uniqueness among service products."""
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_products.tests.common import PICK, PRODUCTS, ProductsCase

TAKEN = 'this product code is already used by another product'


@tagged('post_install', '-at_install', 'liwan')
class TestProductsCode(ProductsCase):

    def assertCodeTaken(self, response):
        self.assertRefused(response, 422, 'invalid')
        self.assertEqual(response.json()['field'], 'code')
        self.assertEqual(response.json()['message'], TAKEN)

    def test_the_code_round_trips_trimmed_and_empty_stores_nothing(self):
        product = self.created({'name': 'Coded', 'type': 'goods', 'code': '  SKU-1 '})
        self.assertEqual(product['code'], 'SKU-1')
        path = f'{PRODUCTS}/{product["id"]}'
        self.assertEqual(self.api('GET', path).json()['code'], 'SKU-1')
        self.assertEqual(self.env['product.template'].browse(product['id']).product_variant_id.default_code, 'SKU-1')
        self.assertEqual(self.api('PATCH', path, {'code': 'SKU-2'}).json()['code'], 'SKU-2')
        self.assertIsNone(self.api('PATCH', path, {'code': '   '}).json()['code'])
        self.assertEqual(self.api('PATCH', path, {'code': 'SKU-3'}).json()['code'], 'SKU-3')
        self.assertIsNone(self.api('PATCH', path, {'code': None}).json()['code'])
        self.assertIsNone(self.created({'name': 'Plain', 'type': 'service'})['code'])

    def test_a_code_of_the_wrong_kind_is_refused(self):
        self.sign_in('pr_root_staff')
        for code in (5, ['a'], 'x' * 65, 'a\x00b'):
            with self.subTest(code=code):
                response = self.api('POST', PRODUCTS, {'name': 'Bad', 'type': 'goods', 'code': code})
                self.assertRefused(response, 422, 'invalid')
                self.assertEqual(response.json()['field'], 'code')
        self.assertEqual(self.created({'name': 'Long', 'type': 'goods', 'code': 'x' * 64})['code'], 'x' * 64)

    def test_a_shared_duplicate_is_refused_on_create_and_edit_even_when_archived(self):
        first = self.created({'name': 'First', 'type': 'goods', 'code': 'DUP'})
        self.sign_in('pr_root_staff')
        self.assertCodeTaken(self.api('POST', PRODUCTS, {'name': 'Second', 'type': 'goods', 'code': 'DUP'}))
        other = self.created({'name': 'Other', 'type': 'goods', 'code': 'OTHER'})
        self.assertCodeTaken(self.api('PATCH', f'{PRODUCTS}/{other["id"]}', {'code': 'DUP'}))
        self.assertEqual(self.api('PATCH', f'{PRODUCTS}/{first["id"]}', {'code': 'DUP'}).status_code, 200)
        self.assertEqual(self.api('POST', f'{PRODUCTS}/{first["id"]}/archive').status_code, 200)
        self.assertCodeTaken(self.api('POST', PRODUCTS, {'name': 'Third', 'type': 'goods', 'code': 'DUP'}))

    def test_empty_codes_never_collide(self):
        for name in ('One', 'Two'):
            self.assertIsNone(self.created({'name': name, 'type': 'goods', 'code': ''})['code'])
        self.assertIsNone(self.created({'name': 'Three', 'type': 'goods', 'code': None})['code'])

    def test_branch_products_collide_with_their_branch_and_with_shared_ones_only(self):
        self.created({'name': 'Shared', 'type': 'goods', 'code': 'SHARED'})
        self.settings.sharing = 'branch'
        self.created({'name': 'A own', 'type': 'goods', 'code': 'A-OWN'}, login='pr_a_staff')
        self.sign_in('pr_a_staff')
        self.assertCodeTaken(self.api('POST', PRODUCTS, {'name': 'A dup', 'type': 'goods', 'code': 'A-OWN'}))
        self.assertCodeTaken(self.api('POST', PRODUCTS, {'name': 'A vs shared', 'type': 'goods', 'code': 'SHARED'}))
        self.created({'name': 'B own', 'type': 'goods', 'code': 'A-OWN'}, login='pr_b_staff')
        # A shared product cannot take the code of a branch product either.
        self.settings.sharing = 'establishment'
        self.sign_in('pr_root_staff')
        self.assertCodeTaken(self.api('POST', PRODUCTS, {'name': 'Shared vs A', 'type': 'goods', 'code': 'A-OWN'}))

    def test_the_model_refuses_a_duplicate_written_outside_the_routes(self):
        first = self.created({'name': 'First', 'type': 'goods', 'code': 'MODEL'})
        other = self.created({'name': 'Other', 'type': 'goods'})
        variant = self.env['product.template'].browse(other['id']).product_variant_id
        with self.assertRaises(ValidationError) as caught, self.env.cr.savepoint():
            variant.sudo().default_code = 'MODEL'
        self.assertIsInstance(caught.exception, LiwanAccessRule)
        self.assertEqual(self.env['product.template'].browse(first['id']).default_code, 'MODEL')

    def test_a_pick_holder_sees_the_code(self):
        product = self.created({'name': 'Pickable', 'type': 'service', 'code': 'PK-1'})
        bare = self.created({'name': 'Bare pick', 'type': 'service'})
        self.sign_in('pr_picker')
        items = {item['id']: item for item in self.api('GET', PICK).json()['items']}
        self.assertEqual(items[product['id']]['code'], 'PK-1')
        self.assertIsNone(items[bare['id']]['code'])

    def test_the_code_needs_products_manage(self):
        product = self.created({'name': 'Guarded', 'type': 'service', 'code': 'G-1'})
        for login in ('pr_nobody', 'pr_picker', 'pr_root_pricer'):
            with self.subTest(login=login):
                self.sign_in(login)
                self.assertRefused(self.api('POST', PRODUCTS, {'name': 'X', 'type': 'goods', 'code': 'N-1'}), 403, 'forbidden')
                self.assertRefused(self.api('PATCH', f'{PRODUCTS}/{product["id"]}', {'code': 'N-2'}), 403, 'forbidden')
        self.assertEqual(self.env['product.template'].browse(product['id']).default_code, 'G-1')
