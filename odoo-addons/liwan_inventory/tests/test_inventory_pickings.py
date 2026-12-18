# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import tagged

from .common import LiwanInventoryCase
from .stock_support import make_receipt, on_hand, put_stock, storable_product, validate

PICKINGS = '/api/v1/inventory/pickings'


@tagged('post_install', '-at_install', 'liwan')
class TestInventoryPickings(LiwanInventoryCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.warehouse = cls.root.warehouse
        cls.stock = cls.warehouse.lot_stock_id
        cls.shelf = cls.env['stock.location'].create({'name': 'Transfer shelf', 'location_id': cls.stock.id, 'usage': 'internal'})
        cls.goods = storable_product(cls.env, 'Transfer goods')
        cls.other = storable_product(cls.env, 'Transfer other')
        cls.plain = cls.env['product.product'].create({'name': 'Transfer plain', 'type': 'consu'})

    def setUp(self):
        super().setUp()
        put_stock(self.env, self.goods, self.stock, 10)

    def draft(self, picking_type, source, destination, lines):
        """A draft transfer of ``lines`` made as the engine does, for the kinds staff do not create."""
        return self.env['stock.picking'].create({
            'picking_type_id': picking_type.id, 'location_id': source.id, 'location_dest_id': destination.id,
            'move_ids': [Command.create({'product_id': product.id, 'product_uom_qty': quantity}) for product, quantity in lines],
        })

    def transfer(self, lines=None, user=None, **values):
        body = {
            'source_location_id': self.stock.id, 'destination_location_id': self.shelf.id,
            'lines': lines or [{'product_id': self.goods.id, 'quantity': 4}], **values,
        }
        return self.api_as(user or self.keeper, 'POST', PICKINGS, body)

    def act(self, picking_id, action, body=None, user=None):
        return self.api_as(user or self.keeper, 'POST', f'{PICKINGS}/{picking_id}/{action}', body)

    def assert_refused(self, response, status, code):
        self.assertEqual((response.status_code, response.json()['code']), (status, code), response.text)

    # ---- creating and editing ----

    def test_a_keeper_saves_an_internal_transfer_as_a_draft(self):
        response = self.transfer(note='Move the bolts', scheduled_date='2030-05-01T08:30:00Z')
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body['kind'], body['state'], body['note']), ('internal', 'draft', 'Move the bolts'))
        self.assertEqual(body['scheduled_date'], '2030-05-01T08:30:00Z')
        self.assertEqual((body['source_location']['id'], body['destination_location']['id']), (self.stock.id, self.shelf.id))
        self.assertEqual(body['warehouse']['id'], self.warehouse.id)
        self.assertEqual((body['partner'], body['source'], body['backorder_of']), (None, None, None))
        self.assertRegex(body['name'], r'^INVR/INT/')
        [line] = body['lines']
        self.assertEqual((line['product']['id'], line['demand'], line['reserved'], line['done']), (self.goods.id, 4, 0, 0))
        self.assertEqual(body['actions'], {'edit': True, 'confirm': True, 'reserve': False, 'validate': False, 'cancel': True})

    def test_a_transfer_is_made_and_validated_while_the_internal_operations_are_archived(self):
        internal = self.env['stock.picking.type'].search([('code', '=', 'internal'), ('warehouse_id', '=', self.warehouse.id)])
        internal.active = False
        self.assertFalse(self.warehouse.int_type_id.active)
        picking_id = self.transfer().json()['id']
        picking = self.env['stock.picking'].browse(picking_id)
        self.assertEqual(picking.picking_type_id, self.warehouse.int_type_id)
        self.assertEqual(self.api_as(self.keeper, 'GET', f'{PICKINGS}/{picking_id}').json()['kind'], 'internal')
        self.assertEqual(self.act(picking_id, 'confirm').status_code, 200)
        response = self.act(picking_id, 'validate')
        self.assertEqual((response.status_code, response.json()['state']), (200, 'done'), response.text)
        listed = self.api_as(self.keeper, 'GET', f'{PICKINGS}?kind=internal').json()['items']
        self.assertIn(picking_id, [item['id'] for item in listed])
        self.assertEqual((on_hand(self.env, self.goods, self.stock), on_hand(self.env, self.goods, self.shelf)), (6, 4))

    def test_the_plain_internal_operation_is_chosen_when_another_internal_one_exists(self):
        quality = self.env['stock.picking.type'].create({
            'name': 'Quality control', 'code': 'internal', 'sequence_code': 'QC', 'warehouse_id': self.warehouse.id,
            'default_location_src_id': self.stock.id, 'default_location_dest_id': self.shelf.id, 'sequence': 0,
        })
        picking_id = self.transfer().json()['id']
        picking_type = self.env['stock.picking'].browse(picking_id).picking_type_id
        self.assertEqual(picking_type, self.warehouse.int_type_id)
        self.assertNotEqual(picking_type, quality)

    def test_a_reader_may_do_nothing_with_a_picking(self):
        picking_id = self.transfer().json()['id']
        body = self.api_as(self.reader, 'GET', f'{PICKINGS}/{picking_id}').json()
        self.assertEqual(set(body['actions'].values()), {False})
        self.assert_refused(self.act(picking_id, 'confirm', user=self.reader), 403, 'forbidden')

    def test_a_transfer_is_refused_for_what_it_cannot_move(self):
        cases = {
            'a product stock is not kept of': (self.transfer([{'product_id': self.plain.id, 'quantity': 1}]), 'not_storable'),
            'a service': (self.transfer([{'product_id': self.env['product.product'].create(
                {'name': 'Transfer service', 'type': 'service'}).id, 'quantity': 1}]), 'not_storable'),
            'an unknown product': (self.transfer([{'product_id': 999999999, 'quantity': 1}]), 'invalid'),
            'the same location': (self.transfer(destination_location_id=self.stock.id), 'invalid'),
            'a customer location': (self.transfer(destination_location_id=self.env.ref('stock.stock_location_customers').id), 'invalid'),
            'a location of another company': (self.transfer(destination_location_id=self.in_branch.warehouse.lot_stock_id.id), 'invalid'),
        }
        for label, (response, code) in cases.items():
            with self.subTest(label):
                self.assert_refused(response, 422, code)

    def test_a_422_names_the_field_to_blame(self):
        response = self.transfer([{'product_id': self.goods.id, 'quantity': 1}, {'product_id': self.plain.id, 'quantity': 1}])
        self.assertEqual(response.json()['field'], 'lines[1].product_id')
        for body, field in (
            ({'destination_location_id': self.shelf.id, 'lines': [{'product_id': self.goods.id, 'quantity': 1}]}, 'source_location_id'),
            ({'source_location_id': self.stock.id, 'destination_location_id': self.shelf.id, 'lines': []}, 'lines'),
            ({'source_location_id': self.stock.id, 'destination_location_id': self.shelf.id,
              'lines': [{'product_id': self.goods.id, 'quantity': 0}]}, 'lines[0].quantity'),
            ({'source_location_id': self.stock.id, 'destination_location_id': self.shelf.id,
              'lines': [{'product_id': self.goods.id, 'quantity': 1, 'price': 5}]}, 'lines[0].price'),
            ({'source_location_id': self.stock.id, 'destination_location_id': self.shelf.id,
              'lines': [{'product_id': self.goods.id, 'quantity': 1}], 'scheduled_date': 'tomorrow'}, 'scheduled_date'),
            ({'source_location_id': self.stock.id, 'destination_location_id': self.shelf.id,
              'lines': [{'product_id': self.goods.id, 'quantity': 1}], 'partner_id': 1}, 'partner_id'),
        ):
            with self.subTest(field=field):
                response = self.api_as(self.keeper, 'POST', PICKINGS, body)
                self.assert_refused(response, 422, 'invalid')
                self.assertEqual(response.json()['field'], field)

    def test_a_draft_is_edited_and_its_lines_replaced(self):
        picking_id = self.transfer().json()['id']
        response = self.api_as(self.keeper, 'PATCH', f'{PICKINGS}/{picking_id}', {
            'note': 'Changed', 'lines': [{'product_id': self.other.id, 'quantity': 2}, {'product_id': self.goods.id, 'quantity': 1}],
        })
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body['note'], 'Changed')
        self.assertEqual({(line['product']['id'], line['demand']) for line in body['lines']}, {(self.other.id, 2), (self.goods.id, 1)})
        cleared = self.api_as(self.keeper, 'PATCH', f'{PICKINGS}/{picking_id}', {'note': None}).json()
        self.assertIsNone(cleared['note'])
        self.assertEqual(len(cleared['lines']), 2)
        self.assert_refused(self.api_as(self.keeper, 'PATCH', f'{PICKINGS}/{picking_id}', {}), 422, 'invalid')

    def test_only_a_draft_internal_transfer_is_edited(self):
        picking_id = self.transfer().json()['id']
        self.act(picking_id, 'confirm')
        self.assert_refused(self.api_as(self.keeper, 'PATCH', f'{PICKINGS}/{picking_id}', {'note': 'x'}), 422, 'invalid_state')
        receipt = self.draft(self.warehouse.in_type_id, self.env.ref('stock.stock_location_suppliers'), self.stock, [(self.goods, 1)])
        self.assert_refused(self.api_as(self.keeper, 'PATCH', f'{PICKINGS}/{receipt.id}', {'note': 'x'}), 422, 'invalid_state')

    # ---- reading ----

    def test_the_list_filters_and_pages_the_pickings_of_the_company(self):
        internal = self.transfer().json()
        receipt = self.draft(self.warehouse.in_type_id, self.env.ref('stock.stock_location_suppliers'), self.stock, [(self.goods, 1)])
        listed = self.api_as(self.reader, 'GET', PICKINGS).json()
        self.assertEqual(listed['total'], len(listed['items']))
        self.assertTrue({internal['id'], receipt.id} <= {item['id'] for item in listed['items']})
        self.assertNotIn('lines', listed['items'][0])
        kinds = self.api_as(self.reader, 'GET', f'{PICKINGS}?kind=receipt').json()['items']
        self.assertEqual({item['kind'] for item in kinds}, {'receipt'})
        found = self.api_as(self.reader, 'GET', f'{PICKINGS}?q={receipt.name}').json()['items']
        self.assertEqual([item['id'] for item in found], [receipt.id])
        drafts = self.api_as(self.reader, 'GET', f'{PICKINGS}?state=draft&warehouse_id={self.warehouse.id}').json()['items']
        self.assertTrue({item['state'] for item in drafts} == {'draft'})
        self.assertEqual(self.api_as(self.reader, 'GET', f'{PICKINGS}?limit=1').json()['items'][0]['id'], listed['items'][0]['id'])
        self.assert_refused(self.api_as(self.reader, 'GET', f'{PICKINGS}?kind=gift'), 422, 'invalid')
        self.assert_refused(self.api_as(self.reader, 'GET', f'{PICKINGS}?state=cancel'), 422, 'invalid')

    def test_a_picking_of_another_company_is_not_found(self):
        picking_id = self.transfer().json()['id']
        for method, path in (('GET', ''), ('POST', '/confirm'), ('POST', '/cancel'), ('POST', '/validate'), ('PATCH', '')):
            with self.subTest(method=method, path=path):
                response = self.api_as(self.in_branch.manager, method, f'{PICKINGS}/{picking_id}{path}', {'note': 'x'} if method == 'PATCH' else None)
                self.assertEqual((response.status_code, response.json()['code']), (404, 'not_found'))
        self.assertEqual(self.api_as(self.in_branch.reader, 'GET', PICKINGS).json()['items'], [])

    def test_a_receipt_and_a_delivery_are_read_with_their_partner_and_default_source(self):
        partner = self.env['res.partner'].create({'name': 'Transfer supplier'})
        receipt = self.draft(self.warehouse.in_type_id, self.env.ref('stock.stock_location_suppliers'), self.stock, [(self.goods, 3)])
        receipt.partner_id = partner
        body = self.api_as(self.reader, 'GET', f'{PICKINGS}/{receipt.id}').json()
        self.assertEqual((body['kind'], body['partner']['id'], body['source']), ('receipt', partner.id, None))
        self.assertEqual(body['source_location']['name'], 'Vendors')
        delivery = self.draft(self.warehouse.out_type_id, self.stock, self.env.ref('stock.stock_location_customers'), [(self.goods, 1)])
        self.assertEqual(self.api_as(self.reader, 'GET', f'{PICKINGS}/{delivery.id}').json()['kind'], 'delivery')

    def test_the_source_hook_names_the_document_a_bridge_gives_it(self):
        service = self.env['liwan.inventory.picking.service']
        picking = self.draft(self.warehouse.in_type_id, self.env.ref('stock.stock_location_suppliers'), self.stock, [(self.goods, 1)])
        self.assertIsNone(service._liwan_picking_source(picking))

    # ---- moving through the states ----

    def test_confirm_reserves_what_is_there_and_cancel_ends_the_transfer(self):
        picking_id = self.transfer().json()['id']
        confirmed = self.act(picking_id, 'confirm').json()
        self.assertEqual(confirmed['state'], 'assigned')
        self.assertEqual(confirmed['lines'][0]['reserved'], 4)
        self.assertEqual(confirmed['actions'], {'edit': False, 'confirm': False, 'reserve': False, 'validate': True, 'cancel': True})
        self.assert_refused(self.act(picking_id, 'confirm'), 422, 'invalid_state')
        cancelled = self.act(picking_id, 'cancel').json()
        self.assertEqual(cancelled['state'], 'cancelled')
        self.assertEqual(set(cancelled['actions'].values()), {False})
        self.assertEqual(cancelled['lines'][0]['reserved'], 0)
        self.assert_refused(self.act(picking_id, 'cancel'), 422, 'invalid_state')
        self.assert_refused(self.act(picking_id, 'validate'), 422, 'invalid_state')

    def test_a_transfer_waiting_for_stock_is_reserved_when_it_arrives(self):
        picking_id = self.transfer([{'product_id': self.other.id, 'quantity': 3}]).json()['id']
        waiting = self.act(picking_id, 'confirm').json()
        self.assertEqual((waiting['state'], waiting['actions']['reserve']), ('confirmed', True))
        put_stock(self.env, self.other, self.stock, 3)
        ready = self.act(picking_id, 'reserve').json()
        self.assertEqual((ready['state'], ready['lines'][0]['reserved']), ('assigned', 3))
        self.assertFalse(ready['actions']['reserve'])
        self.assert_refused(self.act(picking_id, 'reserve'), 422, 'invalid_state')

    def test_a_transfer_is_validated_whole_and_the_stock_moves(self):
        picking_id = self.transfer().json()['id']
        self.act(picking_id, 'confirm')
        response = self.act(picking_id, 'validate')
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body['state'], 'done')
        self.assertEqual((body['lines'][0]['done'], body['lines'][0]['reserved']), (4, 0))
        self.assertEqual(set(body['actions'].values()), {False})
        self.assertEqual((on_hand(self.env, self.goods, self.stock), on_hand(self.env, self.goods, self.shelf)), (6, 4))
        self.assertEqual(self.env['stock.picking'].search_count([('backorder_id', '=', picking_id)]), 0)

    def test_a_partial_validation_leaves_a_backorder_for_the_rest(self):
        picking_id = self.transfer([{'product_id': self.goods.id, 'quantity': 6}]).json()['id']
        line_id = self.act(picking_id, 'confirm').json()['lines'][0]['id']
        response = self.act(picking_id, 'validate', {'lines': [{'line_id': line_id, 'quantity': 2}]})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body['state'], body['lines'][0]['done'], body['lines'][0]['demand']), ('done', 2, 2))
        self.assertEqual((on_hand(self.env, self.goods, self.stock), on_hand(self.env, self.goods, self.shelf)), (8, 2))
        [backorder] = self.env['stock.picking'].search([('backorder_id', '=', picking_id)])
        detail = self.api_as(self.reader, 'GET', f'{PICKINGS}/{backorder.id}').json()
        self.assertEqual(detail['backorder_of'], {'id': picking_id, 'name': body['name']})
        self.assertEqual((detail['state'], detail['lines'][0]['demand'], detail['lines'][0]['reserved']), ('assigned', 4, 4))
        finished = self.act(backorder.id, 'validate').json()
        self.assertEqual(finished['state'], 'done')
        self.assertEqual(on_hand(self.env, self.goods, self.shelf), 6)

    def test_a_line_left_out_of_the_validation_is_done_for_nothing(self):
        picking_id = self.transfer([
            {'product_id': self.goods.id, 'quantity': 2}, {'product_id': self.other.id, 'quantity': 1},
        ]).json()['id']
        put_stock(self.env, self.other, self.stock, 1)
        lines = self.act(picking_id, 'confirm').json()['lines']
        goods_line = next(line for line in lines if line['product']['id'] == self.goods.id)
        self.act(picking_id, 'validate', {'lines': [{'line_id': goods_line['id'], 'quantity': 2}]})
        self.assertEqual((on_hand(self.env, self.goods, self.shelf), on_hand(self.env, self.other, self.shelf)), (2, 0))
        [backorder] = self.env['stock.picking'].search([('backorder_id', '=', picking_id)])
        self.assertEqual(backorder.move_ids.product_id, self.other)

    def test_a_validation_names_the_line_at_fault(self):
        picking_id = self.transfer().json()['id']
        line_id = self.act(picking_id, 'confirm').json()['lines'][0]['id']
        for body, field in (
            ({'lines': [{'line_id': line_id, 'quantity': 5}]}, 'lines[0].quantity'),
            ({'lines': [{'line_id': 999999999, 'quantity': 1}]}, 'lines[0].line_id'),
            ({'lines': [{'line_id': line_id, 'quantity': 1}, {'line_id': line_id, 'quantity': 1}]}, 'lines[1].line_id'),
            ({'lines': [{'line_id': line_id, 'quantity': -1}]}, 'lines[0].quantity'),
            ({'lines': [{'line_id': line_id}]}, 'lines[0].quantity'),
            ({'lines': []}, 'lines'),
            ({'colour': 'red'}, 'colour'),
        ):
            with self.subTest(field=field):
                response = self.act(picking_id, 'validate', body)
                self.assert_refused(response, 422, 'invalid')
                self.assertEqual(response.json()['field'], field)
        self.assertEqual(self.env['stock.picking'].browse(picking_id).state, 'assigned')

    def test_nothing_done_is_refused_and_the_transfer_stays_open(self):
        picking_id = self.transfer().json()['id']
        line_id = self.act(picking_id, 'confirm').json()['lines'][0]['id']
        self.assert_refused(self.act(picking_id, 'validate', {'lines': [{'line_id': line_id, 'quantity': 0}]}), 422, 'invalid')
        self.assertEqual(self.env['stock.picking'].browse(picking_id).state, 'assigned')

    def test_a_receipt_of_the_engine_is_confirmed_and_validated_here(self):
        receipt = self.draft(self.warehouse.in_type_id, self.env.ref('stock.stock_location_suppliers'), self.stock, [(self.other, 5)])
        confirmed = self.act(receipt.id, 'confirm').json()
        self.assertEqual((confirmed['kind'], confirmed['state']), ('receipt', 'assigned'))
        done = self.act(receipt.id, 'validate').json()
        self.assertEqual((done['state'], done['lines'][0]['done']), ('done', 5))
        self.assertEqual(on_hand(self.env, self.other, self.stock), 5)

    def test_a_delivery_beyond_the_stock_is_refused_and_writes_nothing(self):
        delivery = self.draft(self.warehouse.out_type_id, self.stock, self.env.ref('stock.stock_location_customers'), [(self.goods, 25)])
        line_id = self.act(delivery.id, 'confirm').json()['lines'][0]['id']
        response = self.act(delivery.id, 'validate', {'lines': [{'line_id': line_id, 'quantity': 25}]})
        self.assert_refused(response, 422, 'negative_stock')
        self.assertEqual(on_hand(self.env, self.goods, self.stock), 10)
        self.assertEqual(delivery.state, 'assigned')

    def test_a_validation_never_writes_a_done_move_line(self):
        picking_id = self.transfer().json()['id']
        self.act(picking_id, 'confirm')
        self.act(picking_id, 'validate')
        lines = self.env['stock.move.line'].search([('picking_id', '=', picking_id)])
        self.assertEqual(set(lines.mapped('state')), {'done'})
        self.assertEqual(sum(lines.mapped('quantity')), 4)

    def test_a_validated_receipt_of_a_finished_picking_cannot_be_validated_again(self):
        receipt = validate(make_receipt(self.env, self.warehouse, [(self.goods, 1)]))
        self.assert_refused(self.act(receipt.id, 'validate'), 422, 'invalid_state')
        self.assert_refused(self.act(receipt.id, 'cancel'), 422, 'invalid_state')
