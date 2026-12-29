# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Only the particular receipt still held can prove that a prepayment met the original deadline."""
from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.tests import tagged

from .common import DealCase
from .test_refund_clock import HOURS, FailedDeliveryMoves
from odoo.addons.liwan_payments.tests.receipt_common import ReceiptMoves


@tagged('post_install', '-at_install', 'liwan')
class TestPrepaidReceiptCutoff(ReceiptMoves, FailedDeliveryMoves, DealCase):

    DEADLINE = FailedDeliveryMoves.MOMENT + timedelta(hours=HOURS)

    def receive(self, order, amount=300.0, hours=1):
        """Use the server clock while processing a real local gateway notification, never a provider-supplied date."""
        self.moment = self.MOMENT + timedelta(hours=hours)
        with patch.object(fields.Datetime, 'now', return_value=self.moment):
            tx = self.captured(order, amount)
        self.assertEqual(tx.last_state_change, self.moment)
        return tx

    def received_deal(self, amount=300.0, hours=1):
        order = self.deal('percent', 50)
        tx = self.receive(order, amount, hours)
        return order, self.opened(order), tx

    def give_back(self, payment, amount):
        returned = self.env['account.payment'].create({
            'payment_type': 'outbound', 'partner_type': 'customer', 'partner_id': payment.partner_id.id,
            'journal_id': payment.journal_id.id, 'currency_id': payment.currency_id.id, 'amount': amount,
        })
        returned.action_post()
        (payment | returned)._liwan_open_receivables().reconcile()

    def test_a_receipt_held_before_or_at_the_deadline_proves_the_original_entitlement(self):
        for hours in (HOURS - 1, HOURS):
            with self.subTest(hours=hours):
                _order, subscription, _tx = self.received_deal(hours=hours)
                self.assertTrue(subscription._liwan_prepaid_held_by(self.DEADLINE))

    def test_a_late_receipt_with_an_earlier_business_date_is_not_backdated(self):
        _order, subscription, tx = self.received_deal(hours=HOURS + 1)
        tx.payment_id.date = self.MOMENT.date()
        self.assertFalse(subscription._liwan_prepaid_held_by(self.DEADLINE))

    def test_a_receipt_without_a_known_server_confirmation_time_is_not_proof(self):
        _order, subscription, tx = self.received_deal()
        tx.last_state_change = False
        self.assertFalse(subscription._liwan_prepaid_held_by(self.DEADLINE))

    def test_an_old_receipt_given_back_does_not_backdate_a_late_replacement(self):
        order, subscription, tx = self.received_deal()
        self.give_back(tx.payment_id, 300.0)
        self.receive(order, hours=HOURS + 1)
        self.assertTrue(subscription._liwan_has_refundable_payment())
        self.assertFalse(subscription._liwan_prepaid_held_by(self.DEADLINE))

    def test_the_part_of_an_early_receipt_still_open_is_proof(self):
        _order, subscription, tx = self.received_deal()
        self.give_back(tx.payment_id, 299.0)
        self.assertTrue(subscription._liwan_prepaid_held_by(self.DEADLINE))

    def test_a_gateway_refund_without_its_entry_does_not_leave_early_proof(self):
        order, subscription, tx = self.received_deal()
        self.gateway_refund(tx, 300.0, recorded=False)
        self.receive(order, hours=HOURS + 1)
        self.assertFalse(subscription._liwan_prepaid_held_by(self.DEADLINE))

    def test_an_early_receipt_on_a_current_charge_invoice_is_proof(self):
        order, subscription, tx = self.received_deal(amount=150.0)
        move = self.report_created(subscription, self.subscription_invoice(order))
        self.assertEqual((move.amount_residual, bool(tx.payment_id._liwan_open_receivables())), (150.0, False))
        self.assertTrue(subscription._liwan_prepaid_held_by(self.DEADLINE))

    def test_an_old_refunded_charge_does_not_backdate_current_late_money(self):
        order, subscription, _tx = self.received_deal()
        move = self.report_created(subscription, self.subscription_invoice(order))
        self.assertEqual(subscription._liwan_report_invoice_paid(move.id), 'applied')
        self.assertEqual(subscription._liwan_report_invoice_refunded(move.id), 'applied')
        self.receive(order, hours=HOURS + 1)
        self.assertTrue(subscription._liwan_has_refundable_payment())
        self.assertFalse(subscription._liwan_prepaid_held_by(self.DEADLINE))

    def test_money_on_an_unrelated_invoice_does_not_prove_this_subscription(self):
        order, subscription, tx = self.received_deal()
        unrelated = self.subscription_invoice(order)
        receivable = unrelated.line_ids.filtered(lambda line: line.display_type == 'payment_term')
        (receivable | tx.payment_id._liwan_open_receivables()).reconcile()
        self.receive(order, hours=HOURS + 1)
        self.assertFalse(subscription._liwan_prepaid_held_by(self.DEADLINE))

    def test_a_transaction_shared_with_another_order_is_not_subscription_proof(self):
        _order, subscription, tx = self.received_deal()
        tx.sale_order_ids = [Command.link(self.draft_deal().id)]
        self.assertFalse(subscription._liwan_prepaid_held_by(self.DEADLINE))

    def test_a_seller_without_payment_read_rights_cannot_use_the_receipt_proof(self):
        _order, subscription, _tx = self.received_deal()
        self.assertFalse(self.env['account.payment'].with_user(self.seller).has_access('read'))
        self.assertFalse(subscription.with_user(self.seller)._liwan_prepaid_held_by(self.DEADLINE))

    def test_an_unlinked_payment_for_the_same_customer_is_not_subscription_proof(self):
        order = self.accepted(self.deal())
        subscription = self.opened(order)
        self.receive(self.quotation(partner_id=order.partner_id.id))
        self.assertFalse(subscription._liwan_prepaid_held_by(self.DEADLINE))
