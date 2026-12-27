# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The money of the quotation settles the invoices of its subscription, on the bridge's two sides alone: a posted customer
invoice stands in for the one the Finance bridge makes."""
from datetime import timedelta

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import DealCase
from odoo.addons.liwan_payments.tests.receipt_common import LOGGER, ReceiptMoves


@tagged('post_install', '-at_install', 'liwan')
class TestPrepayment(ReceiptMoves, DealCase):

    def prepaid(self, amount=300.0, percent=None):
        order = self.deal('percent' if percent else 'full', percent)
        tx = self.pay(order, amount)
        return order, self.opened(order), tx.payment_id

    def left(self, subscription):
        subscription.invalidate_recordset()
        return -sum(subscription.liwan_prepayment_line_ids.mapped('amount_residual'))

    def test_the_first_invoice_is_settled_as_it_is_reported(self):
        order, subscription, payment = self.prepaid()
        self.assertEqual((payment.liwan_subscription_id, self.left(subscription)), (subscription, 300.0))
        move = self.report_created(subscription, self.subscription_invoice(order))
        self.assertEqual((move.amount_residual, self.left(subscription)), (0.0, 0.0))
        self.assertTrue(payment.move_id.line_ids.filtered('reconciled'))

    def test_a_part_paid_leaves_the_rest_to_pay(self):
        order, subscription, _payment = self.prepaid(150.0, 50)
        move = self.report_created(subscription, self.subscription_invoice(order))
        self.assertEqual((move.amount_residual, self.left(subscription)), (150.0, 0.0))

    def test_what_an_invoice_leaves_pays_the_next_one(self):
        order, subscription, _payment = self.prepaid()
        first = self.report_created(subscription, self.subscription_invoice(order, 200.0))
        subscription._liwan_report_invoice_paid(first.id)
        self.today = subscription.renewal_date
        second = self.report_created(subscription, self.subscription_invoice(order, 200.0))
        self.assertEqual((first.amount_residual, second.amount_residual, self.left(subscription)), (0.0, 100.0, 0.0))

    def test_a_payment_recorded_after_the_invoice_settles_it(self):
        order, subscription, _payment = self.prepaid(150.0, 50)
        move = self.report_created(subscription, self.subscription_invoice(order))
        self.pay(order, 150.0)
        move.invalidate_recordset()
        self.assertEqual((move.amount_residual, self.left(subscription)), (0.0, 0.0))

    def test_reporting_and_handing_over_again_change_nothing(self):
        order, subscription, payment = self.prepaid()
        move = self.report_created(subscription, self.subscription_invoice(order, 200.0))
        due = {'sequence': 0}
        subscription._liwan_report_invoice_created(due, move.id)
        order._liwan_prepay_subscription()
        self.assertEqual((payment.liwan_subscription_id, self.left(subscription)), (subscription, 100.0))

    def test_a_voided_invoice_gives_the_money_to_the_next_one(self):
        order, subscription, _payment = self.prepaid(150.0, 50)
        void = self.report_created(subscription, self.subscription_invoice(order))
        void.button_cancel()
        subscription._liwan_report_invoice_voided(void.id)
        self.assertEqual(self.left(subscription), 150.0)
        again = self.report_created(subscription, self.subscription_invoice(order))
        self.assertEqual(again.amount_residual, 150.0)

    def test_money_refunded_before_the_confirmation_prepays_nothing(self):
        order = self.deal('full')
        self.live_subscription(order)
        first = self.pay(order, 300.0)
        self.env['liwan.payments.service']._liwan_record_refund(order, 300.0, 'GW-BACK')
        self.subscriptions_of(order).with_user(self.seller)._liwan_end('moved')
        second = self.pay(order, 300.0)
        subscription = self.opened(order)
        self.assertEqual((first | second).payment_id.liwan_subscription_id, subscription)
        self.assertEqual(self.left(subscription), 300.0)
        move = self.report_created(subscription, self.subscription_invoice(order, 500.0))
        self.assertEqual(move.amount_residual, 200.0)

    def test_money_refunded_after_the_receivable_account_changed_prepays_nothing(self):
        order = self.deal('full')
        self.live_subscription(order)
        self.pay(order, 300.0)
        customer = order.partner_id.with_company(self.company)
        receivable = customer.property_account_receivable_id
        customer.property_account_receivable_id = receivable.copy({'code': '199996'})
        self.env['liwan.payments.service']._liwan_record_refund(order, 300.0, 'GW-MOVED')
        self.subscriptions_of(order).with_user(self.seller)._liwan_end('moved')
        self.act(self.boss, order.id, 'confirm')
        self.assertEqual(self.left(self.opened(order)), 0.0)

    @mute_logger(LOGGER)
    def test_a_hand_over_that_is_refused_keeps_the_payment_and_is_retried(self):
        order = self.deal('full')
        refusal = self.refuse('sale.order', '_liwan_prepay_subscription', lambda orders: orders.transaction_ids.payment_id)
        tx = self.pay(order, 300.0)
        subscription = self.opened(order)
        self.assert_recorded(tx, 300.0)
        self.assertEqual((self.left(subscription), tx.liwan_invoice_cause), (0.0, 'follow_up'))
        self.finish_due()
        self.assertEqual((self.left(subscription), tx.liwan_invoice_cause), (0.0, 'follow_up'))
        refusal['on'] = False
        self.finish_due()
        self.assertEqual((self.left(subscription), tx.liwan_invoice_cause), (300.0, False))
        self.assertEqual(tx.payment_id.liwan_subscription_id, subscription)

    def test_an_invoice_of_someone_else_a_draft_and_a_number_that_is_none_take_nothing(self):
        for case in ('another customer', 'draft', 'missing'):
            with self.subTest(case=case):
                order, subscription, _payment = self.prepaid()
                move = self.subscription_invoice(self.draft_deal() if case == 'another customer' else order)
                if case == 'draft':
                    move.button_draft()
                invoice_id = move.id + 1000 if case == 'missing' else move.id
                subscription._liwan_report_invoice_created(subscription._liwan_due_charge(self.today, ahead=True), invoice_id)
                self.assertEqual(self.left(subscription), 300.0)

    def test_an_invoice_the_money_cannot_reach_is_refused(self):
        order, subscription, _payment = self.prepaid()
        receivable = order.partner_id.with_company(self.company).property_account_receivable_id
        order.partner_id.with_company(self.company).property_account_receivable_id = receivable.copy({'code': '199998'})
        move = self.subscription_invoice(order)
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self.report_created(subscription, move)

    def test_a_subscription_with_no_prepayment_is_left_alone(self):
        order = self.accepted(self.deal())
        subscription = self.opened(order)
        self.today += timedelta(days=14)
        move = self.report_created(subscription, self.subscription_invoice(order))
        self.assertEqual(move.amount_residual, 300.0)

    def test_an_order_without_terms_hands_nothing_over(self):
        order = self.payable('full', scope=self.office)
        tx = self.pay(order, order.amount_total)
        self.assertEqual(order.state, 'sale')
        self.assertFalse(tx.payment_id.liwan_subscription_id)
