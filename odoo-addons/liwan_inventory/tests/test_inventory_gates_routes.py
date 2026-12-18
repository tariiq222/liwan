# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Every stock route answers the feature gate and the capability gate, in both commercial modes."""
from odoo.tests import tagged

from .common import MODES, LiwanInventoryCase
from .stock_support import storable_product
from odoo.addons.liwan_api.tests.common import set_probe_feature

BASE = '/api/v1/inventory'


@tagged('post_install', '-at_install', 'liwan')
class TestInventoryRouteGates(LiwanInventoryCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.stock = cls.root.warehouse.lot_stock_id
        cls.goods = storable_product(cls.env, 'Gate goods')
        cls.picking = cls.env['stock.picking'].create({
            'picking_type_id': cls.root.warehouse.int_type_id.id, 'location_id': cls.stock.id, 'location_dest_id': cls.stock.id,
        })

    def read_routes(self):
        return (
            ('GET', f'{BASE}/warehouses', None),
            ('GET', f'{BASE}/warehouses/{self.root.warehouse.id}', None),
            ('GET', f'{BASE}/locations', None),
            ('GET', f'{BASE}/locations/{self.stock.id}', None),
            ('GET', f'{BASE}/stock', None),
            ('GET', f'{BASE}/stock/products/{self.goods.id}', None),
            ('GET', f'{BASE}/moves', None),
            ('GET', f'{BASE}/pickings', None),
            ('GET', f'{BASE}/pickings/{self.picking.id}', None),
            ('GET', f'{BASE}/adjustments', None),
            ('GET', f'{BASE}/scraps', None),
        )

    def write_routes(self):
        picking = f'{BASE}/pickings/{self.picking.id}'
        return (
            ('POST', f'{BASE}/locations', {'name': 'x', 'parent_id': self.stock.id}),
            ('PATCH', f'{BASE}/locations/{self.stock.id}', {'name': 'x'}),
            ('POST', f'{BASE}/locations/{self.stock.id}/archive', None),
            ('POST', f'{BASE}/locations/{self.stock.id}/restore', None),
            ('POST', f'{BASE}/pickings', {
                'source_location_id': self.stock.id, 'destination_location_id': self.stock.id,
                'lines': [{'product_id': self.goods.id, 'quantity': 1}],
            }),
            ('PATCH', picking, {'note': 'x'}),
            *(('POST', f'{picking}/{action}', None) for action in ('confirm', 'reserve', 'cancel', 'validate')),
            ('POST', f'{BASE}/adjustments', {'location_id': self.stock.id, 'lines': [{'product_id': self.goods.id, 'count': 1}]}),
            ('POST', f'{BASE}/scraps', {'product_id': self.goods.id, 'location_id': self.stock.id, 'quantity': 1}),
        )

    def assert_refused(self, response, status, code):
        self.assertEqual((response.status_code, response.json()['code']), (status, code), response.text)

    def test_a_closed_feature_refuses_every_route_with_the_feature_code(self):
        set_probe_feature(self, key='inventory.enabled', enabled=False)
        for user in (self.outsider, self.reader, self.keeper, self.manager):
            for method, path, body in (*self.read_routes(), *self.write_routes()):
                with self.subTest(user=user.login, route=f'{method} {path}'):
                    self.assert_refused(self.api_as(user, method, path, body), 403, 'feature_not_included')

    def test_a_user_without_the_capability_gets_403_forbidden(self):
        for method, path, body in (*self.read_routes(), *self.write_routes()):
            with self.subTest(route=f'{method} {path}'):
                self.assert_refused(self.api_as(self.outsider, method, path, body), 403, 'forbidden')

    def test_a_reader_reads_and_writes_nothing(self):
        for method, path, body in self.read_routes():
            with self.subTest(route=f'{method} {path}'):
                self.assertEqual(self.api_as(self.reader, method, path, body).status_code, 200)
        for method, path, body in self.write_routes():
            with self.subTest(route=f'{method} {path}'):
                self.assert_refused(self.api_as(self.reader, method, path, body), 403, 'forbidden')

    def test_a_keeper_passes_both_gates_of_every_route(self):
        for method, path, body in self.read_routes():
            with self.subTest(route=f'{method} {path}'):
                self.assertEqual(self.api_as(self.keeper, method, path, body).status_code, 200)
        for method, path, body in self.write_routes():
            with self.subTest(route=f'{method} {path}'):
                response = self.api_as(self.keeper, method, path, body)
                self.assertNotIn(response.status_code, (401, 403), response.text)

    def test_the_gates_hold_in_both_commercial_modes(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                self.set_mode(mode)
                for method, path, body in self.read_routes():
                    self.assertEqual(self.api_as(self.reader, method, path, body).status_code, 200, path)
                    self.assert_refused(self.api_as(self.outsider, method, path, body), 403, 'forbidden')
                set_probe_feature(self, key='inventory.enabled', enabled=False)
                for method, path, body in self.read_routes():
                    self.assert_refused(self.api_as(self.manager, method, path, body), 403, 'feature_not_included')
                set_probe_feature(self, key='inventory.enabled', enabled=True)
