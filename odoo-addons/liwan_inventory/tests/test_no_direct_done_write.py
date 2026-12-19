# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Stock changes its quants when a done move line is written (``stock_move_line.py`` write and ``_synchronize_quant``),
which the negative-stock guard never sees. No Inventory route may reach that write: every write route is tried against a
finished transfer, its move and its move line, and none changes them."""
import re

from odoo.tests import tagged

from .common import LiwanInventoryCase
from .stock_support import make_delivery, on_hand, put_stock, storable_product, validate
from odoo.addons.liwan_api.tests.common import route_owner_module

WRITE_METHODS = {'POST', 'PATCH', 'PUT', 'DELETE'}
PLACEHOLDER = re.compile(r'<(?:int:)?\w+>')
BODY = {'revision': 1, 'quantity': 99, 'lines': [{'quantity': 99}], 'negative_stock': 'allow'}


@tagged('post_install', '-at_install', 'liwan')
class TestNoDirectDoneWrite(LiwanInventoryCase):

    def write_routes(self):
        return [
            rule for rule in self.env['ir.http'].routing_map().iter_rules()
            if rule.rule.startswith('/api/v1/inventory/')
            and route_owner_module(rule).startswith('odoo.addons.liwan_inventory.')
            and WRITE_METHODS & set(rule.methods or ())
        ]

    def state(self, product, picking):
        self.env.invalidate_all()
        move = picking.move_ids
        return {
            'line': move.move_line_ids.mapped('quantity'),
            'moves': move.mapped('state'),
            'picking': picking.state,
            'stock': on_hand(self.env, product, self.warehouse.lot_stock_id),
            'ledger': self.env['stock.move.line'].search_count([('product_id', '=', product.id)]),
        }

    def test_there_is_no_write_route_on_moves_or_move_lines(self):
        paths = [rule.rule for rule in self.write_routes()]
        self.assertTrue(paths, 'the Inventory write routes were not found')
        for path in paths:
            self.assertNotRegex(path, r'/(moves|move-lines|move_lines)\b', path)

    def test_no_write_route_changes_a_finished_transfer_its_move_or_its_quantities(self):
        product = storable_product(self.env, 'Finished bolt')
        put_stock(self.env, product, self.warehouse.lot_stock_id, 5)
        picking = validate(make_delivery(self.env, self.warehouse, [(product, 3)]))
        line = picking.move_ids.move_line_ids
        before = self.state(product, picking)
        self.assertEqual((before['picking'], before['stock']), ('done', 2))
        ids = (picking.id, picking.move_ids.id, line.id, product.id, self.warehouse.lot_stock_id.id)
        for rule in self.write_routes():
            for identifier in ids:
                path = PLACEHOLDER.sub(str(identifier), rule.rule)
                for method in sorted(WRITE_METHODS & set(rule.methods)):
                    with self.subTest(route=f'{method} {path}'):
                        response = self.api_as(self.manager, method, path, BODY)
                        self.assertLess(response.status_code, 500, response.text)
                        self.assertEqual(self.state(product, picking), before)
