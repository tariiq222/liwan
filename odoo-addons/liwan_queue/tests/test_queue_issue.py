# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date, datetime

from psycopg2 import IntegrityError

from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import LiwanQueueCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_queue.models.queue_counter import NEVER_DAY

MONDAY = '2026-01-05 07:00:00'
TUESDAY = '2026-01-06 07:00:00'
KEY = 'attempt-0123456789'


@tagged('post_install', '-at_install', 'liwan')
class TestQueueIssue(LiwanQueueCase):

    def setUp(self):
        super().setUp()
        self.company = self.env.company
        self.company.partner_id.tz = False  # the branch clock is Riyadh, UTC+3
        self.service = self.env['liwan.queue.service']

    def _counters(self, queue):
        """``{day: last}`` as stored: the counter is written by SQL, behind the cache."""
        self.env.invalidate_all()
        rows = self.env['liwan.queue.counter'].search([('queue_id', '=', queue.id)])
        return {row.day: row.last for row in rows}

    def _assert_refused(self, code, status, field, **kwargs):
        with self.assertRaises(LiwanAccessRule) as caught:
            self.issue(**kwargs)
        self.assertEqual((caught.exception.code, caught.exception.status, caught.exception.field), (code, status, field))

    def _assert_refused_by_database(self, step, values):
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'), self.cr.savepoint():
            with self.service._liwan_writing():
                step.write(values)
            self.env.flush_all()

    def test_numbers_run_per_service_and_day(self):
        with self.at(MONDAY):
            numbers = [self.issue(queue).number for queue in (self.queue_a, self.queue_a, self.queue_b)]
        self.assertEqual(numbers, ['A-001', 'A-002', 'B-001'])
        with self.at(TUESDAY):
            self.assertEqual(self.issue().number, 'A-001')
        self.assertEqual(self._counters(self.queue_a), {date(2026, 1, 5): 2, date(2026, 1, 6): 1})

    def test_never_reset_keeps_counting_across_days(self):
        with self.at('2026-01-04 07:00:00'):
            self.env['liwan.queue.settings'].create({'numbering_reset': 'never'})
        with self.at(MONDAY):
            self.assertEqual(self.issue().number, 'A-001')
        with self.at(TUESDAY):
            self.assertEqual(self.issue().number, 'A-002')
        self.assertEqual(self._counters(self.queue_a), {NEVER_DAY: 2})

    def test_issue_opens_one_waiting_step(self):
        with self.at(MONDAY):
            ticket = self.issue()
        self.assertEqual((ticket.state, ticket.company_id, ticket.source), ('open', self.company, 'reception'))
        self.assertEqual((ticket.priority_class, ticket.request_key), ('walk_in', False))
        step = ticket.step_ids
        self.assertEqual(len(step), 1)
        self.assertEqual((step.state, step.queue_id, step.call_count), ('waiting', self.queue_a, 0))
        self.assertEqual((step.entered_at, step.queued_at), (datetime(2026, 1, 5, 7), datetime(2026, 1, 5, 7)))
        self.assertFalse(step.outcome or step.called_at or step.started_at or step.left_at)

    def test_ticket_day_is_the_branch_date(self):
        with self.at('2026-01-01 10:00:00'):
            self.assertEqual(self.issue().day, date(2026, 1, 1))
        with self.at('2026-01-01 21:30:00'):
            ticket = self.issue()
        self.assertEqual((ticket.day, ticket.number), (date(2026, 1, 2), 'A-001'))

    def test_special_needs_a_priority_and_other_classes_refuse_one(self):
        Priority = self.env['liwan.queue.priority']
        priority = Priority.create({'name_ar': 'كبار السن', 'name_en': 'Elderly'})
        foreign = Priority.create({'company_id': self.other_company.id, 'name_ar': 'أ', 'name_en': 'A'})
        ticket = self.issue(priority_class='special', priority=priority)
        self.assertEqual((ticket.priority_class, ticket.priority_id), ('special', priority))
        self._assert_refused('invalid', 422, 'priority_id', priority_class='special')
        self._assert_refused('invalid', 422, 'priority_id', priority_class='special', priority=foreign)
        for priority_class in ('walk_in', 'booked'):
            self._assert_refused('invalid', 422, 'priority_id', priority_class=priority_class, priority=priority)
        priority.active = False
        self._assert_refused('invalid', 422, 'priority_id', priority_class='special', priority=priority)

    def test_issue_refuses_an_archived_or_foreign_service(self):
        self.queue_a.active = False
        for queue in (self.queue_a, self.other_queue):
            self._assert_refused('not_found', 404, 'queue_id', queue=queue)
            self.assertEqual(self._counters(queue), {})

    def test_token_is_random_and_at_least_32_characters(self):
        tokens = {self.issue().access_token for _ in range(3)}
        self.assertEqual(len(tokens), 3)
        self.assertGreaterEqual(min(map(len, tokens)), 32)

    def test_same_key_and_issuer_on_the_same_day_answer_the_first_ticket(self):
        with self.at(MONDAY):
            first = self.issue(issuer='device-5', request_key=KEY)
            # The body of the repeat is not compared, and the service may have been archived in between.
            self.queue_b.active = False
            again = self.issue(self.queue_b, issuer='device-5', request_key=KEY)
        self.assertEqual((again, again.number, again.access_token), (first, 'A-001', first.access_token))
        self.assertEqual(len(first.step_ids), 1)
        self.assertEqual(list(self._counters(self.queue_a).values()), [1])
        self.assertEqual(self._counters(self.queue_b), {})

    def test_two_keys_give_two_numbers(self):
        with self.at(MONDAY):
            numbers = [self.issue(issuer='device-5', request_key=f'{KEY}-{n}').number for n in range(2)]
        self.assertEqual(numbers, ['A-001', 'A-002'])

    def test_the_same_key_from_another_issuer_or_on_the_next_day_is_a_new_ticket(self):
        with self.at(MONDAY):
            first = self.issue(issuer='device-5', request_key=KEY)
            other_issuer = self.issue(issuer='user-5', request_key=KEY)
        with self.at(TUESDAY):
            next_day = self.issue(issuer='device-5', request_key=KEY)
        self.assertEqual(len(first | other_issuer | next_day), 3)
        self.assertEqual((other_issuer.number, next_day.number), ('A-002', 'A-001'))

    def test_a_key_without_an_issuer_is_a_programming_error(self):
        with self.assertRaises(ValueError):
            self.issue(request_key=KEY)

    def test_an_agent_issues_with_its_own_access(self):
        ticket = self.service.with_user(self.agent)._liwan_issue(
            self.queue_a.with_user(self.agent), source='reception', issuer=f'user-{self.agent.id}', request_key=KEY,
        )
        self.assertEqual((ticket.create_uid, ticket.step_ids.state), (self.agent, 'waiting'))
        with self.assertRaises(AccessError):
            self.service.with_user(self.outsider)._liwan_issue(self.queue_a.with_user(self.outsider), source='reception')

    def test_direct_write_outside_the_service_is_refused(self):
        ticket = self.issue()
        for env in (self.env, self.env(user=self.agent)):
            own = ticket.with_env(env)
            for operation in (
                lambda own=own: own.step_ids.write({'state': 'left'}),
                lambda own=own: own.write({'state': 'closed'}),
                lambda own=own: own.write({'display_label': 'x'}),
                lambda own=own: own.step_ids.unlink(),
                lambda own=own: own.unlink(),
                lambda own=own: own.copy(),
                lambda env=env, own=own: env['liwan.queue.ticket.link'].create({'ticket_id': own.id, 'kind': 'k', 'ref': '1'}),
            ):
                with self.assertRaises(AccessError):
                    operation()
        self.assertEqual((ticket.state, ticket.step_ids.state), ('open', 'waiting'))

    def test_the_writing_block_closes_after_an_error_and_can_be_nested(self):
        step = self.issue().step_ids
        with self.assertRaises(ZeroDivisionError), self.service._liwan_writing():
            raise ZeroDivisionError
        with self.assertRaises(AccessError):
            step.write({'sent_back': True})
        with self.service._liwan_writing():
            with self.service._liwan_writing():
                step.write({'sent_back': True})
            step.write({'call_count': 1})
        self.assertEqual((step.sent_back, step.call_count), (True, 1))

    def test_was_served_follows_the_outcome(self):
        ticket = self.issue()
        self.assertFalse(ticket._liwan_was_served())
        with self.service._liwan_writing():
            ticket.step_ids.write({'state': 'left', 'outcome': 'no_show'})
        self.assertFalse(ticket._liwan_was_served())
        with self.service._liwan_writing():
            # No started_at: a consumer that answered the step leaves it empty, and the ticket was still served.
            ticket.step_ids.write({'outcome': 'served'})
        self.assertTrue(ticket._liwan_was_served())

    def test_a_point_holds_one_called_ticket(self):
        first, second = self.issue().step_ids, self.issue().step_ids
        called = {'state': 'called', 'called_at': datetime(2026, 1, 5, 7), 'point_id': self.point_1.id}
        with self.service._liwan_writing():
            first.write(called)
        self.env.flush_all()
        self._assert_refused_by_database(second, called)
        with self.service._liwan_writing():
            first.write({'state': 'left', 'outcome': 'served'})
            self.env.flush_all()
            second.write(called)
        self.env.flush_all()

    def test_a_called_step_has_exactly_one_destination(self):
        step = self.issue().step_ids
        called = {'state': 'called', 'called_at': datetime(2026, 1, 5, 7)}
        self._assert_refused_by_database(step, called)
        self._assert_refused_by_database(step, {**called, 'point_id': self.point_1.id, 'destination_label': 'Lab'})
        with self.service._liwan_writing():
            step.write({**called, 'destination_label': 'Lab'})
        self.env.flush_all()
