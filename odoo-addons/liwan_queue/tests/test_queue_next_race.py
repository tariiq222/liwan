# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, api, sql_db
from odoo.modules.registry import Registry
from odoo.tests import BaseCase, get_db_name, tagged
from odoo.tools import mute_logger

from odoo.addons.liwan_api.controllers.common import ApiError


@tagged('post_install', '-at_install', 'liwan')
class TestQueueNextRace(BaseCase):
    """Real overlapping transactions call the next ticket.

    A BaseCase holds no test transaction: fixtures are committed through their own cursor and removed afterwards. No
    lock of the service waits, so both transactions run on this thread.
    """

    def setUp(self):
        super().setUp()
        # A hard gate, not a skip: committed concurrency tests never touch a development database.
        if not get_db_name().startswith('liwan_scratch_'):
            self.fail('Committed concurrency tests require a liwan_scratch_ database.')
        self.db = sql_db.db_connect(get_db_name())
        # Calls tell the operators over the bus, which would commit rows and notify real listeners.
        self.patch(Registry(get_db_name())['bus.bus'], '_sendone', lambda *_args: None)
        with self.db.cursor() as cr:
            env = self._env(cr)
            queue = env['liwan.queue.queue'].create({
                'name_ar': 'A', 'name_en': 'A', 'public_label': 'A', 'prefix': 'A',
            })
            self.operator_ids = (SUPERUSER_ID, env.ref('base.user_admin').id)
            points = env['liwan.queue.point'].create([
                {'label': str(label), 'queue_ids': [(6, 0, queue.ids)], 'operator_id': operator_id}
                for label, operator_id in enumerate(self.operator_ids, 1)
            ])
            self.queue_id, self.point_ids = queue.id, points.ids
            service = env['liwan.queue.service']
            self.step_ids = [service._liwan_issue(queue, source='reception').step_ids.id for _ticket in range(3)]
        self.addCleanup(self._remove_fixtures)

    def _env(self, cr, uid=SUPERUSER_ID):
        # Elevated: the races are about rows, and access has its own tests.
        return api.Environment(cr, uid, {}, su=True)

    def _remove_fixtures(self):
        with self.db.cursor() as cr:
            env = self._env(cr)
            with env['liwan.queue.service']._liwan_writing():
                env['liwan.queue.ticket'].search([('step_ids.queue_id', '=', self.queue_id)]).unlink()
            env['liwan.queue.point'].browse(self.point_ids).unlink()
            env['liwan.queue.queue'].browse(self.queue_id).unlink()

    def _cursor(self):
        cursor = self.db.cursor()
        # The snapshot of a REPEATABLE READ transaction starts at its first query; a bound keeps a failure from hanging.
        cursor.execute("SET LOCAL lock_timeout = '10s'")
        cursor.execute('SELECT 1')
        return cursor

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
