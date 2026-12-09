"""Tests for ``PostgresCellStore``: tenant-scoped SQL, DSN non-leakage, and snapshot cache fallback."""

from __future__ import annotations

import contextlib
import logging
import sys
import unittest
from pathlib import Path
from typing import Any

from fakes import make_tenant

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.cell_db import (  # noqa: E402
    DELETE_TENANT_EXTENSIONS_SQL,
    DELETE_TENANT_INBOUND_ROUTES_SQL,
    DELETE_TENANT_LINES_SQL,
    DELETE_TENANT_RECORDING_CONFIG_SQL,
    DELETE_TENANT_SESSIONS_SQL,
    DELETE_TENANT_SQL,
    SELECT_TENANT_LINE_IDS_SQL,
    UPSERT_RECORDING_CONFIG_SQL,
    UPSERT_SESSION_SQL,
    CellStoreError,
    PostgresCellStore,
    parse_gateway_name,
)


class _FakeResult:
    def __init__(self, rows: list[tuple[Any, ...]] | None = None, rowcount: int = 0) -> None:
        self._rows = list(rows or [])
        self.rowcount = rowcount

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)


class _FakeConn:
    def __init__(
        self,
        executed: list[tuple[str, tuple[Any, ...]]],
        replies: dict[str, list[tuple[Any, ...]]] | None = None,
        *,
        db_up: list[bool] | None = None,
    ) -> None:
        self._executed = executed
        self._replies = replies or {}
        self._db_up = db_up
        self.closed = False
        self.fail_on_execute: Exception | None = None
        self.fail_on_close: Exception | None = None

    def close(self) -> None:
        self.closed = True
        if self.fail_on_close is not None:
            raise self.fail_on_close

    @contextlib.contextmanager
    def transaction(self):
        yield

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _FakeResult:
        if self.fail_on_execute is not None:
            raise self.fail_on_execute
        if self._db_up is not None and not self._db_up[0]:
            raise OSError("cell-db transiently down")
        self._executed.append((sql, params))
        for key, rows in self._replies.items():
            if key in sql:
                return _FakeResult(rows)
        return _FakeResult()


