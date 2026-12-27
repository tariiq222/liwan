# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The delivery and usage reports, the pull and the snapshot builder, by the model methods the routes call."""
from datetime import datetime, timedelta, timezone

from odoo.tests import tagged

from .common import SubscriptionEventsCase

UTC = timezone.utc
EPOCH = datetime(2000, 1, 1, tzinfo=UTC)
BASE_REPORT = datetime(2027, 1, 10, 8, 0, 0, tzinfo=UTC)
WORKSPACE = 'https://acme.workspace.example.sa'


@tagged('post_install', '-at_install', 'liwan')
class TestDeliveryReport(SubscriptionEventsCase):

    def at(self, seconds=0):
        return BASE_REPORT + timedelta(seconds=seconds)

    def updates(self, subscription):
        return [item['data'] for item in self.events(subscription) if item['type'] == 'subscription.updated']

    def delivery_rows(self, subscription):
        return [
            (row.from_status, row.to_status, row.trigger, row.detail, row.revision_after)
            for row in subscription.log_ids.sorted('id') if row.kind == 'delivery'
        ]

    def test_each_change_of_the_delivery_state_writes_one_log_row(self):
        subscription = self.make()
        subscription._liwan_apply_delivery('failed', self.at(10), reason='no capacity')
        subscription._liwan_apply_delivery('failed', self.at(11), reason='still no capacity')
        subscription._liwan_apply_delivery('delivered', self.at(5))
        rows = [('pending', 'failed', 'system', 'no capacity', 2)]
        self.assertEqual(self.delivery_rows(subscription), rows)
        subscription._liwan_apply_delivery('delivered', self.at(12))
        self.assertEqual(self.delivery_rows(subscription), [*rows, ('failed', 'delivered', 'system', False, 3)])

    def test_ending_logs_the_failed_delivery_only_when_the_state_changes(self):
        retried, failed = self.make(), self.make()
        for subscription in (retried, failed):
            subscription._liwan_apply_delivery('failed', self.at())
        retried._liwan_apply_delivery('pending', self.at(1))
        for subscription in (retried, failed):
            subscription._liwan_end('over')
        self.assertEqual(
            self.delivery_rows(retried)[-1], ('pending', 'failed', 'system', False, retried.revision),
        )
        self.assertEqual(len(self.delivery_rows(retried)), 3)
        self.assertEqual(len(self.delivery_rows(failed)), 1)

    def test_a_delivery_report_changes_the_state_bumps_once_and_emits_updated(self):
        subscription = self.make()
        answer = subscription._liwan_apply_delivery('delivered', self.at(), workspace_url=WORKSPACE)
        self.assertEqual(answer, {'applied': True, 'revision': 2})
        self.assertEqual((subscription.delivery_state, subscription.workspace_url, subscription.revision), ('delivered', WORKSPACE, 2))
        self.assertEqual(subscription.delivery_reported_at, datetime(2027, 1, 10, 8, 0, 0))
        events = self.updates(subscription)
        self.assertEqual([(item['revision'], item['delivery_state']) for item in events], [(2, 'delivered')])

    def test_an_older_or_equal_report_is_ignored_and_changes_nothing(self):
        subscription = self.make()
        subscription._liwan_apply_delivery('delivered', self.at(10), workspace_url=WORKSPACE)
        events = self.events(subscription)
        for seconds in (10, 9, -1000):
            with self.subTest(seconds=seconds):
                self.assertEqual(subscription._liwan_apply_delivery('failed', self.at(seconds), reason='late'), {'applied': False})
                self.assertEqual((subscription.delivery_state, subscription.delivery_reason, subscription.revision), ('delivered', False, 2))
        self.assertEqual(self.events(subscription), events)

    def test_the_same_report_again_is_idempotent(self):
        subscription = self.make()
        subscription._liwan_apply_delivery('delivered', self.at(), workspace_url=WORKSPACE)
        self.assertEqual(subscription._liwan_apply_delivery('delivered', self.at(), workspace_url=WORKSPACE), {'applied': False})
        self.assertEqual(subscription._liwan_apply_delivery('delivered', self.at(5), workspace_url=WORKSPACE), {'applied': True, 'revision': 2})
        self.assertEqual(len(self.updates(subscription)), 1)

    def test_a_newer_report_with_the_same_state_updates_the_reason_without_a_revision(self):
        subscription = self.make()
        subscription._liwan_apply_delivery('failed', self.at(), reason='no capacity')
        self.assertEqual(subscription._liwan_apply_delivery('failed', self.at(1), reason='still no capacity'), {'applied': True, 'revision': 2})
        self.assertEqual((subscription.delivery_reason, subscription.revision), ('still no capacity', 2))
        self.assertEqual(len(self.updates(subscription)), 1)

    def test_a_report_replaces_the_reason_and_keeps_the_address_when_none_comes(self):
        subscription = self.make()
        subscription._liwan_apply_delivery('delivered', self.at(), workspace_url=WORKSPACE)
        subscription._liwan_apply_delivery('failed', self.at(1), reason='crashed')
        self.assertEqual((subscription.delivery_reason, subscription.workspace_url), ('crashed', WORKSPACE))
        subscription._liwan_apply_delivery('delivered', self.at(2))
        self.assertEqual((subscription.delivery_reason, subscription.workspace_url), (False, WORKSPACE))

    def test_the_time_zone_of_the_report_is_converted_to_utc(self):
        subscription = self.make()
        riyadh = timezone(timedelta(hours=3))
        subscription._liwan_apply_delivery('delivered', datetime(2027, 1, 10, 11, 0, 0, 900000, tzinfo=riyadh))
        self.assertEqual(subscription.delivery_reported_at, datetime(2027, 1, 10, 8, 0, 0))

    def test_a_naive_report_time_is_read_as_utc(self):
        subscription = self.make()
        subscription._liwan_apply_delivery('delivered', datetime(2027, 1, 10, 8, 0, 0, 400000))
        self.assertEqual(subscription.delivery_reported_at, datetime(2027, 1, 10, 8, 0, 0))

    def test_a_bad_value_is_refused_and_changes_nothing(self):
        subscription = self.make()
        self.refused(lambda: subscription._liwan_apply_delivery('broken', self.at()), 422, 'invalid', field='state')
        self.refused(lambda: subscription._liwan_apply_delivery('failed', self.at(), reason='x' * 501), 422, 'invalid', field='reason')
        self.refused(lambda: subscription._liwan_apply_delivery('delivered', self.at(), workspace_url='http://x.example.sa'), 422, 'invalid', field='workspace_url')
        self.assertEqual((subscription.delivery_state, subscription.revision, subscription.delivery_reported_at), ('pending', 1, False))

    def test_a_delivery_report_on_an_ended_subscription_is_accepted_and_writes_nothing(self):
        subscription = self.make()
        subscription._liwan_end('over')
        events = self.events(subscription)
        answer = {'applied': True, 'revision': subscription.revision}
        for seconds in (0, 0, 5):
            self.assertEqual(subscription._liwan_apply_delivery('delivered', self.at(seconds), workspace_url=WORKSPACE), answer)
        self.assertEqual(
            (subscription.status, subscription.delivery_state, subscription.workspace_url, subscription.delivery_reported_at),
            ('ended', 'pending', False, False),
        )
        self.assertEqual(self.events(subscription), events)

    # ---- usage ----

    def line(self, subscription, product):
        return subscription.line_ids.filtered(lambda line: line.product_id.product_tmpl_id == product)

    def test_a_usage_report_writes_the_lines_and_bumps_nothing(self):
        subscription = self.make()
        events = self.events(subscription)
        answer = subscription._liwan_apply_usage([
            {'product_code': 'APP-CRM', 'used': 3, 'limit': 10}, {'product_code': 'APP-HELPDESK', 'used': 1.5},
        ], self.at())
        self.assertEqual(answer, {'applied': True, 'revision': 1})
        self.assertEqual((self.line(subscription, self.crm).usage_used, self.line(subscription, self.crm).usage_limit), (3, 10))
        self.assertEqual((self.line(subscription, self.desk).usage_used, self.line(subscription, self.desk).usage_limit), (1.5, 0))
        self.assertEqual((subscription.revision, subscription.revised_at), (1, self.MOMENT))
        self.assertEqual(self.events(subscription), events)

    def test_an_unknown_product_code_is_ignored_and_the_others_apply(self):
        subscription = self.make()
        answer = subscription._liwan_apply_usage([
            {'product_code': 'NOT-HERE', 'used': 9}, {'product_code': 'APP-CRM', 'used': 4},
        ], self.at())
        self.assertTrue(answer['applied'])
        self.assertEqual(self.line(subscription, self.crm).usage_used, 4)

    def test_a_stale_or_equal_usage_report_is_ignored_and_a_missing_limit_keeps_the_limit(self):
        subscription = self.make()
        subscription._liwan_apply_usage([{'product_code': 'APP-CRM', 'used': 3, 'limit': 10}], self.at(10))
        for seconds in (10, 0):
            self.assertEqual(subscription._liwan_apply_usage([{'product_code': 'APP-CRM', 'used': 99}], self.at(seconds)), {'applied': False})
        self.assertEqual(self.line(subscription, self.crm).usage_used, 3)
        subscription._liwan_apply_usage([{'product_code': 'APP-CRM', 'used': 5}], self.at(11))
        self.assertEqual((self.line(subscription, self.crm).usage_used, self.line(subscription, self.crm).usage_limit), (5, 10))

    def test_the_usage_and_the_delivery_clocks_are_independent(self):
        subscription = self.make()
        subscription._liwan_apply_delivery('delivered', self.at(100))
        self.assertTrue(subscription._liwan_apply_usage([{'product_code': 'APP-CRM', 'used': 1}], self.at(1))['applied'])

    def test_an_ended_subscription_still_records_usage(self):
        subscription = self.make()
        subscription._liwan_end('over')
        self.assertTrue(subscription._liwan_apply_usage([{'product_code': 'APP-CRM', 'used': 8}], self.at())['applied'])
        self.assertEqual(self.line(subscription, self.crm).usage_used, 8)
        self.assertEqual(subscription.status, 'ended')


