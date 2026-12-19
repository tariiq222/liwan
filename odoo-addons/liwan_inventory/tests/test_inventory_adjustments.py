# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo.tests import tagged

from .common import LiwanInventoryCase
from .stock_support import make_receipt, on_hand, put_stock, storable_product, validate
from odoo.addons.stock.models.stock_quant import StockQuant

ADJUSTMENTS = '/api/v1/inventory/adjustments'


@tagged('post_install', '-at_install', 'liwan')
class TestInventoryAdjustments(LiwanInventoryCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.warehouse = cls.root.warehouse
        cls.stock = cls.warehouse.lot_stock_id
        cls.shelf = cls.env['stock.location'].create({'name': 'Count shelf', 'location_id': cls.stock.id, 'usage': 'internal'})
        cls.goods = storable_product(cls.env, 'Count goods')
        cls.other = storable_product(cls.env, 'Count other')
        cls.plain = cls.env['product.product'].create({'name': 'Count plain', 'type': 'consu'})

    def setUp(self):
        super().setUp()
        validate(make_receipt(self.env, self.warehouse, [(self.goods, 10)]))

    def count(self, lines, location=None, user=None, **values):
        body = {'location_id': (location or self.stock).id, 'lines': lines, **values}
        return self.api_as(user or self.keeper, 'POST', ADJUSTMENTS, body)

    def assert_refused(self, response, status, code):
        self.assertEqual((response.status_code, response.json()['code']), (status, code), response.text)

    def test_a_count_below_the_system_quantity_removes_the_difference(self):
        response = self.count([{'product_id': self.goods.id, 'count': 7}])
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body['total'], 1)
        [row] = body['items']
        self.assertEqual((row['previous'], row['counted'], row['difference']), (10, 7, -3))
        self.assertEqual((row['product']['id'], row['location']['id']), (self.goods.id, self.stock.id))
        self.assertEqual(row['unit'], self.goods.uom_id.name)
        self.assertEqual(on_hand(self.env, self.goods, self.stock), 7)

    def test_a_count_above_it_and_a_first_count_add_the_difference(self):
        response = self.count([{'product_id': self.goods.id, 'count': 14}, {'product_id': self.other.id, 'count': 5}])
        rows = {row['product']['id']: row for row in response.json()['items']}
        self.assertEqual((rows[self.goods.id]['previous'], rows[self.goods.id]['difference']), (10, 4))
        self.assertEqual((rows[self.other.id]['previous'], rows[self.other.id]['counted'], rows[self.other.id]['difference']), (0, 5, 5))
        self.assertEqual((on_hand(self.env, self.goods, self.stock), on_hand(self.env, self.other, self.stock)), (14, 5))

    def test_a_count_of_zero_empties_the_location_and_the_same_count_changes_nothing(self):
        emptied = self.count([{'product_id': self.goods.id, 'count': 0}]).json()['items'][0]
        self.assertEqual((emptied['counted'], emptied['difference']), (0, -10))
        self.assertEqual(on_hand(self.env, self.goods, self.stock), 0)
        same = self.count([{'product_id': self.other.id, 'count': 0}]).json()['items']
        self.assertEqual([(row['previous'], row['difference']) for row in same], [(0, 0)])

    def test_a_count_is_made_in_one_location_and_leaves_the_others_alone(self):
        put_stock(self.env, self.goods, self.shelf, 3)
        self.count([{'product_id': self.goods.id, 'count': 1}], location=self.shelf)
        self.assertEqual((on_hand(self.env, self.goods, self.shelf), on_hand(self.env, self.goods, self.stock)), (1, 10))

    def test_the_note_is_the_reference_of_the_lines(self):
        row = self.count([{'product_id': self.goods.id, 'count': 9}], note='Year-end count').json()['items'][0]
        self.assertEqual(row['reference'], 'Year-end count')
        self.assertRegex(row['date'], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
        plain = self.count([{'product_id': self.goods.id, 'count': 8}]).json()['items'][0]
        self.assertTrue(plain['reference'])

    def test_the_applied_lines_are_listed_newest_first_and_filtered(self):
        self.count([{'product_id': self.goods.id, 'count': 7}])
        self.count([{'product_id': self.other.id, 'count': 2}])
        listed = self.api_as(self.reader, 'GET', ADJUSTMENTS).json()
        self.assertEqual((listed['total'], [row['product']['id'] for row in listed['items']]), (2, [self.other.id, self.goods.id]))
        first = next(row for row in listed['items'] if row['product']['id'] == self.goods.id)
        self.assertEqual((first['previous'], first['counted'], first['difference']), (10, 7, -3))
        by_product = self.api_as(self.reader, 'GET', f'{ADJUSTMENTS}?product_id={self.other.id}').json()
        self.assertEqual([row['product']['id'] for row in by_product['items']], [self.other.id])
        by_location = self.api_as(self.reader, 'GET', f'{ADJUSTMENTS}?location_id={self.shelf.id}').json()
        self.assertEqual(by_location, {'items': [], 'total': 0})
        self.assert_refused(self.api_as(self.reader, 'GET', f'{ADJUSTMENTS}?product_id=x'), 422, 'invalid')

    def test_a_later_count_starts_from_what_the_earlier_one_left(self):
        self.count([{'product_id': self.goods.id, 'count': 7}])
        second = self.count([{'product_id': self.goods.id, 'count': 9}]).json()['items'][0]
        self.assertEqual((second['previous'], second['counted'], second['difference']), (7, 9, 2))
        listed = self.api_as(self.reader, 'GET', f'{ADJUSTMENTS}?product_id={self.goods.id}').json()['items']
        self.assertEqual([(row['previous'], row['counted']) for row in listed], [(7, 9), (10, 7)])

    def test_a_product_stock_is_not_kept_of_is_refused_whole(self):
        response = self.count([{'product_id': self.goods.id, 'count': 1}, {'product_id': self.plain.id, 'count': 1}])
        self.assert_refused(response, 422, 'not_storable')
        self.assertEqual(response.json()['field'], 'lines[1].product_id')
        self.assertEqual(on_hand(self.env, self.goods, self.stock), 10)

    def test_a_422_names_the_field_to_blame(self):
        line = {'product_id': self.goods.id, 'count': 1}
        for body, field in (
            ({'location_id': self.stock.id, 'lines': [line, line]}, 'lines'),
            ({'location_id': self.stock.id, 'lines': []}, 'lines'),
            ({'location_id': self.stock.id, 'lines': [line] * 101}, 'lines'),
            ({'location_id': self.stock.id, 'lines': [{'product_id': self.goods.id, 'count': -1}]}, 'lines[0].count'),
            ({'location_id': self.stock.id, 'lines': [{'product_id': self.goods.id}]}, 'lines[0].count'),
            ({'location_id': self.stock.id, 'lines': [{'product_id': 999999999, 'count': 1}]}, 'lines[0].product_id'),
            ({'location_id': self.env.ref('stock.stock_location_customers').id, 'lines': [line]}, 'location_id'),
            ({'location_id': self.in_branch.warehouse.lot_stock_id.id, 'lines': [line]}, 'location_id'),
            ({'lines': [line]}, 'location_id'),
            ({'location_id': self.stock.id, 'lines': [line], 'cost': 1}, 'cost'),
        ):
            with self.subTest(field=field):
                response = self.api_as(self.keeper, 'POST', ADJUSTMENTS, body)
                self.assert_refused(response, 422, 'invalid')
                self.assertEqual(response.json()['field'], field)

    def test_a_count_over_a_quantity_that_moved_since_it_was_set_is_refused_and_writes_nothing(self):
        moves_before = self.env['stock.move'].search_count([('is_inventory', '=', True)])
        # Stock answers an outdated quant with its conflict wizard, an action dict.
        with patch.object(StockQuant, 'action_apply_inventory', return_value={'res_model': 'stock.inventory.conflict'}):
            self.assert_refused(self.count([{'product_id': self.goods.id, 'count': 5}]), 409, 'conflict')
        self.assertEqual(on_hand(self.env, self.goods, self.stock), 10)
        self.assertEqual(self.env['stock.move'].search_count([('is_inventory', '=', True)]), moves_before)

    def test_a_count_below_zero_is_refused_by_the_contract(self):
        self.assert_refused(self.count([{'product_id': self.goods.id, 'count': -0.5}]), 422, 'invalid')

    def test_the_branch_counts_only_its_own_stock(self):
        branch_stock = self.in_branch.warehouse.lot_stock_id
        self.assertEqual(self.count([{'product_id': self.goods.id, 'count': 4}], location=branch_stock, user=self.in_branch.keeper).status_code, 200)
        self.assertEqual(on_hand(self.env, self.goods, branch_stock), 4)
        self.assertEqual(self.api_as(self.in_branch.reader, 'GET', ADJUSTMENTS).json()['total'], 1)
        self.assert_refused(self.count([{'product_id': self.goods.id, 'count': 1}], location=branch_stock), 422, 'invalid')