class PostgresCellStoreTest(unittest.TestCase):
    def test_repr_and_errors_never_leak_dsn_or_password(self) -> None:
        secret_dsn = "postgresql://cell:UltraSecretDBPassword99@cell-db:5432/telephony_cell"

        def broken_connect(_dsn: str, **_kwargs: object):
            raise OSError("connection refused to UltraSecretDBPassword99")

        store = PostgresCellStore(secret_dsn, connect=broken_connect)
        self.assertNotIn("UltraSecretDBPassword99", repr(store))
        self.assertFalse(store.reachable())
        with self.assertRaises(CellStoreError) as ctx:
            store.upsert_recording_config("acme", policy="always", announce=True)
        self.assertNotIn("UltraSecretDBPassword99", str(ctx.exception))

    def test_all_tenant_mutations_scope_sql_with_tenant_id(self) -> None:
        executed: list[tuple[str, tuple[Any, ...]]] = []
        store = PostgresCellStore(
            "postgresql://u:p@host/db",
            connect=lambda _dsn, **_kw: _FakeConn(executed),
        )
        store.sync_tenants([make_tenant("acme")])
        store.upsert_extension_session(
            "acme",
            extension="1001",
            auth_id="1001_aaaa",
            auth_username="1001-aaaa",
            password="pw",
            expires_at=2000.0,
            drop_auth_ids=["1001_old"],
        )
        store.upsert_line(
            "acme",
            line_id=5,
            kind="sip_trunk",
            mode="a",
            auth_method="credentials",
            provider_host="sip.provider.sa",
            provider_port=5060,
            auth_username="acct",
            auth_password="pw",
            outbound_format="0",
            caller_id="+966112223333",
            max_concurrent=10,
            active=True,
            is_default_outbound=True,
            routes=[("+966112223333", "1001")],
        )
        store.upsert_recording_config("acme", policy="always", announce=True)
        store.revoke_extension_sessions("acme", extension="1001", auth_ids=["1001_aaaa"])
        store.delete_line("acme", line_id=5)

        for sql, params in executed:
            if "WHERE" in sql:
                self.assertIn("tenant_id = %s", sql)
            self.assertEqual(params[0], "acme")
        self.assertIn("ON CONFLICT (tenant_id, auth_id)", UPSERT_SESSION_SQL)

    def test_snapshot_cache_serves_routing_reads_during_outage_but_recording_fails_closed(self) -> None:
        executed: list[tuple[str, tuple[Any, ...]]] = []
        db_up = [True]

        def connect(_dsn: str, **_kw: object):
            if not db_up[0]:
                raise OSError("cell-db transiently down")
            return _FakeConn(executed, db_up=db_up)

        now = [1000.0]
        store = PostgresCellStore("postgresql://u:p@host/db", connect=connect, clock=lambda: now[0])
        store.sync_tenants([make_tenant("acme", static_address="198.51.100.10")])
        store.upsert_extension_session(
            "acme",
            extension="1001",
            auth_id="acme_1001_aaaa",
            auth_username="1001-aaaa",
            password="pw-a",
            expires_at=1200.0,
        )
        store.upsert_line(
            "acme",
            line_id=1,
            kind="sip_trunk",
            mode="a",
            auth_method="ip",
            provider_host="198.51.100.5",
            provider_port=5060,
            auth_username=None,
            auth_password=None,
            outbound_format=None,
            caller_id="+966112223333",
            max_concurrent=10,
            active=True,
            is_default_outbound=True,
            routes=[("+966112223333", "1001")],
        )
        store.upsert_recording_config("acme", policy="always", announce=True)

        # Simulate transient cell-db outage
        db_up[0] = False
        self.assertFalse(store.reachable())
        # Cached routing/directory reads for acme still succeed!
        sessions = store.list_active_sessions("acme", auth_username="1001-aaaa", now=1050.0)
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0].password, "pw-a")
        self.assertIsNotNone(store.get_default_outbound_line("acme"))
        self.assertEqual(store.find_inbound_route("acme", "+966112223333"), (1, "1001"))
        self.assertEqual(
            store.find_inbound_by_ip_and_did("198.51.100.5", "+966112223333", local_ip="198.51.100.10"),
            ("acme", 1, "1001"),
        )
        # Recording policy MUST FAIL CLOSED (None) during DB outage (design §4.4)!
        self.assertIsNone(store.get_recording_config("acme"))
        # Tenant B gets ZERO data from Tenant A's cache!
        self.assertEqual(store.list_active_sessions("beta", auth_username="1001-aaaa", now=1050.0), [])
        self.assertIsNone(store.get_default_outbound_line("beta"))
        self.assertIsNone(store.get_recording_config("beta"))

    def test_stale_cache_entries_are_cleared_when_postgres_returns_none(self) -> None:
        executed: list[tuple[str, tuple[Any, ...]]] = []
        db_up = [True]

        def connect(_dsn: str, **_kw: object):
            if not db_up[0]:
                raise OSError("db down")
            return _FakeConn(executed, db_up=db_up)

        store = PostgresCellStore("postgresql://u:p@host/db", connect=connect)
        store.upsert_recording_config("acme", policy="always", announce=True)
        store.upsert_line(
            "acme",
            line_id=1,
            kind="sip_trunk",
            mode="a",
            auth_method="credentials",
            provider_host="sip.zain.sa",
            provider_port=5060,
            auth_username="u",
            auth_password="p",
            outbound_format=None,
            caller_id=None,
            max_concurrent=10,
            active=True,
            is_default_outbound=True,
            routes=[("+966112223333", "1001")],
        )
        store.upsert_line(
            "acme",
            line_id=2,
            kind="analog_gateway",
            mode="b",
            auth_method="credentials",
            provider_host=None,
            provider_port=5060,
            auth_username="line_2",
            auth_password="pw2",
            outbound_format=None,
            caller_id=None,
            max_concurrent=4,
            active=True,
            is_default_outbound=False,
            routes=[],
        )

        # FakeConn returns empty result (None) for reads -> must clear stale cache!
        self.assertIsNone(store.get_recording_config("acme"))
        self.assertIsNone(store.get_default_outbound_line("acme"))
        self.assertIsNone(store.find_mode_b_line_by_username("acme", "line_2"))
        self.assertIsNone(store.find_inbound_route("acme", "+966112223333"))

        # Subsequent DB outage must NOT resurrect those deleted entries from cache!
        db_up[0] = False
        self.assertIsNone(store.get_default_outbound_line("acme"))
        self.assertIsNone(store.find_mode_b_line_by_username("acme", "line_2"))
        self.assertIsNone(store.find_inbound_route("acme", "+966112223333"))

    def test_a_connection_is_reused_replaced_when_dropped_and_closed_with_the_store(self) -> None:
        opened: list[_FakeConn] = []
        executed: list[tuple[str, tuple[Any, ...]]] = []

        def fake_connect(_dsn: str, **_kw: object) -> _FakeConn:
            conn = _FakeConn(executed)
            opened.append(conn)
            return conn

        store = PostgresCellStore("postgresql://u:p@host/db", connect=fake_connect)
        store.upsert_recording_config("acme", policy="always", announce=True)
        store.upsert_recording_config("acme", policy="off", announce=False)
        self.assertEqual(len(opened), 1)
        self.assertFalse(opened[0].closed)

        # The server dropped the idle connection: the write is repeated once on a fresh one.
        opened[0].fail_on_execute = OSError("server closed the connection")
        executed.clear()
        store.upsert_recording_config("acme", policy="always", announce=False)
        self.assertEqual(len(opened), 2)
        self.assertTrue(opened[0].closed)
        self.assertEqual(executed, [(UPSERT_RECORDING_CONFIG_SQL, ("acme", "always", False))])

        store.close()
        self.assertTrue(opened[1].closed)

    def test_close_prevents_late_return_to_idle_pool_and_isolates_close_errors(self) -> None:
        executed: list[tuple[str, tuple[Any, ...]]] = []
        opened: list[_FakeConn] = []

        def fake_connect(_dsn: str, **_kw: object) -> _FakeConn:
            conn = _FakeConn(executed)
            opened.append(conn)
            return conn

        # 1. An in-flight operation finishing after close() closes its connection instead of repopulating _idle.
        store = PostgresCellStore("postgresql://u:p@host/db", connect=fake_connect)

        def close_mid_flight(conn: Any) -> None:
            conn.execute("SELECT 1")
            store.close()

        store._run(close_mid_flight, write=False)
        self.assertEqual(len(opened), 1)
        self.assertTrue(opened[0].closed)
        self.assertEqual(store._idle, [])

        # 2. One failing conn.close() must not raise or skip closing the remaining pooled connections.
        store2 = PostgresCellStore("postgresql://u:p@host/db", connect=fake_connect)
        bad_conn = _FakeConn(executed)
        bad_conn.fail_on_close = OSError("socket already reset")
        good_conn = _FakeConn(executed)
        store2._idle.extend([bad_conn, good_conn])

        with self.assertLogs("pbx_agent.cell_db", level=logging.WARNING):
            store2.close()
        self.assertTrue(bad_conn.closed)
        self.assertTrue(good_conn.closed)
        self.assertEqual(store2._idle, [])

    def test_parse_gateway_name(self) -> None:
        self.assertEqual(parse_gateway_name("t_acme_line_12"), ("acme", 12))
        self.assertEqual(parse_gateway_name("t_tenant-1_line_1"), ("tenant-1", 1))
        self.assertIsNone(parse_gateway_name("t_acme_line_0"))
        self.assertIsNone(parse_gateway_name("line_12"))
        self.assertIsNone(parse_gateway_name("t_acme_line_1;drop"))

    def test_purge_tenant_deletes_all_tenant_tables_and_evicts_snapshot_cache(self) -> None:
        executed: list[tuple[str, tuple[Any, ...]]] = []
        db_up = [True]

        class _PurgeConn(_FakeConn):
            def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _FakeResult:
                super().execute(sql, params)
                if sql == SELECT_TENANT_LINE_IDS_SQL:
                    return _FakeResult([(3,), (9,)])
                if sql.startswith("DELETE FROM "):
                    return _FakeResult(rowcount=1)
                return _FakeResult()

        store = PostgresCellStore(
            "postgresql://u:p@host/db",
            connect=lambda _dsn, **_kw: _PurgeConn(executed, db_up=db_up),
        )
        store.upsert_extension_session(
            "acme",
            extension="1001",
            auth_id="acme_1001_a",
            auth_username="1001-a",
            password="pw",
            expires_at=9999.0,
        )
        store.upsert_extension_session(
            "beta",
            extension="1001",
            auth_id="beta_1001_b",
            auth_username="1001-b",
            password="pw",
            expires_at=9999.0,
        )
        executed.clear()

        result = store.purge_tenant("acme")
        self.assertTrue(result.existed)
        self.assertEqual(result.line_ids, (3, 9))
        self.assertEqual(result.rows_deleted, 6)
        self.assertEqual(
            executed,
            [
                (SELECT_TENANT_LINE_IDS_SQL, ("acme",)),
                (DELETE_TENANT_INBOUND_ROUTES_SQL, ("acme",)),
                (DELETE_TENANT_LINES_SQL, ("acme",)),
                (DELETE_TENANT_SESSIONS_SQL, ("acme",)),
                (DELETE_TENANT_EXTENSIONS_SQL, ("acme",)),
                (DELETE_TENANT_RECORDING_CONFIG_SQL, ("acme",)),
                (DELETE_TENANT_SQL, ("acme",)),
            ],
        )

        # Even if cell-db goes down after purge, acme's cached snapshot is gone while beta stays cached.
        db_up[0] = False
        self.assertEqual(store.list_active_sessions("acme", now=100.0), [])
        self.assertEqual(len(store.list_active_sessions("beta", now=100.0)), 1)


if __name__ == "__main__":
    unittest.main()
