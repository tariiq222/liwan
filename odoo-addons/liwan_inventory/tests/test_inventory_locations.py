# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import LiwanInventoryCase
from .stock_support import make_receipt, storable_product, validate

LOCATIONS = '/api/v1/inventory/locations'


@tagged('post_install', '-at_install', 'liwan')
class TestInventoryLocations(LiwanInventoryCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.stock = cls.root.warehouse.lot_stock_id
        cls.goods = storable_product(cls.env, 'Location goods')

    def create_location(self, name='Shelf A', parent=None, user=None):
        return self.api_as(user or self.keeper, 'POST', LOCATIONS, {'name': name, 'parent_id': (parent or self.stock).id})

    def assert_refused(self, response, status, code):
        self.assertEqual((response.status_code, response.json()['code']), (status, code), response.text)

    def test_the_list_holds_the_company_and_the_shared_virtual_locations(self):
        body = self.api_as(self.reader, 'GET', LOCATIONS).json()
        usages = {item['usage'] for item in body['items']}
        self.assertTrue({'internal', 'view', 'customer', 'supplier'} <= usages)
        ids = {item['id'] for item in body['items']}
        self.assertIn(self.stock.id, ids)
        self.assertNotIn(self.in_branch.warehouse.lot_stock_id.id, ids)
        stock = next(item for item in body['items'] if item['id'] == self.stock.id)
        self.assertEqual(stock['warehouse']['id'], self.root.warehouse.id)
        self.assertEqual(stock['parent']['id'], self.root.warehouse.view_location_id.id)
        self.assertTrue(stock['active'])

    def test_a_location_is_read_by_id_and_another_companys_is_not_found(self):
        body = self.api_as(self.reader, 'GET', f'{LOCATIONS}/{self.stock.id}').json()
        self.assertEqual((body['id'], body['usage'], body['warehouse']['id']), (self.stock.id, 'internal', self.root.warehouse.id))
        customers = self.env.ref('stock.stock_location_customers')
        self.assertEqual(self.api_as(self.reader, 'GET', f'{LOCATIONS}/{customers.id}').json()['usage'], 'customer')
        self.assert_refused(self.api_as(self.reader, 'GET', f'{LOCATIONS}/{self.in_branch.warehouse.lot_stock_id.id}'), 404, 'not_found')
        self.assert_refused(self.api_as(self.outsider, 'GET', f'{LOCATIONS}/{self.stock.id}'), 403, 'forbidden')

    def test_the_list_filters_by_usage_warehouse_and_text(self):
        internal = self.api_as(self.reader, 'GET', f'{LOCATIONS}?usage=internal&warehouse_id={self.root.warehouse.id}').json()
        self.assertTrue(internal['items'])
        self.assertEqual({item['usage'] for item in internal['items']}, {'internal'})
        self.assertEqual({item['warehouse']['id'] for item in internal['items']}, {self.root.warehouse.id})
        found = self.api_as(self.reader, 'GET', f'{LOCATIONS}?q=INVR').json()
        self.assertTrue(all('INVR' in item['complete_name'] for item in found['items']))
        paged = self.api_as(self.reader, 'GET', f'{LOCATIONS}?limit=1').json()
        self.assertEqual((len(paged['items']), paged['total'] > 1), (1, True))
        self.assert_refused(self.api_as(self.reader, 'GET', f'{LOCATIONS}?usage=moon'), 422, 'invalid')
        self.assert_refused(self.api_as(self.reader, 'GET', f'{LOCATIONS}?archived=maybe'), 422, 'invalid')

    def test_a_keeper_creates_an_internal_location_under_an_existing_one(self):
        response = self.create_location()
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body['name'], body['usage'], body['active']), ('Shelf A', 'internal', True))
        self.assertEqual(body['parent']['id'], self.stock.id)
        self.assertEqual(body['company']['id'], self.company.id)
        self.assertEqual(body['complete_name'], f'{self.stock.complete_name}/Shelf A')

    def test_a_new_location_needs_a_parent_of_this_company_that_can_hold_locations(self):
        for parent in (self.in_branch.warehouse.lot_stock_id, self.env.ref('stock.stock_location_customers')):
            with self.subTest(parent=parent.complete_name):
                response = self.create_location(parent=parent)
                self.assert_refused(response, 422, 'invalid')
                self.assertEqual(response.json()['field'], 'parent_id')
        for body in ({'name': 'x'}, {'parent_id': self.stock.id}, {'name': '  ', 'parent_id': self.stock.id},
                     {'name': 'x', 'parent_id': self.stock.id, 'usage': 'view'}):
            with self.subTest(body=body):
                self.assert_refused(self.api_as(self.keeper, 'POST', LOCATIONS, body), 422, 'invalid')

    def test_a_location_is_renamed_and_moved(self):
        shelf = self.create_location('Shelf').json()
        other = self.create_location('Zone').json()
        renamed = self.api_as(self.keeper, 'PATCH', f'{LOCATIONS}/{shelf["id"]}', {'name': 'Rack'})
        self.assertEqual(renamed.json()['name'], 'Rack')
        moved = self.api_as(self.keeper, 'PATCH', f'{LOCATIONS}/{shelf["id"]}', {'parent_id': other['id']}).json()
        self.assertEqual(moved['parent']['id'], other['id'])
        self.assertTrue(moved['complete_name'].endswith('Zone/Rack'))
        self.assert_refused(self.api_as(self.keeper, 'PATCH', f'{LOCATIONS}/{shelf["id"]}', {}), 422, 'invalid')

    def test_a_location_cannot_go_under_itself_or_what_is_inside_it(self):
        outer = self.create_location('Outer').json()
        inner = self.create_location('Inner', self.env['stock.location'].browse(outer['id'])).json()
        for parent_id in (outer['id'], inner['id']):
            with self.subTest(parent_id=parent_id):
                response = self.api_as(self.keeper, 'PATCH', f'{LOCATIONS}/{outer["id"]}', {'parent_id': parent_id})
                self.assert_refused(response, 422, 'invalid')
                self.assertEqual(response.json()['field'], 'parent_id')

    def test_the_locations_of_a_warehouse_and_the_virtual_ones_are_not_changed(self):
        for location in (self.stock, self.root.warehouse.view_location_id, self.env.ref('stock.stock_location_customers')):
            for method, path, body in (
                ('PATCH', f'{LOCATIONS}/{location.id}', {'name': 'x'}),
                ('POST', f'{LOCATIONS}/{location.id}/archive', None),
            ):
                with self.subTest(location=location.complete_name, method=method):
                    self.assert_refused(self.api_as(self.keeper, method, path, body), 422, 'invalid_state')

    def test_a_location_of_another_company_is_not_found(self):
        foreign = self.in_branch.warehouse.lot_stock_id
        for method, path, body in (
            ('PATCH', f'{LOCATIONS}/{foreign.id}', {'name': 'x'}),
            ('POST', f'{LOCATIONS}/{foreign.id}/archive', None),
            ('POST', f'{LOCATIONS}/{foreign.id}/restore', None),
        ):
            with self.subTest(method=method, path=path):
                self.assert_refused(self.api_as(self.keeper, method, path, body), 404, 'not_found')

    def test_an_empty_location_is_archived_and_restored(self):
        shelf = self.create_location().json()
        archived = self.api_as(self.keeper, 'POST', f'{LOCATIONS}/{shelf["id"]}/archive')
        self.assertFalse(archived.json()['active'])
        listed = {item['id'] for item in self.api_as(self.reader, 'GET', LOCATIONS).json()['items']}
        self.assertNotIn(shelf['id'], listed)
        in_archive = {item['id'] for item in self.api_as(self.reader, 'GET', f'{LOCATIONS}?archived=true').json()['items']}
        self.assertIn(shelf['id'], in_archive)
        self.assert_refused(self.api_as(self.keeper, 'POST', f'{LOCATIONS}/{shelf["id"]}/archive'), 422, 'invalid_state')
        restored = self.api_as(self.keeper, 'POST', f'{LOCATIONS}/{shelf["id"]}/restore')
        self.assertTrue(restored.json()['active'])
        self.assert_refused(self.api_as(self.keeper, 'POST', f'{LOCATIONS}/{shelf["id"]}/restore'), 422, 'invalid_state')

    def test_a_location_holding_stock_or_an_open_move_is_not_archived(self):
        held = self.env['stock.location'].browse(self.create_location('Held').json()['id'])
        validate(make_receipt(self.env, self.root.warehouse, [(self.goods, 3)]))
        self.env['stock.quant']._update_available_quantity(self.goods, held, 2)
        self.assert_refused(self.api_as(self.keeper, 'POST', f'{LOCATIONS}/{held.id}/archive'), 422, 'location_in_use')
        self.env['stock.quant']._update_available_quantity(self.goods, held, -2)
        self.assertEqual(self.api_as(self.keeper, 'POST', f'{LOCATIONS}/{held.id}/archive').status_code, 200)
        self.api_as(self.keeper, 'POST', f'{LOCATIONS}/{held.id}/restore')
        transfer = self.api_as(self.keeper, 'POST', '/api/v1/inventory/pickings', {
            'source_location_id': self.stock.id, 'destination_location_id': held.id,
            'lines': [{'product_id': self.goods.id, 'quantity': 1}],
        })
        self.assertEqual(transfer.status_code, 200, transfer.text)
        self.assert_refused(self.api_as(self.keeper, 'POST', f'{LOCATIONS}/{held.id}/archive'), 422, 'location_in_use')

    def test_a_location_inside_one_that_holds_stock_keeps_the_parent_in_use(self):
        parent = self.env['stock.location'].browse(self.create_location('Parent').json()['id'])
        child = self.env['stock.location'].browse(self.create_location('Child', parent).json()['id'])
        self.env['stock.quant']._update_available_quantity(self.goods, child, 1)
        self.assert_refused(self.api_as(self.keeper, 'POST', f'{LOCATIONS}/{parent.id}/archive'), 422, 'location_in_use')

    def test_a_location_under_an_archived_one_is_restored_after_its_parent(self):
        parent = self.create_location('Archived parent').json()
        child = self.create_location('Its child', self.env['stock.location'].browse(parent['id'])).json()
        self.api_as(self.keeper, 'POST', f'{LOCATIONS}/{parent["id"]}/archive')
        self.assertFalse(self.env['stock.location'].with_context(active_test=False).browse(child['id']).active)
        self.assert_refused(self.api_as(self.keeper, 'POST', f'{LOCATIONS}/{child["id"]}/restore'), 422, 'invalid_state')
        self.api_as(self.keeper, 'POST', f'{LOCATIONS}/{parent["id"]}/restore')
        self.assertTrue(self.env['stock.location'].browse(child['id']).active)

    def test_the_branch_sees_and_creates_only_its_own_locations(self):
        branch_stock = self.in_branch.warehouse.lot_stock_id
        created = self.api_as(self.in_branch.keeper, 'POST', LOCATIONS, {'name': 'Branch shelf', 'parent_id': branch_stock.id})
        self.assertEqual(created.json()['company']['id'], self.branch.id)
        listed = {item['id'] for item in self.api_as(self.in_branch.reader, 'GET', LOCATIONS).json()['items']}
        self.assertIn(branch_stock.id, listed)
        self.assertNotIn(self.stock.id, listed)
        self.assert_refused(
            self.api_as(self.in_branch.keeper, 'POST', LOCATIONS, {'name': 'x', 'parent_id': self.stock.id}), 422, 'invalid',
        )
