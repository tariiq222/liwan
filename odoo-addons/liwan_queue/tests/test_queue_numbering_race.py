# Part of Odoo. See LICENSE file for full copyright and licensing details.
import threading

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, api, sql_db
from odoo.exceptions import ConcurrencyError
from odoo.tests import BaseCase, get_db_name, tagged
from odoo.tools import mute_logger

from .fake_consumer import FakeConsumer

RACES = 20
WAIT_SECONDS = 10
KIND = 'test.kind'


@tagged('post_install', '-at_install', 'liwan')
class TestQueueNumberingRace(BaseCase):
    """Real concurrent transactions issue tickets; the counter row and the unique indexes make them take turns.

    A BaseCase holds no test transaction: fixtures are committed through their own cursor and removed afterwards.
    The second transaction waits for the first one, so it runs on its own thread.
    """

    def setUp(self):
        super().setUp()
        # A hard gate, not a skip: committed concurrency tests never touch a development database.
        if not get_db_name().startswith('liwan_scratch_'):
            self.fail('Committed concurrency tests require a liwan_scratch_ database.')
        self.db = sql_db.db_connect(get_db_name())
        with self.db.cursor() as cr:
            self.queue_ids = self._env(cr)['liwan.queue.queue'].create([
                {'name_ar': prefix, 'name_en': prefix, 'public_label': prefix, 'prefix': prefix} for prefix in ('A', 'B')
            ]).ids
        self.addCleanup(self._remove_fixtures)
        self.queue_a, self.queue_b = self.queue_ids

    def _env(self, cr):
        return api.Environment(cr, SUPERUSER_ID, {})

    def _remove_fixtures(self):
        with self.db.cursor() as cr:
            env = self._env(cr)
            with env['liwan.queue.service']._liwan_writing():
                env['liwan.queue.ticket'].search([('step_ids.queue_id', 'in', self.queue_ids)]).unlink()
            env['liwan.queue.queue'].browse(self.queue_ids).unlink()

    def _cursor(self):
        cursor = self.db.cursor()
        # The snapshot of a REPEATABLE READ transaction starts at its first query; a bound keeps a failure from hanging.
        cursor.execute("SET LOCAL lock_timeout = '%ds'" % WAIT_SECONDS)
        cursor.execute('SELECT 1')
        return cursor

    def _wait_until_blocked(self, thread):
        with self.db.cursor() as cr:
            for _ in range(WAIT_SECONDS * 20):
                cr.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'")
                if cr.fetchone()[0] or not thread.is_alive():
                    return
                thread.join(0.05)
        self.fail('the second transaction never waited for the first')

    def _race(self, first, second):
        """The answers of FIRST and SECOND, run in overlapping transactions: FIRST commits while SECOND waits for it.

        A SECOND that fails is run once more in a new transaction, as Odoo's request retry does; the error it failed
        with is the third answer.
        """
        outcome = {}
        with self._cursor() as winner, self._cursor() as loser:
            first_answer = first(self._env(winner))
            winner.flush()
            # Built here: creating an environment takes the registry lock, which module loading holds
            # while this test runs, so the thread must not create one.
            env = self._env(loser)

            def run():
                try:
                    outcome['answer'] = second(env)
                    loser.flush()
                except Exception as error:  # noqa: BLE001 - handed to the asserting thread
                    outcome['error'] = error

            thread = threading.Thread(target=run)
            thread.start()
            self._wait_until_blocked(thread)
            winner.commit()
            thread.join(WAIT_SECONDS)
            self.assertFalse(thread.is_alive(), 'the waiting transaction never returned')
            error = outcome.get('error')
            if error:
                self.assertIsInstance(error, (SerializationFailure, ConcurrencyError))
                loser.rollback()
        if error:
            with self.db.cursor() as cr:
                outcome['answer'] = second(self._env(cr))
        return first_answer, outcome['answer'], error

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
