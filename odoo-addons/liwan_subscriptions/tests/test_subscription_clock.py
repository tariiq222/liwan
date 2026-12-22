# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The 72-hour refund clock of a failed delivery: when it starts, stops and marks, and who is told."""
from datetime import datetime, timedelta, timezone

from odoo.tests import tagged

from .common import SubscriptionEventsCase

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

    def test_a_pending_report_stops_the_clock_and_a_new_failure_starts_a_new_one(self):
        subscription = self.failed()
        self.report(subscription, 'pending')
        self.assertEqual(subscription.delivery_failed_at, False)
        self.assertFalse(self.run_clock(subscription, 100))
        self.moment = self.MOMENT + timedelta(hours=101)
        self.report(subscription, 'failed')
        self.assertEqual(subscription.delivery_failed_at, self.moment)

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

    def test_delivery_after_the_mark_clears_it_while_live(self):
        subscription = self.failed()
        self.assertTrue(self.run_clock(subscription, HOURS))
        self.report(subscription, 'delivered')
        self.assertEqual((subscription.refund_due_at, subscription.refund_due, subscription.delivery_failed_at), (False, False, False))

    def test_an_ended_subscription_gets_no_new_mark_and_keeps_the_one_it_had(self):
        unmarked = self.failed()
        unmarked._liwan_end('over')
        self.assertFalse(self.run_clock(unmarked, HOURS + 1))
        self.assertFalse(unmarked.refund_due)
        marked = self.failed()
        self.assertTrue(self.run_clock(marked, HOURS))
        marked._liwan_end('over')
        self.assertTrue(marked.refund_due)
        self.assertEqual(marked._liwan_apply_delivery('delivered', REPORTED + timedelta(days=5)), {'applied': False})
        self.assertTrue(marked.refund_due)

    # ---- the refund policy ----

    def test_a_marked_refund_is_allowed_after_the_founding_period_until_delivery_clears_it(self):
        subscription = self.failed()
        self.today = subscription.founding_ends_on + timedelta(days=4)
        refused = {'allowed': False, 'reason': 'after_founding'}
        self.assertEqual(subscription._liwan_refund_allowed(), refused)
        self.assertTrue(self.run_clock(subscription, HOURS))
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': True, 'reason': 'delivery_failed'})
        self.report(subscription, 'delivered')
        self.assertEqual(subscription._liwan_refund_allowed(), refused)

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
