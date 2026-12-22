# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import LiwanSubscriptionsCase
from odoo.addons.liwan_api.tests.common import set_probe_feature


@tagged('post_install', '-at_install', 'liwan')
class TestTimerDecisions(LiwanSubscriptionsCase):
    """The pure decision at the boundaries of each clock."""

    def test_nothing_happens_before_the_first_billing_day(self):
        subscription = self.make()
        self.assertIsNone(subscription._liwan_timer_decision(subscription.founding_ends_on - timedelta(days=1)))
        self.assertEqual(subscription._liwan_timer_decision(subscription.founding_ends_on), 'start_grace')

    def test_the_grace_clock_starts_once_and_runs_its_days_inclusive(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.grace_ends_on, self.day(6))
        self.assertEqual(subscription.status, 'founding')
        grace_kinds = self.log_kinds(subscription).count('grace')
        subscription._liwan_settle_timers()
        self.assertEqual(self.log_kinds(subscription).count('grace'), grace_kinds)
        self.assertIsNone(subscription._liwan_timer_decision(subscription.grace_ends_on))
        self.assertEqual(subscription._liwan_timer_decision(subscription.grace_ends_on + timedelta(days=1)), 'suspend')

    def test_the_suspension_lasts_its_days_inclusive_and_then_ends(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on
        subscription._liwan_settle_timers()
        self.today = subscription.grace_ends_on + timedelta(days=1)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.suspension_ends_on, self.day(29))
        self.assertIsNone(subscription._liwan_timer_decision(subscription.suspension_ends_on))
        self.assertEqual(subscription._liwan_timer_decision(subscription.suspension_ends_on + timedelta(days=1)), 'end_suspension')

    def test_one_hop_per_call_and_a_state_clock_starts_on_the_day_it_is_reached(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on + timedelta(days=100)
        subscription._liwan_settle_timers()
        self.assertEqual((subscription.status, subscription.grace_ends_on), ('founding', subscription.founding_ends_on + timedelta(days=6)))
        subscription._liwan_settle_timers()
        self.assertEqual((subscription.status, subscription.suspension_ends_on), ('suspended', self.day(29)))
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.status, 'suspended')

    def test_a_stopped_renewal_ends_the_subscription_the_day_after_its_coverage(self):
        subscription = self.active()
        subscription._liwan_stop_renewal('leaving')
        self.assertIsNone(subscription._liwan_timer_decision(subscription.paid_until))
        self.assertEqual(subscription._liwan_timer_decision(subscription.paid_until + timedelta(days=1)), 'end_unrenewed')
        self.today = subscription.paid_until + timedelta(days=1)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.status, 'ended')

    def test_a_stopped_founding_subscription_ends_when_billing_would_begin(self):
        subscription = self.make()
        subscription._liwan_stop_renewal('never starts')
        self.assertIsNone(subscription._liwan_timer_decision(subscription.founding_ends_on - timedelta(days=1)))
        self.assertEqual(subscription._liwan_timer_decision(subscription.founding_ends_on), 'end_unrenewed')

    def test_an_ended_subscription_has_no_decision(self):
        subscription = self.make()
        subscription._liwan_end('x')
        self.assertIsNone(subscription._liwan_timer_decision(self.day(1000)))

    def test_the_decision_is_a_pure_read(self):
        subscription = self.make()
        before = (subscription.write_date, len(subscription.log_ids), subscription.revision)
        subscription._liwan_timer_decision(subscription.founding_ends_on + timedelta(days=50))
        subscription.invalidate_recordset()
        self.assertEqual((subscription.write_date, len(subscription.log_ids), subscription.revision), before)

    def test_the_grace_days_setting_is_stored_on_the_subscription_when_the_clock_starts(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on
        self.settings.grace_days = 3
        subscription._liwan_settle_timers()
        stored = subscription.grace_ends_on
        self.assertEqual(stored, self.day(2))
        self.settings.grace_days = 30
        self.assertEqual(subscription.grace_ends_on, stored)


@tagged('post_install', '-at_install', 'liwan')
class TestInvoiceLinkedClock(LiwanSubscriptionsCase):
    """With a billing bridge linked the grace clock waits for the invoice, and never longer than the grace days."""

    def setUp(self):
        super().setUp()
        self.patch(type(self.env['liwan.subscription']), '_liwan_invoicing_linked', lambda record: True)

    def test_the_clock_waits_for_the_invoice_and_alerts_the_seller_daily(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on
        self.assertEqual(subscription._liwan_timer_decision(self.today), 'await_invoice')
        subscription._liwan_settle_timers()
        self.assertFalse(subscription.grace_ends_on)
        subscription._liwan_settle_timers()
        self.today += timedelta(days=1)
        subscription._liwan_settle_timers()
        notices = self.env['liwan.subscription.notice'].search([('subscription_id', '=', subscription.id), ('kind', '=', 'await_invoice')])
        self.assertEqual(len(notices), 2)

    def test_the_clock_starts_on_the_day_the_invoice_was_reported(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on + timedelta(days=3)
        self.bill(subscription)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.grace_ends_on, self.today + timedelta(days=6))

    def test_an_invoice_reported_on_the_first_billing_day_starts_the_clock_on_that_day(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on
        self.bill(subscription)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.grace_ends_on, subscription.founding_ends_on + timedelta(days=6))

    def test_the_wait_for_an_invoice_is_capped_at_the_grace_days(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on + timedelta(days=6)
        self.assertEqual(subscription._liwan_timer_decision(self.today), 'await_invoice')
        self.today = subscription.founding_ends_on + timedelta(days=7)
        self.assertEqual(subscription._liwan_timer_decision(self.today), 'start_grace')
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.grace_ends_on, subscription.founding_ends_on + timedelta(days=13))


@tagged('post_install', '-at_install', 'liwan')
class TestCronAndNotices(LiwanSubscriptionsCase):

    def setUp(self):
        super().setUp()
        # The hourly run commits its progress, which a test cursor refuses.
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, *args, **kwargs: float('inf'))

    def customer_mails(self, subscription):
        return [mail for mail in self.mails if mail['res_id'] == subscription.id]

    def test_the_hourly_run_settles_every_live_subscription(self):
        due = self.make(founding_in=0)
        early = self.make(founding_in=30)
        ended = self.make()
        ended._liwan_end('x')
        self.env['liwan.subscription']._liwan_run_timers()
        self.assertTrue(due.grace_ends_on)
        self.assertFalse(early.grace_ends_on)
        self.assertEqual(ended.status, 'ended')

    def test_the_run_is_idempotent_within_a_day(self):
        subscription = self.make(founding_in=0)
        self.env['liwan.subscription']._liwan_run_timers()
        snapshot = (subscription.grace_ends_on, subscription.status, len(subscription.log_ids), len(self.mails))
        self.env['liwan.subscription']._liwan_run_timers()
        self.assertEqual((subscription.grace_ends_on, subscription.status, len(subscription.log_ids), len(self.mails)), snapshot)

    def test_a_failing_subscription_does_not_stop_the_others(self):
        broken = self.make(founding_in=0)
        fine = self.make(founding_in=0)
        original = type(broken)._liwan_settle_timers

        def settle(records, today=None):
            if records.id == broken.id:
                message = 'boom'
                raise RuntimeError(message)
            return original(records, today)

        self.patch(type(broken), '_liwan_settle_timers', settle)
        with mute_logger('odoo.addons.liwan_subscriptions.models.subscription_timers'):
            self.env['liwan.subscription']._liwan_run_timers()
        self.assertFalse(broken.grace_ends_on)
        self.assertTrue(fine.grace_ends_on)

    def test_the_customer_is_told_once_when_the_grace_clock_starts(self):
        subscription = self.make(founding_in=0)
        subscription._liwan_settle_timers()
        subscription._liwan_send_reminders()
        subscription._liwan_send_reminders()
        mails = self.customer_mails(subscription)
        self.assertEqual(len(mails), 1)
        self.assertIn(subscription.reference, mails[0]['subject'])
        self.assertIn('dir="rtl"', mails[0]['body'])
        self.assertIn(subscription.grace_ends_on.isoformat(), mails[0]['body'])
        self.assertEqual(mails[0]['recipients'], [subscription.partner_id.email])

    def test_the_seller_gets_a_bell_once(self):
        subscription = self.make(founding_in=0)
        subscription._liwan_settle_timers()
        subscription._liwan_send_reminders()
        messages = self.env['mail.message'].search([
            ('model', '=', 'liwan.subscription'), ('res_id', '=', subscription.id), ('liwan_notification_kind', '=', 'subscriptions.notice'),
        ])
        self.assertEqual(messages.mapped('liwan_subscriptions_event'), ['payment_overdue'])
        self.assertEqual(messages.partner_ids, subscription.user_id.partner_id)

    def test_the_customer_is_not_mailed_while_the_tenant_may_not_act_outward(self):
        self.outward = False
        subscription = self.make(founding_in=0)
        subscription._liwan_settle_timers()
        self.assertEqual(self.mails, [])
        self.assertTrue(self.env['liwan.subscription.notice'].search([('subscription_id', '=', subscription.id), ('audience', '=', 'seller')]))
        self.assertFalse(self.env['liwan.subscription.notice'].search([('subscription_id', '=', subscription.id), ('audience', '=', 'customer')]))
        self.outward = True
        subscription._liwan_send_reminders()
        self.assertEqual(len(self.customer_mails(subscription)), 1)

    def test_the_customer_is_not_mailed_when_the_setting_is_off_or_there_is_no_address(self):
        self.settings.customer_notices_enabled = False
        subscription = self.make(founding_in=0)
        subscription._liwan_settle_timers()
        self.assertEqual(self.mails, [])
        self.settings.customer_notices_enabled = True
        subscription.partner_id.write({'email': False})
        subscription._liwan_send_reminders()
        self.assertEqual(self.mails, [])

    def test_the_founding_countdown_sends_the_latest_step_reached_once(self):
        subscription = self.make(founding_in=10)
        subscription._liwan_send_reminders()
        self.assertEqual(self.mails, [])
        self.today = subscription.founding_ends_on - timedelta(days=9)
        subscription._liwan_send_reminders()
        self.assertEqual(self.mails, [])
        self.today = subscription.founding_ends_on - timedelta(days=8)
        subscription._liwan_send_reminders()
        subscription._liwan_send_reminders()
        self.assertEqual(len(self.mails), 1)
        self.today = subscription.founding_ends_on - timedelta(days=2)
        subscription._liwan_send_reminders()
        self.assertEqual(len(self.mails), 2)
        steps = self.env['liwan.subscription.notice'].search([
            ('subscription_id', '=', subscription.id), ('kind', '=', 'founding_ending'), ('audience', '=', 'customer'),
        ]).mapped('step')
        self.assertEqual(sorted(steps), [1, 2])

    def test_the_suspension_countdown_and_the_suspended_notice(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on
        subscription._liwan_settle_timers()
        self.today = subscription.grace_ends_on + timedelta(days=1)
        subscription._liwan_settle_timers()
        subscription._liwan_send_reminders()
        kinds = self.env['liwan.subscription.notice'].search([
            ('subscription_id', '=', subscription.id), ('audience', '=', 'customer'),
        ]).mapped('kind')
        self.assertEqual(sorted(kinds), ['payment_overdue', 'suspended'])
        self.today = subscription.suspension_ends_on - timedelta(days=2)
        subscription._liwan_send_reminders()
        self.today = subscription.suspension_ends_on - timedelta(days=1)
        subscription._liwan_send_reminders()
        steps = self.env['liwan.subscription.notice'].search([
            ('subscription_id', '=', subscription.id), ('kind', '=', 'suspension_ending'),
        ]).mapped('step')
        self.assertEqual(sorted(set(steps)), [1, 2])

    def test_ending_tells_the_customer_and_the_seller(self):
        subscription = self.make()
        subscription._liwan_end('finished')
        kinds = self.env['liwan.subscription.notice'].search([('subscription_id', '=', subscription.id), ('kind', '=', 'ended')]).mapped('audience')
        self.assertEqual(sorted(kinds), ['customer', 'seller'])

    def test_without_a_sender_nothing_is_recorded_and_the_next_run_tries_again(self):
        self.patch(type(self.env['liwan.mail.send']), '_liwan_send', lambda model, *args, **kwargs: model.env['mail.mail'])
        subscription = self.make(founding_in=0)
        subscription._liwan_settle_timers()
        self.assertFalse(self.env['liwan.subscription.notice'].search([('subscription_id', '=', subscription.id), ('audience', '=', 'customer')]))

    def test_the_run_does_nothing_while_the_feature_is_closed(self):
        subscription = self.make(founding_in=0)
        set_probe_feature(self, key='subscriptions.enabled', enabled=False)
        self.env['liwan.subscription']._liwan_run_timers()
        self.assertFalse(subscription.grace_ends_on)
