# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import LiwanInventoryCase
from .stock_support import make_delivery, put_stock, storable_product

STOCK = '/api/v1/inventory/stock'


@tagged('post_install', '-at_install', 'liwan')
class TestInventoryStockRead(LiwanInventoryCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.stock = cls.root.warehouse.lot_stock_id
        cls.shelf = cls.env['stock.location'].create({'name': 'Read shelf', 'location_id': cls.stock.id, 'usage': 'internal'})
        cls.bolts = storable_product(cls.env, 'Read bolts', default_code='BOLT')
        cls.nuts = storable_product(cls.env, 'Read nuts')
        cls.plain = cls.env['product.product'].create({'name': 'Read plain', 'type': 'consu'})
        put_stock(cls.env, cls.bolts, cls.stock, 10)
        put_stock(cls.env, cls.bolts, cls.shelf, 5)
        put_stock(cls.env, cls.nuts, cls.shelf, -2)
        put_stock(cls.env, cls.nuts, cls.in_branch.warehouse.lot_stock_id, 7)
        cls.delivery = make_delivery(cls.env, cls.root.warehouse, [(cls.bolts, 4)])

    def rows(self, query='', user=None):
        response = self.api_as(user or self.reader, 'GET', f'{STOCK}{query}')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def row(self, body, product, location):
        found = [item for item in body['items'] if item['product']['id'] == product.id and item['location']['id'] == location.id]
        self.assertEqual(len(found), 1, body)
        return found[0]

    def test_a_row_is_one_product_in_one_internal_location_with_its_quantities(self):
        body = self.rows()
        bolts = self.row(body, self.bolts, self.stock)
        self.assertEqual((bolts['quantity'], bolts['reserved'], bolts['available'], bolts['negative']), (10, 4, 6, False))
        self.assertEqual(bolts['warehouse']['id'], self.root.warehouse.id)
        self.assertEqual(bolts['unit'], self.bolts.uom_id.name)
        self.assertEqual(bolts['location']['name'], self.stock.complete_name)
        self.assertEqual(self.row(body, self.bolts, self.shelf)['quantity'], 5)

    def test_only_the_internal_locations_of_the_working_company_are_listed(self):
        body = self.rows()
        locations = {item['location']['id'] for item in body['items']}
        self.assertEqual(locations, {self.stock.id, self.shelf.id})
        self.assertEqual(body['total'], len(body['items']))
        self.assertNotIn(self.in_branch.warehouse.lot_stock_id.id, locations)

    def test_the_branch_reads_only_its_own_stock(self):
        body = self.rows(user=self.in_branch.reader)
        self.assertEqual([item['location']['id'] for item in body['items']], [self.in_branch.warehouse.lot_stock_id.id])
        self.assertEqual(body['items'][0]['quantity'], 7)

    def test_negative_true_keeps_the_rows_below_zero(self):
        body = self.rows('?negative=true')
        self.assertEqual(len(body['items']), 1)
        nuts = self.row(body, self.nuts, self.shelf)
        self.assertEqual((nuts['quantity'], nuts['negative']), (-2, True))
        self.assertEqual(len(self.rows('?negative=false')['items']), 3)

    def test_the_rows_are_filtered_by_product_location_warehouse_and_text(self):
        self.assertEqual({item['product']['id'] for item in self.rows(f'?product_id={self.nuts.id}')['items']}, {self.nuts.id})
        self.assertEqual({item['location']['id'] for item in self.rows(f'?location_id={self.shelf.id}')['items']}, {self.shelf.id})
        inside = self.rows(f'?location_id={self.stock.id}')
        self.assertEqual({item['location']['id'] for item in inside['items']}, {self.stock.id, self.shelf.id})
        self.assertEqual(len(self.rows(f'?warehouse_id={self.root.warehouse.id}')['items']), 3)
        self.assertEqual({item['product']['id'] for item in self.rows('?q=BOLT')['items']}, {self.bolts.id})
        self.assertEqual({item['product']['id'] for item in self.rows('?q=nuts')['items']}, {self.nuts.id})

    def test_a_page_is_cut_from_the_rows_and_total_counts_them_all(self):
        page = self.rows('?limit=1&offset=1')
        self.assertEqual((len(page['items']), page['total']), (1, 3))
        self.assertEqual(self.rows('?limit=1&offset=3')['items'], [])

    def test_a_bad_argument_is_refused(self):
        for query in ('?negative=maybe', '?product_id=abc', '?product_id=0', '?colour=red'):
            with self.subTest(query=query):
                response = self.api_as(self.reader, 'GET', f'{STOCK}{query}')
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'))

    def test_one_product_has_its_totals_and_its_locations(self):
        response = self.api_as(self.reader, 'GET', f'{STOCK}/products/{self.bolts.id}')
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body['quantity'], body['reserved'], body['available'], body['negative']), (15, 4, 11, False))
        self.assertEqual({item['location']['id']: item['quantity'] for item in body['locations']}, {self.stock.id: 10, self.shelf.id: 5})
        nuts = self.api_as(self.reader, 'GET', f'{STOCK}/products/{self.nuts.id}').json()
        self.assertEqual((nuts['quantity'], nuts['negative']), (-2, True))

    def test_a_product_without_stock_has_none_and_an_unknown_one_is_not_found(self):
        plain = self.api_as(self.reader, 'GET', f'{STOCK}/products/{self.plain.id}').json()
        self.assertEqual((plain['quantity'], plain['reserved'], plain['available'], plain['locations']), (0, 0, 0, []))
        missing = self.api_as(self.reader, 'GET', f'{STOCK}/products/999999999')
        self.assertEqual((missing.status_code, missing.json()['code']), (404, 'not_found'))

    def test_no_cost_is_on_the_wire(self):
        body = self.rows()
        product = self.api_as(self.reader, 'GET', f'{STOCK}/products/{self.bolts.id}').json()
        for shape in (*body['items'], product):
            self.assertFalse({key for key in shape if 'cost' in key or 'price' in key or 'value' in key})
