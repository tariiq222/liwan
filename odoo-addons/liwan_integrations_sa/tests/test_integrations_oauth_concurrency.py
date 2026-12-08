# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from psycopg2.errors import LockNotAvailable

from odoo import SUPERUSER_ID, api, fields
from odoo.modules.registry import DummyRLock, Registry
from odoo.tests import TransactionCase, tagged

from .common import CLIENT_KEY, CLIENT_SECRET, REDIRECT_URI, TIKTOK_REFRESH, grant
from odoo.addons.liwan_core.models import secret_box
from odoo.addons.liwan_integrations_sa.models.constants import OAUTH_REFRESH_LOCK
from odoo.addons.liwan_integrations_sa.models.errors import ReconnectRequired
from odoo.addons.liwan_integrations_sa.providers import errors, tiktok

FRESH_ACCESS = 'fresh-access-token'
FRESH_REFRESH = 'fresh-refresh-token'
WAIT_SECONDS = 20


@tagged('post_install', '-at_install', 'liwan')
class TestOAuthRefreshCommittedCursors(TransactionCase):
    """Use real cursors, not the HTTP harness's shared TestCursor: the refresh commits on cursors of its own."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env_patch = patch.dict(os.environ, {
            secret_box.KEY_ENV: base64.urlsafe_b64encode(os.urandom(32)).decode(),
            'LIWAN_TIKTOK_CLIENT_KEY': CLIENT_KEY,
            'LIWAN_TIKTOK_CLIENT_SECRET': CLIENT_SECRET,
            'LIWAN_TIKTOK_REDIRECT_URI': REDIRECT_URI,
        })
        env_patch.start()
        cls.addClassCleanup(env_patch.stop)

    def setUp(self):
        super().setUp()
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'committed fixtures require a scratch database')
        self.context = {'allowed_company_ids': [self.env.ref('base.main_company').id]}
        self.connection_id = self.committed_connection()
        self.addCleanup(self.discard)

    def connection(self, cursor):
        return api.Environment(cursor, SUPERUSER_ID, self.context)['liwan.integration.connection'].browse(self.connection_id)

    def committed_connection(self):
        """Commit a TikTok connection whose access token is near its deadline, and return its id."""
        authorization = grant(open_id=f'open-id-{uuid4().hex}', expires_in=timedelta(minutes=1))
        with self.registry.cursor() as cursor:
            connection = api.Environment(cursor, SUPERUSER_ID, self.context)['liwan.integration.connection'].create({
                'company_id': self.context['allowed_company_ids'][0], 'provider': 'tiktok',
                'external_id': authorization.open_id,
            })
            connection._liwan_oauth_store(authorization, 'shop')
            return connection.id

    def discard(self):
        """Remove the committed connection (its secrets cascade), so no other test in this database finds it."""
        with self.registry.cursor() as cursor:
            self.connection(cursor).exists().unlink()

    def fresh_grant(self):
        now = fields.Datetime.now()
        return tiktok.TokenGrant(
            'open-id', frozenset(tiktok.SCOPES), FRESH_ACCESS, FRESH_REFRESH,
            now + timedelta(days=1), now + timedelta(days=300),
        )

    def waiting_for_the_refresh_lock(self):
        """Whether a session waits for the advisory lock of this connection's refresh."""
        with self.registry.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
                ' AND classid = %s AND objid = %s AND database = (SELECT oid FROM pg_database WHERE datname = current_database())',
                [OAUTH_REFRESH_LOCK, self.connection_id],
            )
            return bool(cursor.fetchone()[0])

    def test_a_caller_whose_snapshot_predates_the_refresh_gets_the_committed_token(self):
        with self.registry.cursor() as first, self.registry.cursor() as second, \
                patch.object(tiktok, 'refresh_tokens', return_value=self.fresh_grant()) as refresh:
            stale = self.connection(second)
            self.assertLess(stale.token_expires_at, fields.Datetime.now() + timedelta(minutes=5))
            self.assertEqual(self.connection(first)._liwan_oauth_fresh(), FRESH_ACCESS)
            self.assertEqual(stale._liwan_oauth_fresh(), FRESH_ACCESS)
            refresh.assert_called_once_with(tiktok.app_config(os.environ), TIKTOK_REFRESH)
            # The second transaction still reads its own snapshot: only the returned token is the new one.
            second.execute('SELECT token_expires_at FROM liwan_integration_connection WHERE id = %s', [self.connection_id])
            self.assertLess(second.fetchone()[0], fields.Datetime.now() + timedelta(minutes=5))
        with self.registry.cursor() as cursor:
            self.assertEqual(self.connection(cursor)._liwan_secret('refresh_token'), FRESH_REFRESH)

    def test_no_row_lock_is_held_while_the_provider_answers_and_a_second_caller_waits(self):
        entered, release = threading.Event(), threading.Event()
        calls = []

        def slow_refresh(config, refresh_token):
            calls.append(refresh_token)
            entered.set()
            release.wait(WAIT_SECONDS)
            return self.fresh_grant()

        def caller():
            with self.registry.cursor() as cursor:
                return self.connection(cursor)._liwan_oauth_fresh()

        # The test runner holds the registry lock for the whole suite; a thread that opens an environment on a
        # new cursor would wait for it for ever.
        with patch.object(Registry, '_lock', DummyRLock()), \
                patch.object(tiktok, 'refresh_tokens', side_effect=slow_refresh), ThreadPoolExecutor(max_workers=2) as pool:
            try:
                first = pool.submit(caller)
                self.assertTrue(entered.wait(WAIT_SECONDS), 'the provider was never called')
                with self.registry.cursor() as cursor:
                    try:
                        cursor.execute(
                            'SELECT id FROM liwan_integration_connection WHERE id = %s FOR UPDATE NOWAIT', [self.connection_id],
                        )
                    except LockNotAvailable:
                        self.fail('the connection row is locked while the provider answers')
                    self.assertEqual(cursor.fetchone()[0], self.connection_id)
                second = pool.submit(caller)
                deadline = time.monotonic() + WAIT_SECONDS
                while not self.waiting_for_the_refresh_lock():
                    self.assertFalse(second.done(), 'the second caller did not wait for the refresh lock')
                    self.assertLess(time.monotonic(), deadline, 'the second caller never reached the refresh lock')
                    time.sleep(0.05)
            finally:
                release.set()
            tokens = [first.result(WAIT_SECONDS), second.result(WAIT_SECONDS)]
        self.assertEqual((tokens, calls), ([FRESH_ACCESS, FRESH_ACCESS], [TIKTOK_REFRESH]))

    def test_a_refused_refresh_stays_marked_after_the_caller_rolls_back(self):
        refused = errors.ProviderError('refused', retryable=False)
        with patch.object(tiktok, 'refresh_tokens', side_effect=refused) as refresh:
            with self.registry.cursor() as cursor:
                with self.assertRaises(ReconnectRequired):
                    self.connection(cursor)._liwan_oauth_fresh()
                cursor.rollback()
            with self.registry.cursor() as cursor:
                marked = self.connection(cursor)
                self.assertEqual(marked.state, 'error')
                self.assertIn('again', marked.status_message)
                written = marked.write_date
            with self.registry.cursor() as cursor:
                with self.assertRaises(ReconnectRequired):
                    self.connection(cursor)._liwan_oauth_fresh()
                cursor.rollback()
            self.assertEqual(refresh.call_count, 1, 'a connection marked dead is not sent to the provider again')
        with self.registry.cursor() as cursor:
            self.assertEqual(self.connection(cursor).write_date, written, 'an unchanged marker is not written again')
