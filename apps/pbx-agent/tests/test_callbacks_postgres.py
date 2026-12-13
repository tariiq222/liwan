"""Callback queue projection ordering and schema upgrade on an isolated PostgreSQL cluster."""
from __future__ import annotations

import threading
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

    def test_wait_estimate_flag_upgrade_default_revision_and_restart(self):
        from pbx_agent.cell_db import QueueRevisionConflict
        self.store.sync_tenants([make_tenant("acme")])
        self.store.upsert_queue(replace(queue_row("acme"), callback_revision=1))
        self.conn.execute("ALTER TABLE fs_queues DROP COLUMN wait_time_announcement")
        for _ in range(2):
            self.store.check_schema()
        self.assertFalse(self.store.get_queue("acme", queue_id=4).wait_time_announcement)
        self.store.upsert_queue(replace(queue_row("acme"), callback_revision=2, wait_time_announcement=True))
        with self.assertRaises(QueueRevisionConflict):
            self.store.upsert_queue(replace(queue_row("acme"), callback_revision=1))
        restarted = PostgresCellStore(self.dsn)
        self.addCleanup(restarted.close)
        self.assertTrue(restarted.get_queue("acme", queue_id=4).wait_time_announcement)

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


    def write_line(self, line_id, company, *, store=None):
        store = self.store if store is None else store
        return store.upsert_line("acme", line_id=line_id, company_id=company, kind="sip_trunk", mode="a", auth_method="ip",
                                      provider_host="127.0.0.2", provider_port=5060, auth_username=None, auth_password=None,
                                      outbound_format=None, caller_id=None, max_concurrent=2, active=True,
                                      is_default_outbound=True, routes=[])

    def test_company_defaults_survive_concurrent_writes_without_same_scope_ambiguity(self):
        self.store.sync_tenants([make_tenant("acme")])
        stores = [PostgresCellStore(self.dsn) for _ in range(6)]
        for store in stores:
            self.addCleanup(store.close)
        gate = threading.Barrier(6)
        def write(item):
            index, pair = item
            gate.wait()
            self.write_line(*pair, store=stores[index])
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(write, enumerate(((10,1), (11,1), (20,2), (21,2), (30,None), (31,None)))))
        rows = self.conn.execute("SELECT company_id,count(*) FROM fs_lines WHERE active AND is_default_outbound "
                                 "GROUP BY company_id ORDER BY company_id NULLS LAST").fetchall()
        self.assertEqual(rows, [(1,1), (2,1), (None,1)])
        for company in (1,2,None):
            selected = self.store.get_default_outbound_line("acme", company_id=company)
            self.assertEqual(selected.company_id, company)
        self.store.upsert_queue(replace(queue_row("acme"), company_id=2, callback_revision=1))
        config, incoming, outgoing = self.store.get_callback_policy("acme", queue_id=4, line_id=20)
        self.assertEqual((config.company_id, incoming.company_id, outgoing.company_id), (2,2,2))
        self.assertIsNone(self.store.get_default_outbound_line("acme", company_id=3))
        self.connection_enabled = False
        self.assertEqual(self.store.get_default_outbound_line("acme", company_id=1).company_id, 1)
        self.assertEqual(self.store.get_default_outbound_line("acme", company_id=2).company_id, 2)
        self.assertIsNone(self.store.get_default_outbound_line("acme", company_id=3))


    def test_company_default_cache_refresh_clears_only_its_own_scope(self):
        self.store.sync_tenants([make_tenant("acme")])
        self.write_line(10,1)
        self.write_line(20,2)
        self.assertEqual(self.store.get_default_outbound_line("acme", company_id=1).line_id, 10)
        other = PostgresCellStore(self.dsn)
        self.addCleanup(other.close)
        self.write_line(11,1,store=other)
        self.assertEqual(self.store.get_default_outbound_line("acme", company_id=1).line_id, 11)
        self.connection_enabled = False
        self.assertEqual(self.store.get_default_outbound_line("acme", company_id=1).line_id, 11)
        self.assertEqual(self.store.get_default_outbound_line("acme", company_id=2).line_id, 20)
        self.assertIsNone(self.store.get_default_outbound_line("acme"))

    def test_database_rejects_ambiguous_company_default_even_outside_store(self):
        self.store.sync_tenants([make_tenant("acme")])
        self.write_line(10,1)
        with self.assertRaises(hours_pg.psycopg.errors.UniqueViolation):
            self.conn.execute("INSERT INTO fs_lines (tenant_id,line_id,company_id,kind,mode,auth_method,is_default_outbound) "
                              "VALUES ('acme',11,1,'sip_trunk','a','ip',TRUE)")


    def test_session_seeds_null_company_and_rejects_reassignment_in_same_transaction(self):
        from pbx_agent.cell_db import SessionOwnershipConflict
        self.store.sync_tenants([make_tenant("acme")])
        self.store.set_extension_active("acme", extension="1001", active=True)
        self.store.upsert_extension_session("acme", extension="1001", company_id=7, auth_id="a", auth_username="1001-a",
                                            password="test-secret", expires_at=1700000100)
        self.assertEqual(self.store.get_extension_company("acme", extension="1001"), 7)
        with self.assertRaises(SessionOwnershipConflict):
            self.store.upsert_extension_session("acme", extension="1001", company_id=8, auth_id="b", auth_username="1001-b",
                                                password="unissued-secret", expires_at=1700000100)
        self.assertEqual(self.conn.execute("SELECT auth_username FROM fs_extension_sessions").fetchall(), [("1001-a",)])
        self.assertEqual(self.conn.execute("SELECT company_id FROM fs_extensions").fetchall(), [(7,)])
