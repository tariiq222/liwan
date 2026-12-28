# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2.errors import SerializationFailure

from odoo.modules.registry import Registry
from odoo.tests import get_db_name, tagged
from odoo.tools import mute_logger

from .race_case import LiwanQueueRaceCase
from odoo.addons.liwan_api.controllers.common import ApiError


@tagged('post_install', '-at_install', 'liwan')
class TestQueueCancelRace(LiwanQueueRaceCase):
    """A visitor cancels the waiting ticket that an agent is calling: one of them wins, never both.

    No lock of the service waits, so both transactions run on this thread.
    """

    def setUp(self):
        # Before the fixtures: a new ticket tells the operators over the bus, which would commit rows and notify listeners.
        self.patch(Registry(get_db_name())['bus.bus'], '_sendone', lambda *_args: None)
        super().setUp()

    def _create_fixtures(self, env):
        queue = self._create_queues(env, 'A')
        self.step_id = env['liwan.queue.service']._liwan_issue(queue, source='mobile').step_ids.id
        return queue, env['liwan.queue.point']

    def _call(self, cr):
        """The ids of the step an agent calls next on CR: none when nobody waits."""
        queue = self._env(cr)['liwan.queue.queue'].browse(self.queue_ids)
        service = queue.env['liwan.queue.service'].with_company(queue.company_id)
        step = service._liwan_call_next(queue, destination_label='Lab')
        cr.flush()
        return step.ids

    def _cancel(self, cr):
        ticket = self._env(cr)['liwan.queue.ticket.step'].browse(self.step_id).ticket_id
        ticket.env['liwan.queue.service'].with_company(ticket.company_id)._liwan_cancel_waiting(ticket)
        cr.flush()

    def _assert_cancel_refused(self, cr):
        with self.assertRaises(ApiError) as caught:
            self._cancel(cr)
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'conflict'))
        cr.rollback()

    def _assert_ended(self, ticket_state, step_state, outcome):
        with self.db.cursor() as cr:
            step = self._env(cr)['liwan.queue.ticket.step'].browse(self.step_id)
            self.assertEqual((step.ticket_id.state, step.state, step.outcome), (ticket_state, step_state, outcome))

    def test_a_cancel_during_the_call_is_refused(self):
        with self._cursor() as agent, self._cursor() as visitor:
            self.assertEqual(self._call(agent), [self.step_id])
            self._assert_cancel_refused(visitor)
        self._assert_ended('open', 'called', False)

    @mute_logger('odoo.sql_db')
    def test_a_cancel_that_missed_the_call_is_replayed_and_refused(self):
        with self._cursor() as visitor:
            with self._cursor() as agent:
                self.assertEqual(self._call(agent), [self.step_id])
            # The snapshot of the visitor is older than the call, so it still sees a waiting ticket.
            with self.assertRaises(SerializationFailure):
                self._cancel(visitor)
            visitor.rollback()
            # Odoo's request retry runs it again in a new transaction.
            self._assert_cancel_refused(visitor)
        self._assert_ended('open', 'called', False)

    def test_a_call_during_the_cancel_passes_the_ticket_over(self):
        with self._cursor() as visitor, self._cursor() as agent:
            self._cancel(visitor)
            self.assertEqual(self._call(agent), [])
        self._assert_ended('closed', 'left', 'cancelled')

    @mute_logger('odoo.sql_db')
    def test_a_call_that_missed_the_cancel_is_replayed_and_finds_nobody(self):
        with self._cursor() as agent:
            with self._cursor() as visitor:
                self._cancel(visitor)
            with self.assertRaises(SerializationFailure):
                self._call(agent)
            agent.rollback()
            self.assertEqual(self._call(agent), [])
        self._assert_ended('closed', 'left', 'cancelled')
