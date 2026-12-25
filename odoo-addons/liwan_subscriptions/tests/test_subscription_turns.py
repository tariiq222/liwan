# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Every subscription has its turn in the hourly run, however little time one call of the cron has."""
from datetime import datetime, timedelta, timezone

from odoo import SUPERUSER_ID, api
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import LiwanSubscriptionsCase
from .turns_common import CommittedTurnsCase, RowBudget

TIMERS_CRON = 'liwan_subscriptions.ir_cron_liwan_subscriptions_timers'
TIMERS_LOGGER = 'odoo.addons.liwan_subscriptions.models.subscription_timers'


@tagged('post_install', '-at_install', 'liwan')
class TestTurnsOfTheTimers(LiwanSubscriptionsCase):
    """A call has time for two rows and there are five."""

    def setUp(self):
        super().setUp()
        self.budget = RowBudget(2)
        budget = self.budget
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, *args, **kwargs: budget.commit(*args, **kwargs))

    def run_timers(self):
        self.budget.begin()
        self.env['liwan.subscription']._liwan_run_timers()
        self.env.invalidate_all()

    def visits(self, broken=None):
        """The ids settled from now on; ``broken`` fails each time."""
        visited = []

        def settle(record, today=None):
            visited.append(record.id)
            if record == broken:
                raise ZeroDivisionError
            return []

        self.patch(type(self.env['liwan.subscription']), '_liwan_settle_timers', settle)
        return visited

    def stamp(self, subscription):
        self.env.cr.execute('SELECT timers_visited_at FROM liwan_subscription WHERE id = %s', [subscription.id])
        return self.env.cr.fetchone()[0]

    def test_repeated_calls_reach_every_subscription_the_longest_unvisited_first(self):
        first, second, third, fourth, fifth = [self.make().id for _ in range(5)]
        visited = self.visits()
        for _ in range(3):
            self.run_timers()
            self.assertEqual(self.budget.remaining, 3)
        self.assertEqual(visited, [first, second, third, fourth, fifth, first])

    def test_a_failing_subscription_takes_its_turn_and_no_more(self):
        rows = [self.make() for _ in range(5)]
        visited = self.visits(broken=rows[0])
        with mute_logger(TIMERS_LOGGER):
            for _ in range(3):
                self.run_timers()
        self.assertEqual(visited, [*(row.id for row in rows), rows[0].id])

    def test_a_call_with_time_for_all_visits_each_once_and_leaves_none(self):
        self.budget.rows = 100
        rows = [self.make() for _ in range(5)]
        visited = self.visits()
        self.run_timers()
        self.assertEqual((visited, self.budget.remaining), ([row.id for row in rows], 0))

    def test_a_turn_changes_nothing_that_anyone_sees(self):
        subscription = self.make()
        self.env.flush_all()
        self.env.cr.execute("UPDATE liwan_subscription SET write_date = '2027-01-01 00:00:00' WHERE id = %s", [subscription.id])
        self.env.invalidate_all()

        def seen():
            notices = self.env['liwan.subscription.notice'].search_count([('subscription_id', '=', subscription.id)])
            return subscription.write_date, subscription.revision, subscription.revised_at, len(subscription.log_ids), notices, len(self.mails)

        before = seen()
        self.assertIsNone(self.stamp(subscription))
        self.run_timers()
        self.assertTrue(self.stamp(subscription))
        self.assertEqual(seen(), before)

    def test_nobody_reads_or_writes_the_stamp(self):
        subscription = self.make()
        with self.assertRaises(AccessError):
            subscription.with_user(self.manager).read(['timers_visited_at'])
        [dataset] = [item for item in self.env['liwan.tenant.export.hooks']._liwan_export_datasets() if item['key'] == 'subscriptions']
        self.assertFalse([name for name in dataset['header'] if name.endswith('_visited_at')])

    def test_the_held_back_ended_mails_take_their_turns_too(self):
        self.outward = False
        rows = [self.make() for _ in range(5)]
        for row in rows:
            row._liwan_end('over')
        self.outward = True
        for _ in range(3):
            self.run_timers()
        self.assertEqual(sorted(mail['res_id'] for mail in self.mails), [row.id for row in rows])

    def test_the_marks_that_come_back_take_their_turns_too(self):
        held = [True]
        none = self.env['liwan.subscription.charge']
        self.patch(type(self.env['liwan.subscription']), '_liwan_held_payments', lambda record: (held[0], none))
        rows = self.env['liwan.subscription'].browse([self.make().id for _ in range(5)])
        for row in rows:
            row._liwan_end('over')
            row._liwan_mark_payment_on_ended()
        self.today = self.day(30)
        held[0] = False
        for row in rows:
            row._liwan_payment_given_back()
        self.assertEqual(rows.mapped('refund_due_at'), [False] * 5)
        held[0] = True
        for marked in (2, 4, 5):
            self.run_timers()
            self.assertEqual(len(rows.filtered('refund_due_at')), marked)

    def test_an_ended_subscription_with_nothing_to_do_has_no_turn(self):
        subscription = self.make()
        subscription._liwan_end('over')
        self.today = self.day(30)
        self.run_timers()
        self.assertIsNone(self.stamp(subscription))


