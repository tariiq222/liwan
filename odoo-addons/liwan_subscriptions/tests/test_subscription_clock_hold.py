# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The hooks through which a billing bridge pauses the grace and suspension clocks and bills a period served meanwhile."""
from odoo.tests import tagged

from .common import LiwanSubscriptionsCase


@tagged('post_install', '-at_install', 'liwan')
class TestClockHold(LiwanSubscriptionsCase):

    def setUp(self):
        super().setUp()
        self.resumes_on = None
        case = self
        self.patch(type(self.env['liwan.subscription']), '_liwan_clock_resumes_on', lambda record: case.resumes_on)
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, *args, **kwargs: float('inf'))

    def told(self, subscription, audience='customer'):
        notices = self.env['liwan.subscription.notice'].search([
            ('subscription_id', '=', subscription.id), ('audience', '=', audience),
            ('kind', 'in', ('payment_overdue', 'suspended', 'suspension_ending', 'ended')),
        ], order='id')
        return [(notice.kind, notice.reference_date) for notice in notices]

    def test_a_clock_that_starts_while_held_counts_the_wait_and_tells_nobody_until_it_runs(self):
        subscription = self.make(founding_in=0)
        self.resumes_on = self.day(10)
        subscription._liwan_settle_timers()
        ends_on = self.day(16)
        self.assertEqual(subscription.grace_ends_on, ends_on)
        self.today = self.day(9)
        subscription._liwan_send_reminders()
        self.assertEqual((self.told(subscription), self.told(subscription, 'seller')), ([], []))
        self.today = self.day(1)
        subscription._liwan_send_reminders()
        self.assertEqual(self.told(subscription), [('payment_overdue', ends_on)])

    def test_a_clock_that_starts_held_after_its_days_ran_out_ends_with_the_wait(self):
        subscription = self.make(founding_in=0)
        self.today = self.day(9)
        self.resumes_on = self.day(12)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.grace_ends_on, self.day(11))

    def test_a_late_payment_pays_for_its_own_period_only_when_the_bridge_says_so(self):
        for as_itself in (False, True):
            with self.subTest(as_itself=as_itself):
                self.today = self.START
                subscription = self.make(founding_in=0)
                charge = self.bill(subscription)
                period = (charge.period_start, charge.period_end)
                self.today = self.day(40)
                self.patch(type(self.env['liwan.subscription']), '_liwan_bills_past_period', lambda record, row, answer=as_itself: answer)
                subscription._liwan_report_invoice_paid(charge.invoice_id)
                self.assertEqual((charge.period_start, charge.period_end) == period, as_itself)
                self.assertEqual((subscription.status, subscription.anchor_date), ('active', False if as_itself else self.today))
                self.assertEqual(subscription.paid_until, charge.period_end)

    def test_a_held_clock_neither_suspends_nor_ends(self):
        subscription = self.make(founding_in=0)
        subscription._liwan_settle_timers()
        late = self.day(1, subscription.grace_ends_on)
        self.resumes_on = self.day(1, late)
        self.assertIsNone(subscription._liwan_timer_decision(late))
        self.assertEqual(subscription._liwan_timer_decision(self.resumes_on), 'suspend')
        self.today, self.resumes_on = late, None
        subscription._liwan_settle_timers()
        late = self.day(1, subscription.suspension_ends_on)
        self.resumes_on = self.day(1, late)
        self.assertIsNone(subscription._liwan_timer_decision(late))
        self.assertEqual(subscription._liwan_timer_decision(self.resumes_on), 'end_suspension')

    def test_a_held_suspension_sends_no_countdown(self):
        subscription = self.make(founding_in=0)
        subscription._liwan_settle_timers()
        self.today = self.day(1, subscription.grace_ends_on)
        subscription._liwan_settle_timers()
        before = self.told(subscription)
        self.today = self.day(-1, subscription.suspension_ends_on)
        self.resumes_on = self.day(1)
        subscription._liwan_send_reminders()
        self.assertEqual(self.told(subscription), before)
        self.resumes_on = self.today
        subscription._liwan_send_reminders()
        self.assertEqual(self.told(subscription), [*before, ('suspension_ending', subscription.suspension_ends_on)])

    def test_the_hourly_run_refreshes_the_clock_before_it_judges_it(self):
        subscription = self.make(founding_in=0)
        subscription._liwan_settle_timers()
        self.today = self.day(1, subscription.grace_ends_on)
        case = self

        def refresh(record):
            if record == subscription:
                case.resumes_on = case.day(1)

        self.patch(type(self.env['liwan.subscription']), '_liwan_refresh_clock', refresh)
        self.env['liwan.subscription']._liwan_run_timers()
        self.assertEqual(subscription.status, 'founding')
