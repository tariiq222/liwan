# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The order routes: shape, create and edit of a draft, the refusals, and who reads and writes (no elevation)."""
from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .order_common import (
    ACTION_KEYS,
    LINE_KEYS,
    LIST_KEYS,
    ORDER_KEYS,
    ORDERS,
    LiwanPurchaseOrderCase,
)


@tagged('post_install', '-at_install', 'liwan')
class TestPurchaseOrders(LiwanPurchaseOrderCase):

    def test_an_order_is_created_with_the_wire_shape_of_the_contract(self):
        order = self.create_order(body=self.body(self.line(self.goods, 10.0), self.line(self.service, 2.0, unit_price=25.0),
                                                 vendor_reference='V-1', note='Deliver early'))
        self.assertEqual(set(order), ORDER_KEYS)
        self.assertEqual(set(order['actions']), ACTION_KEYS)
        self.assertEqual((order['state'], order['revision'], order['vendor_reference'], order['note']), ('draft', 1, 'V-1', 'Deliver early'))
        self.assertEqual(order['vendor'], {'id': self.vendor.id, 'name': self.vendor.name})
        self.assertEqual(order['currency']['id'], self.company.currency_id.id)
        self.assertEqual((order['receipt_status'], order['billing_status'], order['receipts']), ('none', 'none', []))
        self.assertEqual(order['approval'], {'required': False, 'state': None, 'request_id': None, 'last_decision': None})
        first, second = order['lines']
        self.assertEqual(set(first), LINE_KEYS)
        self.assertEqual(first['product'], {'id': self.goods.id, 'name': self.goods.name})
        self.assertEqual((first['quantity'], first['unit_price'], first['subtotal']), (10.0, 5.0, 50.0))
        self.assertEqual((second['unit_price'], second['subtotal']), (25.0, 50.0))
        self.assertEqual((first['received_quantity'], first['billed_quantity']), (0.0, 0.0))
        self.assertEqual((order['amount_untaxed'], order['amount_total']), (100.0, 100.0))

    def test_the_list_and_the_detail_answer_the_contract_shapes(self):
        created = self.create_order()
        listed = self.api_as(self.reader, 'GET', ORDERS).json()
        self.assertEqual(listed['total'], len(listed['items']))
        self.assertEqual(set(listed['items'][0]), LIST_KEYS)
        self.assertEqual(self.get_order(created, self.reader)['id'], created['id'])

    def test_the_list_filters_by_search_state_and_vendor_and_pages(self):
        first = self.create_order(body=self.body(vendor_reference='FIND-ME'))
        second = self.create_order()
        self.act(second, 'confirm')
        found = self.api_as(self.reader, 'GET', f'{ORDERS}?q=FIND-ME').json()
        self.assertEqual([item['id'] for item in found['items']], [first['id']])
        confirmed = self.api_as(self.reader, 'GET', f'{ORDERS}?state=confirmed').json()
        self.assertEqual([item['id'] for item in confirmed['items']], [second['id']])
        both = self.api_as(self.reader, 'GET', f'{ORDERS}?state=draft,confirmed&vendor_id={self.vendor.id}').json()
        self.assertEqual({item['id'] for item in both['items']}, {first['id'], second['id']})
        self.assertEqual(self.api_as(self.reader, 'GET', f'{ORDERS}?limit=1').json()['total'], 2)
        self.assertEqual(len(self.api_as(self.reader, 'GET', f'{ORDERS}?limit=1').json()['items']), 1)
        self.assert_refused(self.api_as(self.reader, 'GET', f'{ORDERS}?state=nope'), 422, 'invalid', 'state')
        pending = self.api_as(self.reader, 'GET', f'{ORDERS}?receipt_status=pending').json()
        self.assertEqual([item['id'] for item in pending['items']], [second['id']])
        none = self.api_as(self.reader, 'GET', f'{ORDERS}?receipt_status=none').json()
        self.assertEqual([item['id'] for item in none['items']], [first['id']])
        self.assertEqual(self.api_as(self.reader, 'GET', f'{ORDERS}?billing_status=none').json()['total'], 2)
        self.assertEqual(self.api_as(self.reader, 'GET', f'{ORDERS}?billing_status=billed').json()['total'], 0)
        self.assert_refused(self.api_as(self.reader, 'GET', f'{ORDERS}?receipt_status=x'), 422, 'invalid', 'receipt_status')
        self.assert_refused(self.api_as(self.reader, 'GET', f'{ORDERS}?billing_status=x'), 422, 'invalid', 'billing_status')

    def test_an_omitted_price_is_the_default_of_the_product_and_a_given_one_survives_a_quantity_change(self):
        order = self.create_order(body=self.body(self.line(self.goods, 4.0), self.line(self.goods_two, 1.0, unit_price=99.0)))
        self.assertEqual([line['unit_price'] for line in order['lines']], [5.0, 99.0])
        ids = [line['id'] for line in order['lines']]
        patched = self.api_as(self.buyer, 'PATCH', f"{ORDERS}/{order['id']}", {
            'revision': order['revision'],
            'lines': [{'id': ids[0], 'product_id': self.goods.id, 'quantity': 6.0},
                      {'id': ids[1], 'product_id': self.goods_two.id, 'quantity': 3.0}],
        })
        self.assertEqual(patched.status_code, 200, patched.text)
        lines = patched.json()['lines']
        self.assertEqual([(line['id'], line['quantity'], line['unit_price']) for line in lines], [(ids[0], 6.0, 5.0), (ids[1], 3.0, 99.0)])

    def test_a_patch_changes_the_header_and_replaces_the_lines(self):
        other = self.env['liwan.customers.service']._liwan_create({'name': 'Other vendor'})
        order = self.create_order(body=self.body(self.line(self.goods, 1.0), self.line(self.goods_two, 2.0)))
        keep = order['lines'][0]['id']
        response = self.api_as(self.buyer, 'PATCH', f"{ORDERS}/{order['id']}", {
            'revision': order['revision'], 'vendor_id': other.id, 'vendor_reference': 'R2', 'note': 'New note',
            'expected_date': '2031-05-04',
            'lines': [{'id': keep, 'product_id': self.goods.id, 'quantity': 5.0, 'description': 'Custom text'},
                      {'product_id': self.service.id, 'quantity': 1.0, 'unit_price': 8.0}],
        })
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body['vendor']['id'], body['vendor_reference'], body['note'], body['expected_date']), (other.id, 'R2', 'New note', '2031-05-04'))
        self.assertEqual(body['revision'], order['revision'] + 1)
        self.assertEqual(body['lines'][0]['description'], 'Custom text')
        self.assertEqual(len(body['lines']), 2)
        self.assertEqual(body['lines'][0]['id'], keep)
        self.assertEqual(body['amount_untaxed'], 25.0 + 8.0)

    def test_an_expected_date_can_be_cleared_with_null(self):
        order = self.create_order(body=self.body(expected_date='2031-01-02'))
        self.assertEqual(order['expected_date'], '2031-01-02')
        patched = self.api_as(self.buyer, 'PATCH', f"{ORDERS}/{order['id']}", {'revision': 1, 'expected_date': None}).json()
        self.assertIsNone(patched['expected_date'])

    def test_a_stale_revision_is_a_conflict_and_changes_nothing(self):
        order = self.create_order()
        first = self.api_as(self.buyer, 'PATCH', f"{ORDERS}/{order['id']}", {'revision': 1, 'note': 'one'})
        self.assertEqual(first.status_code, 200, first.text)
        stale = self.api_as(self.buyer, 'PATCH', f"{ORDERS}/{order['id']}", {'revision': 1, 'note': 'two'})
        self.assert_refused(stale, 409, 'conflict')
        self.assertEqual(self.get_order(order)['note'], 'one')

    def test_a_confirmed_order_cannot_be_edited(self):
        order = self.confirmed_order()
        response = self.api_as(self.buyer, 'PATCH', f"{ORDERS}/{order['id']}", {'revision': order['revision'], 'note': 'late'})
        self.assert_refused(response, 422, 'invalid_state')

    def test_the_vendor_must_be_an_active_party_of_the_company(self):
        archived = self.env['liwan.customers.service']._liwan_create({'name': 'Archived vendor'})
        archived.active = False
        for vendor_id in (archived.id, 999999999):
            with self.subTest(vendor=vendor_id):
                response = self.api_as(self.buyer, 'POST', ORDERS, {**self.body(), 'vendor_id': vendor_id})
                self.assert_refused(response, 422, 'vendor_unavailable', 'vendor_id')
        foreign = self.env['res.company'].create({'name': 'Foreign company'})
        partner = self.env['res.partner'].create({'name': 'Foreign vendor', 'liwan_party': True, 'company_id': foreign.id})
        response = self.api_as(self.buyer, 'POST', ORDERS, {**self.body(), 'vendor_id': partner.id})
        self.assert_refused(response, 422, 'vendor_unavailable', 'vendor_id')

    def test_a_product_must_be_purchasable_and_a_plain_variant(self):
        hidden = self.product('Not for purchase', 'consu', purchase_ok=False)
        cases = {
            'purchase_ok off': (hidden.id, 'product_not_purchasable'),
            'combo': (self.combo_product().id, 'product_not_purchasable'),
            'missing': (999999999, 'invalid'),
        }
        for label, (product_id, code) in cases.items():
            with self.subTest(case=label):
                response = self.api_as(self.buyer, 'POST', ORDERS, self.body({'product_id': product_id, 'quantity': 1.0}))
                self.assert_refused(response, 422, code, 'lines.0.product_id')

    def test_a_line_takes_only_a_product_a_positive_quantity_and_a_price_without_tax_or_discount(self):
        bad_lines = {
            'quantity zero': ({'product_id': self.goods.id, 'quantity': 0}, 'lines.0.quantity'),
            'quantity negative': ({'product_id': self.goods.id, 'quantity': -1}, 'lines.0.quantity'),
            'quantity too large': ({'product_id': self.goods.id, 'quantity': 10_000_000}, 'lines.0.quantity'),
            'price negative': ({'product_id': self.goods.id, 'quantity': 1, 'unit_price': -1}, 'lines.0.unit_price'),
            'a discount': ({'product_id': self.goods.id, 'quantity': 1, 'discount_percent': 5}, 'lines.0.discount_percent'),
            'a tax': ({'product_id': self.goods.id, 'quantity': 1, 'tax_ids': [1]}, 'lines.0.tax_ids'),
            'a section': ({'kind': 'section', 'name': 'Part'}, 'lines.0.kind'),
            'no product': ({'quantity': 1}, 'lines.0.product_id'),
        }
        for label, (line, field) in bad_lines.items():
            with self.subTest(case=label):
                self.assert_refused(self.api_as(self.buyer, 'POST', ORDERS, self.body(line)), 422, 'invalid', field)

    def test_the_body_takes_only_the_contract_keys(self):
        for key in ('state', 'amount_total', 'liwan_revision', 'tax_ids'):
            with self.subTest(key=key):
                self.assert_refused(self.api_as(self.buyer, 'POST', ORDERS, {**self.body(), key: 1}), 422, 'invalid', key)
        self.assert_refused(self.api_as(self.buyer, 'POST', ORDERS, {'lines': []}), 422, 'invalid', 'vendor_id')
        order = self.create_order()
        self.assert_refused(self.api_as(self.buyer, 'PATCH', f"{ORDERS}/{order['id']}", {'note': 'x'}), 422, 'invalid', 'revision')
        self.assert_refused(self.api_as(self.buyer, 'PATCH', f"{ORDERS}/{order['id']}", {'revision': 1}), 422, 'invalid')

    def test_a_line_of_another_order_or_a_product_change_is_refused(self):
        other = self.create_order()
        order = self.create_order()
        foreign_id = other['lines'][0]['id']
        response = self.api_as(self.buyer, 'PATCH', f"{ORDERS}/{order['id']}", {
            'revision': 1, 'lines': [{'id': foreign_id, 'product_id': self.goods.id, 'quantity': 1.0}],
        })
        self.assert_refused(response, 422, 'invalid', 'lines.0.id')
        own_id = order['lines'][0]['id']
        response = self.api_as(self.buyer, 'PATCH', f"{ORDERS}/{order['id']}", {
            'revision': 1, 'lines': [{'id': own_id, 'product_id': self.goods_two.id, 'quantity': 1.0}],
        })
        self.assert_refused(response, 422, 'invalid', 'lines.0.product_id')

    def test_the_actions_follow_the_capabilities_of_the_caller(self):
        order = self.create_order()
        buyer = self.get_order(order, self.buyer)['actions']
        self.assertEqual({key for key, value in buyer.items() if value}, {'edit', 'confirm', 'cancel'})
        for user in (self.reader, self.receiver, self.approver):
            with self.subTest(user=user.login):
                self.assertFalse(any(self.get_order(order, user)['actions'].values()))
        confirmed = self.act(order, 'confirm')
        self.assertEqual({key for key, value in confirmed['actions'].items() if value}, {'cancel'})
        self.assertEqual({key for key, value in self.get_order(confirmed, self.receiver)['actions'].items() if value}, {'receive'})

    def test_every_route_needs_its_capability(self):
        order = self.create_order()
        for user in (self.reader, self.receiver, self.approver):
            with self.subTest(user=user.login):
                self.assert_refused(self.api_as(user, 'POST', ORDERS, self.body()), 403, 'forbidden')
                self.assert_refused(self.api_as(user, 'PATCH', f"{ORDERS}/{order['id']}", {'revision': 1, 'note': 'x'}), 403, 'forbidden')
        self.assert_refused(self.api_as(self.outsider, 'GET', ORDERS), 403, 'forbidden')
        self.assert_refused(self.api_as(self.outsider, 'GET', f"{ORDERS}/{order['id']}"), 403, 'forbidden')

    def test_an_order_of_another_company_is_not_found(self):
        branch_order = self.create_order(user=self.branch_buyer)
        self.assert_refused(self.api_as(self.buyer, 'GET', f"{ORDERS}/{branch_order['id']}"), 404, 'not_found')
        ids = {item['id'] for item in self.api_as(self.buyer, 'GET', ORDERS).json()['items']}
        self.assertNotIn(branch_order['id'], ids)
        self.assert_refused(self.api_as(self.buyer, 'PATCH', f"{ORDERS}/{branch_order['id']}", {'revision': 1, 'note': 'x'}), 404, 'not_found')

    def test_a_branch_session_creates_and_edits_lines_without_elevation(self):
        # The sudo proof: a branch session cannot read the root company's taxes, so any write of ``tax_ids`` would need
        # an elevation. The service never writes them.
        tax = self.env['account.tax'].create({'name': 'Root purchase VAT', 'amount': 15.0, 'type_tax_use': 'purchase', 'company_id': self.company.id})
        taxed = self.product('Taxed goods', 'consu', cost=10.0, supplier_taxes_id=[Command.set(tax.ids)])
        order = self.create_order(user=self.branch_buyer, body=self.body(self.line(taxed, 2.0)))
        self.assertEqual(order['amount_total'], order['amount_untaxed'])
        patched = self.api_as(self.branch_buyer, 'PATCH', f"{ORDERS}/{order['id']}", {
            'revision': order['revision'],
            'lines': [{'id': order['lines'][0]['id'], 'product_id': taxed.id, 'quantity': 3.0}, self.line(self.goods, 1.0)],
        })
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(len(patched.json()['lines']), 2)

    def test_the_revision_and_the_approval_request_are_not_writable_outside_the_services(self):
        order = self.purchase_order()
        as_manager = order.with_user(self.manager).with_company(self.company)
        for vals in ({'liwan_revision': 9}, {'liwan_approval_request_id': False}):
            with self.subTest(vals=vals), self.assertRaises(AccessError):
                as_manager.write(vals)
        as_manager._liwan_protected_write({'liwan_revision': 2})
        self.assertEqual(order.liwan_revision, 2)
