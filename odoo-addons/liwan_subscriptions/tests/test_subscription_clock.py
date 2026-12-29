# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The 72-hour refund clock of a failed delivery: when it starts, stops and marks, and who is told."""
from datetime import datetime, timedelta, timezone

from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import SubscriptionEventsCase, billing_period, shape_problems
from odoo.addons.liwan_notify.models.mail_mail import MAX_RECIPIENTS

HOURS = 72
REPORTED = datetime(2027, 1, 10, 0, 0, 0, tzinfo=timezone.utc)


@tagged('post_install', '-at_install', 'liwan')
class TestRefundClock(SubscriptionEventsCase):

    def setUp(self):
        super().setUp()
        self.reports = 0

    def report(self, subscription, state, **kwargs):
        """One delivery report, each newer than the last."""
        self.reports += 1
        return subscription._liwan_apply_delivery(state, REPORTED + timedelta(seconds=self.reports), **kwargs)

    def failed(self, paid=True):
        """A subscription whose delivery failed now: paid for its first period by default."""
        self.moment = self.MOMENT
        subscription = self.make()
        if paid:
            self.today = subscription.founding_ends_on
            self.assertEqual(self.pay(subscription), 'applied')
        self.report(subscription, 'failed', reason='no capacity')
        return subscription

    def run_clock(self, subscription, hours):
        self.moment = self.MOMENT + timedelta(hours=hours)
        return subscription._liwan_settle_delivery_clock()

    def notices(self, subscription, kind):
        return self.env['liwan.subscription.notice'].search([('subscription_id', '=', subscription.id), ('kind', '=', kind)])

    def bell_partners(self, subscription, event):
        return self.env['mail.message'].search([
            ('model', '=', 'liwan.subscription'), ('res_id', '=', subscription.id), ('liwan_subscriptions_event', '=', event),
        ]).partner_ids

    # ---- the start and the stop ----

    def test_a_failure_starts_the_clock_and_a_repeated_failure_keeps_the_original_time(self):
        subscription = self.failed(paid=False)
        self.assertEqual(subscription.delivery_failed_at, self.MOMENT)
        self.moment = self.MOMENT + timedelta(hours=5)
        self.report(subscription, 'failed', reason='still')
        self.assertEqual(subscription.delivery_failed_at, self.MOMENT)

    def test_a_subscription_created_pending_has_no_clock(self):
        subscription = self.make()
        self.assertEqual((subscription.delivery_state, subscription.delivery_failed_at, subscription.refund_due_at), ('pending', False, False))
        self.assertFalse(self.run_clock(subscription, 500))
        self.assertFalse(subscription.refund_due)

    def test_delivery_before_the_deadline_stops_the_clock(self):
        subscription = self.failed()
        self.moment = self.MOMENT + timedelta(hours=71)
        self.report(subscription, 'delivered', workspace_url='https://acme.example.sa')
        self.assertEqual((subscription.delivery_failed_at, subscription.refund_due_at), (False, False))
        self.assertFalse(self.run_clock(subscription, 100))

    def test_a_pending_retry_keeps_the_clock_and_its_original_start(self):
        subscription = self.failed()
        self.moment = self.MOMENT + timedelta(hours=30)
        self.report(subscription, 'pending')
        self.assertEqual(subscription.delivery_failed_at, self.MOMENT)
        self.moment = self.MOMENT + timedelta(hours=40)
        self.report(subscription, 'failed')
        self.assertEqual(subscription.delivery_failed_at, self.MOMENT)
        self.assertTrue(self.run_clock(subscription, HOURS))

    def test_the_mark_is_made_while_a_retry_is_still_pending(self):
        subscription = self.failed()
        self.report(subscription, 'pending')
        self.assertFalse(self.run_clock(subscription, HOURS - 1))
        self.assertTrue(self.run_clock(subscription, HOURS))
        self.assertTrue(subscription.refund_due)

    def test_a_failure_after_a_success_starts_a_new_clock(self):
        subscription = self.failed()
        self.moment = self.MOMENT + timedelta(hours=10)
        self.report(subscription, 'delivered')
        self.moment = self.MOMENT + timedelta(hours=20)
        self.report(subscription, 'failed')
        self.assertEqual(subscription.delivery_failed_at, self.MOMENT + timedelta(hours=20))
        self.assertFalse(self.run_clock(subscription, 20 + HOURS - 1))
        self.assertTrue(self.run_clock(subscription, 20 + HOURS))

    def test_a_stale_report_does_not_touch_the_clock(self):
        subscription = self.failed()
        started = subscription.delivery_failed_at
        self.moment = self.MOMENT + timedelta(hours=1)
        self.assertEqual(subscription._liwan_apply_delivery('delivered', REPORTED - timedelta(days=1)), {'applied': False})
        self.assertEqual((subscription.delivery_state, subscription.delivery_failed_at), ('failed', started))

    # ---- the mark ----

    def test_the_mark_is_made_at_72_hours_and_not_before(self):
        subscription = self.failed()
        self.assertFalse(self.run_clock(subscription, HOURS - 1))
        self.assertEqual((subscription.refund_due_at, subscription.refund_due), (False, False))
        self.assertTrue(self.run_clock(subscription, HOURS))
        self.assertEqual((subscription.refund_due_at, subscription.refund_due), (self.MOMENT + timedelta(hours=HOURS), True))
        self.assertEqual(self.log_kinds(subscription)[-1], 'refund_due')

    def test_the_mark_is_made_once_and_a_second_cron_run_changes_nothing(self):
        subscription = self.failed()
        self.assertTrue(self.run_clock(subscription, HOURS))
        marked, logs = subscription.refund_due_at, self.log_kinds(subscription)
        self.assertFalse(self.run_clock(subscription, HOURS + 30))
        self.assertEqual((subscription.refund_due_at, self.log_kinds(subscription)), (marked, logs))
        self.assertEqual(len(self.notices(subscription, 'refund_due')), 1)

    def test_the_hourly_run_leaves_a_marked_subscription_as_it_is(self):
        """Its ``write_date`` is the ``updated_at`` of the API."""
        written = []
        model = type(self.env['liwan.subscription'])
        original = model._liwan_write
        self.patch(model, '_liwan_write', lambda record, vals: written.append(vals) or original(record, vals))
        for late in (False, True):
            with self.subTest(late=late):
                subscription = self.failed()
                subscription._liwan_end('over')
                self.cron(HOURS)
                if late:
                    self.holds_open_money()
                    subscription._liwan_mark_payment_on_ended()
                self.assertTrue(subscription.refund_due_at)
                written.clear()
                self.cron(HOURS + 1)
                self.cron(HOURS + 2)
                self.assertEqual(written, [])

    def test_the_hourly_cron_marks_through_its_loop(self):
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, *args, **kwargs: float('inf'))
        subscription = self.failed()
        self.moment = self.MOMENT + timedelta(hours=HOURS + 1)
        self.env['liwan.subscription']._liwan_run_timers()
        self.env['liwan.subscription']._liwan_run_timers()
        subscription.invalidate_recordset()
        self.assertTrue(subscription.refund_due)
        self.assertEqual(self.log_kinds(subscription).count('refund_due'), 1)

    def test_nothing_is_marked_when_nothing_was_paid_and_the_team_is_told_once(self):
        subscription = self.failed(paid=False)
        self.assertFalse(self.run_clock(subscription, HOURS))
        self.assertFalse(self.run_clock(subscription, HOURS + 5))
        self.assertEqual((subscription.refund_due_at, len(self.notices(subscription, 'delivery_unpaid'))), (False, 1))

    def test_a_refunded_payment_is_not_refundable_again(self):
        subscription = self.failed()
        charge = subscription.charge_ids.filtered(lambda row: row.settlement == 'paid')
        subscription._liwan_report_invoice_refunded(charge.invoice_id)
        self.assertEqual(subscription.status, 'ended')
        self.assertFalse(self.run_clock(subscription, HOURS + 1))

    def test_a_payment_that_arrives_while_failed_is_marked_at_the_next_run(self):
        subscription = self.failed(paid=False)
        self.assertFalse(self.run_clock(subscription, HOURS + 1))
        self.today = subscription.founding_ends_on
        self.assertEqual(self.pay(subscription), 'applied')
        self.assertTrue(self.run_clock(subscription, HOURS + 2))
        self.assertEqual(subscription.refund_due_at, self.MOMENT + timedelta(hours=HOURS + 2))

    def test_money_received_before_the_cutoff_is_due_at_that_cutoff_even_when_cron_is_late(self):
        subscription = self.failed(paid=False)
        self.moment = self.MOMENT + timedelta(hours=HOURS - 1)
        self.today = subscription.founding_ends_on
        self.assertEqual(self.pay(subscription), 'applied')
        self.assertTrue(self.run_clock(subscription, HOURS + 20))
        self.assertEqual(subscription.refund_due_at, self.MOMENT + timedelta(hours=HOURS))
        self.assertEqual(subscription.delivery_failed_at, self.MOMENT)

    def test_unproved_prepaid_receipt_time_is_not_backdated_to_the_failure_deadline(self):
        subscription = self.failed(paid=False)
        self.holds_open_money()
        self.assertTrue(self.run_clock(subscription, HOURS + 20))
        self.assertEqual(subscription.refund_due_at, self.MOMENT + timedelta(hours=HOURS + 20))

    def test_prepaid_proved_held_by_the_cutoff_uses_the_original_deadline(self):
        subscription = self.failed(paid=False)
        self.holds_open_money()
        self.patch(type(subscription), '_liwan_prepaid_held_by', lambda record, deadline: deadline == self.MOMENT + timedelta(hours=HOURS))
        self.assertTrue(self.run_clock(subscription, HOURS + 20))
        self.assertEqual(subscription.refund_due_at, self.MOMENT + timedelta(hours=HOURS))

    def test_a_refunded_early_charge_does_not_backdate_a_different_late_payment(self):
        subscription = self.failed()
        early = subscription.charge_ids.filtered(lambda charge: charge.settlement == 'paid')
        self.today = subscription.paid_until + timedelta(days=1)
        self.moment = self.MOMENT + timedelta(hours=HOURS + 1)
        subscription._liwan_manual_settle('cheque', 'cover', *billing_period(subscription.founding_ends_on, 1))
        self.assertEqual(subscription._liwan_report_invoice_refunded(early.invoice_id), 'applied')
        self.assertEqual(subscription.status, 'active')
        self.assertEqual(self.pay(subscription), 'applied')
        self.assertTrue(self.run_clock(subscription, HOURS + 2))
        self.assertEqual(subscription.refund_due_at, self.MOMENT + timedelta(hours=HOURS + 2))

    def test_delivery_after_the_mark_cannot_clear_it(self):
        subscription = self.failed()
        self.assertTrue(self.run_clock(subscription, HOURS))
        self.assertEqual(self.report(subscription, 'delivered'), {
            'applied': False, 'reason': 'delivery_deadline_reached',
        })
        self.assertEqual(
            (subscription.refund_due_at, subscription.refund_due, subscription.delivery_failed_at),
            (self.MOMENT + timedelta(hours=HOURS), True, self.MOMENT),
        )

    def test_delivery_at_the_deadline_cannot_beat_the_clock_before_cron(self):
        subscription = self.failed()
        self.report(subscription, 'pending', reason='same attempt')
        before = subscription.read()[0], self.events(subscription), subscription.log_ids.ids
        self.moment = self.MOMENT + timedelta(hours=HOURS)
        self.assertEqual(self.report(subscription, 'delivered', workspace_url='https://late.example.sa'), {
            'applied': False, 'reason': 'delivery_deadline_reached',
        })
        self.assertEqual((subscription.read()[0], self.events(subscription), subscription.log_ids.ids), before)
        self.assertFalse(subscription.refund_due_at, 'the machine request does not decide whether money is held')
        self.cron(HOURS)
        self.assertEqual(subscription.refund_due_at, self.MOMENT + timedelta(hours=HOURS))
        for hours in (HOURS + 1, HOURS + 2):
            self.moment = self.MOMENT + timedelta(hours=hours)
            self.assertEqual(self.report(subscription, 'delivered'), {
                'applied': False, 'reason': 'delivery_deadline_reached',
            })
            self.cron(hours)
        self.assertEqual((subscription.delivery_state, subscription.delivery_failed_at), ('pending', self.MOMENT))
        self.assertEqual((len(self.notices(subscription, 'refund_due')), self.log_kinds(subscription).count('refund_due')), (1, 1))

    def test_backdated_delivery_received_after_the_deadline_is_refused(self):
        subscription = self.failed()
        self.moment = self.MOMENT + timedelta(hours=HOURS, seconds=1)
        # Newer than the previous caller report but before the deadline: source time alone decides.
        before = subscription.read()[0], self.events(subscription), subscription.log_ids.ids
        self.assertEqual(subscription._liwan_apply_delivery(
            'delivered', REPORTED + timedelta(seconds=2), workspace_url='https://backdated.example.sa',
        ), {'applied': False, 'reason': 'delivery_deadline_reached'})
        self.assertEqual((subscription.read()[0], self.events(subscription), subscription.log_ids.ids), before)

    def test_a_refund_mark_survives_source_time_moving_backwards(self):
        subscription = self.failed()
        self.assertTrue(self.run_clock(subscription, HOURS))
        marked = subscription.refund_due_at
        self.moment = self.MOMENT + timedelta(hours=1)
        self.assertEqual(self.report(subscription, 'delivered'), {
            'applied': False, 'reason': 'delivery_deadline_reached',
        })
        self.assertEqual((subscription.delivery_state, subscription.delivery_failed_at, subscription.refund_due_at), ('failed', self.MOMENT, marked))

    def test_delivery_checks_source_time_after_taking_the_subscription_lock(self):
        subscription = self.failed()
        self.moment = self.MOMENT + timedelta(hours=HOURS) - timedelta(seconds=1)
        model = type(subscription)
        original = model._liwan_lock

        def lock(record):
            result = original(record)
            self.moment = self.MOMENT + timedelta(hours=HOURS)
            return result

        self.patch(model, '_liwan_lock', lock)
        self.assertEqual(self.report(subscription, 'delivered'), {
            'applied': False, 'reason': 'delivery_deadline_reached',
        })
        self.assertEqual((subscription.delivery_state, subscription.delivery_failed_at, subscription.refund_due_at), ('failed', self.MOMENT, False))

    def test_unpaid_late_delivery_waits_for_verification_without_awarding_a_refund(self):
        subscription = self.failed(paid=False)
        self.moment = self.MOMENT + timedelta(hours=HOURS)
        self.assertEqual(self.report(subscription, 'delivered'), {
            'applied': False, 'reason': 'delivery_deadline_reached',
        })
        self.cron(HOURS)
        self.cron(HOURS + 1)
        self.assertEqual((subscription.delivery_state, subscription.delivery_failed_at, subscription.refund_due_at), ('failed', self.MOMENT, False))
        self.assertEqual(len(self.notices(subscription, 'delivery_unpaid')), 1)

    # ---- ending and refunding ----

    def cron(self, hours):
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, *args, **kwargs: float('inf'))
        self.moment = self.MOMENT + timedelta(hours=hours)
        self.env['liwan.subscription']._liwan_run_timers()
        self.env.invalidate_all()

    def test_ending_a_subscription_does_not_drop_the_refund(self):
        subscription = self.failed()
        subscription._liwan_end('over')
        self.cron(HOURS - 1)
        self.assertFalse(subscription.refund_due)
        self.cron(HOURS + 1)
        self.cron(HOURS + 2)
        self.assertTrue(subscription.refund_due)
        self.assertEqual(self.log_kinds(subscription).count('refund_due'), 1)
        self.assertEqual(len(self.notices(subscription, 'refund_due')), 1)
        self.assertEqual(subscription._liwan_apply_delivery('delivered', REPORTED + timedelta(days=5)), {
            'applied': True, 'revision': subscription.revision,
        })
        self.assertTrue(subscription.refund_due)

    def test_a_delivery_before_the_end_stops_the_clock_of_an_ended_subscription(self):
        subscription = self.failed()
        self.report(subscription, 'delivered')
        subscription._liwan_end('over')
        self.cron(HOURS + 1)
        self.assertEqual((subscription.delivery_failed_at, subscription.refund_due_at), (False, False))

    def test_a_refund_that_ends_the_subscription_clears_the_clock_and_the_mark(self):
        for marked in (False, True):
            with self.subTest(marked=marked):
                subscription = self.failed()
                if marked:
                    self.assertTrue(self.run_clock(subscription, HOURS))
                charge = subscription.charge_ids.filtered(lambda row: row.settlement == 'paid')
                self.assertEqual(subscription._liwan_report_invoice_refunded(charge.invoice_id), 'applied')
                self.assertEqual(subscription.status, 'ended')
                self.assertEqual(
                    (subscription.delivery_failed_at, subscription.refund_due_at, subscription.refund_due), (False, False, False),
                )
                self.assertFalse(self.run_clock(subscription, HOURS + 5))

    def test_a_refund_on_a_live_failed_subscription_clears_the_mark_and_keeps_the_clock(self):
        subscription = self.failed()
        self.assertTrue(self.run_clock(subscription, HOURS))
        charge = subscription.charge_ids.filtered(lambda row: row.settlement == 'paid')
        self.today = subscription.paid_until + timedelta(days=1)
        subscription._liwan_manual_settle('cheque', 'cover', *billing_period(subscription.founding_ends_on, 1))
        self.assertEqual(subscription._liwan_report_invoice_refunded(charge.invoice_id), 'applied')
        self.assertEqual(subscription.status, 'active')
        self.assertEqual((subscription.refund_due_at, subscription.delivery_failed_at), (False, self.MOMENT))

    def test_an_ended_subscription_with_nothing_to_refund_stops_its_clock_after_the_alert(self):
        subscription = self.failed(paid=False)
        subscription._liwan_end('over')
        self.cron(HOURS - 1)
        self.assertTrue(subscription.delivery_failed_at)
        self.cron(HOURS + 1)
        self.cron(HOURS + 2)
        self.assertEqual((subscription.delivery_failed_at, subscription.refund_due_at), (False, False))
        self.assertEqual(len(self.notices(subscription, 'delivery_unpaid')), 1)

    def test_a_live_subscription_with_nothing_to_refund_keeps_its_clock(self):
        subscription = self.failed(paid=False)
        self.cron(HOURS + 1)
        self.assertEqual(subscription.delivery_failed_at, self.MOMENT)

    # ---- money that arrives after the end ----

    def holds_open_money(self):
        """Prepaid money is open, as a bridge that hands payments over answers; the test moves it."""
        held = [True]
        none = self.env['liwan.subscription.charge']
        self.patch(type(self.env['liwan.subscription']), '_liwan_held_payments', lambda record: (held[0], none))
        return held

    def test_money_on_an_ended_subscription_is_due_and_told_at_once(self):
        self.manage_only.partner_id.email = 'manage.only@example.sa'
        subscription = self.make()
        subscription._liwan_end('gone')
        self.holds_open_money()
        self.mails.clear()
        before = (subscription.revision, len(self.events(subscription)))
        subscription._liwan_mark_payment_on_ended()
        self.assertEqual((subscription.refund_due_at, subscription.ended_refund_due), (self.MOMENT, True))
        self.assertEqual(self.log_kinds(subscription).count('refund_due'), 1)
        self.assertEqual(self.notices(subscription, 'payment_on_ended').mapped('audience'), ['team'])
        self.assertIn(self.manage_only.partner_id, self.bell_partners(subscription, 'payment_on_ended'))
        sent = [mail for mail in self.mails if mail['res_id'] == subscription.id]
        self.assertEqual([subscription.reference in mail['body'] for mail in sent], [True])
        # The mark is not part of the snapshot.
        self.assertEqual((subscription.revision, len(self.events(subscription))), before)

    def test_each_arrival_on_an_ended_subscription_is_told_once_and_the_first_dates_the_mark(self):
        subscription = self.make()
        subscription._liwan_end('gone')
        self.holds_open_money()
        subscription._liwan_mark_payment_on_ended()
        self.moment = self.MOMENT + timedelta(hours=1)
        subscription._liwan_mark_payment_on_ended()
        self.cron(2)
        self.cron(3)
        self.assertEqual((subscription.refund_due_at, len(self.notices(subscription, 'payment_on_ended'))), (self.MOMENT, 2))

    def test_money_on_a_live_subscription_or_none_at_all_marks_nothing(self):
        live, ended = self.make(), self.make()
        ended._liwan_end('gone')
        held = self.holds_open_money()
        live._liwan_mark_payment_on_ended()
        held[0] = False
        ended._liwan_mark_payment_on_ended()
        self.assertEqual((live | ended).mapped('refund_due_at'), [False, False])
        self.assertFalse(self.notices(live, 'payment_on_ended') | self.notices(ended, 'payment_on_ended'))

    def test_a_period_paid_before_the_end_is_settled_money_and_one_paid_after_it_is_not(self):
        early = self.active()
        self.assertEqual((early._liwan_holds_unearned_money(), early._liwan_holds_settled_money()), (False, True))
        late = self.make(founding_in=0)
        charge = self.bill(late)
        late._liwan_end('gone')
        self.assertEqual(late._liwan_report_invoice_paid(charge.invoice_id), 'ended_payment')
        self.assertEqual((late._liwan_holds_unearned_money(), late._liwan_holds_settled_money()), (True, False))

    def test_a_payment_that_pays_the_open_invoice_after_the_end_is_told_once(self):
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription)
        subscription._liwan_end('gone')
        model = type(self.env['liwan.subscription'])
        self.patch(model, '_liwan_apply_prepayment', lambda record: record._liwan_report_invoice_paid(charge.invoice_id))
        subscription._liwan_receive_payment()
        self.assertEqual(len(self.notices(subscription, 'payment_on_ended')), 1)
        # The next one finds no invoice to pay: it is an arrival of its own.
        self.holds_open_money()
        subscription._liwan_receive_payment()
        self.assertEqual(len(self.notices(subscription, 'payment_on_ended')), 2)

    def test_the_invoice_of_a_period_settled_by_hand_is_late_money_only_behind_a_failed_delivery(self):
        for state, answer in (('delivered', 'applied'), ('failed', 'ended_payment')):
            with self.subTest(state=state):
                self.today = self.START
                subscription = self.make(founding_in=0)
                charge = self.bill(subscription)
                subscription._liwan_manual_settle('cash', 'activate', *billing_period(subscription.founding_ends_on))
                self.report(subscription, state)
                subscription._liwan_end('gone')
                self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), answer)
                late = state == 'failed'
                self.assertEqual((charge.settlement, charge.paid_on_ended, subscription.ended_refund_due), ('paid', late, late))
                self.assertEqual(len(self.notices(subscription, 'payment_on_ended')), int(late))

    def served_unpaid(self, delivery='delivered'):
        """An ended subscription and its open charge, of a period the bridge says was served although it is unpaid."""
        self.patch(type(self.env['liwan.subscription']), '_liwan_bills_past_period', lambda record, charge: True)
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription)
        self.report(subscription, delivery)
        subscription._liwan_end('gone')
        return subscription, charge

    def test_the_invoice_of_a_period_served_unpaid_is_late_money_only_behind_a_failed_delivery(self):
        for state, answer in (('delivered', 'applied'), ('failed', 'ended_payment')):
            with self.subTest(state=state):
                self.today = self.START
                subscription, charge = self.served_unpaid(state)
                self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), answer)
                self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), 'already')
                late = state == 'failed'
                self.assertEqual((charge.settlement, charge.paid_on_ended, subscription.ended_refund_due), ('paid', late, late))
                self.assertEqual((subscription.status, subscription.paid_until), ('ended', False))
                self.assertEqual(self.notices(subscription, 'owed_invoice_paid').mapped('audience'), [] if late else ['seller'])
                self.assertEqual(self.notices(subscription, 'payment_on_ended').mapped('audience'), ['team'] if late else [])
                self.today = self.day(1)
                self.assertEqual(subscription._liwan_refund_allowed(), {
                    'allowed': late, 'reason': 'payment_on_ended' if late else 'after_founding',
                })

    def test_part_of_the_invoice_of_a_period_served_unpaid_is_late_money_only_behind_a_failed_delivery(self):
        for state in ('delivered', 'failed'):
            with self.subTest(state=state):
                self.today = self.START
                subscription, charge = self.served_unpaid(state)
                self.patch(type(subscription), '_liwan_held_payments', lambda record, part=charge: (False, part))
                subscription._liwan_receive_payment()
                self.assertEqual(subscription.ended_refund_due, state == 'failed')

    def test_a_refund_of_a_period_served_unpaid_neither_makes_nor_hides_a_mark(self):
        for beside in (False, True):
            with self.subTest(late_money_beside=beside):
                self.today = self.START
                self.moment = self.MOMENT
                subscription, charge = self.served_unpaid()
                held = self.holds_open_money()
                held[0] = beside
                self.patch(type(subscription), '_liwan_apply_prepayment', lambda record, row=charge: record._liwan_report_invoice_paid(row.invoice_id))
                # One payment settles the invoice, and what it brought beyond it, when there is any, is late money.
                subscription._liwan_receive_payment()
                self.assertEqual((charge.paid_on_ended, bool(subscription.refund_due_at)), (False, beside))
                self.assertEqual(len(self.notices(subscription, 'owed_invoice_paid')), 1)
                self.assertEqual(subscription._liwan_report_invoice_refunded(charge.invoice_id), 'applied')
                self.assertEqual((charge.refunded_on, bool(subscription.refund_due_at)), (self.today, beside))
                self.cron(1)
                self.assertEqual(bool(subscription.refund_due_at), beside)
                held[0] = False
                subscription._liwan_payment_given_back()
                self.cron(2)
                self.assertFalse(subscription.refund_due_at)

    def test_giving_back_late_money_leaves_no_mark_for_a_period_served_unpaid(self):
        subscription, charge = self.served_unpaid()
        held = self.holds_open_money()
        subscription._liwan_mark_payment_on_ended()
        subscription._liwan_report_invoice_paid(charge.invoice_id)
        self.assertTrue(subscription.refund_due_at)
        held[0] = False
        subscription._liwan_payment_given_back()
        self.assertFalse(subscription.refund_due_at)
        self.cron(1)
        self.assertFalse(subscription.refund_due_at)

    def test_late_money_moved_to_a_period_settled_by_hand_stays_due_after_its_failed_delivery(self):
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription)
        subscription._liwan_manual_settle('cash', 'activate', *billing_period(subscription.founding_ends_on))
        self.report(subscription, 'failed')
        subscription._liwan_end('gone')
        none = self.env['liwan.subscription.charge']
        held = [(True, none)]
        self.patch(type(subscription), '_liwan_held_payments', lambda record: held[0])
        subscription._liwan_mark_payment_on_ended()
        self.assertEqual((subscription.delivery_failed_at, subscription.refund_due_at), (False, self.MOMENT))
        # An accountant allocates the open money to the bill of that period.
        held[0] = (False, charge)
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': True, 'reason': 'delivery_failed'})
        subscription._liwan_payment_given_back()
        self.assertTrue(subscription.refund_due_at)
        held[0] = (False, none)
        subscription._liwan_payment_given_back()
        self.assertFalse(subscription.refund_due_at)
        # The money is back on that bill: it is due again.
        held[0] = (False, charge)
        self.cron(1)
        self.cron(2)
        self.assertEqual(subscription.refund_due_at, self.MOMENT + timedelta(hours=1))
        self.assertEqual(len(self.notices(subscription, 'payment_on_ended')), 2)

    def test_an_invoice_paid_while_a_mark_stands_is_told_to_the_seller_alone_when_money_is_held_already(self):
        for still_held, told in ((True, ['team', 'seller']), (False, ['team', 'team'])):
            with self.subTest(still_held=still_held):
                self.today = self.START
                subscription = self.make(founding_in=0)
                charge = self.bill(subscription)
                subscription._liwan_end('gone')
                held = self.holds_open_money()
                subscription._liwan_mark_payment_on_ended()
                held[0] = still_held
                self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), 'ended_payment')
                self.assertEqual(subscription.refund_due_at, self.MOMENT)
                self.assertEqual(self.notices(subscription, 'payment_on_ended').sorted('id').mapped('audience'), told)

    def test_an_old_failure_before_a_delivery_does_not_make_a_period_settled_by_hand_late_money(self):
        for states, answer in ((('failed', 'delivered', 'pending'), 'applied'), (('failed', 'pending'), 'ended_payment')):
            with self.subTest(states=states):
                self.today = self.START
                subscription = self.make(founding_in=0)
                charge = self.bill(subscription)
                subscription._liwan_manual_settle('cash', 'activate', *billing_period(subscription.founding_ends_on))
                for state in states:
                    self.moment = self.MOMENT
                    self.report(subscription, state)
                    self.cron(0)
                self.assertEqual(len(self.notices(subscription, 'delivery_failed')), 1)
                subscription._liwan_end('gone')
                # Nothing is held, so a clock that still runs stops after its 72 hours.
                self.cron(HOURS)
                self.assertFalse(subscription.delivery_failed_at)
                self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), answer)
                late = answer == 'ended_payment'
                self.assertEqual((charge.paid_on_ended, subscription.ended_refund_due), (late, late))
                self.assertEqual(len(self.notices(subscription, 'payment_on_ended')), int(late))

    def test_ending_while_a_retry_is_pending_reads_failed_in_one_ended_event(self):
        subscription = self.failed()
        self.report(subscription, 'pending')
        revision, sent = subscription.revision, len(self.events(subscription))
        subscription._liwan_end('gone')
        self.assertEqual((subscription.delivery_state, subscription.delivery_failed_at), ('failed', self.MOMENT))
        [event] = self.events(subscription)[sent:]
        data = event['data']
        self.assertEqual(
            (event['type'], data['revision'], data['status'], data['delivery_state']),
            ('subscription.ended', revision + 1, 'ended', 'failed'),
        )
        self.assertEqual(shape_problems(data, self.fixture('subscription.ended')['data']), [])

    def test_the_hourly_run_locks_no_ended_subscription_that_holds_nothing(self):
        subscription = self.make()
        subscription._liwan_end('gone')
        held = self.holds_open_money()
        subscription._liwan_mark_payment_on_ended()
        held[0] = False
        subscription._liwan_payment_given_back()
        model = type(self.env['liwan.subscription'])
        original, locked = model._liwan_try_lock, []

        def try_lock(record):
            locked.append(record.id)
            return original(record)

        self.patch(model, '_liwan_try_lock', try_lock)
        self.cron(1)
        self.assertNotIn(subscription.id, locked)
        held[0] = True
        self.cron(2)
        self.assertIn(subscription.id, locked)
        self.assertTrue(subscription.refund_due_at)

    def test_a_mark_that_cannot_be_restored_is_logged_and_the_others_still_are(self):
        broken, other = self.make(), self.make()
        held = self.holds_open_money()
        for subscription in (broken, other):
            subscription._liwan_end('gone')
            subscription._liwan_mark_payment_on_ended()
        held[0] = False
        (broken | other).mapped(lambda record: record._liwan_payment_given_back())
        held[0] = True
        model = type(self.env['liwan.subscription'])
        original = model._liwan_mark_payment_on_ended

        def mark(record):
            original(record)
            if record.id == broken.id:
                raise ZeroDivisionError

        self.patch(model, '_liwan_mark_payment_on_ended', mark)
        with self.assertLogs('odoo.addons.liwan_subscriptions.models.subscription_timers', 'ERROR'):
            self.cron(1)
        self.assertEqual((bool(broken.refund_due_at), bool(other.refund_due_at)), (False, True))

    def test_a_team_above_the_mail_limit_is_mailed_in_batches_and_one_that_fails_stops_no_other(self):
        team = self.env['res.users'].create([
            {'name': f'Member {number}', 'login': f'late_member_{number}', 'email': f'member{number}@example.sa'}
            for number in range(MAX_RECIPIENTS * 2 + 1)
        ])
        batches = []

        def send(service, model, res_id, kind, recipients, *args, **kwargs):
            batches.append(list(recipients))
            service._liwan_addresses(recipients)
            if len(batches) == 2:
                message = 'This batch cannot be sent.'
                raise ValidationError(message)

        self.patch(type(self.env['liwan.mail.send']), '_liwan_send', send)
        self.patch(type(self.env['liwan.subscription']), '_liwan_team', lambda record: team)
        subscription = self.make()
        subscription._liwan_end('gone')
        # The customer's mail that it ended is no mail of the team.
        batches.clear()
        self.holds_open_money()
        with self.assertLogs('odoo.addons.liwan_subscriptions.models.subscription_notice', 'WARNING') as logs:
            subscription._liwan_mark_payment_on_ended()
        self.assertEqual([len(batch) for batch in batches], [MAX_RECIPIENTS, MAX_RECIPIENTS, 1])
        self.assertEqual(sorted(email for batch in batches for email in batch), sorted(team.mapped('email')))
        self.assertEqual((len(logs.output), subscription.refund_due_at), (1, self.MOMENT))

    def test_a_mark_a_refund_cleared_comes_back_only_after_a_late_payment(self):
        subscription, never_late = self.make(), self.make()
        (subscription | never_late).mapped(lambda record: record._liwan_end('gone'))
        held = self.holds_open_money()
        subscription._liwan_mark_payment_on_ended()
        held[0] = False
        subscription._liwan_payment_given_back()
        self.cron(1)
        self.assertFalse(subscription.refund_due_at)
        held[0] = True
        self.cron(3)
        self.cron(4)
        self.assertEqual(subscription.refund_due_at, self.MOMENT + timedelta(hours=3))
        self.assertEqual(len(self.notices(subscription, 'payment_on_ended')), 2)
        self.assertEqual((never_late.refund_due_at, len(self.notices(never_late, 'payment_on_ended'))), (False, 0))

    def test_a_team_mail_that_fails_half_way_leaves_the_mark_the_bell_and_no_mail(self):
        def send(service, *args, **kwargs):
            service.env['mail.mail'].sudo().create({'subject': 'Half a team mail'})
            message = 'An email goes to at most 50 recipients.'
            raise ValidationError(message)

        self.manage_only.partner_id.email = 'manage.only@example.sa'
        subscription = self.make()
        subscription._liwan_end('gone')
        self.holds_open_money()
        self.patch(type(self.env['liwan.mail.send']), '_liwan_send', send)
        with self.assertLogs('odoo.addons.liwan_subscriptions.models.subscription_notice', 'WARNING'):
            subscription._liwan_mark_payment_on_ended()
        self.assertEqual((subscription.refund_due_at, len(self.notices(subscription, 'payment_on_ended'))), (self.MOMENT, 1))
        self.assertTrue(self.bell_partners(subscription, 'payment_on_ended'))
        self.assertFalse(self.env['mail.mail'].search([('subject', '=', 'Half a team mail')]))

    def test_the_hourly_run_keeps_the_mark_of_money_that_is_gone_for_now(self):
        subscription = self.active()
        subscription._liwan_end('over')
        held = self.holds_open_money()
        subscription._liwan_mark_payment_on_ended()
        self.cron(1)
        self.assertTrue(subscription.ended_refund_due)
        held[0] = False
        self.assertFalse(subscription._liwan_refund_allowed()['allowed'])
        self.cron(2)
        self.assertEqual((subscription.refund_due_at, subscription.charge_ids.settlement), (self.MOMENT, 'paid'))
        held[0] = True
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': True, 'reason': 'payment_on_ended'})
        held[0] = False
        subscription._liwan_payment_given_back()
        self.assertFalse(subscription.refund_due_at)
        self.assertEqual(len(self.notices(subscription, 'payment_on_ended')), 1)

    def test_the_clock_of_a_failed_delivery_goes_on_for_its_paid_charge(self):
        subscription = self.failed()
        subscription._liwan_end('over')
        held = self.holds_open_money()
        subscription._liwan_mark_payment_on_ended()
        self.assertEqual((subscription.delivery_failed_at, subscription.refund_due_at), (self.MOMENT, self.MOMENT))
        held[0] = False
        self.cron(HOURS - 1)
        self.assertFalse(self.notices(subscription, 'refund_due'))
        for hours in (HOURS, HOURS + 1):
            self.cron(hours)
            self.assertEqual((len(self.notices(subscription, 'refund_due')), self.log_kinds(subscription).count('refund_due')), (1, 2))
        self.assertEqual((subscription.refund_due_at, len(self.notices(subscription, 'payment_on_ended'))), (self.MOMENT, 1))
        self.assertEqual(subscription._liwan_report_invoice_refunded(subscription.charge_ids.invoice_id), 'applied')
        self.assertEqual((subscription.delivery_failed_at, subscription.refund_due_at), (False, False))

    # ---- the closed feature ----

    def test_a_closed_feature_keeps_the_original_paid_deadline_and_alerts_once_when_it_opens(self):
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, *args, **kwargs: float('inf'))
        subscription = self.failed()
        self.run_clock(subscription, 1)
        closed = [True]
        service = type(self.env['liwan.entitlement.service'])
        original = service._liwan_feature_write
        self.patch(service, '_liwan_feature_write', lambda model, key: False if closed[0] else original(model, key))
        self.cron(500)
        self.cron(501)
        self.assertEqual(subscription.delivery_failed_at, self.MOMENT)
        self.assertFalse(subscription.refund_due)
        closed[0] = False
        self.cron(502)
        self.assertEqual(subscription.refund_due_at, self.MOMENT + timedelta(hours=HOURS))
        self.assertEqual(subscription.delivery_failed_at, self.MOMENT)
        self.cron(503)
        self.assertEqual(subscription.refund_due_at, self.MOMENT + timedelta(hours=HOURS))
        self.assertEqual(len(self.notices(subscription, 'delivery_failed')), 1)
        self.assertEqual((len(self.notices(subscription, 'refund_due')), self.log_kinds(subscription).count('refund_due')), (1, 1))

    def test_a_closed_feature_keeps_an_unpaid_failure_for_one_team_referral_without_a_refund(self):
        subscription = self.failed(paid=False)
        closed = [True]
        service = type(self.env['liwan.entitlement.service'])
        original = service._liwan_feature_write
        self.patch(service, '_liwan_feature_write', lambda model, key: False if closed[0] else original(model, key))
        self.cron(500)
        self.assertEqual(subscription.delivery_failed_at, self.MOMENT)
        self.assertFalse(self.notices(subscription, 'delivery_unpaid'))
        closed[0] = False
        self.cron(501)
        self.cron(502)
        self.assertEqual((subscription.refund_due_at, subscription.delivery_failed_at), (False, self.MOMENT))
        self.assertEqual(len(self.notices(subscription, 'delivery_unpaid')), 1)
        self.assertTrue(self.bell_partners(subscription, 'delivery_unpaid'))
        self.assertEqual(self.report(subscription, 'delivered'), {
            'applied': False, 'reason': 'delivery_deadline_reached',
        })
        self.assertEqual(self.log_kinds(subscription).count('refund_due'), 0)

    def test_a_closed_feature_does_not_invent_a_clock_for_a_pending_subscription(self):
        subscription = self.make()
        self.patch(type(self.env['liwan.entitlement.service']), '_liwan_feature_write', lambda model, key: False)
        self.cron(500)
        self.assertEqual((subscription.delivery_failed_at, subscription.refund_due_at), (False, False))

    # ---- the refund policy ----

    def test_a_marked_refund_stays_allowed_after_the_founding_period_despite_late_delivery(self):
        subscription = self.failed()
        self.today = subscription.founding_ends_on + timedelta(days=4)
        refused = {'allowed': False, 'reason': 'after_founding'}
        self.assertEqual(subscription._liwan_refund_allowed(), refused)
        self.assertTrue(self.run_clock(subscription, HOURS))
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': True, 'reason': 'delivery_failed'})
        self.assertEqual(self.report(subscription, 'delivered'), {
            'applied': False, 'reason': 'delivery_deadline_reached',
        })
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': True, 'reason': 'delivery_failed'})

    def test_nothing_paid_is_never_marked_and_the_answer_is_unchanged(self):
        subscription = self.failed(paid=False)
        self.today = subscription.founding_ends_on + timedelta(days=4)
        self.assertFalse(self.run_clock(subscription, HOURS))
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': False, 'reason': 'after_founding'})

    def test_a_marked_refund_stays_allowed_when_ended_and_stops_once_refunded(self):
        subscription = self.failed()
        self.today = subscription.founding_ends_on + timedelta(days=4)
        self.assertTrue(self.run_clock(subscription, HOURS))
        subscription._liwan_end('over')
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': True, 'reason': 'delivery_failed'})
        charge = subscription.charge_ids.filtered(lambda row: row.settlement == 'paid')
        subscription._liwan_report_invoice_refunded(charge.invoice_id)
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': False, 'reason': 'after_founding'})

    # ---- the alerts ----

    def test_a_failure_wakes_the_timers_once_and_a_repeated_failure_does_not(self):
        woken = []
        cron = type(self.env['ir.cron'])
        self.patch(cron, '_trigger', lambda record, at=None: woken.append(record.id))
        subscription = self.make()
        self.report(subscription, 'failed')
        self.report(subscription, 'failed', reason='again')
        self.assertEqual(woken, [self.env.ref('liwan_subscriptions.ir_cron_liwan_subscriptions_timers').id])

    def test_the_team_is_told_once_per_failure_episode_however_often_the_timers_run(self):
        subscription = self.make()
        self.report(subscription, 'failed', reason='no capacity')
        self.report(subscription, 'failed', reason='again')
        for hours in (1, 2, 3):
            self.run_clock(subscription, hours)
        self.assertEqual(len(self.notices(subscription, 'delivery_failed')), 1)
        self.assertIn(subscription.user_id.partner_id, self.bell_partners(subscription, 'delivery_failed'))
        self.assertEqual(self.log_kinds(subscription).count('alert'), 1)

    def test_a_new_failure_after_a_success_is_a_new_episode_with_its_own_alert(self):
        subscription = self.make()
        self.report(subscription, 'failed')
        self.run_clock(subscription, 0)
        self.report(subscription, 'delivered')
        self.moment = self.MOMENT + timedelta(hours=1)
        self.report(subscription, 'failed')
        self.run_clock(subscription, 1)
        self.run_clock(subscription, 2)
        self.assertEqual(len(self.notices(subscription, 'delivery_failed')), 2)

    def test_a_delivery_before_the_timers_run_leaves_no_alert(self):
        subscription = self.make()
        self.report(subscription, 'failed')
        self.report(subscription, 'delivered')
        self.assertFalse(self.run_clock(subscription, 1))
        self.assertEqual(self.notices(subscription, 'delivery_failed').ids, [])

    def test_the_recipients_are_the_seller_and_the_holders_of_the_write_capability(self):
        subscription = self.make()
        self.report(subscription, 'failed')
        self.run_clock(subscription, 1)
        partners = self.bell_partners(subscription, 'delivery_failed')
        self.assertIn(subscription.user_id.partner_id, partners)
        self.assertIn(self.manage_only.partner_id, partners)
        self.assertNotIn(self.reader.partner_id, partners)
        self.assertNotIn(self.outsider.partner_id, partners)

    def test_the_refund_mark_alerts_the_team_again_and_mails_the_addresses_that_can_receive(self):
        self.manage_only.partner_id.email = 'manage.only@example.sa'
        subscription = self.failed()
        self.run_clock(subscription, 1)
        self.mails.clear()
        self.assertTrue(self.run_clock(subscription, HOURS))
        self.assertTrue(self.bell_partners(subscription, 'refund_due'))
        sent = [mail for mail in self.mails if mail['res_id'] == subscription.id]
        self.assertEqual(len(sent), 1)
        self.assertIn('manage.only@example.sa', sent[0]['recipients'])
        self.assertIn('dir="rtl"', sent[0]['body'])

    def test_no_team_mail_goes_out_while_the_tenant_may_not_act_outward(self):
        self.outward = False
        subscription = self.make()
        self.report(subscription, 'failed')
        self.run_clock(subscription, 1)
        self.assertEqual([mail for mail in self.mails if mail['res_id'] == subscription.id], [])
        self.assertTrue(self.bell_partners(subscription, 'delivery_failed'))
