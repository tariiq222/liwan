"""Callback queue projection ordering and schema upgrade on an isolated PostgreSQL cluster."""
from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import replace

import test_hours_postgres as hours_pg
from fakes import make_tenant, queue_row

from pbx_agent.cell_db import PostgresCellStore


class CallbackPostgresTest(unittest.TestCase):
    setUpClass = classmethod(hours_pg.HoursPostgresTest.setUpClass.__func__)
    setUp = hours_pg.HoursPostgresTest.setUp

    def test_concurrent_queue_revisions_never_restore_withdrawn_callback(self):
        from pbx_agent.cell_db import QueueRevisionConflict
        self.store.sync_tenants([make_tenant("acme")])
        def write(revision):
            row = replace(queue_row("acme"), company_id=1, callback_revision=revision)
            with suppress(QueueRevisionConflict):
                self.store.upsert_queue(row)
        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(write, (1, 5, 3, 2, 4)))
        self.assertEqual(self.store.get_queue("acme", queue_id=4).callback_revision, 5)
        with self.assertRaises(QueueRevisionConflict):
            self.store.upsert_queue(replace(queue_row("acme"), callback_revision=4))
        winner = self.store.get_queue("acme", queue_id=4)
        self.store.upsert_queue(winner)
        with self.assertRaises(QueueRevisionConflict):
            self.store.upsert_queue(replace(winner, name="different same revision"))
        restarted = PostgresCellStore(self.dsn)
        self.addCleanup(restarted.close)
        self.assertEqual(restarted.get_queue("acme", queue_id=4).callback_revision, 5)

    def test_deleted_queue_cannot_be_resurrected_by_delayed_projection(self):
        from pbx_agent.cell_db import QueueRevisionConflict
        self.store.sync_tenants([make_tenant("acme")])
        self.store.upsert_queue(replace(queue_row("acme"), callback_revision=1))
        self.store.delete_queue("acme", queue_id=4)
        with self.assertRaises(QueueRevisionConflict):
            self.store.upsert_queue(replace(queue_row("acme"), callback_revision=100))
        self.assertIsNone(self.store.get_queue("acme", queue_id=4))

    def test_self_number_guard_normalized_candidates_is_boolean_and_fails_closed(self):
        self.store.sync_tenants([make_tenant("acme")])
        self.conn.execute("INSERT INTO fs_lines (tenant_id,line_id,kind,mode,auth_method,provider_port,max_concurrent,active,"
                          "is_default_outbound,caller_id) VALUES ('acme',2,'sip_trunk','a','ip',5060,2,true,true,'0501234567')")
        self.assertTrue(self.store.is_owned_phone(("+966501234567", "00966501234567", "0501234567")))
        self.assertFalse(self.store.is_owned_phone(("+966501234568", "00966501234568", "0501234568")))
        self.store.upsert_queue(replace(queue_row("acme"), callback_revision=1, callback_expires_at=1700000300))
        config, inbound, outbound = self.store.get_callback_policy("acme", queue_id=4, line_id=2)
        self.assertEqual((config.queue_id, config.callback_expires_at, inbound.line_id, outbound.line_id), (4, 1700000300, 2, 2))
        self.assertIsNone(self.store.get_callback_policy("beta", queue_id=4, line_id=2))
