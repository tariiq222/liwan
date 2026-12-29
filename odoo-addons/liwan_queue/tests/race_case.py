# Part of Odoo. See LICENSE file for full copyright and licensing details.
import threading

from odoo import SUPERUSER_ID, api, sql_db
from odoo.tests import BaseCase, get_db_name

WAIT_SECONDS = 10


class LiwanQueueRaceCase(BaseCase):
    """Real overlapping transactions on committed fixtures.

    A BaseCase holds no test transaction: fixtures are committed through their own cursor and removed afterwards.
    ``_create_fixtures`` answers the services and the service points it created.
    """

    def setUp(self):
        super().setUp()
        # A hard gate, not a skip: committed concurrency tests never touch a development database.
        if not get_db_name().startswith('liwan_scratch_'):
            self.fail('Committed concurrency tests require a liwan_scratch_ database.')
        self.db = sql_db.db_connect(get_db_name())
        with self.db.cursor() as cr:
            queues, points = self._create_fixtures(self._env(cr))
            self.queue_ids, self.point_ids = queues.ids, points.ids
        self.addCleanup(self._remove_fixtures)

    def _create_fixtures(self, env):
        raise NotImplementedError

    def _create_queues(self, env, *prefixes):
        return env['liwan.queue.queue'].create([
            {'name_ar': prefix, 'name_en': prefix, 'public_label': prefix, 'prefix': prefix} for prefix in prefixes
        ])

    def _remove_fixtures(self):
        with self.db.cursor() as cr:
            env = self._env(cr)
            with env['liwan.queue.service']._liwan_writing():
                env['liwan.queue.ticket'].search([('step_ids.queue_id', 'in', self.queue_ids)]).unlink()
            env['liwan.queue.point'].browse(self.point_ids).unlink()
            env['liwan.queue.queue'].browse(self.queue_ids).unlink()

    def _env(self, cr, uid=SUPERUSER_ID):
        # Elevated for every user: the races are about rows, and access has its own tests.
        return api.Environment(cr, uid, {}, su=True)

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

    def _overlap(self, first, second):
        """``(answer of FIRST, answer of SECOND, error of SECOND)``: FIRST commits while SECOND waits for it.

        SECOND waits, so it runs on its own thread. When it fails, its answer is None and it is rolled back.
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
                loser.rollback()
        return first_answer, None if error else outcome['answer'], error
