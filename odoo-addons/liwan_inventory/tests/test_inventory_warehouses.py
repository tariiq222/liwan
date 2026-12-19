# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import LiwanInventoryCase

WAREHOUSES = '/api/v1/inventory/warehouses'


@tagged('post_install', '-at_install', 'liwan')
class TestInventoryWarehouses(LiwanInventoryCase):

    def test_a_reader_lists_the_warehouses_of_the_working_company_only(self):
        body = self.api_as(self.reader, 'GET', WAREHOUSES).json()
        names = {item['name'] for item in body['items']}
        self.assertIn(self.root.warehouse.name, names)
        self.assertNotIn(self.in_branch.warehouse.name, names)
        self.assertEqual(body['total'], len(body['items']))
        item = next(item for item in body['items'] if item['id'] == self.root.warehouse.id)
        self.assertEqual(item['code'], 'INVR')
        self.assertEqual(item['company']['id'], self.company.id)
        self.assertEqual(item['stock_location']['id'], self.root.warehouse.lot_stock_id.id)

    def test_a_warehouse_is_read_by_id_and_another_companys_is_not_found(self):
        response = self.api_as(self.reader, 'GET', f'{WAREHOUSES}/{self.root.warehouse.id}')
        self.assertEqual(response.json()['code'], 'INVR')
        other = self.api_as(self.reader, 'GET', f'{WAREHOUSES}/{self.in_branch.warehouse.id}')
        self.assertEqual((other.status_code, other.json()['code']), (404, 'not_found'))

    def test_the_branch_sees_its_own_warehouse(self):
        body = self.api_as(self.in_branch.reader, 'GET', WAREHOUSES).json()
        ids = {item['id'] for item in body['items']}
        self.assertIn(self.in_branch.warehouse.id, ids)
        self.assertNotIn(self.root.warehouse.id, ids)

    def test_an_unknown_argument_is_refused_and_a_warehouse_cannot_be_written(self):
        response = self.api_as(self.reader, 'GET', f'{WAREHOUSES}?colour=red')
        self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'))
        for method in ('POST', 'PATCH', 'DELETE'):
            with self.subTest(method=method):
                response = self.api_as(self.manager, method, f'{WAREHOUSES}/{self.root.warehouse.id}', {'name': 'x'})
                self.assertIn(response.status_code, (404, 405))
