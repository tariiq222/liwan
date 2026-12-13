"""Tests for ``PostgresCellStore``: tenant-scoped SQL, DSN non-leakage, and snapshot cache fallback."""

from __future__ import annotations

import contextlib
import logging
import sys
import unittest
from pathlib import Path
from typing import Any

from fakes import make_tenant, queue_row

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.cell_db import (  # noqa: E402
    CLEAR_GATEWAY_RELOAD_PENDING_SQL,
    DELETE_TENANT_AGENT_STATUS_SQL,
    DELETE_TENANT_EXTENSIONS_SQL,
    DELETE_TENANT_INBOUND_ROUTES_SQL,
    DELETE_TENANT_LINES_SQL,
    DELETE_TENANT_QUEUE_CONFIG_SQL,
    DELETE_TENANT_QUEUE_MEMBERS_SQL,
    DELETE_TENANT_QUEUES_SQL,
    DELETE_TENANT_RECORDING_CONFIG_SQL,
    DELETE_TENANT_SESSIONS_SQL,
    DELETE_TENANT_SQL,
    SELECT_TENANT_LINE_IDS_SQL,
    UPSERT_RECORDING_CONFIG_SQL,
    UPSERT_SESSION_SQL,
    CellSchemaError,
    CellStoreError,
    LineRouteRow,
    PostgresCellStore,
    parse_gateway_name,
)