@tagged('post_install', '-at_install', 'liwan')
class TestPull(SubscriptionEventsCase):

    def pull(self, since=EPOCH, after_id=0, limit=100):
        return self.env['liwan.subscription']._liwan_pull_snapshots(since, after_id, limit)

    def made_at(self, minutes):
        self.moment = self.MOMENT + timedelta(minutes=minutes)
        return self.make()

    def test_the_pull_orders_by_the_revision_moment_then_the_id_and_counts_every_match(self):
        first, second = self.made_at(0), self.made_at(0)
        third = self.made_at(5)
        page, total = self.pull()
        self.assertEqual((page.ids, total), ([first.id, second.id, third.id], 3))
        self.moment = self.MOMENT + timedelta(minutes=9)
        first._liwan_edit({'admin_name': 'Mona'}, 'x')
        page, total = self.pull()
        self.assertEqual(page.ids, [second.id, third.id, first.id])

    def test_the_keyset_continues_after_the_last_row_with_no_gap_and_no_repeat(self):
        made = [self.made_at(minutes) for minutes in (0, 0, 0, 5, 5)]
        seen, since, after_id = [], EPOCH, 0
        while True:
            page, _total = self.pull(since, after_id, limit=2)
            seen += page.ids
            if len(page) < 2:
                break
            since, after_id = page[-1].revised_at.replace(tzinfo=UTC), page[-1].id
        self.assertEqual(seen, [subscription.id for subscription in made])

    def test_the_cursor_is_exclusive_and_the_total_counts_what_remains(self):
        first, second, third = self.made_at(0), self.made_at(0), self.made_at(3)
        page, total = self.pull(first.revised_at, first.id, limit=1)
        self.assertEqual((page.ids, total), ([second.id], 2))
        page, total = self.pull(third.revised_at, third.id)
        self.assertEqual((page.ids, total), ([], 0))
        page, total = self.pull(self.MOMENT + timedelta(minutes=1), 0)
        self.assertEqual((page.ids, total), ([third.id], 1))

    def test_a_usage_write_does_not_move_a_subscription_in_the_pull(self):
        subscription = self.made_at(0)
        self.moment = self.MOMENT + timedelta(minutes=30)
        subscription._liwan_apply_usage([{'product_code': 'APP-CRM', 'used': 2}], BASE_REPORT)
        page, _total = self.pull(self.MOMENT, subscription.id)
        self.assertEqual(page.ids, [])

    def test_an_ended_subscription_is_pulled_and_the_naive_and_aware_cursors_agree(self):
        subscription = self.made_at(0)
        subscription._liwan_end('over')
        aware, _ = self.pull(EPOCH)
        naive, _ = self.pull(EPOCH.replace(tzinfo=None))
        self.assertEqual((aware.ids, naive.ids), ([subscription.id], [subscription.id]))
        self.assertEqual(aware.status, 'ended')

    def test_a_row_stamped_with_the_cursor_moment_is_returned_by_its_id(self):
        first, second = self.made_at(0), self.made_at(0)
        page, _total = self.pull(first.revised_at, 0)
        self.assertEqual(page.ids, [first.id, second.id])
