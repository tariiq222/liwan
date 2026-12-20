# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import LiwanInventoryCase
from .stock_support import on_hand, put_stock, storable_product

SCRAPS = '/api/v1/inventory/scraps'


@tagged('post_install', '-at_install', 'liwan')
class TestInventoryScraps(LiwanInventoryCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.warehouse = cls.root.warehouse
        cls.stock = cls.warehouse.lot_stock_id
        cls.goods = storable_product(cls.env, 'Scrap goods')
        cls.plain = cls.env['product.product'].create({'name': 'Scrap plain', 'type': 'consu'})

    def setUp(self):
        super().setUp()
        put_stock(self.env, self.goods, self.stock, 10)

    def scrap(self, quantity=3, user=None, **values):
        body = {'product_id': self.goods.id, 'location_id': self.stock.id, 'quantity': quantity, **values}
        return self.api_as(user or self.keeper, 'POST', SCRAPS, body)

    def assert_refused(self, response, status, code):
        self.assertEqual((response.status_code, response.json()['code']), (status, code), response.text)

    def test_a_scrap_is_done_as_it_is_recorded(self):
        response = self.scrap(reason='Dropped in the aisle')
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body['quantity'], body['reason']), (3, 'Dropped in the aisle'))
        self.assertEqual((body['product']['id'], body['location']['id']), (self.goods.id, self.stock.id))
        self.assertEqual(body['unit'], self.goods.uom_id.name)
        self.assertRegex(body['name'], r'^SP/')
        self.assertRegex(body['date'], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
        self.assertEqual(on_hand(self.env, self.goods, self.stock), 7)
        self.assertEqual(self.env['stock.scrap'].browse(body['id']).state, 'done')

    def test_a_scrap_without_a_reason_has_none(self):
        self.assertIsNone(self.scrap().json()['reason'])

    def test_the_scraps_are_listed_newest_first_and_filtered(self):
        first = self.scrap(1).json()
        second = self.scrap(2, reason='Wet').json()
        listed = self.api_as(self.reader, 'GET', SCRAPS).json()
        self.assertEqual(([item['id'] for item in listed['items']], listed['total']), ([second['id'], first['id']], 2))
        other = storable_product(self.env, 'Scrap other')
        put_stock(self.env, other, self.stock, 5)
        self.scrap(1, product_id=other.id)
        by_product = self.api_as(self.reader, 'GET', f'{SCRAPS}?product_id={other.id}').json()
        self.assertEqual(by_product['total'], 1)
        self.assertEqual(self.api_as(self.reader, 'GET', f'{SCRAPS}?location_id={self.stock.id}').json()['total'], 3)
        self.assert_refused(self.api_as(self.reader, 'GET', f'{SCRAPS}?colour=red'), 422, 'invalid')

    def test_a_scrap_beyond_the_stock_is_refused_under_block_and_writes_nothing(self):
        self.assertEqual(self.settings().negative_stock, 'block')
        self.assert_refused(self.scrap(11), 422, 'negative_stock')
        self.assertEqual(on_hand(self.env, self.goods, self.stock), 10)
        self.assertEqual(self.env['stock.scrap'].search_count([('product_id', '=', self.goods.id)]), 0)

    def test_a_scrap_beyond_the_stock_is_done_under_allow(self):
        self.settings().negative_stock = 'allow'
        self.assertEqual(self.scrap(11).status_code, 200)
        self.assertEqual(on_hand(self.env, self.goods, self.stock), -1)

    def test_a_422_names_the_field_to_blame(self):
        for body, field, code in (
            ({'product_id': self.plain.id, 'location_id': self.stock.id, 'quantity': 1}, 'product_id', 'not_storable'),
            ({'product_id': 999999999, 'location_id': self.stock.id, 'quantity': 1}, 'product_id', 'invalid'),
            ({'product_id': self.goods.id, 'location_id': self.env.ref('stock.stock_location_customers').id, 'quantity': 1}, 'location_id', 'invalid'),
            ({'product_id': self.goods.id, 'location_id': self.in_branch.warehouse.lot_stock_id.id, 'quantity': 1}, 'location_id', 'invalid'),
            ({'product_id': self.goods.id, 'location_id': self.stock.id, 'quantity': 0}, 'quantity', 'invalid'),
            ({'product_id': self.goods.id, 'location_id': self.stock.id, 'quantity': 2_000_000}, 'quantity', 'invalid'),
            ({'product_id': self.goods.id, 'location_id': self.stock.id}, 'quantity', 'invalid'),
            ({'product_id': self.goods.id, 'location_id': self.stock.id, 'quantity': 1, 'reason': '  '}, 'reason', 'invalid'),
            ({'product_id': self.goods.id, 'location_id': self.stock.id, 'quantity': 1, 'cost': 5}, 'cost', 'invalid'),
        ):
            with self.subTest(field=field, code=code):
                response = self.api_as(self.keeper, 'POST', SCRAPS, body)
                self.assert_refused(response, 422, code)
                self.assertEqual(response.json()['field'], field)

    def test_the_branch_scraps_and_reads_only_its_own(self):
        self.scrap()
        self.assertEqual(self.api_as(self.in_branch.reader, 'GET', SCRAPS).json(), {'items': [], 'total': 0})
        self.assert_refused(self.scrap(user=self.in_branch.keeper), 422, 'invalid')
