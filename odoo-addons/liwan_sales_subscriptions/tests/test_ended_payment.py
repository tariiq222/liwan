# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A prepayment captured after its subscription ended: it is due for refund at once, the team is told once and Sales may give
back what is still open of it."""
from datetime import timedelta, timezone
from unittest.mock import patch

from odoo import Command, fields
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import DealCase
from .finance_common import FinanceDealCase
from .test_adversarial import DealMoves
from .test_refund_clock import ALLOWED, HOURS, REFUSED, FailedDeliveryMoves
from odoo.addons.liwan_notify.models.mail_mail import DAILY_CEILING_PARAM
from odoo.addons.liwan_payments.tests.receipt_common import LOGGER, ReceiptMoves
from odoo.addons.liwan_sales.tests.payment_common import ORDERS
from odoo.addons.liwan_subscriptions.models.subscription_notice import (
    LiwanSubscriptionNotices,
)
from odoo.addons.liwan_subscriptions.tests.common import (
    MANAGER_ROLE,
    SUBSCRIPTIONS,
    billing_period,
    period_json,
)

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
        return outbound

    def team_mails(self):
        """The mails the team is really sent from now on, as ``(recipients, body)``: ``FailedDeliveryMoves`` sends none."""
        mails = []
        self.patch(type(self.env['liwan.subscription']), '_liwan_mail_team', LiwanSubscriptionNotices._liwan_mail_team)
        self.patch(type(self.env['liwan.entitlement.service']), '_liwan_may_act_outward', lambda service: True)

        def send(service, model, res_id, kind, recipients, subject, body, *args, **kwargs):
            mails.append((sorted(recipients), str(body)))
            return service.env['mail.mail']

        self.patch(type(self.env['liwan.mail.send']), '_liwan_send', send)
        return mails

    def arrivals(self, subscription):
        """How many arrivals of late money the log of ``subscription`` holds."""
        return len(subscription.log_ids.filtered(lambda row: (row.kind, row.trigger) == ('refund_due', 'system')))

    def refund_in_sales(self, order, amount, reference='GW-LATE', expect=200):
        response = self.api_as(self.refunder, 'POST', f'{ORDERS}/{order.id}/refunds', {'amount': amount, 'reference': reference})
        self.assertEqual(response.status_code, expect, response.text)
        self.env.invalidate_all()

    def assert_due(self, order, subscription, since, amount, notices=1):
        self.assertEqual(self.facts(order, subscription), {
            'refund_due_at': since, 'team_notices': notices, 'refundable_in_sales': amount, 'refund': PAYMENT_ON_ENDED,
        })

    def assert_nothing_due(self, order, subscription, notices=0, marked=False):
        """Nothing goes back. The mark stays (``marked``, its moment) when no refund was recorded or reported."""
        self.assertEqual(self.facts(order, subscription), {
            'refund_due_at': marked, 'team_notices': notices, 'refundable_in_sales': 0.0, 'refund': REFUSED,
        })


@tagged('post_install', '-at_install', 'liwan')
class TestPaymentOnEnded(ReceiptMoves, LateCaptureMoves, DealCase):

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
        # The payout does not drop the mark, and neither does the hourly run.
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

    def assert_handed_over_late(self, refusal, order, subscription, tx):
        """The refused hand-over of ``tx``, whose order is cancelled, is tried by every run; once it may be, the money is due and told."""
        self.finish_due()
        self.assert_recorded(tx, 300.0)
        self.assertEqual((order.state, tx.liwan_invoice_cause, self.told(subscription)), ('cancel', 'follow_up', 0))
        refusal['on'] = False
        self.moment = self.MOMENT + timedelta(hours=3)
        self.finish_due()
        self.finish_due()
        self.assertEqual((tx.payment_id.liwan_subscription_id, tx.liwan_invoice_cause), (subscription, False))
        self.assert_due(order, subscription, self.moment, 300.0)

    @mute_logger(LOGGER)
    def test_a_hand_over_refused_on_a_cancelled_order_is_retried_until_it_is_due_and_told(self):
        order, subscription, tx = self.confirmed_with_open_checkout()
        self.end_by_route(subscription)
        self.act(self.boss, order.id, 'cancel')
        refusal = self.refuse('sale.order', '_liwan_prepay_subscription')
        self.capture(tx, 1)
        self.assert_handed_over_late(refusal, order, subscription, tx)

    @mute_logger(LOGGER)
    def test_a_refused_hand_over_outlives_the_cancellation_of_its_order(self):
        order, subscription, tx = self.confirmed_with_open_checkout()
        self.end_by_route(subscription)
        refusal = self.refuse('sale.order', '_liwan_prepay_subscription')
        self.capture(tx, 1)
        self.act(self.boss, order.id, 'cancel')
        self.assert_handed_over_late(refusal, order, subscription, tx)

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

    def test_two_captures_while_subscriptions_is_closed_are_told_by_one_notice(self):
        order, subscription, tx = self.confirmed_with_open_checkout()
        second = self.checkout(order, 300.0)
        self.end_by_route(subscription)
        self.feature('subscriptions.enabled', False)
        since = self.capture(tx, 1)
        self.capture(second, 2)
        self.feature('subscriptions.enabled', True)
        self.hourly_run(3)
        self.hourly_run(4)
        self.assert_due(order, subscription, since, 600.0)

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
        self.refund_in_sales(order, 300.0, expect=403)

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

    def test_a_late_capture_recorded_from_another_company_tells_only_the_team_of_its_own(self):
        other = self.env['res.company'].create({'name': 'Another company'})
        stranger = self.dealer('late_stranger', 'liwan_sales.role_sales_manager', MANAGER_ROLE, company=other)
        stranger.email = 'stranger@example.sa'
        self.seller.email, self.boss.email = 'late.seller@example.sa', 'late.boss@example.sa'
        order, subscription, tx = self.confirmed_with_open_checkout()
        order.partner_id.email = 'late.customer@example.sa'
        self.end_by_route(subscription)
        mails = self.team_mails()
        self.moment = self.MOMENT + timedelta(hours=1)
        elsewhere = tx.with_context(allowed_company_ids=other.ids)
        self.assertEqual(elsewhere.env.company, other)
        elsewhere._process('paymob', self.paymob_notification(tx, 30000))
        elsewhere._post_process()
        self.assert_due(order, subscription, self.moment, 300.0)
        team = subscription._liwan_team()
        self.assertTrue({self.seller, self.boss} <= set(team))
        self.assertNotIn(stranger, team)
        rung = self.env['mail.message'].search([
            ('model', '=', 'liwan.subscription'), ('res_id', '=', subscription.id), ('liwan_subscriptions_event', '=', 'payment_on_ended'),
        ]).partner_ids
        self.assertEqual(rung, team.partner_id)
        self.assertEqual([recipients for recipients, _body in mails], [sorted(email for email in team.mapped('email') if email)])
        self.assertNotIn('late.customer@example.sa', mails[0][0])
        self.assertFalse(self.told(subscription, 'customer') + self.told(subscription, 'seller'))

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
        self.assertEqual((order.liwan_refund_due_amount, subscription._liwan_refund_allowed()), (0.0, REFUSED))
        self.refund_in_sales(order, 200.0, expect=422)
        self.hourly_run(2)
        self.assert_nothing_due(order, subscription, notices=1, marked=since)

    def test_a_payout_undone_by_the_accountant_makes_the_money_due_again(self):
        for undo in ('unallocated', 'cancelled'):
            with self.subTest(undo=undo):
                self.today = self.START
                order, subscription, tx, since = self.late_capture()
                payout = self.paid_out(tx.payment_id, 300.0)
                self.hourly_run(2)
                self.assert_nothing_due(order, subscription, notices=1, marked=since)
                if undo == 'cancelled':
                    payout.action_cancel()
                else:
                    payout.move_id.line_ids.remove_move_reconcile()
                self.hourly_run(3)
                self.assert_due(order, subscription, since, 300.0)

    def test_a_payout_undone_after_a_refund_cleared_the_mark_is_marked_and_told_again(self):
        for undo in ('unallocated', 'cancelled'):
            with self.subTest(undo=undo):
                self.today = self.START
                order, subscription, first = self.confirmed_with_open_checkout()
                second = self.checkout(order, 300.0)
                self.end_by_route(subscription)
                self.capture(first, 1)
                self.capture(second, 2)
                payout = self.paid_out(first.payment_id, 300.0)
                self.refund_in_sales(order, 300.0)
                self.hourly_run(3)
                self.assert_nothing_due(order, subscription, notices=2)
                if undo == 'cancelled':
                    payout.action_cancel()
                else:
                    payout.move_id.line_ids.remove_move_reconcile()
                self.hourly_run(4)
                self.assert_due(order, subscription, self.moment, 300.0, notices=3)
                since = self.moment
                self.hourly_run(5)
                self.assert_due(order, subscription, since, 300.0, notices=3)
                self.refund_in_sales(order, 300.0, 'GW-REOPENED')
                self.hourly_run(6)
                self.assert_nothing_due(order, subscription, notices=3)

    def test_older_money_that_opens_again_after_a_late_payment_is_marked_too(self):
        order, subscription, early = self.confirmed_with_open_checkout()
        late = self.checkout(order, 300.0)
        self.capture(early, 1)
        self.end_by_route(subscription)
        self.capture(late, 2)
        payout = self.paid_out(early.payment_id, 300.0)
        self.refund_in_sales(order, 300.0)
        self.hourly_run(3)
        self.assert_nothing_due(order, subscription, notices=1)
        payout.move_id.line_ids.remove_move_reconcile()
        self.hourly_run(4)
        self.assert_due(order, subscription, self.moment, 300.0, notices=2)

    def test_a_late_payment_cancelled_by_mistake_is_due_again_once_it_is_posted(self):
        order, subscription, tx, since = self.late_capture()
        tx.payment_id.action_cancel()
        self.hourly_run(2)
        self.assert_nothing_due(order, subscription, notices=1, marked=since)
        tx.payment_id.action_draft()
        tx.payment_id.action_post()
        self.hourly_run(3)
        self.assert_due(order, subscription, since, 300.0)

    def test_money_held_before_the_end_goes_back_with_the_late_money(self):
        """300 was open when the subscription ended and 300 arrived late: Sales offers 600. By default a refund is all of it or
        nothing; where the tenant allows any part, 300 may go back alone."""
        order, subscription, tx = self.confirmed_with_open_checkout()
        late = self.checkout(order, 300.0)
        self.capture(tx, 1)
        self.end_by_route(subscription)
        self.assertEqual(order.liwan_refund_due_amount, 0.0)
        since = self.capture(late, 2)
        self.assert_due(order, subscription, since, 600.0)
        response = self.api_as(self.refunder, 'POST', f'{ORDERS}/{order.id}/refunds', {'amount': 300.0, 'reference': 'GW-ONE'})
        body = response.json()
        self.assertEqual((response.status_code, body['code'], body['field']), (422, 'invalid', 'amount'))
        self.assertIn('whole amount due at once', body['message'])
        self.assert_due(order, subscription, since, 600.0)
        self.seats.liwan_refund_amounts = 'any'
        self.refund_in_sales(order, 300.0)
        self.assert_due(order, subscription, since, 300.0)

    def test_a_late_payment_cancelled_or_reset_in_the_books_is_not_offered(self):
        for method in ('action_cancel', 'action_draft'):
            with self.subTest(method=method):
                self.today = self.START
                order, subscription, tx, since = self.late_capture()
                getattr(tx.payment_id, method)()
                self.env.invalidate_all()
                self.assertEqual(order.liwan_refund_due_amount, 0.0)
                self.refund_in_sales(order, 300.0, expect=422)
                self.hourly_run(2)
                self.assert_nothing_due(order, subscription, notices=1, marked=since)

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
                    self.hourly_run(2)
                self.assert_nothing_due(order, subscription, notices=1, marked=since if by == 'accountant' else False)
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

    def test_the_reason_follows_what_is_left_once_the_late_money_went_back(self):
        order, subscription, tx = self.paid_then_ended(delivery_failed=True)
        self.capture(tx, 10)
        self.assertEqual(self.facts(order, subscription)['refund'], PAYMENT_ON_ENDED)
        self.refund_in_sales(order, 300.0)
        self.assertEqual((bool(subscription.refund_due_at), subscription._liwan_refund_allowed()), (True, ALLOWED))

    def test_late_money_given_back_while_closed_is_not_announced_beside_a_paid_charge(self):
        order, subscription, tx = self.paid_then_ended(delivery_failed=True)
        self.feature('subscriptions.enabled', False)
        self.capture(tx, 10)
        self.refund_in_sales(order, 300.0)
        self.feature('subscriptions.enabled', True)
        self.hourly_run(11)
        self.assertEqual((self.told(subscription), bool(subscription.refund_due_at)), (0, True))
        self.hourly_run(HOURS)
        self.assertEqual((self.told(subscription), self.announced(subscription)), (0, (1, 0)))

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
                # Refunded before the 72 hours, that period is nothing the failed delivery still owes: only the late money is.
                early = refunded_at < HOURS
                self.assertEqual(self.announced(subscription), (int(not early), 0))
                self.assertEqual(self.facts(order, subscription)['refund'], PAYMENT_ON_ENDED if early else ALLOWED)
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
        subscription.with_user(self.boss)._liwan_manual_settle('cash', 'activate', *billing_period(subscription.founding_ends_on))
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


class BilledDealMoves(LateCaptureMoves, FinanceDealCase):

    def billed_with_open_checkout(self, amount, delivery_failed=False):
        """``(order, subscription, tx, bill)``: the first bill of 345 is open when the subscription ends."""
        order, subscription, tx = self.confirmed_with_open_checkout(amount, lines=[self.deal_line(self.seats, 3, 115.0)])
        _subscription, bill = self.first_bill(order)
        if delivery_failed:
            self.delivery_fails(subscription)
        self.end_by_route(subscription)
        self.assertEqual((bill.state, bill.amount_residual), ('posted', 345.0))
        return order, subscription, tx, bill

    def receipt(self, order, bill, amount):
        """A receipt of ``amount`` that the accountant records and allocates to ``bill``, by the Finance routes."""
        journal = self.env['account.payment'].search([('partner_id', '=', order.partner_id.id)], limit=1).journal_id or self.paymob.journal_id
        payment = self.ask(self.accountant, 'POST', '/api/v1/finance/payments/standalone', {
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': order.partner_id.id, 'amount': amount,
            'payment_date': fields.Date.to_string(fields.Date.today()), 'journal_id': journal.id,
        }, expect=201)
        self.ask(self.accountant, 'POST', f"/api/v1/finance/payments/{payment['id']}/allocate", {'invoice_ids': bill.ids})
        self.env.invalidate_all()


@tagged('post_install', '-at_install', 'liwan')
class TestPaymentOnEndedWithFinance(BilledDealMoves):

    def credited(self, order, bill, amount):
        """A posted credit of ``amount`` to the customer, allocated to ``bill``."""
        credit = self.env['account.move'].create({
            'move_type': 'out_refund', 'partner_id': order.partner_id.id, 'currency_id': bill.currency_id.id, 'invoice_date': bill.invoice_date,
            'invoice_line_ids': [Command.create({'name': 'Goodwill', 'quantity': 1, 'price_unit': amount, 'tax_ids': []})],
        })
        credit.action_post()
        (credit | bill).line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable').reconcile()
        self.env.invalidate_all()

    def test_an_open_bill_completed_by_the_late_payment_is_due_and_told_to_the_team_once(self):
        for amount, left in ((345.0, 0.0), (445.0, 100.0)):
            for failed in (False, True):
                with self.subTest(amount=amount, failed=failed):
                    self.today = self.START
                    order, subscription, tx, bill = self.billed_with_open_checkout(amount, failed)
                    since = self.capture(tx, 1)
                    self.assertEqual((bill.amount_residual, subscription.charge_ids.paid_on_ended), (0.0, True))
                    self.assertEqual(self.money_left(subscription), left)
                    # Sales offers only what the bill did not need: the rest is Finance's to give back.
                    self.assert_due(order, subscription, since, left)
                    self.hourly_run(2)
                    self.hourly_run(HOURS + 1)
                    self.assert_due(order, subscription, since, left)
                    self.assertEqual((self.told(subscription, 'seller'), self.announced(subscription)), (0, (0, 0)))
                    self.assertEqual(subscription._liwan_report_invoice_refunded(bill.id), 'applied')
                    self.assertEqual(bool(subscription.refund_due_at), bool(left))

    def test_an_archived_seller_leaves_the_team_to_hear_of_it(self):
        _order, subscription, tx, _bill = self.billed_with_open_checkout(345.0)
        self.seller.active = False
        self.capture(tx, 1)
        rung = self.env['mail.message'].search([
            ('model', '=', 'liwan.subscription'), ('res_id', '=', subscription.id), ('liwan_subscriptions_event', '=', 'payment_on_ended'),
        ]).partner_ids
        self.assertIn(self.boss.partner_id, rung)
        self.assertNotIn(self.seller.partner_id, rung)

    def test_a_bill_half_paid_late_and_completed_afterwards_stays_due(self):
        for by in ('checkout', 'receipt', 'credit'):
            with self.subTest(by=by):
                self.today = self.START
                order, subscription, tx, bill = self.billed_with_open_checkout(172.5, delivery_failed=True)
                second = self.checkout(order, 172.5)
                since = self.capture(tx, 1)
                self.assertEqual((bill.amount_residual, self.clock_of(subscription)), (172.5, (since, False)))
                self.assert_due(order, subscription, since, 0.0)
                if by == 'checkout':
                    self.capture(second, 2)
                elif by == 'receipt':
                    self.receipt(order, bill, 172.5)
                else:
                    self.credited(order, bill, 172.5)
                self.assertEqual((bill.amount_residual, subscription.charge_ids.paid_on_ended), (0.0, True))
                self.hourly_run(3)
                self.hourly_run(HOURS + 1)
                # The gateway's second payment is told as it is handed over; Finance completes a bill whose mark stands already.
                arrived = 2 if by == 'checkout' else 1
                self.assert_due(order, subscription, since, 0.0, notices=arrived)
                self.assertEqual(self.arrivals(subscription), arrived)
                # The seller is one of the team, and hears alone of what the team is not told again.
                self.assertEqual(self.told(subscription, 'seller'), 2 - arrived)
                self.assertEqual(subscription._liwan_report_invoice_refunded(bill.id), 'applied')
                self.assertFalse(subscription.refund_due_at)

    def half_prepaid_bill(self, delivery_failed=False):
        """``(order, subscription, bill)``: half of the first bill of 345 was prepaid when the subscription ended."""
        order = self.deal('percent', 50, lines=[self.deal_line(self.seats, 3, 115.0)])
        self.notify(self.checkout(order, 172.5))
        subscription, bill = self.first_bill(order)
        if delivery_failed:
            self.delivery_fails(subscription)
        self.end_by_route(subscription)
        self.assertEqual((bill.amount_residual, subscription.charge_ids.settlement), (172.5, False))
        return order, subscription, bill

    def paid_by_link(self, bill, hours):
        """The customer pays what is left of ``bill`` from its own pay link, ``hours`` after ``MOMENT``."""
        self.capture(self.paymob_transaction(bill.amount_residual, invoice_ids=[Command.set(bill.ids)], partner_id=bill.partner_id.id), hours)
        self.assertEqual(bill.amount_residual, 0.0)

    def test_the_other_half_of_a_bill_paid_late_from_its_own_link_is_told_to_the_seller_once(self):
        order, subscription, tx, bill = self.billed_with_open_checkout(172.5)
        since = self.capture(tx, 1)
        self.assertEqual((self.told(subscription), self.told(subscription, 'seller')), (1, 0))
        self.paid_by_link(bill, 2)
        self.hourly_run(3)
        self.run_billing()
        self.assert_due(order, subscription, since, 0.0)
        self.assertEqual(self.told(subscription, 'seller'), 1)

    def test_a_bill_paid_from_its_own_link_after_the_72_hours_is_told_to_the_seller_once(self):
        order, subscription, bill = self.half_prepaid_bill(delivery_failed=True)
        self.hourly_run(HOURS)
        since = subscription.refund_due_at
        self.assertEqual((self.announced(subscription), self.told(subscription, 'seller')), ((1, 0), 0))
        self.paid_by_link(bill, HOURS + 1)
        self.hourly_run(HOURS + 2)
        self.run_billing()
        self.assert_due(order, subscription, since, 0.0, notices=0)
        self.assertEqual((self.announced(subscription), self.told(subscription, 'seller')), ((1, 0), 1))

    def test_a_credit_on_a_bill_half_paid_before_the_end_is_told_once_and_claims_no_arrival(self):
        self.seller.email = 'late.seller@example.sa'
        order, subscription, bill = self.half_prepaid_bill()
        mails = self.team_mails()
        self.moment = self.MOMENT + timedelta(hours=1)
        self.credited(order, bill, 172.5)
        self.hourly_run(2)
        self.assert_due(order, subscription, self.MOMENT + timedelta(hours=1), 0.0)
        [(_recipients, body)] = mails
        self.assertIn('has ended and holds a payment that is due for refund', body)
        self.assertNotIn('arrived', body)
        self.assertNotIn('وصلت', body)

    def test_a_credit_after_the_clock_made_the_mark_is_not_told_as_a_late_payment(self):
        order, subscription, bill = self.half_prepaid_bill(delivery_failed=True)
        self.hourly_run(HOURS)
        self.assertEqual((self.announced(subscription), self.told(subscription)), ((1, 0), 0))
        since = subscription.refund_due_at
        self.credited(order, bill, 172.5)
        self.hourly_run(HOURS + 1)
        self.assertTrue(subscription.charge_ids.paid_on_ended)
        self.assert_due(order, subscription, since, 0.0, notices=0)

    # ---- a period settled by hand ----

    def settle_by_route(self, subscription, period, expect=200):
        """The answer to staff who activate ``subscription`` by hand and name ``period``."""
        body = {'reason': 'paid at the counter', **period_json(period)}
        answer = self.ask(self.boss, 'POST', f'{SUBSCRIPTIONS}/{subscription.id}/activate', body, expect=expect)
        self.env.invalidate_all()
        return answer

    def settled_by_hand(self, prepaid, delivery=()):
        """``(order, subscription, bill)``: the first bill of 345, half ``prepaid`` or not, is open although staff activated the
        subscription by hand; ``delivery`` is reported before it ends."""
        order = self.deal('percent', 50, lines=[self.deal_line(self.seats, 3, 115.0)])
        if prepaid:
            self.notify(self.checkout(order, 172.5))
        else:
            self.act(self.boss, order.id, 'confirm')
        subscription, bill = self.first_bill(order)
        self.settle_by_route(subscription, billing_period(subscription.founding_ends_on))
        for number, state in enumerate(delivery):
            reported = (self.MOMENT + timedelta(minutes=number)).replace(tzinfo=timezone.utc)
            self.assertTrue(subscription._liwan_apply_delivery(state, reported)['applied'])
            self.hourly_run(0)
        self.end_by_route(subscription)
        self.assertEqual((subscription.charge_ids.settlement, bill.amount_residual), ('manual', 172.5 if prepaid else 345.0))
        return order, subscription, bill

    def test_what_pays_the_bill_of_a_delivered_period_settled_by_hand_is_not_late_money(self):
        # An earlier failure that was delivered since counts for nothing, also when a new report is pending at the end.
        redelivered = ('failed', 'delivered', 'pending')
        for by, prepaid, delivery in (
            ('receipt', True, ('delivered',)), ('credit', True, ('delivered',)), ('receipt', False, ('delivered',)), ('receipt', True, redelivered),
        ):
            with self.subTest(by=by, prepaid=prepaid, delivery=delivery):
                self.today, self.moment = self.START, self.MOMENT
                order, subscription, bill = self.settled_by_hand(prepaid, delivery)
                (self.receipt if by == 'receipt' else self.credited)(order, bill, bill.amount_residual)
                charge = subscription.charge_ids
                self.assertEqual((bill.amount_residual, charge.settlement, charge.paid_on_ended), (0.0, 'paid', False))
                self.hourly_run(HOURS + 1)
                self.assert_nothing_due(order, subscription)
                self.assertEqual(self.arrivals(subscription), 0)

    def test_what_pays_the_bill_of_a_period_settled_by_hand_whose_delivery_failed_is_due(self):
        for delivery in (('failed',), ('failed', 'pending')):
            for prepaid, hours in ((True, 1), (False, 1), (False, HOURS + 1)):
                with self.subTest(delivery=delivery, prepaid=prepaid, hours=hours):
                    self.today, self.moment = self.START, self.MOMENT
                    order, subscription, bill = self.settled_by_hand(prepaid, delivery)
                    self.hourly_run(hours)
                    # With nothing held the clock stopped after its 72 hours; the delivery had failed all the same.
                    self.assertEqual(bool(subscription.delivery_failed_at), hours == 1)
                    self.receipt(order, bill, bill.amount_residual)
                    self.assert_due(order, subscription, self.moment, 0.0)

    def allocated(self, tx, bill):
        """The accountant allocates the 172.5 of ``tx`` to ``bill`` of 345, which stays half open."""
        self.ask(self.accountant, 'POST', f'/api/v1/finance/payments/{tx.payment_id.id}/allocate', {'invoice_ids': bill.ids})
        self.env.invalidate_all()
        self.assertEqual(bill.amount_residual, 172.5)

    def test_late_money_the_accountant_allocates_to_a_bill_settled_by_hand_stays_due_after_a_failed_delivery(self):
        order, subscription, bill = self.settled_by_hand(prepaid=False, delivery=('failed',))
        late, other = self.checkout(order, 172.5), self.checkout(order, 172.5)
        since = self.capture(late, 1)
        self.assertEqual(self.clock_of(subscription), (since, False))
        self.allocated(late, bill)
        self.assertEqual((subscription.charge_ids.settlement, self.money_left(subscription)), ('manual', 0.0))
        self.assertEqual(self.ask(self.boss, 'GET', f'{SUBSCRIPTIONS}/{subscription.id}')['refund'], ALLOWED)
        self.capture(other, 2)
        self.refund_in_sales(order, 172.5)
        self.hourly_run(3)
        self.assertEqual(self.facts(order, subscription), {
            'refund_due_at': since, 'team_notices': 2, 'refundable_in_sales': 0.0, 'refund': ALLOWED,
        })
        # What completes the bill that holds the late money is no news.
        self.receipt(order, bill, 172.5)
        self.assertTrue(subscription.charge_ids.paid_on_ended)
        self.assert_due(order, subscription, since, 0.0, notices=2)

    def test_late_money_allocated_to_a_bill_settled_by_hand_while_closed_is_told_once_it_opens(self):
        order, subscription, bill = self.settled_by_hand(prepaid=False, delivery=('failed',))
        late = self.checkout(order, 172.5)
        self.feature('subscriptions.enabled', False)
        since = self.capture(late, 1)
        self.allocated(late, bill)
        self.hourly_run(2)
        self.assertEqual((self.clock_of(subscription), self.told(subscription)), ((since, False), 0))
        self.feature('subscriptions.enabled', True)
        self.hourly_run(3)
        self.hourly_run(4)
        self.assertEqual(self.facts(order, subscription), {
            'refund_due_at': since, 'team_notices': 1, 'refundable_in_sales': 0.0, 'refund': ALLOWED,
        })

    def test_a_payout_undone_onto_a_bill_settled_by_hand_after_the_mark_was_cleared_is_due_again(self):
        order, subscription, bill = self.settled_by_hand(prepaid=False, delivery=('failed',))
        late, other = self.checkout(order, 172.5), self.checkout(order, 172.5)
        self.capture(late, 1)
        payout = self.paid_out(late.payment_id, 172.5)
        self.capture(other, 2)
        self.refund_in_sales(order, 172.5)
        self.hourly_run(3)
        self.assert_nothing_due(order, subscription, notices=2)
        # The bank rejects the payout, and the accountant puts the money on the open bill.
        self.ask(self.accountant, 'POST', f'/api/v1/finance/payments/{payout.id}/unallocate', {})
        self.allocated(late, bill)
        self.hourly_run(4)
        since = self.moment
        self.hourly_run(5)
        self.assertEqual(self.facts(order, subscription), {
            'refund_due_at': since, 'team_notices': 3, 'refundable_in_sales': 0.0, 'refund': ALLOWED,
        })

    def test_a_bill_paid_after_the_late_money_was_returned_by_hand_is_told_again(self):
        for failed in (False, True):
            with self.subTest(failed=failed):
                self.today = self.START
                order, subscription, tx, bill = self.billed_with_open_checkout(172.5, failed)
                since = self.capture(tx, 1)
                self.ask(self.accountant, 'POST', f'/api/v1/finance/payments/{tx.payment_id.id}/unallocate', {})
                self.paid_out(tx.payment_id, 172.5)
                self.hourly_run(2)
                self.assertEqual(bill.amount_residual, 345.0)
                self.assert_nothing_due(order, subscription, notices=1, marked=since)
                self.receipt(order, bill, 345.0)
                self.assert_due(order, subscription, since, 0.0, notices=2)
                self.hourly_run(3)
                self.assert_due(order, subscription, since, 0.0, notices=2)

    # ---- the period a settlement names ----

    def test_a_capture_after_the_end_for_a_period_that_is_over_is_due_and_told(self):
        for by_hand in (False, True):
            with self.subTest(by_hand=by_hand):
                self.today = self.START
                order, subscription, tx = self.confirmed_with_open_checkout(345.0, lines=[self.deal_line(self.seats, 3, 115.0)])
                _subscription, bill = self.first_bill(order)
                first = billing_period(subscription.founding_ends_on)
                if by_hand:
                    self.settle_by_route(subscription, first)
                self.end_by_route(subscription)
                self.today = first[1] + timedelta(days=5)
                since = self.capture(tx, 1)
                # The open bill takes it; one of a period settled by hand does not, so Sales gives it back.
                left = 345.0 if by_hand else 0.0
                charge = subscription.charge_ids
                self.assertEqual((bill.amount_residual, charge.settlement, charge.paid_on_ended), (left, 'manual' if by_hand else 'paid', not by_hand))
                self.assertEqual((charge.period_start, charge.period_end), first)
                self.assert_due(order, subscription, since, left)
                self.assertEqual(subscription.status, 'ended')

    def test_a_capture_after_a_settlement_refused_for_its_period_is_due_and_told(self):
        order, subscription, tx = self.confirmed_with_open_checkout(345.0, lines=[self.deal_line(self.seats, 3, 115.0)])
        _subscription, bill = self.first_bill(order)
        refusal = self.settle_by_route(subscription, billing_period(subscription.founding_ends_on, 1), expect=409)
        self.assertEqual(refusal['details']['reason'], 'period_changed')
        self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('founding', False))
        self.end_by_route(subscription)
        since = self.capture(tx, 1)
        self.assertEqual((bill.amount_residual, subscription.charge_ids.paid_on_ended), (0.0, True))
        self.assert_due(order, subscription, since, 0.0)

    def test_late_money_after_an_activation_that_named_a_later_period_is_due_and_told(self):
        for failed in (False, True):
            with self.subTest(failed=failed):
                self.today = self.START
                order, subscription, tx = self.confirmed_with_open_checkout(172.5, lines=[self.deal_line(self.seats, 3, 115.0)])
                _subscription, bill = self.first_bill(order)
                self.hourly_run(0)
                self.today = subscription.grace_ends_on + timedelta(days=1)
                self.hourly_run(0)
                self.assertEqual(subscription.status, 'suspended')
                later = billing_period(self.today)
                self.assertGreater(later[0], subscription.founding_ends_on)
                self.settle_by_route(subscription, later)
                charge = subscription.charge_ids
                self.assertEqual((charge.settlement, charge.period_start, charge.period_end), ('manual', *later))
                if failed:
                    self.delivery_fails(subscription)
                self.end_by_route(subscription)
                since = self.capture(tx, 1)
                self.assert_due(order, subscription, since, 172.5)
                # On the bill of that period it stays due only behind the failed delivery.
                self.allocated(tx, bill)
                self.assertEqual(self.facts(order, subscription), {
                    'refund_due_at': since, 'team_notices': 1, 'refundable_in_sales': 0.0, 'refund': ALLOWED if failed else REFUSED,
                })

    # ---- a payout that comes back ----

    def test_a_payout_the_accountant_unallocates_after_the_mark_was_cleared_is_due_again(self):
        order, subscription, first = self.confirmed_with_open_checkout()
        second = self.checkout(order, 300.0)
        self.end_by_route(subscription)
        self.capture(first, 1)
        self.capture(second, 2)
        payout = self.paid_out(first.payment_id, 300.0)
        self.refund_in_sales(order, 300.0)
        self.assert_nothing_due(order, subscription, notices=2)
        self.ask(self.accountant, 'POST', f'/api/v1/finance/payments/{payout.id}/unallocate', {})
        self.env.invalidate_all()
        self.hourly_run(3)
        self.assert_due(order, subscription, self.moment, 300.0, notices=3)

    # ---- a team mail that cannot be sent ----

    def test_a_team_mail_that_cannot_be_sent_never_undoes_the_payment(self):
        self.seller.email = 'late.seller@example.sa'
        self.patch(type(self.env['liwan.subscription']), '_liwan_mail_team', LiwanSubscriptionNotices._liwan_mail_team)
        self.patch(type(self.env['liwan.entitlement.service']), '_liwan_may_act_outward', lambda service: True)
        self.patch(type(self.env['liwan.mail.send']), '_liwan_sender', lambda service: 'Liwan <no-reply@example.sa>')
        for by in ('capture', 'receipt'):
            with self.subTest(by=by):
                self.today = self.START
                self.env['ir.config_parameter'].set_param(DAILY_CEILING_PARAM, '0')
                order, subscription, tx, bill = self.billed_with_open_checkout(345.0)
                self.env['ir.config_parameter'].set_param(DAILY_CEILING_PARAM, 'many')
                self.moment = self.MOMENT + timedelta(hours=1)
                with self.assertLogs('odoo.addons.liwan_subscriptions.models.subscription_notice', 'WARNING'):
                    if by == 'capture':
                        self.capture(tx, 1)
                    else:
                        self.receipt(order, bill, 345.0)
                self.assertEqual(bill.amount_residual, 0.0)
                self.assert_due(order, subscription, self.moment, 0.0)

    def test_a_bill_paid_to_the_accountant_after_the_end_tells_the_team_with_its_mail(self):
        self.seller.email = 'late.seller@example.sa'
        order, subscription, _tx, bill = self.billed_with_open_checkout(345.0)
        mails = self.team_mails()
        self.moment = self.MOMENT + timedelta(hours=1)
        self.receipt(order, bill, 345.0)
        self.assert_due(order, subscription, self.moment, 0.0)
        self.assertEqual(['late.seller@example.sa' in recipients for recipients, _body in mails], [True])

    def test_a_late_payment_the_accountant_cancels_is_not_offered(self):
        order, subscription, tx = self.confirmed_with_open_checkout(345.0, lines=[self.deal_line(self.seats, 3, 115.0)])
        self.end_by_route(subscription)
        self.capture(tx, 1)
        self.assertEqual(order.liwan_refund_due_amount, 345.0)
        self.ask(self.accountant, 'POST', f'/api/v1/finance/payments/{tx.payment_id.id}/cancel', {})
        self.env.invalidate_all()
        self.assertEqual(order.liwan_refund_due_amount, 0.0)
        self.refund_in_sales(order, 345.0, expect=422)


@tagged('post_install', '-at_install', 'liwan')
class TestPaymentOfAServedPeriod(BilledDealMoves):
    """Late payments of the real checkouts of a deal whose first bill of 345 a cheque had covered in its grace: the period was
    served, so what settles it is not owed back, and what is open is."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['liwan.finance.settings']._liwan_ensure(cls.company).module_cheques = True
        cls.cheques = cls.env['account.journal']._liwan_setup_cheque_journal()

    def record_cheque(self, bill):
        cheque = self.env['account.payment'].create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': bill.partner_id.id, 'date': self.today,
            'amount': bill.amount_residual, 'journal_id': self.cheques.id,
            'payment_method_line_id': self.cheques.inbound_payment_method_line_ids.filtered(lambda line: line.code == 'manual')[:1].id,
            'liwan_is_cheque': True, 'liwan_cheque_number': f'CH-{bill.id}', 'liwan_cheque_bank_name': 'Drawer Bank',
        })
        cheque.action_post()
        (cheque.move_id | bill).line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable').reconcile()
        self.env.invalidate_all()
        return cheque

    def bounce(self, cheque):
        cheque._liwan_bounce_cheque(self.today, 'Returned')
        self.env.invalidate_all()

    def served(self, *amounts, cheque_stays=False):
        """``(order, subscription, checkouts, bill, cheque)``: the subscription ended while the bill was open, or while the cheque
        still covered it; the customer had opened a checkout of each of ``amounts``."""
        self.today, self.moment = self.START, self.MOMENT
        order, subscription, first = self.confirmed_with_open_checkout(amounts[0], lines=[self.deal_line(self.seats, 3, 115.0)])
        checkouts = [first, *(self.checkout(order, amount) for amount in amounts[1:])]
        _subscription, bill = self.first_bill(order)
        cheque = self.record_cheque(bill)
        self.assertTrue(subscription.charge_ids.liwan_clock_resumes_on)
        if not cheque_stays:
            self.bounce(cheque)
        self.end_by_route(subscription)
        self.assertEqual((bill.state, bill.amount_residual), ('posted', 0.0 if cheque_stays else 345.0))
        return order, subscription, checkouts, bill, cheque

    def allocation(self, tx, action, **body):
        self.ask(self.accountant, 'POST', f'/api/v1/finance/payments/{tx.payment_id.id}/{action}', body)
        self.env.invalidate_all()

    def told_owed(self, subscription):
        """How often the seller was told that the invoice the subscription still owed was paid."""
        return self.env['liwan.subscription.notice'].search_count([
            ('subscription_id', '=', subscription.id), ('kind', '=', 'owed_invoice_paid'), ('audience', '=', 'seller'),
        ])

    def test_late_money_taken_off_the_served_period_again_is_due_and_offered_in_sales(self):
        for amount, settles in ((345.0, 1), (172.5, 0)):
            for paid_in_cash in (False, True):
                with self.subTest(amount=amount, paid_in_cash=paid_in_cash):
                    order, subscription, [tx], bill, _cheque = self.served(amount)
                    self.capture(tx, 1)
                    self.hourly_run(2)
                    self.assertEqual(bill.amount_residual, 345.0 - amount)
                    self.assert_nothing_due(order, subscription)
                    self.assertEqual((self.arrivals(subscription), self.told_owed(subscription)), (0, settles))
                    self.allocation(tx, 'unallocate')
                    self.moment = self.MOMENT + timedelta(hours=3)
                    if paid_in_cash:
                        self.receipt(order, bill, 345.0)
                    self.hourly_run(3)
                    self.assert_due(order, subscription, self.moment, amount)
                    self.hourly_run(4)
                    self.assert_due(order, subscription, self.MOMENT + timedelta(hours=3), amount)
                    self.refund_in_sales(order, amount)
                    self.hourly_run(5)
                    self.assert_nothing_due(order, subscription, notices=1)

    def test_a_mark_goes_when_the_money_it_stands_for_settles_the_served_period(self):
        order, subscription, [tx], bill, cheque = self.served(345.0, cheque_stays=True)
        since = self.capture(tx, 1)
        self.assert_due(order, subscription, since, 345.0)
        self.bounce(cheque)
        self.allocation(tx, 'allocate', invoice_ids=bill.ids)
        self.assertEqual((bill.amount_residual, subscription.charge_ids.settlement), (0.0, 'paid'))
        self.assert_nothing_due(order, subscription, notices=1)
        self.hourly_run(2)
        self.assert_nothing_due(order, subscription, notices=1)
        # Off the bill and on it again: the mark comes back and goes, although the period was reported paid before.
        self.allocation(tx, 'unallocate')
        self.hourly_run(3)
        self.assert_due(order, subscription, self.moment, 345.0, notices=2)
        self.allocation(tx, 'allocate', invoice_ids=bill.ids)
        self.assert_nothing_due(order, subscription, notices=2)

    def test_a_mark_goes_when_a_second_late_payment_brings_the_first_to_the_served_period(self):
        for amounts, left in (((200.0, 145.0), 0.0), ((100.0, 100.0), 145.0)):
            with self.subTest(amounts=amounts):
                order, subscription, [first, second], bill, cheque = self.served(*amounts, cheque_stays=True)
                since = self.capture(first, 1)
                self.assert_due(order, subscription, since, amounts[0])
                self.bounce(cheque)
                self.capture(second, 2)
                self.assertEqual((bill.amount_residual, self.money_left(subscription)), (left, 0.0))
                self.assert_nothing_due(order, subscription, notices=1)
                self.hourly_run(3)
                self.assert_nothing_due(order, subscription, notices=1)

    def test_what_a_late_payment_brings_beyond_the_served_period_is_due_and_told_once(self):
        for by, offered in (('checkout', 155.0), ('receipt', 0.0)):
            with self.subTest(by=by):
                order, subscription, [tx], bill, _cheque = self.served(500.0)
                if by == 'checkout':
                    self.capture(tx, 1)
                else:
                    self.moment = self.MOMENT + timedelta(hours=1)
                    self.receipt(order, bill, 500.0)
                since = self.moment
                self.assertEqual((bill.amount_residual, subscription.charge_ids.paid_on_ended), (0.0, False))
                self.hourly_run(2)
                # Sales gives back only what came through it; the rest of a receipt is Finance's.
                self.assert_due(order, subscription, since, offered)
                self.assertEqual((self.arrivals(subscription), self.told_owed(subscription)), (1, 1))

    def test_what_a_receipt_brings_beyond_the_served_period_beside_known_late_money_rings_the_seller(self):
        for amount in (845.0, 345.0):
            with self.subTest(amount=amount):
                order, subscription, [tx], bill, cheque = self.served(100.0, cheque_stays=True)
                since = self.capture(tx, 1)
                self.bounce(cheque)
                self.assertEqual((self.told(subscription), self.told(subscription, 'seller')), (1, 0))
                self.receipt(order, bill, amount)
                self.assertEqual((bill.amount_residual, subscription.charge_ids.paid_on_ended), (0.0, False))
                self.hourly_run(2)
                self.assert_due(order, subscription, since, 100.0)
                self.assertEqual((self.told(subscription, 'seller'), self.told_owed(subscription)), (1, 1))
