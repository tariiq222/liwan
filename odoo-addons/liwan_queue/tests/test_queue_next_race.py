# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID
from odoo.modules.registry import Registry
from odoo.tests import get_db_name, tagged
from odoo.tools import mute_logger

from .race_case import LiwanQueueRaceCase
from odoo.addons.liwan_api.controllers.common import ApiError


@tagged('post_install', '-at_install', 'liwan')
class TestQueueNextRace(LiwanQueueRaceCase):
    """Real overlapping transactions call the next ticket and open or close service points.

    No lock of the service waits, so both transactions run on this thread, except where a unique index makes one wait.
    """

    def setUp(self):
        # Before the fixtures: a new ticket tells the operators over the bus, which would commit rows and notify listeners.
        self.patch(Registry(get_db_name())['bus.bus'], '_sendone', lambda *_args: None)
        super().setUp()

    def _create_fixtures(self, env):
        queue = self._create_queues(env, 'A')
        self.queue_id = queue.id
        self.operator_ids = (SUPERUSER_ID, env.ref('base.user_admin').id)
        points = env['liwan.queue.point'].create([
            {'label': str(label), 'queue_ids': [(6, 0, queue.ids)], 'operator_id': operator_id}
            for label, operator_id in enumerate(self.operator_ids, 1)
        ])
        service = env['liwan.queue.service']
        self.step_ids = [service._liwan_issue(queue, source='reception').step_ids.id for _ticket in range(3)]
        return queue, points

    def _next(self, cr, agent=0):
        """The id of the step that AGENT, the operator of the point of the same position, calls on CR."""
        env = self._env(cr, self.operator_ids[agent])
        queue = env['liwan.queue.queue'].browse(self.queue_id)
        step = env['liwan.queue.service'].with_company(queue.company_id)._liwan_call_next(
            queue, point=env['liwan.queue.point'].browse(self.point_ids[agent]),
        )
        cr.flush()
        return step.id

    def _close_point(self, cr):
        env = self._env(cr)
        env['liwan.queue.service']._liwan_close_point(env['liwan.queue.point'].browse(self.point_ids[0]))
        cr.flush()

    def _called(self):
        """``{step id: point id}`` of the called steps, as committed."""
        with self.db.cursor() as cr:
            steps = self._env(cr)['liwan.queue.ticket.step'].browse(self.step_ids)
            return {step.id: step.point_id.id for step in steps if step.state == 'called'}

    def _assert_conflict(self, operation, *args):
        with self.assertRaises(ApiError) as caught:
            operation(*args)
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'conflict'))

    def test_two_agents_get_different_tickets(self):
        with self._cursor() as first, self._cursor() as second:
            self.assertEqual(self._next(first, agent=0), self.step_ids[0])
            self.assertEqual(self._next(second, agent=1), self.step_ids[1])
        self.assertEqual(self._called(), dict(zip(self.step_ids, self.point_ids)))

    def test_two_presses_on_one_point_leave_one_called_step(self):
        with self._cursor() as first, self._cursor() as second:
            self.assertEqual(self._next(first), self.step_ids[0])
            self._assert_conflict(self._next, second)
            second.rollback()
        self.assertEqual(self._called(), {self.step_ids[0]: self.point_ids[0]})

    def _assert_replayed_and_refused(self, operation):
        """OPERATION, begun before another transaction called a ticket to its point, fails and is 409 when replayed."""
        with self._cursor() as late:
            with self._cursor() as first:
                self._next(first)
            # The snapshot of LATE is older than the call, so it still sees a free point.
            with self.assertRaises(SerializationFailure):
                operation(late)
            late.rollback()
            # Odoo's request retry runs it again in a new transaction.
            self._assert_conflict(operation, late)
            late.rollback()
        self.assertEqual(self._called(), {self.step_ids[0]: self.point_ids[0]})

    @mute_logger('odoo.sql_db')
    def test_a_press_that_missed_the_first_one_is_replayed_and_refused(self):
        self._assert_replayed_and_refused(self._next)

    @mute_logger('odoo.sql_db')
    def test_a_point_never_closes_under_a_ticket_called_meanwhile(self):
        self._assert_replayed_and_refused(self._close_point)
        with self.db.cursor() as cr:
            point = self._env(cr)['liwan.queue.point'].browse(self.point_ids[0])
            self.assertEqual(point.operator_id.id, self.operator_ids[0])

    @mute_logger('odoo.sql_db')
    def test_one_user_opening_two_points_at_once_gets_one(self):
        with self.db.cursor() as cr:
            self._env(cr)['liwan.queue.point'].browse(self.point_ids).write({'operator_id': False})

        def opener(point_id):
            return lambda env: env['liwan.queue.service']._liwan_open_point(env['liwan.queue.point'].browse(point_id)).id

        opened, _none, error = self._overlap(*(opener(point_id) for point_id in self.point_ids))
        self.assertEqual(opened, self.point_ids[0])
        self.assertIsInstance(error, ApiError)
        self.assertEqual((error.status, error.code), (409, 'conflict'))
        with self.db.cursor() as cr:
            points = self._env(cr)['liwan.queue.point'].browse(self.point_ids)
            self.assertEqual([point.operator_id.id for point in points], [SUPERUSER_ID, False])