@tagged('post_install', '-at_install', 'liwan')
class TestTurnsAcrossCronCalls(CommittedTurnsCase):
    """The loop of Odoo's cron, several jobs per pass."""

    def setUp(self):
        super().setUp()
        self.forget_cron(TIMERS_CRON)
        model = type(self.env['liwan.subscription'])
        case = self
        self.broken = None

        def settle(record, today=None):
            case.visits.append(record.id)
            if record.id == case.broken:
                raise ZeroDivisionError
            return []

        self.patch(model, '_liwan_settle_timers', settle)
        self.patch(model, '_liwan_settle_delivery_clock', lambda record, now=None: False)

    def test_a_pass_goes_on_where_the_last_job_stopped_and_then_ends(self):
        self.assert_every_row_has_its_turn(TIMERS_CRON)

    def test_a_held_row_neither_stops_the_pass_nor_loses_its_place(self):
        self.assert_a_held_row_keeps_its_place(TIMERS_CRON)

    @mute_logger(TIMERS_LOGGER)
    def test_a_held_row_and_a_failing_one_together(self):
        self.broken = self.ids[1]
        self.assert_a_held_row_keeps_its_place(TIMERS_CRON)

    def test_a_failed_delivery_is_told_by_the_pass_that_goes_on(self):
        self.assertEqual(self.job(TIMERS_CRON), ('partially done', self.ids[:2]))
        with self.registry.cursor() as cursor:
            subscription = api.Environment(cursor, SUPERUSER_ID, self.context)['liwan.subscription'].browse(self.ids[0])
            subscription._liwan_apply_delivery('failed', datetime.now(timezone.utc) + timedelta(seconds=1))
        self.assertEqual(self.job(TIMERS_CRON), ('partially done', [self.ids[0], self.ids[2]]))

    def end_two_rows(self):
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, self.context)
            for subscription in env['liwan.subscription'].browse(self.ids[:2]):
                subscription._liwan_end('over')

    def visit_ended_rows_first(self, during):
        """One job with time for all; ``during`` runs inside the visit of the second ended row, which is visited without its
        lock."""
        case = self
        send = type(self.env['liwan.subscription'])._liwan_send_ended_notices
        disturb = [during]

        def send_ended_notices(record):
            case.visits.append(record.id)
            send(record)
            if record.id == case.ids[1] and disturb:
                disturb[0](record)

        self.patch(type(self.env['liwan.subscription']), '_liwan_send_ended_notices', send_ended_notices)
        self.assertEqual(self.job(TIMERS_CRON, seconds=60), ('fully done', self.ids))
        disturb.clear()

    def assert_the_second_row_waits_first(self):
        with self.registry.cursor() as cursor:
            cursor.execute('SELECT timers_visited_at FROM liwan_subscription WHERE id = %s', [self.ids[1]])
            self.assertIsNone(cursor.fetchone()[0])
        self.assertEqual(self.job(TIMERS_CRON), ('partially done', [self.ids[1], self.ids[0]]))

    def test_an_ended_row_changed_during_its_visit_keeps_its_place(self):
        def change(record):
            with self.registry.cursor() as cursor:
                cursor.execute('UPDATE liwan_subscription SET write_date = write_date WHERE id = %s', [record.id])

        self.end_two_rows()
        self.visit_ended_rows_first(change)
        self.assert_the_second_row_waits_first()

    def test_an_ended_row_held_during_its_stamp_keeps_its_place(self):
        def fail_fast(record):
            record.env.cr.execute("SET LOCAL lock_timeout = '2s'")

        self.end_two_rows()
        with self.held(self.ids[1]):
            self.visit_ended_rows_first(fail_fast)
        self.assert_the_second_row_waits_first()
