"""IVR schema and revision ordering against a throwaway PostgreSQL cluster only."""
from __future__ import annotations

import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from fakes import make_tenant
import test_hours_postgres as hours_pg
from test_ivr import ivr_payload

from pbx_agent.cell_db import CellStoreError, PostgresCellStore
from pbx_agent.ivr import IvrRequest, IvrRevisionConflict


class IvrPostgresTest(unittest.TestCase):
    setUpClass = classmethod(hours_pg.HoursPostgresTest.setUpClass.__func__)
    setUp = hours_pg.HoursPostgresTest.setUp
    seed_legacy = hours_pg.HoursPostgresTest.seed_legacy

    def snapshot(self, revision=1, company=1, tenant="acme", **changes):
        return IvrRequest.model_validate(ivr_payload(revision=revision, database=f"liwan_{tenant}", **changes)).snapshot(tenant, company)

    def test_upgrade_preserves_line_session_and_recording_state_and_matches_fresh_schema(self):
        self.seed_legacy()
        fresh = hours_pg.schema_shape(self.conn)
        self.conn.execute("DROP TABLE fs_ivr")
        for _ in range(3):
            self.store.check_schema()
        self.assertEqual(hours_pg.schema_shape(self.conn), fresh)
        self.assertEqual(self.store.get_line("acme", line_id=9).auth_password, "keep-secret")
        self.assertEqual(self.store.list_active_sessions("acme", extension="1001")[0].password, "keep-session")
        self.assertEqual(self.store.get_recording_config("acme").policy, "always")

    def test_media_is_projected_and_snapshot_retry_cannot_replace_same_revision_content(self):
        self.store.sync_tenants([make_tenant("acme"), make_tenant("beta")])
        row = self.snapshot()
        self.assertEqual(self.store.upsert_ivr(row), (True, 1))
        self.assertEqual(self.store.upsert_ivr(row), (False, 1))
        with self.assertRaises(IvrRevisionConflict):
            self.store.upsert_ivr(self.snapshot(closed_prompt_id=1))
        self.assertEqual(self.store.get_ivr("acme", company_id=1), row)
        stored = self.conn.execute("SELECT policy FROM fs_ivr").fetchone()[0]
        self.assertEqual(set(stored["prompts"][0]), {"id", "filename", "duration_ms"})
        self.assertIsNone(self.store.get_ivr("beta", company_id=1))
        self.assertEqual(self.store.upsert_ivr(self.snapshot(revision=2, menus=[], bindings=[], prompts=[])), (True, 2))
        self.assertEqual(self.store.upsert_ivr(row), (False, 2))
        self.assertEqual(self.store.get_ivr("acme", company_id=1).menus, ())

    def test_concurrent_revisions_never_regress_and_restart_reads_persisted_winner(self):
        self.store.sync_tenants([make_tenant("acme")])
        gate = threading.Barrier(5)
        def write(revision):
            gate.wait()
            return self.store.upsert_ivr(self.snapshot(revision=revision))
        with ThreadPoolExecutor(max_workers=5) as executor:
            list(executor.map(write, (5, 2, 4, 1, 3)))
        self.assertEqual(self.store.get_ivr("acme", company_id=1).revision, 5)
        restarted = PostgresCellStore(self.dsn)
        self.addCleanup(restarted.close)
        self.assertEqual(restarted.get_ivr("acme", company_id=1).revision, 5)

    def test_corrupt_persisted_routing_keeps_valid_cache_and_fails_closed_after_restart(self):
        self.store.sync_tenants([make_tenant("acme")])
        self.store.upsert_ivr(self.snapshot())
        self.conn.execute("UPDATE fs_ivr SET policy = jsonb_set(policy, '{menus,0,options,0,destination,target}', '\"../../other\"')")
        self.assertEqual(self.store.get_ivr("acme", company_id=1).revision, 1)
        restarted = PostgresCellStore(self.dsn)
        self.addCleanup(restarted.close)
        self.assertIsNone(restarted.get_ivr("acme", company_id=1))

    def test_failed_commit_preserves_last_snapshot_cache_and_purge_removes_only_target_tenant(self):
        self.store.sync_tenants([make_tenant("acme"), make_tenant("beta")])
        self.store.upsert_ivr(self.snapshot())
        self.store.upsert_ivr(self.snapshot(tenant="beta"))
        self.connection_enabled = False
        with self.store._idle_lock:
            for connection in self.store._idle:
                connection.close()
            self.store._idle = []
        with self.assertRaises(CellStoreError):
            self.store.upsert_ivr(self.snapshot(revision=2))
        self.assertEqual(self.store.get_ivr("acme", company_id=1).revision, 1)
        with self.assertRaises(CellStoreError):
            self.store.list_ivr("acme")
        self.connection_enabled = True
        self.store.purge_tenant("acme")
        self.assertIsNone(self.store.get_ivr("acme", company_id=1))
        self.assertEqual(self.store.get_ivr("beta", company_id=1).revision, 1)
