# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The product key ``track_inventory`` (stock's ``is_storable``) through the product service."""
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import LiwanInventoryCase
from .stock_support import make_delivery, put_stock, validate
from odoo.addons.liwan_api.tests.common import (
    PROBE_FEATURE,
    register_probe_feature,
    set_probe_feature,
)

PRODUCTS = '/api/v1/products'


@tagged('post_install', '-at_install', 'liwan')
class TestProductKey(LiwanInventoryCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.catalog = cls.custom_user('inventory_catalog', ['products.read', 'products.manage'])

    def create(self, expect=201, **values):
        response = self.api_as(self.catalog, 'POST', PRODUCTS, {'name': 'Tracked bolt', 'type': 'goods', **values})
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    def patch_product(self, product_id, expect=200, **values):
        response = self.api_as(self.catalog, 'PATCH', f'{PRODUCTS}/{product_id}', values)
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    def variant(self, product_id):
        return self.env['product.template'].browse(product_id).product_variant_id

    def test_goods_created_with_the_key_track_inventory(self):
        body = self.create(track_inventory=True)
        self.assertTrue(body['track_inventory'])
        self.assertTrue(self.env['product.template'].browse(body['id']).is_storable)

    def test_the_key_defaults_to_false(self):
        body = self.create()
        self.assertIs(body['track_inventory'], False)
        self.assertFalse(self.env['product.template'].browse(body['id']).is_storable)

    def test_the_key_is_turned_on_and_off_on_a_clean_product(self):
        product_id = self.create()['id']
        self.assertTrue(self.patch_product(product_id, track_inventory=True)['track_inventory'])
        self.assertIs(self.patch_product(product_id, track_inventory=False)['track_inventory'], False)
        self.assertFalse(self.env['product.template'].browse(product_id).is_storable)

    def test_the_key_is_read_in_the_list_and_the_detail(self):
        product_id = self.create(track_inventory=True)['id']
        detail = self.api_as(self.catalog, 'GET', f'{PRODUCTS}/{product_id}').json()
        self.assertTrue(detail['track_inventory'])
        listed = next(row for row in self.api_as(self.catalog, 'GET', PRODUCTS).json()['items'] if row['id'] == product_id)
        self.assertTrue(listed['track_inventory'])

    def test_a_service_cannot_track_inventory(self):
        before = self.env['product.template'].search_count([('liwan_product', '=', True)])
        response = self.api_as(self.catalog, 'POST', PRODUCTS, {'name': 'Tracked service', 'type': 'service', 'track_inventory': True})
        self.assertEqual((response.status_code, response.json()['code'], response.json()['field']), (422, 'invalid', 'track_inventory'))
        self.assertEqual(self.env['product.template'].search_count([('liwan_product', '=', True)]), before)
        service = self.api_as(self.catalog, 'POST', PRODUCTS, {'name': 'Plain service', 'type': 'service'}).json()
        refused = self.api_as(self.catalog, 'PATCH', f'{PRODUCTS}/{service["id"]}', {'track_inventory': True})
        self.assertEqual((refused.status_code, refused.json()['code']), (422, 'invalid'))

    def test_a_service_reports_the_key_as_false(self):
        service = self.api_as(self.catalog, 'POST', PRODUCTS, {'name': 'Plain service', 'type': 'service'}).json()
        self.assertIs(service['track_inventory'], False)

    def test_a_value_that_is_not_a_boolean_is_a_422(self):
        product_id = self.create()['id']
        for value in ('yes', 1, None, [True]):
            with self.subTest(value=value):
                response = self.api_as(self.catalog, 'PATCH', f'{PRODUCTS}/{product_id}', {'track_inventory': value})
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'))

    def test_turning_it_off_is_refused_while_the_product_holds_stock(self):
        product_id = self.create(track_inventory=True)['id']
        put_stock(self.env, self.variant(product_id), self.warehouse.lot_stock_id, 3)
        refused = self.patch_product(product_id, expect=422, track_inventory=False)
        self.assertEqual((refused['code'], refused['field']), ('product_in_use', 'track_inventory'))
        self.assertTrue(self.env['product.template'].browse(product_id).is_storable)

    def test_turning_it_off_is_refused_while_a_move_is_open(self):
        product_id = self.create(track_inventory=True)['id']
        make_delivery(self.env, self.warehouse, [(self.variant(product_id), 1)])
        self.assertEqual(self.patch_product(product_id, expect=422, track_inventory=False)['code'], 'product_in_use')

    def test_turning_it_off_passes_once_the_stock_is_gone_and_the_moves_are_done(self):
        product_id = self.create(track_inventory=True)['id']
        variant = self.variant(product_id)
        put_stock(self.env, variant, self.warehouse.lot_stock_id, 2)
        validate(make_delivery(self.env, self.warehouse, [(variant, 2)]))
        self.assertIs(self.patch_product(product_id, track_inventory=False)['track_inventory'], False)

    def test_changing_the_type_is_refused_while_the_product_holds_stock(self):
        product_id = self.create(track_inventory=True)['id']
        put_stock(self.env, self.variant(product_id), self.warehouse.lot_stock_id, 3)
        refused = self.patch_product(product_id, expect=422, type='service')
        self.assertEqual((refused['code'], refused['field']), ('product_in_use', 'type'))
        template = self.env['product.template'].browse(product_id)
        self.assertEqual((template.type, template.is_storable), ('consu', True))

    def test_changing_the_type_is_refused_while_a_move_is_open(self):
        product_id = self.create(track_inventory=True)['id']
        make_delivery(self.env, self.warehouse, [(self.variant(product_id), 1)])
        self.assertEqual(self.patch_product(product_id, expect=422, type='service')['code'], 'product_in_use')

    def test_changing_the_type_passes_without_stock_or_open_moves(self):
        product_id = self.create(track_inventory=True)['id']
        self.assertEqual(self.patch_product(product_id, type='service')['type'], 'service')
        template = self.env['product.template'].browse(product_id)
        self.assertEqual((template.type, template.is_storable), ('service', False))

    def test_changing_the_type_of_an_untracked_product_passes_even_with_stock(self):
        product_id = self.create()['id']
        self.assertEqual(self.patch_product(product_id, type='service')['type'], 'service')

    def test_stock_in_a_branch_the_user_reads_keeps_the_key_on(self):
        self.join_branch(self.catalog, ['products.read', 'products.manage', 'inventory.stock.read'], self.branch)
        product_id = self.create(track_inventory=True)['id']
        branch_env = self.env(context={**self.env.context, 'allowed_company_ids': [self.branch.id]})
        put_stock(branch_env, self.variant(product_id), self.in_branch.warehouse.lot_stock_id, 1)
        self.assertEqual(self.patch_product(product_id, expect=422, track_inventory=False)['code'], 'product_in_use')

    def test_stock_in_a_branch_the_user_has_no_grant_in_still_keeps_the_key_on_and_the_type(self):
        product_id = self.create(track_inventory=True)['id']
        branch_env = self.env(context={**self.env.context, 'allowed_company_ids': [self.branch.id]})
        put_stock(branch_env, self.variant(product_id), self.in_branch.warehouse.lot_stock_id, 1)
        self.assertEqual(self.patch_product(product_id, expect=422, track_inventory=False)['code'], 'product_in_use')
        refused = self.patch_product(product_id, expect=422, type='service')
        self.assertEqual((refused['code'], refused['field']), ('product_in_use', 'type'))
        template = self.env['product.template'].browse(product_id)
        self.assertEqual((template.type, template.is_storable), ('consu', True))

    def test_inventory_registers_its_feature_on_the_products_service(self):
        self.assertIn('inventory.enabled', self.env['liwan.products.service']._liwan_products_feature_keys())

    def test_a_product_manager_without_stock_rights_archives_and_restores_a_product_with_a_reordering_rule(self):
        product_id = self.create(track_inventory=True)['id']
        rule = self.env['stock.warehouse.orderpoint'].create({
            'product_id': self.variant(product_id).id, 'location_id': self.warehouse.lot_stock_id.id,
            'product_min_qty': 1, 'product_max_qty': 5,
        })
        for action, active in (('archive', False), ('restore', True)):
            with self.subTest(action=action):
                response = self.api_as(self.catalog, 'POST', f'{PRODUCTS}/{product_id}/{action}')
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(self.env['product.template'].with_context(active_test=False).browse(product_id).active, active)
                self.assertEqual(rule.with_context(active_test=False).active, active)

    def test_a_prices_only_user_cannot_archive_a_product_and_its_reordering_rule_stays(self):
        product_id = self.create(track_inventory=True)['id']
        rule = self.env['stock.warehouse.orderpoint'].create({
            'product_id': self.variant(product_id).id, 'location_id': self.warehouse.lot_stock_id.id,
            'product_min_qty': 1, 'product_max_qty': 5,
        })
        pricer = self.custom_user('inventory_pricer', ['products.read', 'products.prices.manage'])
        response = self.api_as(pricer, 'POST', f'{PRODUCTS}/{product_id}/archive')
        self.assertEqual(response.status_code, 403, response.text)
        self.assertTrue(self.env['product.template'].browse(product_id).active)
        self.assertTrue(rule.active)

    def test_the_products_routes_follow_the_inventory_feature(self):
        self.patch(type(self.env['liwan.products.service']), '_liwan_products_feature_keys', lambda model: ('inventory.enabled',))
        self.assertEqual(self.api_as(self.catalog, 'GET', PRODUCTS).status_code, 200)
        set_probe_feature(self, key='inventory.enabled', enabled=False)
        refused = self.api_as(self.catalog, 'GET', PRODUCTS)
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'feature_not_included'))

    def test_a_closed_feature_hides_the_key_and_refuses_it(self):
        # Another application keeps the products routes open (Inventory alone would close them with its own feature).
        self.patch(type(self.env['liwan.products.service']), '_liwan_products_feature_keys', lambda model: (PROBE_FEATURE,))
        register_probe_feature(self)
        set_probe_feature(self)
        product_id = self.create(track_inventory=True)['id']
        set_probe_feature(self, key='inventory.enabled', enabled=False)
        self.assertNotIn('track_inventory', self.api_as(self.catalog, 'GET', f'{PRODUCTS}/{product_id}').json())
        refused = self.api_as(self.catalog, 'PATCH', f'{PRODUCTS}/{product_id}', {'track_inventory': False})
        self.assertEqual((refused.status_code, refused.json()['code'], refused.json()['field']), (422, 'invalid', 'track_inventory'))
        self.assertTrue(self.env['product.template'].browse(product_id).is_storable)
        created = self.api_as(self.catalog, 'POST', PRODUCTS, {'name': 'Late bolt', 'type': 'goods'}).json()
        self.assertNotIn('track_inventory', created)
        self.assertFalse(self.env['product.template'].browse(created['id']).is_storable)

    def test_only_the_product_service_writes_the_field_of_a_product_it_made(self):
        product_id = self.create(track_inventory=True)['id']
        template = self.env['product.template'].browse(product_id)
        with self.assertRaises(AccessError) as refused:
            template.with_user(self.catalog).write({'is_storable': False})
        self.assertIn('use_liwan_products_service', str(refused.exception))
