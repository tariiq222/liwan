# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import LiwanInventoryCase
from .stock_support import (
    make_delivery,
    make_receipt,
    put_stock,
    storable_product,
    validate,
)

MOVES = '/api/v1/inventory/moves'
ADJUSTMENTS = '/api/v1/inventory/adjustments'
SCRAPS = '/api/v1/inventory/scraps'
PICKINGS = '/api/v1/inventory/pickings'


@tagged('post_install', '-at_install', 'liwan')
class TestInventoryMoves(LiwanInventoryCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.warehouse = cls.root.warehouse
        cls.stock = cls.warehouse.lot_stock_id
        cls.shelf = cls.env['stock.location'].create({'name': 'Ledger shelf', 'location_id': cls.stock.id, 'usage': 'internal'})
        cls.goods = storable_product(cls.env, 'Ledger goods')
        cls.receipt = validate(make_receipt(cls.env, cls.warehouse, [(cls.goods, 20)]))
        cls.delivery = validate(make_delivery(cls.env, cls.warehouse, [(cls.goods, 5)]))
        cls.open_delivery = make_delivery(cls.env, cls.warehouse, [(cls.goods, 2)])

    def ledger(self, query='', user=None):
        response = self.api_as(user or self.reader, 'GET', f'{MOVES}{query}')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_each_kind_of_move_is_in_the_ledger_with_its_kind(self):
        self.assertEqual(self.api_as(self.keeper, 'POST', ADJUSTMENTS, {
            'location_id': self.stock.id, 'lines': [{'product_id': self.goods.id, 'count': 12}],
        }).status_code, 200)
        self.assertEqual(self.api_as(self.keeper, 'POST', SCRAPS, {
            'product_id': self.goods.id, 'location_id': self.stock.id, 'quantity': 1,
        }).status_code, 200)
        transfer = self.api_as(self.keeper, 'POST', PICKINGS, {
            'source_location_id': self.stock.id, 'destination_location_id': self.shelf.id,
            'lines': [{'product_id': self.goods.id, 'quantity': 3}],
        }).json()
        self.api_as(self.keeper, 'POST', f'{PICKINGS}/{transfer["id"]}/confirm')
        self.api_as(self.keeper, 'POST', f'{PICKINGS}/{transfer["id"]}/validate')
        kinds = {item['kind'] for item in self.ledger()['items']}
        self.assertEqual(kinds, {'receipt', 'delivery', 'internal', 'adjustment', 'scrap'})

    def test_the_kind_filter_keeps_that_kind_only(self):
        receipts = self.ledger('?kind=receipt')
        self.assertEqual({item['kind'] for item in receipts['items']}, {'receipt'})
        self.assertEqual(receipts['items'][0]['picking']['id'], self.receipt.id)
        self.assertEqual(receipts['items'][0]['source']['name'], 'Vendors')
        self.assertEqual({item['kind'] for item in self.ledger('?kind=delivery')['items']}, {'delivery'})

    def test_a_move_shows_its_quantity_state_unit_and_document(self):
        [move] = self.ledger(f'?picking_id={self.delivery.id}')['items']
        self.assertEqual((move['state'], move['quantity'], move['kind']), ('done', 5, 'delivery'))
        self.assertEqual(move['reference'], self.delivery.name)
        self.assertEqual(move['product']['id'], self.goods.id)
        self.assertEqual(move['destination']['name'], 'Customers')
        self.assertEqual(move['unit'], self.goods.uom_id.name)
        self.assertRegex(move['date'], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
        open_move = self.ledger(f'?picking_id={self.open_delivery.id}')['items'][0]
        self.assertEqual((open_move['state'], open_move['quantity']), ('assigned', 2))

    def test_the_state_filter_uses_the_contract_names(self):
        self.assertEqual({item['state'] for item in self.ledger('?state=done')['items']}, {'done'})
        self.api_as(self.keeper, 'POST', f'{PICKINGS}/{self.open_delivery.id}/cancel')
        cancelled = self.ledger('?state=cancelled')
        self.assertEqual({item['state'] for item in cancelled['items']}, {'cancelled'})
        self.assertEqual(self.api_as(self.reader, 'GET', f'{MOVES}?state=cancel').status_code, 422)

    def test_the_product_and_location_filters_and_the_order(self):
        other = storable_product(self.env, 'Ledger other')
        put_stock(self.env, other, self.shelf, 1)
        validate(make_receipt(self.env, self.warehouse, [(other, 1)]))
        by_product = self.ledger(f'?product_id={other.id}')
        self.assertEqual({item['product']['id'] for item in by_product['items']}, {other.id})
        by_location = self.ledger(f'?location_id={self.stock.id}')
        self.assertTrue(by_location['items'])
        self.assertTrue(all(self.stock.id in (item['source']['id'], item['destination']['id']) for item in by_location['items']))
        everything = self.ledger()['items']
        dates = [item['date'] for item in everything]
        self.assertEqual(dates, sorted(dates, reverse=True))

    def test_the_ledger_is_per_company_and_bad_arguments_are_refused(self):
        self.assertEqual(self.ledger(user=self.in_branch.reader), {'items': [], 'total': 0})
        for query in ('?kind=gift', '?state=lost', '?picking_id=x', '?colour=red'):
            with self.subTest(query=query):
                response = self.api_as(self.reader, 'GET', f'{MOVES}{query}')
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'))
