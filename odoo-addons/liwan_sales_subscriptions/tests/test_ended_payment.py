# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A prepayment captured after its subscription ended: it is due for refund at once, the team is told once and Sales may give
back what is still open of it."""
from datetime import timedelta
from unittest.mock import patch

from odoo.tests import tagged

from .common import DealCase
from .finance_common import FinanceDealCase
from .test_adversarial import DealMoves
from .test_refund_clock import ALLOWED, HOURS, REFUSED, FailedDeliveryMoves
from odoo.addons.liwan_sales.tests.payment_common import ORDERS

PAYMENT_ON_ENDED = {'allowed': True, 'reason': 'payment_on_ended'}


class LateCaptureMoves(FailedDeliveryMoves, DealMoves):
    maxDiff = None

    def confirmed_with_open_checkout(self, amount=300.0, **values):
        """``(order, subscription, tx)``: the customer opened a checkout of ``amount`` on a deal that staff then confirmed by
        hand."""
        order = self.deal('percent', 50, **values)
        tx = self.checkout(order, amount)
        self.act(self.boss, order.id, 'confirm')
        subscription = self.opened(order)
        self.assertEqual((subscription.status, order._liwan_received()), ('founding', 0.0))
        return order, subscription, tx

    def capture(self, tx, hours):
        """The gateway captures ``tx``, ``hours`` after ``MOMENT``: the moment of the capture."""
        self.moment = self.MOMENT + timedelta(hours=hours)
        self.notify(tx)
        return self.moment

    def told(self, subscription, audience='team'):
        """How often ``audience`` was told that a payment arrived on the ended subscription."""
        return self.env['liwan.subscription.notice'].search_count([
            ('subscription_id', '=', subscription.id), ('kind', '=', 'payment_on_ended'), ('audience', '=', audience),
        ])

    def facts(self, order, subscription):
        """What the subscription, the team and Sales say of the late money, read after the first billing day."""
        self.env.invalidate_all()
        self.today = max(self.today, subscription.founding_ends_on + timedelta(days=1))
        return {
            'refund_due_at': subscription.refund_due_at,
            'team_notices': self.told(subscription),
            'refundable_in_sales': order.liwan_refund_due_amount,
            'refund': subscription._liwan_refund_allowed(),
        }

    def paid_out(self, payment, amount):
        """An accountant pays ``amount`` of ``payment`` out and allocates it to that payment."""
        outbound = self.env['account.payment'].create({
            'payment_type': 'outbound', 'partner_type': 'customer', 'partner_id': payment.partner_id.id,
            'journal_id': payment.journal_id.id, 'currency_id': payment.currency_id.id, 'amount': amount,
        })
        outbound.action_post()
        (payment | outbound)._liwan_open_receivables().reconcile()

    def refund_in_sales(self, order, amount, reference='GW-LATE', expect=200):
        response = self.api_as(self.refunder, 'POST', f'{ORDERS}/{order.id}/refunds', {'amount': amount, 'reference': reference})
        self.assertEqual(response.status_code, expect, response.text)
        self.env.invalidate_all()

    def assert_due(self, order, subscription, since, amount, notices=1):
        self.assertEqual(self.facts(order, subscription), {
            'refund_due_at': since, 'team_notices': notices, 'refundable_in_sales': amount, 'refund': PAYMENT_ON_ENDED,
        })

    def assert_nothing_due(self, order, subscription, notices=0):
        self.assertEqual(self.facts(order, subscription), {
            'refund_due_at': False, 'team_notices': notices, 'refundable_in_sales': 0.0, 'refund': REFUSED,
        })


@tagged('post_install', '-at_install', 'liwan')
class TestPaymentOnEnded(LateCaptureMoves, DealCase):

    def late_capture(self, hours=1, **values):
        """``(order, subscription, tx, since)`` of a checkout captured on a subscription that ended without a failed delivery."""
        order, subscription, tx = self.confirmed_with_open_checkout(**values)
        self.end_by_route(subscription)
        return order, subscription, tx, self.capture(tx, hours)

    def assert_announced(self, order, subscription, tx, hours, amount=300.0):
        """``tx``, captured on the ended subscription, is due, told and refundable at once; the hourly runs change nothing."""
        since = self.capture(tx, hours)
        self.assertEqual((order.state, subscription.status, self.money_left(subscription)), ('sale', 'ended', amount))
        self.assert_due(order, subscription, since, amount)
        self.hourly_run(hours + 1)
        self.hourly_run(hours + HOURS + 1)
        self.assert_due(order, subscription, since, amount)
        self.assertFalse(subscription.delivery_failed_at)
        self.assertEqual(subscription.log_ids.mapped('kind').count('refund_due'), 1)

    # ---- when it is due and who is told ----

    def test_a_checkout_captured_after_the_clock_of_the_ended_subscription_stopped(self):
        order, subscription, tx = self.confirmed_with_open_checkout()
        self.delivery_fails(subscription)
        self.end_by_route(subscription)
        self.hourly_run(HOURS)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((False, False), (0, 1)))
        self.assert_announced(order, subscription, tx, HOURS + 1)

    def test_a_checkout_captured_after_an_end_without_a_failed_delivery(self):
        order, subscription, tx = self.confirmed_with_open_checkout()
        self.end_by_route(subscription)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((False, False), (0, 0)))
        self.assert_announced(order, subscription, tx, 1)

    def test_a_capture_while_the_clock_still_runs_does_not_wait_for_the_72_hours(self):
        order, subscription, tx = self.confirmed_with_open_checkout()
        self.delivery_fails(subscription)
        self.end_by_route(subscription)
        self.hourly_run(1)
        self.assertEqual(self.clock_of(subscription), (False, self.MOMENT))
        self.assert_announced(order, subscription, tx, 10)
        self.assertEqual(self.announced(subscription), (0, 0))

    def test_a_capture_after_the_72_hour_mark_keeps_its_moment_and_is_announced(self):
        order, subscription, tx = self.confirmed_with_open_checkout()
        self.notify(self.checkout(order, 150.0))
        self.delivery_fails(subscription)
        self.end_by_route(subscription)
        self.hourly_run(HOURS)
        marked = self.MOMENT + timedelta(hours=HOURS)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((marked, self.MOMENT), (1, 0)))
        self.assertEqual(self.told(subscription), 0)
        self.capture(tx, HOURS + 5)
        self.assert_due(order, subscription, marked, 450.0)
        self.assertEqual(self.announced(subscription), (1, 0))

    def test_part_of_the_deal_captured_late_is_due(self):
        order, subscription, tx = self.confirmed_with_open_checkout(amount=150.0)
        self.end_by_route(subscription)
        self.assert_announced(order, subscription, tx, 1, amount=150.0)

    def test_the_same_capture_reported_twice_is_told_once(self):
        order, subscription, tx, since = self.late_capture()
        self.capture(tx, 5)
        self.hourly_run(6)
        self.assertEqual(self.money_left(subscription), 300.0)
        self.assert_due(order, subscription, since, 300.0)

    def test_a_second_late_capture_adds_to_the_same_mark_and_is_told_too(self):
        order, subscription, tx = self.confirmed_with_open_checkout()
        second = self.checkout(order, 300.0)
        self.end_by_route(subscription)
        since = self.capture(tx, 1)
        self.capture(second, 5)
        self.hourly_run(6)
        self.assert_due(order, subscription, since, 600.0, notices=2)

    def test_a_late_capture_after_an_accountant_paid_the_first_out_is_told(self):
        order, subscription, tx = self.confirmed_with_open_checkout()
        second = self.checkout(order, 300.0)
        self.end_by_route(subscription)
        since = self.capture(tx, 1)
        self.paid_out(tx.payment_id, 300.0)
        # The hourly run has not dropped the mark yet.
        self.capture(second, 2)
        self.assert_due(order, subscription, since, 300.0, notices=2)
        self.hourly_run(3)
        self.assert_due(order, subscription, since, 300.0, notices=2)

    def test_a_capture_after_the_order_was_cancelled_too_is_due_and_told(self):
        order, subscription, tx = self.confirmed_with_open_checkout()
        self.end_by_route(subscription)
        self.act(self.boss, order.id, 'cancel')
        since = self.capture(tx, 1)
        self.assertEqual((order.state, tx.payment_id.liwan_subscription_id), ('cancel', subscription))
        self.assert_due(order, subscription, since, 300.0)
        self.refund_in_sales(order, 300.0)
        self.assert_nothing_due(order, subscription, notices=1)
        self.refund_in_sales(order, 300.0, 'GW-AGAIN', expect=422)

    def test_money_paid_out_by_the_accountant_is_not_offered_on_a_cancelled_order(self):
        order, subscription, tx = self.confirmed_with_open_checkout()
        self.end_by_route(subscription)
        self.act(self.boss, order.id, 'cancel')
        self.capture(tx, 1)
        self.paid_out(tx.payment_id, 300.0)
        self.assertEqual(order.liwan_refund_due_amount, 0.0)
        self.refund_in_sales(order, 300.0, expect=422)

    def test_a_payment_of_a_cancelled_quotation_without_a_subscription_stays_with_sales(self):
        order = self.deal('percent', 50)
        tx = self.checkout(order, 300.0)
        self.act(self.boss, order.id, 'cancel')
        self.capture(tx, 1)
        self.assertEqual((order.state, order.liwan_refund_due_amount, self.subscriptions_of(order).ids), ('cancel', 300.0, []))
        self.assertFalse(tx.payment_id.liwan_subscription_id)

    def test_the_visitor_whose_gateway_callback_records_it_tells_the_team(self):
        _order, subscription, tx = self.confirmed_with_open_checkout()
        self.end_by_route(subscription)
        visitor = tx.with_user(self.env.ref('base.public_user')).sudo()
        visitor._process('paymob', self.paymob_notification(tx, 30000))
        visitor._post_process()
        self.env.invalidate_all()
        self.assertEqual((bool(subscription.refund_due_at), self.told(subscription)), (True, 1))
        rung = self.env['mail.message'].search([
            ('model', '=', 'liwan.subscription'), ('res_id', '=', subscription.id), ('liwan_subscriptions_event', '=', 'payment_on_ended'),
        ]).partner_ids
        self.assertIn(self.seller.partner_id, rung)

    def test_while_subscriptions_is_closed_it_is_marked_and_told_once_it_opens(self):
        order, subscription, tx = self.confirmed_with_open_checkout()
        self.end_by_route(subscription)
        self.feature('subscriptions.enabled', False)
        since = self.capture(tx, 1)
        self.hourly_run(2)
        self.assert_due(order, subscription, since, 300.0, notices=0)
        self.feature('subscriptions.enabled', True)
        self.hourly_run(3)
        self.hourly_run(4)
        self.assert_due(order, subscription, since, 300.0)

    def test_money_given_back_while_subscriptions_is_closed_is_never_announced(self):
        order, subscription, tx = self.confirmed_with_open_checkout()
        self.end_by_route(subscription)
        self.feature('subscriptions.enabled', False)
        self.capture(tx, 1)
        self.refund_in_sales(order, 300.0)
        self.feature('subscriptions.enabled', True)
        self.hourly_run(2)
        self.assert_nothing_due(order, subscription)

    def test_a_plan_without_payments_still_records_and_announces_it(self):
        order, subscription, tx = self.confirmed_with_open_checkout()
        self.end_by_route(subscription)
        self.payments(False)
        self.assert_announced(order, subscription, tx, 1)
        self.assertIsNone(self.ask(self.seller, 'GET', f'{ORDERS}/{order.id}')['payment'])

    # ---- what is not a late payment ----

    def test_money_already_given_back_when_it_is_handed_over_is_not_due(self):
        order, subscription, tx = self.confirmed_with_open_checkout()
        self.end_by_route(subscription)
        # The payment is recorded and paid out before the hand-over, which then finds nothing open.
        with patch.object(type(order), '_liwan_prepay_subscription', lambda record: None):
            self.capture(tx, 1)
        self.paid_out(tx.payment_id, 300.0)
        order._liwan_prepay_subscription()
        self.assertEqual(tx.payment_id.liwan_subscription_id, subscription)
        self.hourly_run(2)
        self.assert_nothing_due(order, subscription)

    def test_a_live_subscription_keeps_the_payment_for_its_invoices(self):
        for failed in (False, True):
            with self.subTest(failed=failed):
                self.today = self.START
                order, subscription, tx = self.confirmed_with_open_checkout()
                if failed:
                    self.delivery_fails(subscription)
                self.capture(tx, 1)
                self.hourly_run(2)
                self.assertEqual((subscription.status, self.money_left(subscription)), ('founding', 300.0))
                self.assertEqual(self.clock_of(subscription), (False, self.MOMENT if failed else False))
                self.assertEqual((self.told(subscription), order.liwan_refund_due_amount), (0, 0.0))

    def test_money_held_before_an_end_without_a_failed_delivery_is_not_announced(self):
        order, subscription, tx = self.confirmed_with_open_checkout()
        self.capture(tx, 1)
        self.end_by_route(subscription)
        self.hourly_run(HOURS + 1)
        self.assertEqual((self.money_left(subscription), self.announced(subscription)), (300.0, (0, 0)))
        self.assert_nothing_due(order, subscription)

    def test_the_open_money_of_an_ended_subscription_marked_at_72_hours_goes_back_in_sales(self):
        order, subscription, tx = self.confirmed_with_open_checkout()
        self.capture(tx, 1)
        self.delivery_fails(subscription)
        self.end_by_route(subscription)
        self.hourly_run(HOURS)
        self.today = subscription.founding_ends_on + timedelta(days=1)
        self.assertEqual((self.announced(subscription), subscription._liwan_refund_allowed()), ((1, 0), ALLOWED))
        self.assertEqual((self.told(subscription), order.liwan_refund_due_amount), (0, 300.0))
        self.refund_in_sales(order, 300.0)
        self.assertEqual((self.clock_of(subscription), order.liwan_refund_due_amount), ((False, False), 0.0))
        self.refund_in_sales(order, 300.0, 'GW-AGAIN', expect=422)

    # ---- giving it back ----

    def test_a_refund_in_sales_drops_the_mark_and_tells_nobody_again(self):
        order, subscription, _tx, _since = self.late_capture()
        self.assertEqual(self.ask(self.refunder, 'GET', f'{ORDERS}/{order.id}')['payment']['amount_refundable'], 300.0)
        self.refund_in_sales(order, 300.0)
        self.assertEqual(self.money_left(subscription), 0.0)
        self.assert_nothing_due(order, subscription, notices=1)
        self.hourly_run(2)
        self.assert_nothing_due(order, subscription, notices=1)
        self.refund_in_sales(order, 300.0, 'GW-AGAIN', expect=422)

    def test_a_partial_refund_in_sales_keeps_the_rest_due(self):
        self.seats.liwan_refund_amounts = 'any'
        order, subscription, _tx, since = self.late_capture()
        self.refund_in_sales(order, 100.0, 'GW-PART')
        self.hourly_run(2)
        self.assert_due(order, subscription, since, 200.0)
        self.refund_in_sales(order, 200.0, 'GW-REST')
        self.assert_nothing_due(order, subscription, notices=1)

    def test_a_payout_of_the_accountant_leaves_sales_nothing_to_give_back(self):
        self.seats.liwan_refund_amounts = 'any'
        order, subscription, tx, since = self.late_capture()
        self.paid_out(tx.payment_id, 100.0)
        self.assert_due(order, subscription, since, 200.0)
        self.refund_in_sales(order, 300.0, expect=422)
        self.paid_out(tx.payment_id, 200.0)
        # Sales knows at once; the hourly run then drops the mark.
        self.assertEqual((order.liwan_refund_due_amount, subscription._liwan_refund_allowed()), (0.0, REFUSED))
        self.refund_in_sales(order, 200.0, expect=422)
        self.hourly_run(2)
        self.assert_nothing_due(order, subscription, notices=1)

    def test_a_late_payment_cancelled_or_reset_in_the_books_is_not_offered(self):
        for method in ('action_cancel', 'action_draft'):
            with self.subTest(method=method):
                self.today = self.START
                order, subscription, tx, _since = self.late_capture()
                getattr(tx.payment_id, method)()
                self.env.invalidate_all()
                self.assertEqual(order.liwan_refund_due_amount, 0.0)
                self.refund_in_sales(order, 300.0, expect=422)
                self.hourly_run(2)
                self.assert_nothing_due(order, subscription, notices=1)

    def test_one_of_two_late_payments_cancelled_leaves_the_other_due(self):
        order, subscription, tx = self.confirmed_with_open_checkout()
        second = self.checkout(order, 300.0)
        self.end_by_route(subscription)
        since = self.capture(tx, 1)
        self.capture(second, 2)
        second.payment_id.action_cancel()
        self.assert_due(order, subscription, since, 300.0, notices=2)
        self.hourly_run(3)
        self.assert_due(order, subscription, since, 300.0, notices=2)

    def test_the_older_checkout_captured_late_is_refunded_once_and_the_books_match(self):
        """The refund is recorded on the newest payment, whose money the paid year took: it settles the older, open one."""
        self.seats.liwan_refund_amounts = 'any'
        for parts in ((300.0,), (100.0, 200.0)):
            with self.subTest(parts=parts):
                self.today = self.START
                order, subscription, older = self.confirmed_with_open_checkout(cycle='yearly')
                newer = self.checkout(order, 300.0)
                self.capture(newer, 1)
                self.today = subscription.founding_ends_on
                move = self.report_created(subscription, self.subscription_invoice(order))
                self.assertEqual(subscription._liwan_report_invoice_paid(move.id), 'applied')
                self.end_by_route(subscription)
                since, left = self.capture(older, 2), 300.0
                for number, amount in enumerate(parts):
                    self.assert_due(order, subscription, since, left)
                    self.refund_in_sales(order, amount, f'GW-{number}')
                    left -= amount
                    self.assertEqual(self.money_left(subscription), left)
                self.assert_nothing_due(order, subscription, notices=1)
                self.refund_in_sales(order, 300.0, 'GW-AGAIN', expect=422)
                refunds = newer.child_transaction_ids | older.child_transaction_ids
                self.assertEqual(sum(refunds.mapped('amount')), -300.0)
                self.assertFalse((newer | older | refunds).payment_id._liwan_open_receivables())
                self.assertEqual((move.payment_state in ('paid', 'in_payment'), move.amount_residual), (True, 0.0))
                self.assertEqual((subscription.charge_ids.settlement, subscription.charge_ids.refunded_on), ('paid', False))

    # ---- beside a period that was invoiced ----

    def paid_then_ended(self, delivery_failed=False):
        """``(order, subscription, tx)``: the first year was invoiced and paid otherwise, then the subscription ended."""
        order, subscription, tx = self.confirmed_with_open_checkout(cycle='yearly')
        self.today = subscription.founding_ends_on
        move = self.report_created(subscription, self.subscription_invoice(order))
        self.assertEqual(subscription._liwan_report_invoice_paid(move.id), 'applied')
        if delivery_failed:
            self.delivery_fails(subscription)
        self.end_by_route(subscription)
        self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('ended', 'paid'))
        return order, subscription, tx

    def test_a_paid_and_delivered_year_does_not_hold_the_mark_once_the_late_money_is_back(self):
        for by in ('sales', 'accountant'):
            with self.subTest(by=by):
                self.today = self.START
                order, subscription, tx = self.paid_then_ended()
                since = self.capture(tx, 1)
                self.assert_due(order, subscription, since, 300.0)
                if by == 'sales':
                    self.refund_in_sales(order, 300.0)
                else:
                    self.paid_out(tx.payment_id, 300.0)
                    self.assertEqual(subscription._liwan_refund_allowed(), REFUSED)
                    self.hourly_run(2)
                self.assert_nothing_due(order, subscription, notices=1)
                self.assertFalse(subscription.charge_ids.refunded_on)

    def test_late_money_beside_a_paid_charge_of_a_failed_delivery_is_due_at_once(self):
        order, subscription, tx = self.paid_then_ended(delivery_failed=True)
        since = self.capture(tx, 10)
        self.assert_due(order, subscription, since, 300.0)
        self.assertEqual(subscription.delivery_failed_at, self.MOMENT)
        # The clock of the failed delivery goes on for the charge, which the team hears of when it is over.
        for hours in (11, HOURS, HOURS + 1):
            self.hourly_run(hours)
            self.assertEqual((self.announced(subscription), self.told(subscription)), ((int(hours >= HOURS), 0), 1))
        self.assertEqual(self.clock_of(subscription), (since, self.MOMENT))
        self.assertEqual((order.liwan_refund_due_amount, subscription._liwan_refund_allowed()['allowed']), (300.0, True))

    def test_the_paid_charge_stays_due_after_the_late_money_went_back(self):
        for refunded_at in (11, HOURS + 1):
            with self.subTest(refunded_at=refunded_at):
                self.today = self.START
                order, subscription, tx = self.paid_then_ended(delivery_failed=True)
                self.capture(tx, 10)
                self.hourly_run(refunded_at)
                self.refund_in_sales(order, 300.0)
                self.hourly_run(HOURS + 2)
                self.assertEqual((bool(subscription.refund_due_at), self.announced(subscription)), (True, (1, 0)))
                self.assertEqual((subscription._liwan_refund_allowed(), order.liwan_refund_due_amount), (ALLOWED, 0.0))
                self.refund_in_sales(order, 300.0, 'GW-AGAIN', expect=422)
                charge = subscription.charge_ids
                self.assertEqual(subscription._liwan_report_invoice_refunded(charge.invoice_id), 'applied')
                self.assertEqual(self.clock_of(subscription), (False, False))

    def test_the_late_money_stays_due_after_the_paid_charge_was_refunded(self):
        for refunded_at in (11, HOURS + 1):
            with self.subTest(refunded_at=refunded_at):
                self.today = self.START
                order, subscription, tx = self.paid_then_ended(delivery_failed=True)
                self.capture(tx, 10)
                self.hourly_run(refunded_at)
                self.assertEqual(subscription._liwan_report_invoice_refunded(subscription.charge_ids.invoice_id), 'applied')
                self.hourly_run(HOURS + 2)
                self.assertEqual((bool(subscription.refund_due_at), order.liwan_refund_due_amount), (True, 300.0))
                self.refund_in_sales(order, 300.0)
                self.assertEqual((self.clock_of(subscription), self.told(subscription)), ((False, False), 1))

    def test_late_money_beside_a_paid_charge_captured_while_closed_is_told_once_it_opens(self):
        # Before the 72 hours, and after the clock already made its own mark.
        for hours in (10, HOURS + 5):
            with self.subTest(hours=hours):
                self.today = self.START
                order, subscription, tx = self.paid_then_ended(delivery_failed=True)
                self.hourly_run(hours - 1)
                self.feature('subscriptions.enabled', False)
                self.capture(tx, hours)
                self.assertEqual((order.liwan_refund_due_amount, self.told(subscription)), (300.0, 0))
                self.feature('subscriptions.enabled', True)
                self.hourly_run(HOURS + 6)
                self.hourly_run(HOURS + 7)
                self.assertEqual((self.told(subscription), self.announced(subscription)), (1, (1, 0)))

    def half_prepaid_settled_by_hand(self, delivery_failed=False):
        """``(order, subscription, late)``: half was prepaid and is on the open invoice of a period that staff settled by hand,
        then the subscription ended; ``late`` is a checkout of the other half."""
        order = self.deal('percent', 50)
        first, late = self.checkout(order, 150.0), self.checkout(order, 150.0)
        self.notify(first)
        subscription = self.opened(order)
        move = self.report_created(subscription, self.subscription_invoice(order))
        self.today = subscription.founding_ends_on
        subscription.with_user(self.boss)._liwan_manual_settle('cash', 'activate')
        self.env.invalidate_all()
        if delivery_failed:
            self.delivery_fails(subscription)
        self.end_by_route(subscription)
        self.assertEqual((move.amount_residual, subscription.charge_ids.settlement), (150.0, 'manual'))
        return order, subscription, late

    def test_money_on_a_delivered_period_settled_by_hand_does_not_hold_the_mark(self):
        order, subscription, late = self.half_prepaid_settled_by_hand()
        since = self.capture(late, 1)
        self.assert_due(order, subscription, since, 150.0)
        self.refund_in_sales(order, 150.0)
        self.assert_nothing_due(order, subscription, notices=1)
        self.hourly_run(2)
        self.assert_nothing_due(order, subscription, notices=1)

    def test_money_on_a_period_settled_by_hand_whose_delivery_failed_stays_due(self):
        order, subscription, late = self.half_prepaid_settled_by_hand(delivery_failed=True)
        since = self.capture(late, 1)
        self.assert_due(order, subscription, since, 150.0)
        self.refund_in_sales(order, 150.0)
        self.hourly_run(HOURS)
        self.assertEqual((bool(subscription.refund_due_at), self.announced(subscription)), (True, (1, 0)))
        self.assertEqual((subscription._liwan_refund_allowed(), order.liwan_refund_due_amount), (ALLOWED, 0.0))


@tagged('post_install', '-at_install', 'liwan')
class TestPaymentOnEndedWithFinance(LateCaptureMoves, FinanceDealCase):

    def test_an_open_invoice_that_takes_the_late_payment_is_told_to_the_seller_alone(self):
        for amount, left in ((345.0, 0.0), (445.0, 100.0)):
            with self.subTest(amount=amount):
                self.today = self.START
                order, subscription, tx = self.confirmed_with_open_checkout(
                    amount, lines=[self.deal_line(self.seats, 3, 115.0)],
                )
                _subscription, bill = self.first_bill(order)
                self.end_by_route(subscription)
                self.assertEqual((bill.state, bill.amount_residual), ('posted', 345.0))
                since = self.capture(tx, 1)
                self.assertEqual((bill.amount_residual, subscription.charge_ids.paid_on_ended), (0.0, True))
                self.assertEqual((self.told(subscription, 'seller'), self.money_left(subscription)), (1, left))
                # Only what the invoice did not need is told to the team and goes back in Sales.
                self.assertEqual((subscription.refund_due_at, self.told(subscription)), (since, 1) if left else (False, 0))
                self.assertEqual(order.liwan_refund_due_amount, left)
                self.assertEqual(subscription._liwan_refund_allowed(), PAYMENT_ON_ENDED)

    def test_a_late_payment_the_accountant_cancels_is_not_offered(self):
        order, subscription, tx = self.confirmed_with_open_checkout(345.0, lines=[self.deal_line(self.seats, 3, 115.0)])
        self.end_by_route(subscription)
        self.capture(tx, 1)
        self.assertEqual(order.liwan_refund_due_amount, 345.0)
        self.ask(self.accountant, 'POST', f'/api/v1/finance/payments/{tx.payment_id.id}/cancel', {})
        self.env.invalidate_all()
        self.assertEqual(order.liwan_refund_due_amount, 0.0)
        self.refund_in_sales(order, 345.0, expect=422)
