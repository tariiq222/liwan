# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Confirm and cancel: the state table, the approval gate with its stamp hook, and the races (lock and revision)."""
from odoo.exceptions import LockError
from odoo.tests import tagged

from .order_common import ORDERS, LiwanPurchaseOrderCase


@tagged('post_install', '-at_install', 'liwan')
class TestPurchaseTransitions(LiwanPurchaseOrderCase):

    def test_a_draft_is_confirmed_into_a_purchase_order_with_a_receipt_for_its_goods(self):
        order = self.create_order(body=self.body(self.line(self.goods, 10.0), self.line(self.service, 1.0)))
        confirmed = self.act(order, 'confirm')
        self.assertEqual((confirmed['state'], confirmed['revision']), ('confirmed', order['revision'] + 1))
        self.assertEqual(self.record(confirmed).state, 'purchase')
        self.assertEqual((confirmed['receipt_status'], len(confirmed['receipts'])), ('pending', 1))
        self.assertEqual(confirmed['receipts'][0]['state'], 'expected')
        self.assertIsNone(confirmed['receipts'][0]['received_at'])
        self.assertTrue(confirmed['actions']['cancel'])
        self.assertFalse(confirmed['actions']['confirm'])

    def test_an_order_of_services_only_has_no_receipt(self):
        confirmed = self.confirmed_order(self.body(self.line(self.service, 3.0)))
        self.assertEqual((confirmed['receipt_status'], confirmed['receipts']), ('none', []))

    def test_an_order_without_a_line_cannot_be_confirmed(self):
        order = self.create_order(body={'vendor_id': self.vendor.id})
        response = self.api_as(self.buyer, 'POST', f"{ORDERS}/{order['id']}/confirm", {'revision': order['revision']})
        self.assert_refused(response, 422, 'invalid', 'lines')

    def test_confirming_twice_or_a_cancelled_order_is_an_invalid_state(self):
        order = self.create_order()
        confirmed = self.act(order, 'confirm')
        self.assert_refused(self.api_as(self.buyer, 'POST', f"{ORDERS}/{order['id']}/confirm", {'revision': confirmed['revision']}), 422, 'invalid_state')
        other = self.create_order()
        cancelled = self.act(other, 'cancel')
        self.assert_refused(self.api_as(self.buyer, 'POST', f"{ORDERS}/{other['id']}/confirm", {'revision': cancelled['revision']}), 422, 'invalid_state')

    def test_an_action_body_takes_the_revision_and_nothing_else(self):
        order = self.create_order()
        for action in ('confirm', 'cancel'):
            with self.subTest(action=action):
                path = f"{ORDERS}/{order['id']}/{action}"
                self.assert_refused(self.api_as(self.buyer, 'POST', path, {}), 422, 'invalid', 'revision')
                self.assert_refused(self.api_as(self.buyer, 'POST', path, {'revision': 0}), 422, 'invalid', 'revision')
                self.assert_refused(self.api_as(self.buyer, 'POST', path, {'revision': 1, 'force': True}), 422, 'invalid', 'force')

    def test_only_a_buyer_confirms_and_cancels(self):
        order = self.create_order()
        for user in (self.reader, self.receiver, self.approver):
            for action in ('confirm', 'cancel'):
                with self.subTest(user=user.login, action=action):
                    response = self.api_as(user, 'POST', f"{ORDERS}/{order['id']}/{action}", {'revision': order['revision']})
                    self.assert_refused(response, 403, 'forbidden')

    def test_a_draft_is_cancelled_and_stays_cancelled(self):
        cancelled = self.act(self.create_order(), 'cancel')
        self.assertEqual((cancelled['state'], self.record(cancelled).state), ('cancelled', 'cancel'))
        self.assertFalse(any(cancelled['actions'].values()))

    def test_cancelling_a_confirmed_order_cancels_its_waiting_receipt(self):
        confirmed = self.confirmed_order()
        picking = self.record(confirmed).picking_ids
        cancelled = self.act(confirmed, 'cancel')
        self.assertEqual(cancelled['state'], 'cancelled')
        self.assertEqual(picking.state, 'cancel')
        self.assertEqual((cancelled['receipt_status'], cancelled['receipts'][0]['state']), ('none', 'cancelled'))

    def test_an_order_with_something_received_cannot_be_cancelled(self):
        confirmed = self.confirmed_order()
        received = self.receive(confirmed, {confirmed['lines'][0]['id']: 4.0})
        self.assertFalse(received['actions']['cancel'])
        response = self.api_as(self.buyer, 'POST', f"{ORDERS}/{received['id']}/cancel", {'revision': received['revision']})
        self.assert_refused(response, 422, 'already_received')
        self.assertEqual(self.record(received).state, 'purchase')

    def test_an_order_with_a_posted_bill_cannot_be_cancelled(self):
        confirmed = self.confirmed_order()
        self.patch(type(self.record(confirmed)), '_liwan_has_bills', lambda order: True)
        response = self.api_as(self.buyer, 'POST', f"{ORDERS}/{confirmed['id']}/cancel", {'revision': confirmed['revision']})
        self.assert_refused(response, 422, 'has_bills')
        self.assertFalse(self.get_order(confirmed)['actions']['cancel'])

    def test_a_stale_revision_is_a_conflict_on_every_action(self):
        order = self.create_order()
        self.api_as(self.buyer, 'PATCH', f"{ORDERS}/{order['id']}", {'revision': 1, 'note': 'moved on'})
        for action in ('confirm', 'cancel'):
            with self.subTest(action=action):
                self.assert_refused(self.api_as(self.buyer, 'POST', f"{ORDERS}/{order['id']}/{action}", {'revision': 1}), 409, 'conflict')
        self.assertEqual(self.record(order).state, 'draft')

    def test_a_busy_order_is_a_conflict_to_retry(self):
        order = self.create_order()
        # Another transaction holds the row: stock's lock reports it with a LockError.
        self.patch(type(self.record(order)), 'lock_for_update', lambda records, **_: (_ for _ in ()).throw(LockError('held')))
        for action in ('confirm', 'cancel'):
            with self.subTest(action=action):
                self.assert_refused(self.api_as(self.buyer, 'POST', f"{ORDERS}/{order['id']}/{action}", {'revision': order['revision']}), 409, 'conflict')
        self.assert_refused(self.api_as(self.buyer, 'PATCH', f"{ORDERS}/{order['id']}", {'revision': order['revision'], 'note': 'x'}), 409, 'conflict')

    def test_two_decisions_on_one_revision_let_only_the_first_through(self):
        order = self.create_order()
        self.act(order, 'confirm')
        self.assert_refused(self.api_as(self.buyer, 'POST', f"{ORDERS}/{order['id']}/cancel", {'revision': order['revision']}), 409, 'conflict')
        self.assertEqual(self.record(order).state, 'purchase')

    # ---- the approval gate (the stamp itself belongs to the approval process) ----

    def test_with_approval_off_every_order_is_confirmed_by_its_buyer(self):
        self.set_approval('off')
        order = self.create_order()
        self.assertFalse(order['approval']['required'])
        self.assertTrue(order['actions']['confirm'])
        self.assertEqual(self.act(order, 'confirm')['state'], 'confirmed')

    def test_with_approval_always_an_unstamped_order_is_refused_even_at_zero(self):
        self.set_approval('always')
        order = self.create_order(body=self.body(self.line(self.goods, 1.0, unit_price=0.0)))
        self.assertTrue(order['approval']['required'])
        self.assertFalse(order['actions']['confirm'])
        response = self.api_as(self.buyer, 'POST', f"{ORDERS}/{order['id']}/confirm", {'revision': order['revision']})
        self.assert_refused(response, 422, 'approval_required')
        self.assertEqual(self.record(order).state, 'draft')

    def test_above_the_threshold_only_the_orders_over_it_need_approval_and_equal_is_below(self):
        self.set_approval('above_threshold', 100.0)
        below = self.create_order(body=self.body(self.line(self.goods, 1.0, unit_price=99.0)))
        equal = self.create_order(body=self.body(self.line(self.goods, 1.0, unit_price=100.0)))
        above = self.create_order(body=self.body(self.line(self.goods, 1.0, unit_price=100.01)))
        self.assertEqual([order['approval']['required'] for order in (below, equal, above)], [False, False, True])
        self.assertEqual(self.act(equal, 'confirm')['state'], 'confirmed')
        response = self.api_as(self.buyer, 'POST', f"{ORDERS}/{above['id']}/confirm", {'revision': above['revision']})
        self.assert_refused(response, 422, 'approval_required')

    def test_a_foreign_total_is_compared_in_the_root_currency_and_fails_closed_without_a_rate(self):
        self.set_approval('above_threshold', 100.0)
        foreign = self.env['res.currency'].search([('id', '!=', self.company.currency_id.id), ('active', 'in', (True, False))], limit=1)
        foreign.active = True
        self.env['res.currency.rate'].search([('currency_id', '=', foreign.id)]).unlink()
        order = self.create_order(body=self.body(self.line(self.goods, 1.0, unit_price=1.0), currency_id=foreign.id))
        self.assertTrue(order['approval']['required'], 'no rate on record: no amount to compare')
        self.env['res.currency.rate'].create({'currency_id': foreign.id, 'name': '2020-01-01', 'rate': 1.0, 'company_id': self.company.root_id.id})
        self.assertFalse(self.get_order(order)['approval']['required'])
