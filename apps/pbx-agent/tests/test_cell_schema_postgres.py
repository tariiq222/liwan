"""Opt-in cell schema checks against an explicitly isolated PostgreSQL scratch database.

Set PBX_TEST_POSTGRES_DSN to a database named liwan_scratch_*; each test owns a temporary schema.
The ordinary pure-Python suite skips these checks when that explicit target is absent.
"""

from __future__ import annotations

import os
import unittest
import uuid
from dataclasses import replace
from pathlib import Path

from fakes import make_tenant, queue_row

from pbx_agent.cell_db import CellStoreError, PostgresCellStore

DSN = os.environ.get("PBX_TEST_POSTGRES_DSN")
SCHEMA_SQL = Path(__file__).resolve().parents[3] / "deploy/telephony/postgres/01-schema.sql"
STRATEGIES = ("ring_all", "longest_idle", "round_robin", "sequential", "random", "fewest_calls")


@unittest.skipUnless(DSN, "set PBX_TEST_POSTGRES_DSN to an isolated liwan_scratch_* database")
class CellSchemaPostgresTest(unittest.TestCase):
    def setUp(self) -> None:
        import psycopg
        from psycopg import sql

        self.conn = psycopg.connect(DSN, autocommit=True, client_encoding="UTF8")
        self.addCleanup(self.conn.close)
        if not self.conn.info.dbname.startswith("liwan_scratch_"):
            self.fail("PBX_TEST_POSTGRES_DSN must name an isolated liwan_scratch_* database")
        self.schema = "queue_test_" + uuid.uuid4().hex
        self.conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.addCleanup(lambda: self.conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema))))
        self.conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(self.schema)))
        self.store = PostgresCellStore(
            DSN,
            connect=lambda dsn, **kwargs: psycopg.connect(
                dsn, **kwargs, client_encoding="UTF8", options=f"-c search_path={self.schema} -c lock_timeout=500ms",
            ),
        )
        self.addCleanup(self.store.close)

    def assert_strategies_round_trip(self) -> None:
        for queue_id, strategy in enumerate(STRATEGIES, 1):
            with self.subTest(strategy=strategy):
                queue = replace(queue_row("acme"), queue_id=queue_id, number=str(700 + queue_id), strategy=strategy)
                self.store.upsert_queue(queue)
                self.assertEqual(self.store.get_queue("acme", queue_id=queue_id), queue)
        with self.assertLogs("pbx_agent.cell_db", level="WARNING"), self.assertRaises(CellStoreError):
            self.store.upsert_queue(replace(queue_row("acme"), queue_id=99, strategy="unknown"))
        self.assertEqual(len(self.store.list_queues("acme")), 6)

    def test_fresh_schema_accepts_all_six_and_refuses_unknown(self) -> None:
        self.conn.execute(SCHEMA_SQL.read_text())
        self.store.sync_tenants([make_tenant()])
        self.assert_strategies_round_trip()

    def test_upgrade_preserves_rows_and_repeated_start_needs_no_exclusive_table_lock(self) -> None:
        self.conn.execute(SCHEMA_SQL.read_text())
        self.conn.execute("ALTER TABLE fs_queues DROP CONSTRAINT fs_queues_strategy_check")
        self.conn.execute(
            "ALTER TABLE fs_queues ADD CONSTRAINT fs_queues_strategy_check "
            "CHECK (strategy IN ('ring_all', 'longest_idle', 'round_robin', 'sequential'))",
        )
        self.store.sync_tenants([make_tenant()])
        original = replace(queue_row("acme"), queue_id=1, number="701", strategy="ring_all")
        self.store.upsert_queue(original)
        self.store.check_schema()
        self.assertEqual(self.store.get_queue("acme", queue_id=1), original)
        self.assert_strategies_round_trip()
        # An ordinary reader permits schema inspection, but blocks ALTER TABLE's ACCESS EXCLUSIVE lock.
        with self.conn.transaction():
            self.conn.execute("LOCK TABLE fs_queues IN ACCESS SHARE MODE")
            self.store.check_schema()
            self.store.check_schema()

    def test_missing_ivr_table_is_created_and_repeated_start_runs_no_ddl_for_it(self) -> None:
        self.conn.execute(SCHEMA_SQL.read_text())
        self.conn.execute("DROP TABLE fs_ivr")
        self.store.check_schema()
        self.assertEqual(self.conn.execute("SELECT to_regclass('fs_ivr') IS NOT NULL").fetchone(), (True,))
        # CREATE TABLE ... REFERENCES cell_tenants would need SHARE ROW EXCLUSIVE on it, which a writer's lock blocks.
        with self.conn.transaction():
            self.conn.execute("LOCK TABLE cell_tenants IN ROW EXCLUSIVE MODE")
            self.store.check_schema()
