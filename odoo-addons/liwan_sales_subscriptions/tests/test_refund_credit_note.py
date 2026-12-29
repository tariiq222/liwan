# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A refund of a cancelled order that opened a subscription and has an invoice of its own: the credit note comes first, and only
the rest is matched with the money that prepays the subscription. While the note is refused, what it needs stays open."""
from datetime import timedelta

from odoo.tests import tagged
from odoo.tools import mute_logger

from . import test_founding_financial_reports as founding
from . import test_refund_clock as clock
from .common import DealCase
from odoo.addons.liwan_payments.tests.receipt_common import (
    LOGGER,
    RECEIPT_LOGGER,
    ReceiptMoves,
)


@tagged('post_install', '-at_install', 'liwan')
class TestRefundOfAnInvoicedDeal(ReceiptMoves, clock.FailedDeliveryMoves, DealCase):

    MARKED = clock.TestPrepaidRefundClock.MARKED
    pay = clock.TestPrepaidRefundClock.pay
    ended_and_cancelled = clock.TestPrepaidRefundClock.ended_and_cancelled
    refund_in_sales = clock.TestPrepaidRefundClock.refund_in_sales

    def setUp(self):
        super().setUp()
        self.seats.liwan_refund_amounts = 'any'

    def invoice_when_paid(self, enabled):
        self.env['ir.config_parameter'].sudo().set_param('sale.automatic_invoice', str(enabled))

    def ordinary_order(self):
        """A quotation of 300 without subscription terms that asks half of it."""
        return self.payable('percent', 50, 'none', scope=self.office, lines=[self.deal_line(self.seats)])

    def becomes_a_deal(self, order, invoiced):
        """The subscription ``order`` opens once it is cancelled, reopened, given terms and confirmed; it keeps the invoice of
        ``invoiced`` it has of its own."""
        self.act(self.boss, order.id, 'cancel')
        self.act(self.boss, order.id, 'reopen')
        self.ask(self.boss, 'PUT', self.terms_url(order), self.terms_body())
        self.act(self.boss, order.id, 'confirm')
        subscription = self.opened(order)
        invoices = order.invoice_ids
        self.assertEqual((invoices.mapped('state'), invoices.mapped('amount_total')), (['posted'], [invoiced]))
        return subscription

    def end_with_a_failed_delivery(self, order, subscription):
        """The subscription ended free, its refund is announced as due and its order is cancelled."""
        self.delivery_fails(subscription)
        self.ended_and_cancelled(order, subscription)
        self.assertTrue(self.clock_at(subscription, clock.HOURS))

    def invoiced_then_prepaid(self):
        """``(order, subscription)``: 150 the order invoiced itself, then 150 that prepays the subscription."""
        self.invoice_when_paid(True)
        order = self.ordinary_order()
        self.pay(order, 150.0)
        subscription = self.becomes_a_deal(order, 150.0)
        self.pay(order, 150.0)
        self.end_with_a_failed_delivery(order, subscription)
        self.assert_books(order, left=150.0, due=150.0)
        return order, subscription

    def open_then_invoiced(self):
        """``(order, subscription)``: 150 received without an invoice prepays the subscription, 100 received after it has one."""
        self.invoice_when_paid(False)
        order = self.ordinary_order()
        self.pay(order, 150.0)
        self.invoice_when_paid(True)
        newest = self.pay(order, 100.0)
        # The run would invoice the older payment as well.
        self.invoice_when_paid(False)
        self.assertEqual((order.invoice_ids.amount_total, newest._liwan_open_amount()), (100.0, 0.0))
        subscription = self.becomes_a_deal(order, 100.0)
        self.end_with_a_failed_delivery(order, subscription)
        self.assert_books(order, left=150.0, due=150.0)
        return order, subscription

    def refuse_notes(self):
        return self.refuse('account.move', 'action_post', lambda moves: 'out_refund' in moves.mapped('move_type'))

    def assert_books(self, order, left, due, notes=(), waiting=0.0, marked=True):
        """The books of ``order``, now and after two more runs: ``left`` prepays the subscription, Sales offers ``due``, the credit
        notes of its invoices are ``notes``, all settled, and ``waiting`` is what its refunds keep open for a note, on a cause."""
        subscription = order.liwan_subscription_id
        for _run in range(3):
            self.env.invalidate_all()
            refunds = order.transaction_ids.child_transaction_ids
            made = order.invoice_ids.filtered(lambda move: move.move_type == 'out_invoice').reversal_move_ids.sorted('id')
            held = refunds.payment_id._liwan_open_receivables()
            self.assertEqual((self.money_left(subscription), order.liwan_refund_due_amount), (left, due))
            self.assertEqual([(note.state, note.amount_total, note.amount_residual) for note in made], [('posted', note, 0.0) for note in notes])
            self.assertEqual((sum(held.mapped('amount_residual')), any(refunds.mapped('liwan_invoice_cause'))), (waiting, bool(waiting)))
            open_lines = self.env['account.move.line'].search([
                ('partner_id', '=', order.partner_id.id), ('parent_state', '=', 'posted'),
                ('account_id.account_type', '=', 'asset_receivable'), ('reconciled', '=', False),
            ])
            self.assertEqual(sum(open_lines.mapped('amount_residual')), waiting - left)
            self.assertEqual(self.clock_of(subscription), (self.MARKED, self.MOMENT) if marked else (False, False))
            self.finish_due()

    def test_the_note_of_the_first_invoice_comes_before_the_money_that_prepays(self):
        order, _subscription = self.invoiced_then_prepaid()
        self.refund_in_sales(order, 150.0, 'GW-1')
        self.assert_books(order, left=150.0, due=150.0, notes=(150.0,))
        self.refund_in_sales(order, 150.0, 'GW-2')
        self.assert_books(order, left=0.0, due=0.0, notes=(150.0,), marked=False)

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_a_refused_note_of_the_first_invoice_is_posted_by_a_later_run(self):
        order, _subscription = self.invoiced_then_prepaid()
        refusal = self.refuse_notes()
        self.refund_in_sales(order, 150.0, 'GW-1')
        self.assert_books(order, left=150.0, due=150.0, waiting=150.0)
        refusal['on'] = False
        self.finish_due()
        self.assert_books(order, left=150.0, due=150.0, notes=(150.0,))
        self.refund_in_sales(order, 150.0, 'GW-2')
        self.assert_books(order, left=0.0, due=0.0, notes=(150.0,), marked=False)

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_the_mark_stays_while_a_note_waits_although_the_rest_went_back(self):
        order, _subscription = self.invoiced_then_prepaid()
        refusal = self.refuse_notes()
        self.refund_in_sales(order, 150.0, 'GW-1')
        self.refund_in_sales(order, 150.0, 'GW-2')
        self.assert_books(order, left=0.0, due=0.0, waiting=150.0)
        refusal['on'] = False
        self.finish_due()
        self.assert_books(order, left=0.0, due=0.0, notes=(150.0,), marked=False)

    def test_a_split_refund_credits_the_invoice_and_takes_the_rest_from_the_prepayment(self):
        order, _subscription = self.open_then_invoiced()
        self.refund_in_sales(order, 150.0, 'GW-1')
        self.assertEqual(sorted(order.transaction_ids.child_transaction_ids.mapped('amount')), [-100.0, -50.0])
        self.assert_books(order, left=100.0, due=100.0, notes=(100.0,))
        self.refund_in_sales(order, 100.0, 'GW-2')
        self.assert_books(order, left=0.0, due=0.0, notes=(100.0,), marked=False)

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_a_split_refund_keeps_open_what_its_refused_note_needs(self):
        order, _subscription = self.open_then_invoiced()
        refusal = self.refuse_notes()
        self.refund_in_sales(order, 150.0, 'GW-1')
        self.assert_books(order, left=100.0, due=100.0, waiting=100.0)
        refusal['on'] = False
        self.finish_due()
        self.assert_books(order, left=100.0, due=100.0, notes=(100.0,))
        self.refund_in_sales(order, 100.0, 'GW-2')
        self.assert_books(order, left=0.0, due=0.0, notes=(100.0,), marked=False)

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_a_late_hand_over_leaves_open_what_a_refused_note_needs(self):
        self.invoice_when_paid(True)
        order = self.ordinary_order()
        self.pay(order, 150.0)
        subscription = self.becomes_a_deal(order, 150.0)
        hand_over = self.refuse('sale.order', '_liwan_prepay_subscription')
        self.pay(order, 150.0)
        self.ended_and_cancelled(order, subscription)
        notes = self.refuse_notes()
        self.refund_in_sales(order, 150.0, 'GW-1')
        hand_over['on'] = False
        self.finish_due()
        refund = order.transaction_ids.child_transaction_ids
        self.assertEqual((self.money_left(subscription), self.left_open(refund)), (150.0, -150.0))
        self.assertTrue(refund.liwan_invoice_cause)
        notes['on'] = False
        self.finish_due()
        note = order.invoice_ids.reversal_move_ids
        self.assertEqual((note.state, note.amount_total, note.amount_residual), ('posted', 150.0, 0.0))
        self.assertEqual((self.money_left(subscription), self.left_open(refund), refund.liwan_invoice_cause), (150.0, 0.0, False))

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_a_clock_that_cannot_be_read_leaves_the_refund_recorded_and_is_tried_again(self):
        order, subscription = self.invoiced_then_prepaid()
        self.refund_in_sales(order, 150.0, 'GW-1')
        refusal = self.refuse('liwan.subscription', '_liwan_payment_given_back')
        self.refund_in_sales(order, 150.0, 'GW-2')
        refund = order.transaction_ids.child_transaction_ids.sorted('id')[-1:]
        self.assert_recorded(refund, 150.0)
        self.assertEqual((refund.liwan_invoice_cause, self.clock_of(subscription)), ('other', (self.MARKED, self.MOMENT)))
        refusal['on'] = False
        self.finish_due()
        self.assert_books(order, left=0.0, due=0.0, notes=(150.0,), marked=False)

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_refused_founding_follow_up_preserves_refund_and_seals_confirmation_until_retry(self):
        order = self.deal('percent', 50)
        self.pay(order, 300.0)
        subscription = self.opened(order)
        machine, bound, grant = founding.TestFoundingFinancialReports.issue(self, subscription)
        refusal = self.refuse('liwan.subscription', '_liwan_payment_given_back')
        self.refund_in_sales(order, 150.0, 'EXTERNAL-HELD')
        refund = order.transaction_ids.child_transaction_ids
        self.assertEqual(len(refund), 1)
        self.assert_recorded(refund, 150.0)
        payment = refund.payment_id
        self.assertEqual(refund.liwan_invoice_cause, 'other')
        self.assertEqual(subscription._liwan_founding_execution_record().state, 'closing')
        self.assertEqual(machine._liwan_founding_execution({
            'action': 'confirm', 'binding': bound, 'grant': grant,
        }), {'ok': False, 'reason': 'terminal'})
        self.assertFalse(subscription._liwan_founding_financial_permission()['allowed'])
        self.assertFalse(subscription.refund_due_at or subscription.paid_until or subscription.workspace_url)
        self.assertEqual((subscription.delivery_state, subscription.delivery_failed_at), ('failed', self.MOMENT))
        refusal['on'] = False
        self.moment += timedelta(hours=2)
        for _run in range(2):
            self.finish_due()
        self.assertEqual((order.transaction_ids.child_transaction_ids, refund.payment_id), (refund, payment))
        self.assert_recorded(refund, 150.0)
        self.assertFalse(refund.liwan_invoice_cause)
        self.assertEqual(self.money_left(subscription), 150.0)
        self.assertEqual((subscription.status, subscription.delivery_state), ('founding', 'failed'))
        self.assertEqual(subscription.delivery_failed_at, self.MOMENT)
        self.assertEqual(subscription._liwan_founding_execution_record().state, 'closing')

    def test_external_full_refund_seals_pending_delivery_and_preserves_failure_clock(self):
        order = self.deal('full')
        self.pay(order, 300.0)
        subscription = self.opened(order)
        founding.TestFoundingFinancialReports.issue(self, subscription)
        self.refund_in_sales(order, 300.0, 'EXTERNAL-WHOLE')
        refund = order.transaction_ids.child_transaction_ids
        self.assert_recorded(refund, 300.0)
        self.assertEqual((subscription.delivery_state, subscription.delivery_failed_at), ('failed', self.MOMENT))
        self.assertEqual(subscription._liwan_founding_execution_record().state, 'closing')
        self.assertEqual(self.money_left(subscription), 0.0)
        self.assertFalse(refund.liwan_invoice_cause or subscription.paid_until or subscription.workspace_url)
        self.moment += timedelta(hours=2)
        self.env['liwan.payments.service']._liwan_finish_refund(refund)
        self.assertEqual(subscription.delivery_failed_at, self.MOMENT)
        self.assertEqual(order.transaction_ids.child_transaction_ids, refund)

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_shared_refund_seals_all_subscriptions_before_first_listener_can_fail(self):
        self.env['liwan.subscriptions.settings']._liwan_current().one_live_per_customer = False
        first = self.accepted(self.deal())
        second = self.accepted(self.deal(partner_id=first.partner_id.id))
        orders = first | second
        subscriptions = orders.liwan_subscription_id
        self.assertEqual(len(subscriptions), 2)
        original = first.liwan_subscription_id
        self.delivery_fails(original)
        executions = [founding.TestFoundingFinancialReports.issue(self, row) for row in subscriptions]
        self.moment += timedelta(minutes=30)
        started = {row.id: self.MOMENT if row == original else self.moment for row in subscriptions}
        tx = self.pay(orders, 600.0)
        refund = self.gateway_refund(tx, 150.0)
        payment = refund.payment_id
        refusal = self.refuse('liwan.subscription', '_liwan_payment_given_back', lambda rows: original in rows)
        self.env['liwan.payments.service']._liwan_finish_refund(refund)
        self.assert_recorded(refund, 150.0)
        self.assertEqual(refund.liwan_invoice_cause, 'other')
        for row, (machine, bound, grant) in zip(subscriptions, executions):
            self.assertEqual(row._liwan_founding_execution_record().state, 'closing')
            self.assertEqual((row.delivery_state, row.delivery_failed_at), ('failed', started[row.id]))
            self.assertFalse(row._liwan_founding_financial_permission()['allowed'])
            self.assertEqual(machine._liwan_founding_execution({
                'action': 'confirm', 'binding': bound, 'grant': grant,
            }), {'ok': False, 'reason': 'terminal'})
        refusal['on'] = False
        self.moment += timedelta(hours=2)
        for _run in range(2):
            self.finish_due()
        self.assertEqual((tx.child_transaction_ids, refund.payment_id), (refund, payment))
        self.assert_recorded(refund, 150.0)
        self.assertFalse(refund.liwan_invoice_cause)
        for row in subscriptions:
            self.assertEqual(row.delivery_failed_at, started[row.id])
            self.assertEqual(row._liwan_founding_execution_record().state, 'closing')
            self.assertFalse(row.paid_until or row.workspace_url)
