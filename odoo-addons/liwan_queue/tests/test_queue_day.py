# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo.tests import tagged
from odoo.tools import SQL

from .common import LiwanQueueCase

# Riyadh is UTC+3. 2026-01-05 is a Monday; its hours below end at 17:00 branch time, 14:00 UTC.
YESTERDAY, YESTERDAY_LATER = '2026-01-04 07:00:00', '2026-01-04 07:05:00'
TODAY, BEFORE_CLOSE = '2026-01-05 07:00:00', '2026-01-05 13:55:00'
AFTER_CLOSE, ISSUED_AFTER_CLOSE, NEXT_TICK = '2026-01-05 14:05:00', '2026-01-05 14:30:00', '2026-01-05 14:35:00'
# A branch on UTC closing at 12:00: at 09:30 UTC it is past noon in Riyadh but not there.
UTC_OPEN, UTC_CLOSED = '2026-01-05 09:30:00', '2026-01-05 12:05:00'


@tagged('post_install', '-at_install', 'liwan')
class TestQueueDay(LiwanQueueCase):

    def setUp(self):
        super().setUp()
        self.service = self.env['liwan.queue.service']
        self.settings = self.env['liwan.queue.settings'].create({'timezone': 'Asia/Riyadh'})

    def _tick(self, moment):
        with self.at(moment):
            self.service._liwan_tick()
        self.env.flush_all()

    def _open_points(self):
        for user, point in ((self.agent, self.point_1), (self.manager, self.point_2)):
            self.service.with_user(user)._liwan_open_point(point.with_user(user))

    def _other_ticket(self):
        service = self.service.with_company(self.other_company)
        return service._liwan_issue(self.other_queue, source='reception')

    def _monday_hours(self):
        self.env['liwan.queue.hours'].create({'weekday': 0, 'from_minute': 480, 'to_minute': 1020})

    def _state(self, ticket):
        step = ticket.step_ids[-1:]
        return step.state, step.outcome, step.auto_closed, ticket.state

    def test_day_end_cancels_waiting_and_called_and_serves_serving(self):
        with self.at(YESTERDAY):
            waiting, called, serving = self.issue(), self.issue(), self.issue()
            self.call(called, self.point_1)
            self.service._liwan_start(self.call(serving, self.point_2))
        with self.at(TODAY):
            current = self.issue()
        self._tick(TODAY)
        self.assertEqual(self._state(waiting), ('left', 'cancelled', False, 'closed'))
        self.assertEqual(self._state(called), ('left', 'cancelled', False, 'closed'))
        self.assertEqual(self._state(serving), ('left', 'served', True, 'closed'))
        self.assertEqual(self._state(current), ('waiting', False, False, 'open'))

    def test_day_end_releases_every_point(self):
        with self.at(YESTERDAY):
            self._open_points()
            self.call(self.issue(), self.point_1)
        self._tick(YESTERDAY_LATER)
        self.assertEqual(self.point_1.operator_id | self.point_2.operator_id, self.agent | self.manager)
        self._tick(TODAY)
        for point in (self.point_1, self.point_2):
            self.assertFalse(point.operator_id or point.opened_at)

    def test_day_end_releases_an_archived_point(self):
        with self.at(YESTERDAY):
            self._open_points()
        self.point_1.active = False
        self._tick(TODAY)
        self.assertFalse(self.point_1.operator_id or self.point_1.opened_at)

    def test_serve_remaining_keeps_waiting_steps_after_hours(self):
        self._monday_hours()
        with self.at(TODAY):
            ticket = self.issue()
        self._tick(AFTER_CLOSE)
        self.assertEqual(self._state(ticket), ('waiting', False, False, 'open'))

    def test_cancel_at_close_cancels_waiting_steps_after_the_last_interval(self):
        self._monday_hours()
        self.settings.closing_policy = 'cancel_at_close'
        with self.at(TODAY):
            waiting, called, moved, postponed = self.issue(), self.issue(), self.issue(), self.issue()
            self.call(called, self.point_1)
            self.call(postponed, self.point_2)
        self._tick(BEFORE_CLOSE)
        self.assertEqual(waiting.step_ids.state, 'waiting')
        # Both join a line after the hours ended; the transfer keeps the time of the step it leaves.
        with self.at(AFTER_CLOSE):
            self.service._liwan_transfer(moved.step_ids, self.queue_b)
            self.service._liwan_postpone(postponed.step_ids)
        self._tick(AFTER_CLOSE)
        self.assertEqual(self._state(waiting), ('left', 'cancelled', False, 'closed'))
        self.assertEqual(self._state(called), ('called', False, False, 'open'))
        self.assertEqual(self._state(moved), ('waiting', False, False, 'open'))
        self.assertEqual(self._state(postponed), ('waiting', False, False, 'open'))
        # Staff may still issue after closing: that visitor was not waiting when the hours ended.
        with self.at(ISSUED_AFTER_CLOSE):
            late = self.issue()
        self._tick(NEXT_TICK)
        self.assertEqual(self._state(late), ('waiting', False, False, 'open'))

    def test_each_branch_closes_on_its_own_clock_and_policy(self):
        self._monday_hours()
        self.env['liwan.queue.settings'].create({
            'company_id': self.other_company.id, 'timezone': 'UTC', 'closing_policy': 'cancel_at_close',
        })
        self.env['liwan.queue.hours'].create({
            'company_id': self.other_company.id, 'weekday': 0, 'from_minute': 480, 'to_minute': 720,
        })
        with self.at(TODAY):
            ticket, other = self.issue(), self._other_ticket()
        self._tick(UTC_OPEN)
        self.assertEqual(self._state(other), ('waiting', False, False, 'open'))
        self._tick(UTC_CLOSED)
        self.assertEqual(self._state(other), ('left', 'cancelled', False, 'closed'))
        self.assertEqual(self._state(ticket), ('waiting', False, False, 'open'))

    def test_a_failing_branch_does_not_stop_the_others(self):
        with self.at(YESTERDAY):
            ticket, other = self.issue(), self._other_ticket()
        failing = self.env.company

        def on_step_event(_model, step, _event):
            if step.ticket_id.company_id == failing:
                message = 'a consumer hook failed'
                raise ValueError(message)

        self.patch(type(self.env['liwan.queue.links']), '_liwan_on_step_event', on_step_event)
        with self.assertLogs('odoo.addons.liwan_queue.models.queue_day', 'ERROR') as logs:
            self._tick(TODAY)
        self.assertIn(failing.name, logs.output[0])
        self.env.invalidate_all()
        self.assertEqual(self._state(ticket), ('waiting', False, False, 'open'))
        self.assertEqual(self._state(other), ('left', 'cancelled', False, 'closed'))

    def test_tick_with_nothing_to_do_writes_nothing(self):
        with self.at(TODAY):
            self._open_points()
            self.issue()
            self.call(self.issue())
        # Also sends the bus messages the setup left pending, which the tick's savepoint would otherwise send.
        self.env.cr.flush()
        with patch.object(self.env.cr, 'execute', wraps=self.env.cr.execute) as execute:
            self._tick(BEFORE_CLOSE)
        statements = [call.args[0] for call in execute.call_args_list]
        texts = [statement.code if isinstance(statement, SQL) else statement for statement in statements]
        self.assertTrue(texts)
        self.assertFalse([text for text in texts if text.lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE'))])
