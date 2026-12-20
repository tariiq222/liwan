# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""One-step receiving: goods through the stock engine, services by quantity, in one transaction, with no elevation."""
from odoo.exceptions import LockError
from odoo.tests import tagged

from .order_common import ORDERS, LiwanPurchaseOrderCase


@tagged('post_install', '-at_install', 'liwan')
class TestPurchaseReceipts(LiwanPurchaseOrderCase):

    def line_of(self, order, product):
        return next(line for line in order['lines'] if line['product']['id'] == product.id)

    def test_a_goods_line_received_in_full_completes_the_receipt(self):
        confirmed = self.confirmed_order()
        line = confirmed['lines'][0]
        received = self.receive(confirmed, {line['id']: 10.0})
        self.assertEqual(received['lines'][0]['received_quantity'], 10.0)
        self.assertEqual((received['receipt_status'], received['revision']), ('full', confirmed['revision'] + 1))
        self.assertEqual([receipt['state'] for receipt in received['receipts']], ['received'])
        self.assertIsNotNone(received['receipts'][0]['received_at'])
        self.assertFalse(received['actions']['receive'])
        self.assertEqual(received['state'], 'confirmed')

    def test_a_part_leaves_a_backorder_and_two_parts_then_the_rest_complete_it(self):
        confirmed = self.confirmed_order()
        line_id = confirmed['lines'][0]['id']
        first = self.receive(confirmed, {line_id: 4.0})
        self.assertEqual((first['lines'][0]['received_quantity'], first['receipt_status']), (4.0, 'partial'))
        self.assertEqual(sorted(receipt['state'] for receipt in first['receipts']), ['expected', 'received'])
        self.assertTrue(first['actions']['receive'])
        second = self.receive(first, {line_id: 3.0})
        self.assertEqual((second['lines'][0]['received_quantity'], second['receipt_status']), (7.0, 'partial'))
        third = self.receive(second, {line_id: 3.0})
        self.assertEqual((third['lines'][0]['received_quantity'], third['receipt_status']), (10.0, 'full'))
        self.assertEqual(len(third['receipts']), 3)
        self.assertTrue(all(receipt['state'] == 'received' for receipt in third['receipts']))

    def test_more_than_is_left_to_receive_is_refused_and_nothing_moves(self):
        confirmed = self.confirmed_order()
        line_id = confirmed['lines'][0]['id']
        first = self.receive(confirmed, {line_id: 6.0})
        response = self.api_as(self.receiver, 'POST', f"{ORDERS}/{first['id']}/receive", {
            'revision': first['revision'], 'lines': [{'line_id': line_id, 'quantity': 4.5}],
        })
        self.assert_refused(response, 422, 'over_receipt', 'lines.0.quantity')
        self.assertEqual(response.json()['details'], {'max_quantity': 4.0})
        after = self.get_order(first, self.receiver)
        self.assertEqual((after['revision'], after['lines'][0]['received_quantity']), (first['revision'], 6.0))

    def test_a_service_line_is_received_by_quantity_without_a_receipt(self):
        confirmed = self.confirmed_order(self.body(self.line(self.service, 5.0)))
        line_id = confirmed['lines'][0]['id']
        part = self.receive(confirmed, {line_id: 2.0})
        self.assertEqual((part['lines'][0]['received_quantity'], part['receipts'], part['receipt_status']), (2.0, [], 'none'))
        done = self.receive(part, {line_id: 3.0})
        self.assertEqual(done['lines'][0]['received_quantity'], 5.0)
        self.assertFalse(done['actions']['receive'])
        self.assertIn('Received', ''.join(self.record(done).message_ids.mapped('body')))
        response = self.api_as(self.receiver, 'POST', f"{ORDERS}/{done['id']}/receive", {
            'revision': done['revision'], 'lines': [{'line_id': line_id, 'quantity': 1.0}],
        })
        self.assert_refused(response, 422, 'over_receipt', 'lines.0.quantity')

    def test_goods_and_services_are_received_together_and_a_left_out_line_waits(self):
        confirmed = self.confirmed_order(self.body(self.line(self.goods, 10.0), self.line(self.goods_two, 4.0), self.line(self.service, 2.0)))
        goods, other, service = (self.line_of(confirmed, product) for product in (self.goods, self.goods_two, self.service))
        received = self.receive(confirmed, {goods['id']: 10.0, service['id']: 2.0})
        by_id = {line['id']: line for line in received['lines']}
        self.assertEqual((by_id[goods['id']]['received_quantity'], by_id[service['id']]['received_quantity']), (10.0, 2.0))
        self.assertEqual(by_id[other['id']]['received_quantity'], 0.0)
        self.assertEqual(received['receipt_status'], 'partial')
        rest = self.receive(received, {other['id']: 4.0})
        self.assertEqual(rest['receipt_status'], 'full')

    def test_a_receipts_only_user_receives_the_goods_without_elevation(self):
        # The sudo proof: the receiver role holds the read and ``purchase.receipts.manage`` and nothing else, and the
        # stock engine runs as that user; a missing ACL row would fail here.
        confirmed = self.confirmed_order()
        received = self.receive(confirmed, {confirmed['lines'][0]['id']: 10.0}, user=self.receiver)
        self.assertEqual(received['receipt_status'], 'full')
        self.assertEqual(self.record(received).picking_ids.state, 'done')

    def test_only_a_receiver_receives_and_only_a_confirmed_order(self):
        order = self.create_order()
        confirmed = self.confirmed_order()

        def body(target):
            return {'revision': target['revision'], 'lines': [{'line_id': target['lines'][0]['id'], 'quantity': 1.0}]}

        for user in (self.buyer, self.reader, self.approver, self.outsider):
            with self.subTest(user=user.login):
                self.assert_refused(self.api_as(user, 'POST', f"{ORDERS}/{confirmed['id']}/receive", body(confirmed)), 403, 'forbidden')
        self.assert_refused(self.api_as(self.receiver, 'POST', f"{ORDERS}/{order['id']}/receive", body(order)), 422, 'invalid_state')

    def test_the_body_names_each_line_once_with_a_positive_quantity_of_this_order(self):
        confirmed = self.confirmed_order()
        other = self.confirmed_order()
        line_id = confirmed['lines'][0]['id']
        path = f"{ORDERS}/{confirmed['id']}/receive"
        revision = confirmed['revision']
        cases = {
            'empty': ({'revision': revision, 'lines': []}, 'lines'),
            'zero': ({'revision': revision, 'lines': [{'line_id': line_id, 'quantity': 0}]}, 'lines.0.quantity'),
            'twice': ({'revision': revision, 'lines': [{'line_id': line_id, 'quantity': 1}, {'line_id': line_id, 'quantity': 1}]}, 'lines'),
            'foreign line': ({'revision': revision, 'lines': [{'line_id': other['lines'][0]['id'], 'quantity': 1}]}, 'lines.0.line_id'),
            'unknown key': ({'revision': revision, 'lines': [{'line_id': line_id, 'quantity': 1, 'lot': 'x'}]}, 'lines.0.lot'),
            'no revision': ({'lines': [{'line_id': line_id, 'quantity': 1}]}, 'revision'),
        }
        for label, (body, field) in cases.items():
            with self.subTest(case=label):
                self.assert_refused(self.api_as(self.receiver, 'POST', path, body), 422, 'invalid', field)

    def test_a_stale_revision_or_a_busy_order_is_a_conflict_and_receives_nothing(self):
        confirmed = self.confirmed_order()
        line_id = confirmed['lines'][0]['id']
        self.receive(confirmed, {line_id: 1.0})
        stale = self.api_as(self.receiver, 'POST', f"{ORDERS}/{confirmed['id']}/receive", {
            'revision': confirmed['revision'], 'lines': [{'line_id': line_id, 'quantity': 1.0}],
        })
        self.assert_refused(stale, 409, 'conflict')
        self.patch(type(self.record(confirmed)), 'lock_for_update', lambda records, **_: (_ for _ in ()).throw(LockError('held')))
        busy = self.api_as(self.receiver, 'POST', f"{ORDERS}/{confirmed['id']}/receive", {
            'revision': confirmed['revision'] + 1, 'lines': [{'line_id': line_id, 'quantity': 1.0}],
        })
        self.assert_refused(busy, 409, 'conflict')

    def test_a_refusal_in_a_later_line_rolls_the_whole_receipt_back(self):
        confirmed = self.confirmed_order(self.body(self.line(self.goods, 10.0), self.line(self.goods_two, 2.0)))
        first, second = confirmed['lines']
        response = self.api_as(self.receiver, 'POST', f"{ORDERS}/{confirmed['id']}/receive", {
            'revision': confirmed['revision'],
            'lines': [{'line_id': first['id'], 'quantity': 10.0}, {'line_id': second['id'], 'quantity': 3.0}],
        })
        self.assert_refused(response, 422, 'over_receipt', 'lines.1.quantity')
        after = self.get_order(confirmed, self.receiver)
        self.assertEqual([line['received_quantity'] for line in after['lines']], [0.0, 0.0])
        self.assertEqual(after['receipt_status'], 'pending')

    def test_cancelling_before_the_receipt_closes_it_and_after_it_is_refused(self):
        before = self.confirmed_order()
        cancelled = self.act(before, 'cancel')
        response = self.api_as(self.receiver, 'POST', f"{ORDERS}/{cancelled['id']}/receive", {
            'revision': cancelled['revision'], 'lines': [{'line_id': before['lines'][0]['id'], 'quantity': 1.0}],
        })
        self.assert_refused(response, 422, 'invalid_state')
        after = self.confirmed_order()
        received = self.receive(after, {after['lines'][0]['id']: 1.0})
        refused = self.api_as(self.buyer, 'POST', f"{ORDERS}/{after['id']}/cancel", {'revision': received['revision']})
        self.assert_refused(refused, 422, 'already_received')