LINE_TOKEN = "2f1c6c52-7d56-4f0e-9d3e-5b1f3d1c9a11"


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
        if sql.startswith("INSERT INTO fs_lines"):
            return _FakeResult([(LINE_TOKEN,)])  # the RETURNING gateway_token of the line write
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

    def test_check_schema_refuses_the_old_route_column(self) -> None:
        old = PostgresCellStore(
            "postgresql://u:p@host/db",
            connect=lambda _dsn, **_kw: _FakeConn([], {"column_name = 'target_extension'": [(1,)]}),
        )
        with self.assertRaisesRegex(CellSchemaError, "recreate the cell-db volume"):
            old.check_schema()
        current = PostgresCellStore("postgresql://u:p@host/db", connect=lambda _dsn, **_kw: _FakeConn([]))
        current.check_schema()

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
            routes=[LineRouteRow("+966112223333", "extension", "1001")],
        )
        store.upsert_recording_config("acme", policy="always", announce=True)
        store.revoke_extension_sessions("acme", extension="1001", auth_ids=["1001_aaaa"])
        store.delete_line("acme", line_id=5)
        store.upsert_queue(queue_row("acme"))
        store.list_queues("acme")
        store.delete_queue("acme", queue_id=4)
        store.upsert_queue_config("acme", ring_seconds=20, wrap_up_seconds=10, auto_unavailable_missed_calls=3)
        store.get_queue_config("acme")
        store.upsert_agent_status("acme", extension="1001", status="available")
        store.list_agent_statuses("acme")
        store.list_agent_extensions("acme")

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
            routes=[LineRouteRow("+966112223333", "extension", "1001")],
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
        self.assertEqual(store.find_inbound_route("acme", "+966112223333"), (1, "extension", "1001"))
        self.assertEqual(
            store.find_inbound_by_ip_and_did("198.51.100.5", "+966112223333", local_ip="198.51.100.10"),
            ("acme", 1, "extension", "1001"),
        )
        # Recording policy MUST FAIL CLOSED (None) during DB outage (design §4.4)!
        self.assertIsNone(store.get_recording_config("acme"))
        # Tenant B gets ZERO data from Tenant A's cache!
        self.assertEqual(store.list_active_sessions("beta", auth_username="1001-aaaa", now=1050.0), [])
        self.assertIsNone(store.get_default_outbound_line("beta"))
        self.assertIsNone(store.get_recording_config("beta"))

    def test_queue_reads_fall_back_to_the_owning_tenant_cache_only(self) -> None:
        executed: list[tuple[str, tuple[Any, ...]]] = []
        db_up = [True]
        store = PostgresCellStore("postgresql://u:p@host/db", connect=lambda _dsn, **_kw: _FakeConn(executed, db_up=db_up))
        queue = queue_row("acme")
        store.upsert_queue(queue)
        store.upsert_queue_config("acme", ring_seconds=20, wrap_up_seconds=10, auto_unavailable_missed_calls=3)
        store.upsert_agent_status("acme", extension="1001", status="available")

        db_up[0] = False
        self.assertEqual(store.list_queues("acme"), [queue])
        self.assertEqual(store.get_queue("acme", queue_id=4), queue)
        self.assertEqual(store.find_queue_by_number("acme", "700"), queue)
        self.assertEqual(store.get_queue_config("acme").ring_seconds, 20)
        self.assertEqual(store.list_agent_statuses("acme"), {"1001": "available"})
        with self.assertRaises(CellStoreError):
            store.list_agent_extensions("acme")

        self.assertEqual(store.list_queues("beta"), [])
        self.assertIsNone(store.get_queue("beta", queue_id=4))
        self.assertIsNone(store.find_queue_by_number("beta", "700"))
        self.assertIsNone(store.get_queue_config("beta"))
        self.assertEqual(store.list_agent_statuses("beta"), {})

        # An empty answer from a reachable cell-db clears the cache, so a later outage does not resurrect it.
        db_up[0] = True
        self.assertEqual(store.list_queues("acme"), [])
        self.assertIsNone(store.get_queue_config("acme"))
        self.assertEqual(store.list_agent_statuses("acme"), {})
        db_up[0] = False
        self.assertEqual(store.list_queues("acme"), [])
        self.assertIsNone(store.get_queue_config("acme"))
        self.assertEqual(store.list_agent_statuses("acme"), {})

    def test_queue_rows_are_assembled_with_their_members(self) -> None:
        replies = {
            "FROM fs_queue_members": [(4, "1001", 1), (4, "1002", 2), (5, "2001", 1)],
            "FROM fs_queues": [
                ("acme", 4, "Support", "700", "ring_all", 300, 3, 0, "default", False, 45, "policy", "external",
                 "+966500000000", True, None, False, 30, None, 0, 0, True),
            ],
        }
        store = PostgresCellStore("postgresql://u:p@host/db", connect=lambda _dsn, **_kw: _FakeConn([], replies))
        (queue,) = store.list_queues("acme")
        self.assertEqual((queue.queue_id, queue.number, queue.strategy), (4, "700", "ring_all"))
        self.assertEqual((queue.no_answer_type, queue.no_answer_target), ("external", "+966500000000"))
        self.assertTrue(queue.wait_time_announcement)
        self.assertEqual([(m.extension, m.position) for m in queue.members], [("1001", 1), ("1002", 2)])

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
            routes=[LineRouteRow("+966112223333", "extension", "1001")],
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
        self.assertEqual(result.rows_deleted, 13)
        self.assertEqual(
            executed,
            [
                ("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ("acme",)),
                (SELECT_TENANT_LINE_IDS_SQL, ("acme",)),
                ("DELETE FROM fs_ivr WHERE tenant_id = %s", ("acme",)),
                ("DELETE FROM fs_extension_routing WHERE tenant_id = %s", ("acme",)),
                ("DELETE FROM fs_queue_tombstones WHERE tenant_id = %s", ("acme",)),
                (DELETE_TENANT_INBOUND_ROUTES_SQL, ("acme",)),
                (DELETE_TENANT_LINES_SQL, ("acme",)),
                (DELETE_TENANT_SESSIONS_SQL, ("acme",)),
                (DELETE_TENANT_EXTENSIONS_SQL, ("acme",)),
                (DELETE_TENANT_RECORDING_CONFIG_SQL, ("acme",)),
                (DELETE_TENANT_QUEUE_MEMBERS_SQL, ("acme",)),
                (DELETE_TENANT_QUEUES_SQL, ("acme",)),
                (DELETE_TENANT_QUEUE_CONFIG_SQL, ("acme",)),
                (DELETE_TENANT_AGENT_STATUS_SQL, ("acme",)),
                (DELETE_TENANT_SQL, ("acme",)),
            ],
        )

        # Even if cell-db goes down after purge, acme's cached snapshot is gone while beta stays cached.
        db_up[0] = False
        self.assertEqual(store.list_active_sessions("acme", now=100.0), [])
        self.assertEqual(len(store.list_active_sessions("beta", now=100.0)), 1)


TRUNK = {
    "line_id": 5, "kind": "sip_trunk", "mode": "a", "auth_method": "credentials", "provider_host": "sip.provider.sa",
    "provider_port": 5060, "auth_username": "acct", "auth_password": "pw", "outbound_format": None, "caller_id": None,
    "max_concurrent": 10, "active": True, "is_default_outbound": False, "routes": [],
}


def _stored_trunk(*, pending: bool = False, **changes: Any) -> tuple[Any, ...]:
    row = {**TRUNK, **changes}
    return ("acme", row["line_id"], row["kind"], row["mode"], row["auth_method"], row["provider_host"], row["provider_port"],
            row["auth_username"], row["auth_password"], row["outbound_format"], row["caller_id"], row["max_concurrent"],
            row["active"], row["is_default_outbound"], None, pending)


class LineGatewayChangeTest(unittest.TestCase):
    def upsert(self, stored: tuple[Any, ...] | None, **changes: Any) -> tuple[bool, list[tuple[str, tuple[Any, ...]]]]:
        executed: list[tuple[str, tuple[Any, ...]]] = []
        replies = {"FOR UPDATE": [stored]} if stored is not None else {}
        store = PostgresCellStore("postgresql://u:p@host/db", connect=lambda _dsn, **_kw: _FakeConn(executed, replies))
        token = store.upsert_line("acme", **{**TRUNK, **changes})
        self.assertIn(token, (None, LINE_TOKEN))  # the token of the write, only when a reload is owed
        return token is not None, executed

    def test_new_trunk_is_pending_and_the_row_is_read_before_it_is_written(self) -> None:
        pending, executed = self.upsert(None)
        self.assertTrue(pending)
        self.assertIn("pg_advisory_xact_lock", executed[0][0])
        self.assertIn("FOR UPDATE", executed[1][0])
        self.assertTrue(executed[2][0].startswith("INSERT INTO fs_lines"))
        self.assertTrue(executed[2][1][-1])

    def test_a_line_without_a_rendered_gateway_is_never_pending(self) -> None:
        for changes in ({"mode": "b"}, {"active": False}, {"provider_host": None}):
            with self.subTest(changes=changes):
                pending, executed = self.upsert(None, **changes)
                self.assertFalse(pending)
                self.assertFalse(next(params[-1] for sql, params in executed if sql.startswith("INSERT INTO fs_lines")))

    def test_only_gateway_defining_fields_make_the_reload_pending(self) -> None:
        stored = _stored_trunk()
        self.assertFalse(self.upsert(stored)[0])
        self.assertFalse(self.upsert(stored, auth_password=None)[0])
        self.assertFalse(self.upsert(stored, caller_id="+966112223333", max_concurrent=3, outbound_format="0", kind="mobile_gateway")[0])
        for changes in ({"provider_host": "sip2.provider.sa"}, {"provider_port": 5070}, {"auth_password": "other"},
                        {"auth_username": "other"}, {"auth_method": "ip"}, {"active": False}, {"mode": "b"}):
            with self.subTest(changes=changes):
                pending, executed = self.upsert(stored, **changes)
                self.assertTrue(pending)
                self.assertTrue(next(params[-1] for sql, params in executed if sql.startswith("INSERT INTO fs_lines")))

    def test_fields_the_gateway_does_not_render_do_not_make_it_pending(self) -> None:
        stored = _stored_trunk(auth_method="ip", auth_username="x", auth_password="y")
        self.assertFalse(self.upsert(stored, auth_method="ip", auth_username=None, auth_password="z")[0])
        disabled = _stored_trunk(active=False, provider_host="old.provider.sa")
        self.assertFalse(self.upsert(disabled, active=False)[0])

    def test_a_reload_an_earlier_request_left_pending_stays_pending_until_cleared(self) -> None:
        for changes in ({}, {"caller_id": "+966112223333"}, {"active": False}, {"mode": "b"}):
            with self.subTest(changes=changes):
                pending, executed = self.upsert(_stored_trunk(pending=True), **changes)
                self.assertTrue(pending)
                self.assertTrue(next(params[-1] for sql, params in executed if sql.startswith("INSERT INTO fs_lines")))

    def test_clearing_the_flag_is_scoped_to_the_tenant_line_and_write_token(self) -> None:
        executed: list[tuple[str, tuple[Any, ...]]] = []
        store = PostgresCellStore("postgresql://u:p@host/db", connect=lambda _dsn, **_kw: _FakeConn(executed))
        store.clear_gateway_reload("acme", line_id=5, token=LINE_TOKEN)
        self.assertEqual(executed, [(CLEAR_GATEWAY_RELOAD_PENDING_SQL, ("acme", 5, LINE_TOKEN))])
        self.assertIn("tenant_id = %s AND line_id = %s AND gateway_token = %s", CLEAR_GATEWAY_RELOAD_PENDING_SQL)

    def test_every_line_write_replaces_the_token_and_answers_it(self) -> None:
        pending, executed = self.upsert(_stored_trunk(pending=True), caller_id="+966112223333")
        self.assertTrue(pending)
        self.assertIn("gateway_token = EXCLUDED.gateway_token", next(sql for sql, _ in executed if sql.startswith("INSERT INTO fs_lines")))
        self.assertIn("RETURNING gateway_token", next(sql for sql, _ in executed if sql.startswith("INSERT INTO fs_lines")))


class BusinessHoursAnswerTest(unittest.TestCase):
    def hours(self, revision: int):
        from pbx_agent.hours import BusinessHoursRequest
        return BusinessHoursRequest.model_validate({
            "database": "liwan_acme", "revision": revision, "timezone": "Asia/Riyadh", "weekly": [], "exceptions": [],
            "closed_destination": {"type": "hangup", "target": None},
        }).snapshot("acme", 1)

    def test_upsert_answers_applied_and_the_stored_revision(self) -> None:
        saved = self.hours(1_786_000_000_123_456)
        policy = {"database": "liwan_acme", "timezone": "Asia/Riyadh", "weekly": [], "exceptions": [],
                  "closed_destination": {"type": "hangup", "target": None}}
        written = PostgresCellStore("postgresql://u:p@host/db", connect=lambda _dsn, **_kw: _FakeConn(
            [], {"RETURNING tenant_id": [("acme", 1, saved.revision, policy)]}))
        self.assertEqual(written.upsert_business_hours(saved), (True, saved.revision))
        kept = PostgresCellStore("postgresql://u:p@host/db", connect=lambda _dsn, **_kw: _FakeConn(
            [], {"SELECT revision FROM fs_business_hours": [(saved.revision + 5,)]}))
        self.assertEqual(kept.upsert_business_hours(saved), (False, saved.revision + 5))
        self.assertIsNone(kept.get_business_hours("acme", company_id=1))

    def test_a_vanished_row_is_a_store_error(self) -> None:
        store = PostgresCellStore("postgresql://u:p@host/db", connect=lambda _dsn, **_kw: _FakeConn([]))
        with self.assertRaises(CellStoreError):
            store.upsert_business_hours(self.hours(1))


if __name__ == "__main__":
    unittest.main()
