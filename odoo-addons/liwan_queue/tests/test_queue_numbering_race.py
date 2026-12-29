# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2.errors import SerializationFailure

from odoo.exceptions import ConcurrencyError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .fake_consumer import FakeConsumer
from .race_case import LiwanQueueRaceCase
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

RACES = 20
KIND = 'test.kind'


@tagged('post_install', '-at_install', 'liwan')
class TestQueueNumberingRace(LiwanQueueRaceCase):
    """Real concurrent transactions issue tickets; the counter row and the unique indexes make them take turns."""

    def _create_fixtures(self, env):
        queues = self._create_queues(env, 'A', 'B')
        self.queue_a, self.queue_b = queues.ids
        return queues, env['liwan.queue.point']

    def _race(self, first, second):
        """The answers of FIRST and SECOND, run in overlapping transactions.

        A SECOND that fails is run once more in a new transaction, as Odoo's request retry does; the error it failed
        with is the third answer.
        """
        first_answer, second_answer, error = self._overlap(first, second)
        if error:
            self.assertIsInstance(error, (SerializationFailure, ConcurrencyError))
            with self.db.cursor() as cr:
                second_answer = second(self._env(cr))
        return first_answer, second_answer, error

    def _issuer(self, queue_id, **kwargs):
        """An operation that issues a ticket of QUEUE_ID and answers its ``(id, number)``."""
        def issue(env):
            ticket = env['liwan.queue.service']._liwan_issue(
                env['liwan.queue.queue'].browse(queue_id), source='kiosk', **kwargs,
            )
            return ticket.id, ticket.number
        return issue

    def _ensurer(self, queue_id, *refs):
        def ensure(env):
            return env['liwan.queue.service']._liwan_ensure_ticket(
                env['liwan.queue.queue'].browse(queue_id), [(KIND, ref) for ref in refs], 'booked',
            ).id
        return ensure

    def _numbers(self):
        with self.db.cursor() as cr:
            tickets = self._env(cr)['liwan.queue.ticket'].search([('step_ids.queue_id', 'in', self.queue_ids)])
            return sorted(tickets.mapped('number'))

    @mute_logger('odoo.sql_db')
    def test_concurrent_issuers_get_distinct_consecutive_numbers(self):
        numbers = []
        for _race in range(RACES):
            (_id, first), (_id, second), _error = self._race(self._issuer(self.queue_a), self._issuer(self.queue_a))
            numbers += [first, second]
        self.assertEqual(sorted(numbers), ['A-%03d' % n for n in range(1, 2 * RACES + 1)])
        self.assertEqual(self._numbers(), sorted(numbers))

    @mute_logger('odoo.sql_db')
    def test_concurrent_duplicates_of_one_key_give_one_ticket(self):
        duplicate = self._issuer(self.queue_a, issuer='device-5', request_key='attempt-0123456789')
        first, second, _error = self._race(duplicate, duplicate)
        self.assertEqual(second, first)
        self.assertEqual(self._numbers(), ['A-001'])

    @mute_logger('odoo.sql_db')
    def test_concurrent_duplicates_in_two_services_meet_on_the_key_index(self):
        attempt = {'issuer': 'device-5', 'request_key': 'attempt-0123456789'}
        first, second, error = self._race(self._issuer(self.queue_a, **attempt), self._issuer(self.queue_b, **attempt))
        self.assertIsInstance(error, ConcurrencyError)
        self.assertEqual(second, first)
        self.assertEqual(self._numbers(), ['A-001'])

    @mute_logger('odoo.sql_db')
    def test_concurrent_consumers_of_one_link_get_one_ticket(self):
        FakeConsumer(self, KIND)
        first, second, error = self._race(self._ensurer(self.queue_a, '7'), self._ensurer(self.queue_b, '7'))
        self.assertIsInstance(error, ConcurrencyError)
        self.assertEqual(second, first)
        self.assertEqual(self._numbers(), ['A-001'])

    @mute_logger('odoo.sql_db')
    def test_a_link_never_lands_on_a_ticket_closed_meanwhile(self):
        FakeConsumer(self, KIND)
        with self.db.cursor() as cr:
            closed_id = self._ensurer(self.queue_a, '7')(self._env(cr))

        def close(env):
            with env['liwan.queue.service']._liwan_writing():
                env['liwan.queue.ticket'].browse(closed_id).write({'state': 'closed'})

        _none, second, error = self._race(close, self._ensurer(self.queue_a, '7', '8'))
        self.assertIsInstance(error, SerializationFailure)
        self.assertNotEqual(second, closed_id)
        with self.db.cursor() as cr:
            tickets = self._env(cr)['liwan.queue.ticket'].browse([closed_id, second])
            self.assertEqual([ticket.link_ids.mapped('ref') for ticket in tickets], [['7'], ['7', '8']])

    def _updater(self, queue_id, **values):
        """An operation that changes the settings of QUEUE_ID."""
        return lambda env: env['liwan.queue.queue'].browse(queue_id)._liwan_update(values)

    def _assert_second_replayed_and_refused(self, first, second, refusal, status):
        """SECOND, which cannot see what FIRST did, fails serialization; its replay raises REFUSAL with STATUS."""
        _answer, _none, error = self._overlap(first, second)
        self.assertIsInstance(error, SerializationFailure)
        with self.db.cursor() as cr:
            with self.assertRaises(refusal) as caught:
                second(self._env(cr))
            cr.rollback()
        self.assertEqual(caught.exception.status, status)

    @mute_logger('odoo.sql_db')
    def test_a_service_is_not_archived_or_renamed_under_a_ticket_issued_meanwhile(self):
        for values in ({'active': False}, {'prefix': 'X'}):
            self._assert_second_replayed_and_refused(
                self._issuer(self.queue_a), self._updater(self.queue_a, **values), ApiError, 409,
            )
        with self.db.cursor() as cr:
            queue = self._env(cr)['liwan.queue.queue'].browse(self.queue_a)
            self.assertEqual((queue.active, queue.prefix), (True, 'A'))

    @mute_logger('odoo.sql_db')
    def test_no_ticket_is_issued_for_a_service_archived_meanwhile(self):
        self._assert_second_replayed_and_refused(
            self._updater(self.queue_a, active=False), self._issuer(self.queue_a), LiwanAccessRule, 404,
        )
        self.assertEqual(self._numbers(), [])

    @mute_logger('odoo.sql_db')
    def test_a_service_is_not_archived_under_a_ticket_transferred_to_it_meanwhile(self):
        with self.db.cursor() as cr:
            ticket_id, _number = self._issuer(self.queue_a)(self._env(cr))

        def transfer(env):
            step = env['liwan.queue.ticket'].browse(ticket_id).step_ids
            env['liwan.queue.service']._liwan_transfer(step, env['liwan.queue.queue'].browse(self.queue_b))

        self._assert_second_replayed_and_refused(transfer, self._updater(self.queue_b, active=False), ApiError, 409)
