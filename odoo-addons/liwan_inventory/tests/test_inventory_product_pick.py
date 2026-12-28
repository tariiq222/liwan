# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Inventory picks stock variants without opening the priced product-template catalog."""
from odoo import Command
from odoo.tests import tagged

from .common import MODES, LiwanInventoryCase
from .stock_support import on_hand, put_stock, storable_product
from odoo.addons.liwan_api.tests.common import set_probe_feature

PICK = '/api/v1/inventory/products/pick'


@tagged('post_install', '-at_install', 'liwan')
class TestInventoryProductPick(LiwanInventoryCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        attribute = cls.env['product.attribute'].create({'name': 'Picker colour'})
        colours = cls.env['product.attribute.value'].create([
            {'name': 'Blue', 'attribute_id': attribute.id}, {'name': 'Red', 'attribute_id': attribute.id},
        ])
        cls.template = cls.env['product.template'].create({
            'name': 'Picker bolts', 'type': 'consu', 'is_storable': True,
            'attribute_line_ids': [Command.create({'attribute_id': attribute.id, 'value_ids': [Command.set(colours.ids)]})],
        })
        cls.variants = cls.template.product_variant_ids.sorted('id')
        cls.variants[0].default_code = 'PICK-BLUE'
        cls.variants[1].default_code = 'PICK-RED'
        # Multiple variants advance product_product independently of product_template.
        cls.goods = storable_product(cls.env, 'Picker local', company_id=cls.company.id)
        cls.foreign = storable_product(cls.env, 'Picker foreign', company_id=cls.branch.id)
        cls.plain = cls.env['product.product'].create({'name': 'Picker untracked', 'type': 'consu'})
        cls.archived = storable_product(cls.env, 'Picker archived', active=False)
        cls.shelf = cls.env['stock.location'].create({
            'name': 'Picker shelf', 'location_id': cls.warehouse.lot_stock_id.id, 'usage': 'internal',
        })

    def picks(self, query='?q=Picker', user=None):
        response = self.api_as(user or self.keeper, 'GET', PICK + query)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_keepers_and_managers_pick_without_product_read_or_pricing(self):
        for user in (self.keeper, self.manager):
            with self.subTest(user=user.login):
                body = self.picks(user=user)
                self.assertTrue(body['items'])
                self.assertTrue(all(set(item) == {'id', 'name'} for item in body['items']))
                priced = self.api_as(user, 'GET', '/api/v1/products/pick')
                self.assertEqual(priced.status_code, 403, priced.text)

    def test_only_active_storable_shared_and_working_company_variants_are_returned(self):
        ids = {item['id'] for item in self.picks()['items']}
        self.assertEqual(ids, set(self.variants.ids) | {self.goods.id})
        branch_ids = {item['id'] for item in self.picks(user=self.in_branch.keeper)['items']}
        self.assertEqual(branch_ids, set(self.variants.ids) | {self.foreign.id})
        # Membership in a second allowed company must not broaden the working-company picker.
        self.join_branch(self.keeper, ['inventory.stock.read', 'inventory.stock.manage'], self.branch)
        self.assertEqual({item['id'] for item in self.picks()['items']}, ids)

    def test_search_by_code_names_each_variant_and_paginates_in_stable_order(self):
        body = self.picks('?q=PICK-')
        self.assertEqual([item['id'] for item in body['items']], self.variants.ids)
        self.assertTrue(any('Blue' in item['name'] for item in body['items']))
        self.assertTrue(any('Red' in item['name'] for item in body['items']))
        self.assertEqual(self.picks('?q=PICK-&limit=1&offset=1'), {'items': body['items'][1:], 'total': 2})
        self.assertEqual(self.picks('?q=PICK-BLUE')['items'][0]['id'], self.variants[0].id)
        self.assertEqual(self.picks('?q=does-not-exist'), {'items': [], 'total': 0})

    def test_selected_variant_id_is_used_for_transfers_counts_and_scraps(self):
        goods = self.variants.filtered(lambda product: product.id != self.template.id)[:1]
        self.assertNotEqual(goods.id, self.template.id)
        [picked] = self.picks(f'?q={goods.default_code}')['items']
        self.assertEqual(picked['id'], goods.id)
        stock = self.warehouse.lot_stock_id
        put_stock(self.env, goods, stock, 10)
        picking = self.api_as(self.keeper, 'POST', '/api/v1/inventory/pickings', {
            'source_location_id': stock.id, 'destination_location_id': self.shelf.id,
            'lines': [{'product_id': picked['id'], 'quantity': 1}],
        })
        self.assertEqual(picking.status_code, 200, picking.text)
        self.assertEqual(picking.json()['lines'][0]['product']['id'], goods.id)
        count = self.api_as(self.keeper, 'POST', '/api/v1/inventory/adjustments', {
            'location_id': stock.id, 'lines': [{'product_id': picked['id'], 'count': 12}],
        })
        self.assertEqual(count.status_code, 200, count.text)
        self.assertEqual(count.json()['items'][0]['product']['id'], goods.id)
        scrap = self.api_as(self.keeper, 'POST', '/api/v1/inventory/scraps', {
            'location_id': stock.id, 'product_id': picked['id'], 'quantity': 1,
            'reason': 'Damaged during handling',
        })
        self.assertEqual(scrap.status_code, 200, scrap.text)
        self.assertEqual(scrap.json()['product']['id'], goods.id)
        self.assertEqual(scrap.json()['reason'], 'Damaged during handling')
        self.assertEqual(on_hand(self.env, goods, stock), 11)

    def test_gates_hold_in_both_modes_without_widening_reader_access(self):
        for mode in MODES:
            self.set_mode(mode)
            for user in (self.reader, self.outsider):
                refused = self.api_as(user, 'GET', PICK)
                self.assertEqual((refused.status_code, refused.json()['code']), (403, 'forbidden'))
            self.picks()
            set_probe_feature(self, key='inventory.enabled', enabled=False)
            refused = self.api_as(self.manager, 'GET', PICK)
            self.assertEqual((refused.status_code, refused.json()['code']), (403, 'feature_not_included'))
            set_probe_feature(self, key='inventory.enabled', enabled=True)

    def test_bad_or_unknown_query_arguments_are_refused(self):
        for query, field in (
            ('?colour=red', 'colour'), ('?limit=abc', 'limit'), ('?limit=-1', 'limit'),
            ('?offset=abc', 'offset'), ('?offset=-1', 'offset'),
        ):
            with self.subTest(query=query):
                refused = self.api_as(self.keeper, 'GET', PICK + query)
                self.assertEqual(refused.status_code, 422, refused.text)
                body = refused.json()
                self.assertEqual((body.get('code'), body.get('field')), ('invalid', field), body)
                self.assertIsInstance(body.get('message'), str)

    def test_zero_limit_keeps_the_standard_bounded_default(self):
        # Shared parse_page intentionally treats zero as the default, never an unlimited search.
        self.assertEqual(self.picks('?q=Picker&limit=0'), self.picks())
