# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from .common import SERVICE_REF_KEYS, LiwanQueueRouteCase
from .fake_consumer import FakeConsumer
from odoo.addons.liwan_api.tests.common import set_probe_feature

BOARD_KEYS = {'day', 'server_time', 'cursor', 'my_point_id', 'queues', 'points'}
QUEUE_KEYS = {'queue', 'call_order', 'issuing_open', 'waiting', 'longest_wait_seconds', 'next'}
POINT_KEYS = {'id', 'label', 'queue_ids', 'operator', 'opened_at', 'current'}
VISIT = 'test.visit'
# Riyadh is UTC+3. 2026-01-05 is a Monday; its hours below are 08:00 to 17:00 branch time.
BEFORE_OPENING, OPEN, LATER, AFTER_CLOSING = (f'2026-01-05 {time}:00' for time in ('04:55', '06:00', '09:00', '14:05'))
BEFORE_MIDNIGHT, AFTER_MIDNIGHT = '2026-01-05 20:59:00', '2026-01-05 21:01:00'


@tagged('post_install', '-at_install', 'liwan')
class TestQueueBoardRoutes(LiwanQueueRouteCase):

    def setUp(self):
        super().setUp()
        self.settings = self.env['liwan.queue.settings'].create({'timezone': 'Asia/Riyadh'})
        self.service = self.env['liwan.queue.service']
        self.board = self.env['liwan.queue.board']

    def _board(self):
        return self.send('GET', 'board')

    def _row(self, board, queue):
        return next(row for row in board['queues'] if row['queue']['id'] == queue.id)

    def _cursor_at(self, moment, **kwargs):
        with self.at(moment):
            return self.board._liwan_cursor(self.env.company, **kwargs)

    def _open_points(self):
        for user, point in ((self.agent, self.point_1), (self.manager, self.point_2)):
            self.service.with_user(user)._liwan_open_point(point.with_user(user))

    def test_the_board_has_exactly_the_keys_of_the_shape(self):
        self.call(self.issue())
        self.issue()
        self.sign_in(self.agent)
        board = self._board()
        self.assertEqual(set(board), BOARD_KEYS)
        self.assertEqual({row['queue']['id'] for row in board['queues']}, set((self.queue_a | self.queue_b).ids))
        self.assertEqual({row['id'] for row in board['points']}, set((self.point_1 | self.point_2).ids))
        for row in board['queues']:
            self.assertEqual(set(row), QUEUE_KEYS)
            self.assertEqual(set(row['queue']), SERVICE_REF_KEYS)
        for row in board['points']:
            self.assertEqual(set(row), POINT_KEYS)
        self.assert_ticket_shape(self._row(board, self.queue_a)['next'][0])
        self.assert_ticket_shape(next(row['current'] for row in board['points'] if row['id'] == self.point_1.id))

    def test_no_capability_and_a_closed_feature_are_refused(self):
        self.sign_in(self.outsider)
        self.send('GET', 'board', status=403)
        set_probe_feature(self, 'queue.enabled', enabled=False)
        self.sign_in(self.agent)
        self.send('GET', 'board', status=403)

    def test_an_agent_outside_the_companies_of_the_reader_is_still_named(self):
        former = new_test_user(
            self.env, login='queue_former_agent', name='Former Agent', groups='liwan_core.group_employee',
            company_id=self.other_company.id, company_ids=[Command.set(self.other_company.ids)],
        )
        ticket = self.issue()
        step = self.call(ticket)
        with self.service._liwan_writing():
            step.write({'called_by_id': former.id})
        self.point_1.operator_id = former
        # ``access.users.read`` narrows the users its holder reads to those of the working company.
        self.sign_in(self.user_with('queue.board.read', 'access.users.read', 'access.roles.read'))
        named = {'id': former.id, 'name': 'Former Agent'}
        point = next(row for row in self._board()['points'] if row['id'] == self.point_1.id)
        self.assertEqual((point['operator'], point['current']['steps'][-1]['called_by']), (named, named))
        self.assertEqual(self.send('GET', f'tickets/{ticket.id}')['steps'][-1]['called_by'], named)
        self.assertEqual(self.send('GET', 'tickets')['items'][0]['steps'][-1]['called_by'], named)
        points = self.send('GET', 'points')['items']
        self.assertEqual(next(row for row in points if row['id'] == self.point_1.id)['operator'], named)

    def test_board_counts_waiting_and_longest_wait_and_names_my_point(self):
        with self.at(fields.Datetime.now() - timedelta(minutes=10)):
            first = self.issue()
        self.issue()
        self._open_points()
        self.sign_in(self.agent)
        board = self._board()
        self.assertEqual(board['my_point_id'], self.point_1.id)
        row = self._row(board, self.queue_a)
        self.assertEqual((row['waiting'], row['issuing_open'], row['call_order']), (2, True, 'promised_time'))
        self.assertIs(type(row['longest_wait_seconds']), int)
        self.assertGreaterEqual(row['longest_wait_seconds'], 600)
        self.assertLess(row['longest_wait_seconds'], 700)
        empty = self._row(board, self.queue_b)
        self.assertEqual((empty['waiting'], empty['longest_wait_seconds'], empty['next']), (0, None, []))
        called = self.send('POST', f'points/{self.point_1.id}/next')['ticket']
        self.assertEqual(called['id'], first.id)
        point = next(row for row in self._board()['points'] if row['id'] == self.point_1.id)
        self.assertEqual((point['operator']['id'], point['current']['id']), (self.agent.id, first.id))

    def test_board_next_lists_at_most_five_in_call_order(self):
        priority = self.env['liwan.queue.priority'].create({'name_ar': 'كبار السن', 'name_en': 'Elderly'})
        ordinary = [self.issue().id for _ in range(5)]
        special = self.issue(priority_class='special', priority=priority)
        self.sign_in(self.agent)
        row = self._row(self._board(), self.queue_a)
        self.assertEqual([ticket['id'] for ticket in row['next']], [special.id, *ordinary[:4]])
        self.assertEqual(row['waiting'], 6)

    def test_cursor_changes_on_a_ticket_change_and_on_a_configuration_change(self):
        self.env['liwan.queue.priority'].create({'name_ar': 'أ', 'name_en': 'A'})
        hours = self.env['liwan.queue.hours'].create({'weekday': 0, 'from_minute': 0, 'to_minute': 60})
        self.sign_in(self.manager)
        seen = [self._board()['cursor']]

        def assert_changed(method, path, json=None):
            answer = self.send(method, path, json)
            cursor = self._board()['cursor']
            self.assertNotIn(cursor, seen, f'{method} {path}')
            seen.append(cursor)
            return answer

        ticket_id = assert_changed('POST', 'tickets', {'queue_id': self.queue_a.id})['ticket']['id']
        assert_changed('POST', f'points/{self.point_1.id}/open')
        assert_changed('POST', f'points/{self.point_1.id}/next')
        for move in ('recall', 'start', 'finish'):
            assert_changed('POST', f'tickets/{ticket_id}/{move}')
        assert_changed('PATCH', f'queues/{self.queue_a.id}', {'sequence': 3})
        assert_changed('PATCH', f'points/{self.point_2.id}', {'label': '22'})
        assert_changed('POST', 'priorities', {'name_ar': 'ب', 'name_en': 'B'})
        assert_changed('DELETE', f'hours/{hours.id}')
        assert_changed('PATCH', 'settings', {'revision': 1, 'recall_limit': 2})

    def test_cursor_changes_when_issuing_hours_open_or_close_with_no_write(self):
        self.env['liwan.queue.hours'].create({'weekday': 0, 'from_minute': 480, 'to_minute': 1020})
        opened = self._cursor_at(OPEN)
        self.assertNotEqual(self._cursor_at(BEFORE_OPENING), opened)
        self.assertNotEqual(self._cursor_at(AFTER_CLOSING), opened)
        self.assertEqual(self._cursor_at(LATER), opened)

    def test_cursor_changes_when_the_branch_day_rolls_over(self):
        self.assertNotEqual(self._cursor_at(BEFORE_MIDNIGHT), self._cursor_at(AFTER_MIDNIGHT))

    def test_cursor_changes_when_the_day_end_closes_a_ticket_of_yesterday(self):
        with self.at(BEFORE_MIDNIGHT):
            ticket = self.issue()
        open_overnight = self._cursor_at(AFTER_MIDNIGHT)
        with self.at(AFTER_MIDNIGHT):
            self.service._liwan_tick()
        self.assertEqual(ticket.state, 'closed')
        self.assertNotEqual(self._cursor_at(AFTER_MIDNIGHT), open_overnight)

    def test_cursor_is_stable_while_nothing_changes(self):
        self.issue()
        self.sign_in(self.agent)
        self.assertEqual(self._board()['cursor'], self._board()['cursor'])

    def test_cursor_is_narrowed_to_services_and_widened_by_extra(self):
        narrow = {'queues': self.queue_b}
        with self.at(OPEN):
            whole, only_b = self._cursor_at(OPEN), self._cursor_at(OPEN, **narrow)
            self.issue()
            self.assertNotEqual(self._cursor_at(OPEN), whole)
            self.assertEqual(self._cursor_at(OPEN, **narrow), only_b)
        self.assertNotEqual(self._cursor_at(OPEN, **narrow, extra=('paired',)), only_b)
        # A device whose services were all archived has an empty scope, not the whole branch.
        nothing = self.env['liwan.queue.queue']
        self.assertNotIn(self._cursor_at(OPEN, queues=nothing), (self._cursor_at(OPEN), only_b))

    def _serve(self, start, minutes):
        """Serve a ticket of service A from START for MINUTES."""
        with self.at(start):
            step = self.service._liwan_start(self.call(self.issue()))
        with self.at(start + timedelta(minutes=minutes)):
            self.service._liwan_finish(step)

    def test_estimated_wait_is_the_average_service_time_over_the_open_points(self):
        self.settings.show_estimated_wait = True
        FakeConsumer(self, VISIT, owns=True)
        start = fields.Datetime.to_datetime(OPEN)
        self._serve(start, 4)
        self._serve(start + timedelta(minutes=10), 8)
        # A consumer's service is not timed by the queue, so it is not in the average.
        with self.at(LATER):
            self.service._liwan_ensure_ticket(self.queue_a, [(VISIT, '1')], 'booked')
            self.service._liwan_answer((VISIT, '1'))
            self.service._liwan_close((VISIT, '1'), 'served')
            self.service.with_user(self.agent)._liwan_open_point(self.point_1.with_user(self.agent))
            self.assertEqual(self.board._liwan_estimated_wait_minutes(self.queue_a, 3), 18)
            self.service.with_user(self.manager)._liwan_open_point(self.point_2.with_user(self.manager))
            self.assertEqual(self.board._liwan_estimated_wait_minutes(self.queue_a, 3), 9)
            for _ticket in range(3):
                self.issue()
            slip = self.board._liwan_slip(self.issue())
        self.assertEqual((slip['waiting_ahead'], slip['estimated_wait_minutes']), (3, 9))

    def test_estimated_wait_is_null_when_the_setting_is_off_or_nothing_was_served(self):
        self._open_points()
        estimate = self.board._liwan_estimated_wait_minutes
        with self.at(LATER):
            self.settings.show_estimated_wait = True
            self.assertIsNone(estimate(self.queue_a, 2))
        self._serve(fields.Datetime.to_datetime(OPEN), 4)
        with self.at(LATER):
            self.assertEqual(estimate(self.queue_a, 2), 4)
            self.assertIsNone(estimate(self.queue_b, 2))
            self.settings.show_estimated_wait = False
            self.assertIsNone(estimate(self.queue_a, 2))
            self.settings.show_estimated_wait = True
            (self.point_1 | self.point_2).write({'operator_id': False})
            self.assertIsNone(estimate(self.queue_a, 2))

    def test_waiting_ahead_follows_the_call_order_and_is_zero_after_the_call(self):
        priority = self.env['liwan.queue.priority'].create({'name_ar': 'كبار السن', 'name_en': 'Elderly'})
        first, second = self.issue(), self.issue()
        special = self.issue(priority_class='special', priority=priority)
        ahead = [self.board._liwan_waiting_ahead(ticket.step_ids) for ticket in (special, first, second)]
        self.assertEqual(ahead, [0, 1, 2])
        self.assertEqual(self.board._liwan_waiting_ahead(self.call(second)), 0)
