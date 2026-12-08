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
from odoo.exceptions import ConcurrencyError
from odoo.modules.registry import DummyRLock, Registry
from odoo.tests import TransactionCase, tagged

from .common import CLIENT_KEY, CLIENT_SECRET, REDIRECT_URI, TIKTOK_REFRESH, grant
from odoo.addons.liwan_core.models import secret_box
from odoo.addons.liwan_integrations_sa.models import connection_oauth
from odoo.addons.liwan_integrations_sa.models.constants import OAUTH_REFRESH_LOCK
from odoo.addons.liwan_integrations_sa.models.errors import ReconnectRequired
from odoo.addons.liwan_integrations_sa.providers import errors, tiktok

FRESH_ACCESS = 'fresh-access-token'
FRESH_REFRESH = 'fresh-refresh-token'
WAIT_SECONDS = 20
SHORT_LOCK_TIMEOUT = timedelta(seconds=1)
REFUSED = errors.ProviderError('refused', retryable=False)
BUSY = errors.ProviderError('busy', retryable=True)
LOCK_ROW = 'SELECT id FROM liwan_integration_connection WHERE id = %s FOR UPDATE'


@tagged('post_install', '-at_install', 'liwan')
class TestOAuthRefreshCommittedCursors(TransactionCase):
    """Use real cursors, not the HTTP harness's shared TestCursor: the refresh commits on cursors of its own."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        key = base64.urlsafe_b64encode(os.urandom(32)).decode()
        env_patch = patch.dict(os.environ, {
            secret_box.KEYS_ENV: f'k1:{key}',
            secret_box.KEY_ID_ENV: 'k1',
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
        self.released = threading.Event()
        self.holders = []
        self.addCleanup(self.release_holders)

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

    def commit_row(self, **values):
        with self.registry.cursor() as cursor:
            self.connection(cursor).write(values)

    def committed_state(self):
        with self.registry.cursor() as cursor:
            return self.connection(cursor).state

    def hold(self, query, release_after):
        """Run ``query`` on a cursor of its own and keep that transaction open for ``release_after`` seconds."""
        holder = self.registry.cursor()
        holder.execute(query, [self.connection_id])

        def release():
            self.released.wait(release_after)
            holder.rollback()
            holder.close()

        thread = threading.Thread(target=release)
        thread.start()
        self.holders.append(thread)

    def release_holders(self):
        self.released.set()
        for thread in self.holders:
            thread.join(WAIT_SECONDS)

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

    def test_a_busy_row_delays_the_store_and_the_issued_grant_is_kept(self):
        provider_answered = []

        def provider(config, refresh_token):
            self.hold(LOCK_ROW, release_after=0.5)
            provider_answered.append(time.monotonic())
            return self.fresh_grant()

        with patch.object(tiktok, 'refresh_tokens', side_effect=provider), self.registry.cursor() as cursor:
            self.assertEqual(self.connection(cursor)._liwan_oauth_fresh(), FRESH_ACCESS)
        self.assertGreaterEqual(time.monotonic() - provider_answered[0], 0.4, 'the store did not wait for the busy row')
        with self.registry.cursor() as cursor:
            self.assertEqual(self.connection(cursor)._liwan_secret('refresh_token'), FRESH_REFRESH)

    def test_a_row_that_only_references_the_connection_does_not_block_the_store(self):
        with self.registry.cursor() as inserter:
            # The foreign key check takes FOR KEY SHARE on the connection row until this transaction ends.
            inserter.execute(
                "INSERT INTO liwan_integration_secret (connection_id, name, value_enc) VALUES (%s, 'other', 'x')",
                [self.connection_id],
            )
            with patch.object(connection_oauth, 'ROW_LOCK_TIMEOUT', SHORT_LOCK_TIMEOUT), \
                    patch.object(tiktok, 'refresh_tokens', return_value=self.fresh_grant()), self.registry.cursor() as cursor:
                self.assertEqual(self.connection(cursor)._liwan_oauth_fresh(), FRESH_ACCESS)
            inserter.rollback()

    def test_a_caller_that_wrote_the_row_is_refused_before_the_provider_is_called(self):
        # The api_handler runs a route inside a savepoint, and a write there carries the subtransaction's id.
        for in_savepoint in (False, True):
            with self.subTest(in_savepoint=in_savepoint), \
                    patch.object(connection_oauth, 'ROW_LOCK_TIMEOUT', SHORT_LOCK_TIMEOUT), \
                    patch.object(tiktok, 'refresh_tokens', return_value=self.fresh_grant()) as refresh, \
                    self.registry.cursor() as cursor:
                connection = self.connection(cursor)
                if in_savepoint:
                    with cursor.savepoint():
                        connection.write({'label': 'written by the caller'})
                else:
                    connection.write({'label': 'written by the caller'})
                    connection.flush_recordset()
                with self.assertRaises(ConcurrencyError):
                    connection._liwan_oauth_fresh()
                refresh.assert_not_called()
                cursor.rollback()

    def test_the_probe_does_not_keep_the_row_locked(self):
        with patch.object(tiktok, 'refresh_tokens', return_value=self.fresh_grant()) as refresh, self.registry.cursor() as cursor:
            self.assertEqual(self.connection(cursor)._liwan_oauth_fresh(), FRESH_ACCESS)
        refresh.assert_called_once()
        with self.registry.cursor() as cursor:
            cursor.execute(LOCK_ROW.replace('FOR UPDATE', 'FOR UPDATE NOWAIT'), [self.connection_id])
            self.assertEqual(cursor.fetchone()[0], self.connection_id)

    def test_a_caller_that_wrote_the_row_still_gets_the_reconnect_answer_without_waiting(self):
        self.commit_row(state='error')
        with self.registry.cursor() as cursor, patch.object(tiktok, 'refresh_tokens') as refresh:
            connection = self.connection(cursor)
            connection.write({'label': 'written by the caller'})
            with self.assertRaises(ReconnectRequired):
                connection._liwan_oauth_fresh()
            refresh.assert_not_called()
            cursor.rollback()
        self.commit_row(state='connected', refresh_expires_at=fields.Datetime.now() - timedelta(hours=1))
        with patch.object(connection_oauth, 'ROW_LOCK_TIMEOUT', timedelta(seconds=3)), self.registry.cursor() as cursor:
            connection = self.connection(cursor)
            connection.write({'label': 'written by the caller'})
            connection.flush_recordset()
            started = time.monotonic()
            with self.assertRaises(ReconnectRequired):
                connection._liwan_oauth_fresh()
            self.assertLess(time.monotonic() - started, 2, 'the marker waited for the row the caller itself holds')
            cursor.rollback()
        self.assertEqual(self.committed_state(), 'connected', 'the marker cannot be written under the caller\'s own lock')

    def test_a_busy_row_is_refused_before_the_provider_is_called(self):
        self.hold(LOCK_ROW, release_after=WAIT_SECONDS)
        with patch.object(tiktok, 'refresh_tokens') as refresh, self.registry.cursor() as cursor:
            with self.assertRaises(ConcurrencyError):
                self.connection(cursor)._liwan_oauth_fresh()
        refresh.assert_not_called()

    def test_a_busy_row_leaves_a_refused_connection_unmarked_but_still_raises_reconnect(self):
        def refused_while_the_row_is_busy(config, refresh_token):
            self.hold(LOCK_ROW, release_after=WAIT_SECONDS)
            raise REFUSED

        with patch.object(tiktok, 'refresh_tokens', side_effect=refused_while_the_row_is_busy), \
                self.registry.cursor() as cursor:
            with self.assertRaises(ReconnectRequired):
                self.connection(cursor)._liwan_oauth_fresh()
        self.release_holders()
        self.assertEqual(self.committed_state(), 'connected')

    def test_the_mark_is_skipped_when_the_grant_changed_while_the_provider_answered(self):
        def refused_after_a_reconnect(config, refresh_token):
            self.commit_row(token_expires_at=fields.Datetime.now() + timedelta(days=1))
            raise REFUSED

        with patch.object(tiktok, 'refresh_tokens', side_effect=refused_after_a_reconnect), self.registry.cursor() as cursor:
            with self.assertRaises(ReconnectRequired):
                self.connection(cursor)._liwan_oauth_fresh()
        self.assertEqual(self.committed_state(), 'connected')

    def test_a_marked_connection_is_skipped_by_automatic_callers_and_asked_again_by_a_test(self):
        # The mark is the state: the text of the message is in whatever language the marking caller had.
        self.commit_row(state='error', status_message='رسالة بلغة أخرى')
        with patch.object(tiktok, 'refresh_tokens', return_value=self.fresh_grant()) as refresh:
            with self.registry.cursor() as cursor, self.assertRaises(ReconnectRequired):
                self.connection(cursor)._liwan_oauth_fresh()
            refresh.assert_not_called()
            with self.registry.cursor() as cursor:
                self.assertEqual(self.connection(cursor)._liwan_oauth_fresh(recheck_marked=True), FRESH_ACCESS)
            refresh.assert_called_once()

    def test_the_callback_waits_for_a_refresh_that_holds_the_advisory_lock(self):
        entered, release = threading.Event(), threading.Event()

        def slow_refusal(config, refresh_token):
            entered.set()
            release.wait(WAIT_SECONDS)
            raise BUSY

        def refresh():
            with self.registry.cursor() as cursor:
                self.connection(cursor)._liwan_oauth_fresh()

        def reconnect():
            with self.registry.cursor() as cursor:
                self.connection(cursor)._liwan_oauth_store(self.fresh_grant(), 'shop')

        with patch.object(Registry, '_lock', DummyRLock()), \
                patch.object(tiktok, 'refresh_tokens', side_effect=slow_refusal), ThreadPoolExecutor(max_workers=2) as pool:
            try:
                refreshing = pool.submit(refresh)
                self.assertTrue(entered.wait(WAIT_SECONDS), 'the provider was never called')
                reconnecting = pool.submit(reconnect)
                deadline = time.monotonic() + WAIT_SECONDS
                while not self.waiting_for_the_refresh_lock():
                    self.assertFalse(reconnecting.done(), 'the callback did not wait for the refresh lock')
                    self.assertLess(time.monotonic(), deadline, 'the callback never reached the refresh lock')
                    time.sleep(0.05)
            finally:
                release.set()
            with self.assertRaises(errors.ProviderError):
                refreshing.result(WAIT_SECONDS)
            reconnecting.result(WAIT_SECONDS)
        with self.registry.cursor() as cursor:
            self.assertEqual(self.connection(cursor)._liwan_secret('refresh_token'), FRESH_REFRESH)

    def test_a_request_never_waits_for_ever_on_the_refresh_advisory_lock(self):
        holder = self.registry.cursor()
        holder.execute('SELECT pg_advisory_xact_lock(%s, %s)', [OAUTH_REFRESH_LOCK, self.connection_id])
        # A bound on the test itself: the lock is released after this long, whatever the code under test does.
        threading.Timer(5, self.released.set).start()

        def release():
            self.released.wait(WAIT_SECONDS)
            holder.rollback()
            holder.close()

        thread = threading.Thread(target=release)
        thread.start()
        self.holders.append(thread)
        with patch.object(connection_oauth, 'ROW_LOCK_TIMEOUT', SHORT_LOCK_TIMEOUT), \
                patch.object(tiktok, 'refresh_tokens', return_value=self.fresh_grant()) as refresh, \
                self.registry.cursor() as cursor:
            started = time.monotonic()
            with self.assertRaises(LockNotAvailable):
                self.connection(cursor)._liwan_oauth_fresh()
            self.assertLess(time.monotonic() - started, 3)
            refresh.assert_not_called()
