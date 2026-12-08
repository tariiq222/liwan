from __future__ import annotations

import logging
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.pbx_db import (  # noqa: E402
    DELETE_AOR_SQL,
    DELETE_AUTH_SQL,
    DELETE_ENDPOINT_SQL,
    DELETE_IDENTIFY_SQL,
    DELETE_INBOUND_ROUTES_SQL,
    DELETE_ORPHAN_AUTHS_SQL,
    DELETE_OUTBOUND_CONFIG_SQL,
    DELETE_REGISTRATION_SQL,
    UPDATE_AUTH_USERNAME_SQL,
    UPDATE_ENDPOINT_AUTH_SQL,
    UPSERT_AOR_SQL,
    UPSERT_AUTH_SQL,
    UPSERT_ENDPOINT_SQL,
    UPSERT_IDENTIFY_SQL,
    UPSERT_INBOUND_ROUTE_SQL,
    UPSERT_LINE_AOR_DYNAMIC_SQL,
    UPSERT_LINE_AOR_STATIC_SQL,
    UPSERT_LINE_ENDPOINT_SQL,
    UPSERT_OUTBOUND_CONFIG_SQL,
    UPSERT_RECORDING_CONFIG_SQL,
    UPSERT_REGISTRATION_SQL,
    PbxStoreError,
    PostgresPbxStore,
    _escape_like_prefix,
)

SECRET_PASSWORD = "db-super-secret-password-98765"
TEST_DSN = f"postgresql://pbx:{SECRET_PASSWORD}@pbx-db:5432/telephony_pbx"


class FakeTransaction:
    def __init__(self, conn: FakeConnection) -> None:
        self._conn = conn

    def __enter__(self) -> FakeTransaction:
        self._conn.transactions_started += 1
        self._conn.in_transaction = True
        return self

    def __exit__(self, exc_type, _exc, _tb) -> None:
        self._conn.in_transaction = False
        if exc_type is None:
            self._conn.transactions_committed += 1
        else:
            self._conn.transactions_rolled_back += 1


class FakeConnection:
    def __init__(self, *, fail_on_execute: Exception | None = None) -> None:
        self.fail_on_execute = fail_on_execute
        self.statements: list[tuple[str, tuple]] = []
        self.transactions_started = 0
        self.transactions_committed = 0
        self.transactions_rolled_back = 0
        self.in_transaction = False
        self.closed = False

    def close(self) -> None:
        self.closed = True

    def transaction(self) -> FakeTransaction:
        return FakeTransaction(self)

    def execute(self, sql: str, params: tuple = ()) -> None:
        assert self.in_transaction, "every write must execute inside conn.transaction()"
        if self.fail_on_execute is not None:
            raise self.fail_on_execute
        self.statements.append((sql, params))


class PostgresPbxStoreTest(unittest.TestCase):
    def test_repr_hides_dsn_and_password(self) -> None:
        store = PostgresPbxStore(TEST_DSN, connect_timeout=7)
        shown = repr(store)
        self.assertNotIn(SECRET_PASSWORD, shown)
        self.assertNotIn("pbx-db", shown)
        self.assertNotIn("postgresql://", shown)
        self.assertIn("connect_timeout=7", shown)

    def test_upsert_extension_session_runs_in_one_atomic_transaction(self) -> None:
        conn = FakeConnection()
        connect_calls: list[tuple[str, int]] = []

        def fake_connect(dsn: str, *, connect_timeout: int) -> FakeConnection:
            connect_calls.append((dsn, connect_timeout))
            return conn

        store = PostgresPbxStore(TEST_DSN, connect_timeout=6, connect=fake_connect)
        store.upsert_extension_session(
            extension="101",
            auth_id="101_a1b2c3d4",
            auth_username="101-a1b2c3d4",
            password="session-password",
            auth_ids=["101_a1b2c3d4", "101_00001111"],
            session_seconds=120,
            transport="transport-ws",
            context="from-extension",
            from_domain="acme.example.test",
            drop_auth_ids=["101_deadbeef"],
        )

        self.assertEqual(connect_calls, [(TEST_DSN, 6)])
        self.assertEqual(conn.transactions_started, 1)
        self.assertEqual(conn.transactions_committed, 1)
        self.assertEqual(conn.transactions_rolled_back, 0)
        self.assertFalse(conn.closed)
        self.assertEqual(
            conn.statements,
            [
                (UPSERT_AUTH_SQL, ("101_a1b2c3d4", "101-a1b2c3d4", "session-password")),
                (UPSERT_AOR_SQL, ("101", 120, 120)),
                (
                    UPSERT_ENDPOINT_SQL,
                    (
                        "101",
                        "transport-ws",
                        "101",
                        "101_a1b2c3d4,101_00001111",
                        "from-extension",
                        "acme.example.test",
                        "Extension 101 <101>",
                    ),
                ),
                (DELETE_AUTH_SQL, ("101_deadbeef",)),
            ],
        )

    def test_a_connection_is_reused_replaced_when_dropped_and_closed_with_the_store(self) -> None:
        opened: list[FakeConnection] = []

        def fake_connect(_dsn: str, **_kw) -> FakeConnection:
            opened.append(FakeConnection())
            return opened[-1]

        store = PostgresPbxStore(TEST_DSN, connect=fake_connect)
        store.upsert_recording_config(policy="always", announce=True)
        store.upsert_recording_config(policy="off", announce=False)
        self.assertEqual(len(opened), 1)

        # The server dropped the idle connection: the write is repeated once on a new one.
        opened[0].fail_on_execute = OSError("server closed the connection")
        store.upsert_recording_config(policy="always", announce=False)
        self.assertEqual(len(opened), 2)
        self.assertTrue(opened[0].closed)
        self.assertEqual(opened[1].statements, [(UPSERT_RECORDING_CONFIG_SQL, ("always", False))])

        store.close()
        self.assertTrue(opened[1].closed)

    def test_upsert_endpoint_sql_allows_g711_only(self) -> None:
        # The pinned Asterisk image has no opus translator: an opus browser leg records an empty WAV and bridges to the
        # ulaw trunk without audio, so the endpoint offers G.711 alone and a peer that offers none is refused.
        columns, values = UPSERT_ENDPOINT_SQL.split(") VALUES (")
        columns = columns.split("ps_endpoints (", 1)[1].split(", ")
        values = values.split(")", 1)[0].split(", ")
        self.assertEqual("'ulaw,alaw'", values[columns.index("allow")])

    def test_update_endpoint_auths_narrows_auth_and_drops_expired_in_one_transaction(self) -> None:
        conn = FakeConnection()
        store = PostgresPbxStore(TEST_DSN, connect=lambda _dsn, **_kw: conn)
        store.update_endpoint_auths(
            extension="101",
            auth_ids=["101_bbbb2222"],
            drop_auth_ids=["101_aaaa1111", "101_00000000"],
        )

        self.assertEqual(conn.transactions_started, 1)
        self.assertEqual(conn.transactions_committed, 1)
        self.assertFalse(conn.closed)
        self.assertEqual(
            conn.statements,
            [
                (UPDATE_ENDPOINT_AUTH_SQL, ("101_bbbb2222", "101")),
                (DELETE_AUTH_SQL, ("101_aaaa1111",)),
                (DELETE_AUTH_SQL, ("101_00000000",)),
            ],
        )

    def test_delete_extension_removes_endpoint_aor_known_auths_and_orphans_in_one_transaction(self) -> None:
        conn = FakeConnection()
        store = PostgresPbxStore(TEST_DSN, connect=lambda _dsn, **_kw: conn)
        store.delete_extension(extension="101", auth_ids=["101_bbbb2222", "101_aaaa1111"])

        self.assertEqual(conn.transactions_started, 1)
        self.assertEqual(conn.transactions_committed, 1)
        self.assertFalse(conn.closed)
        self.assertEqual(
            conn.statements,
            [
                (DELETE_ENDPOINT_SQL, ("101",)),
                (DELETE_AOR_SQL, ("101",)),
                (DELETE_AUTH_SQL, ("101_bbbb2222",)),
                (DELETE_AUTH_SQL, ("101_aaaa1111",)),
                (DELETE_ORPHAN_AUTHS_SQL, ("101\\_%",)),
            ],
        )
        # PostgreSQL standard_conforming_strings requires ESCAPE '\' to be a single backslash character.
        self.assertTrue(DELETE_ORPHAN_AUTHS_SQL.endswith("ESCAPE '\\'"))
        self.assertEqual(_escape_like_prefix("10_1%\\"), "10\\_1\\%\\\\")

    def test_upsert_recording_config_writes_the_single_row_in_one_transaction(self) -> None:
        conn = FakeConnection()
        store = PostgresPbxStore(TEST_DSN, connect=lambda _dsn, **_kw: conn)
        store.upsert_recording_config(policy="always", announce=True)
        store.upsert_recording_config(policy="off", announce=False)

        self.assertEqual(conn.transactions_started, 2)
        self.assertEqual(conn.transactions_committed, 2)
        self.assertFalse(conn.closed)
        self.assertEqual(
            conn.statements,
            [
                (UPSERT_RECORDING_CONFIG_SQL, ("always", True)),
                (UPSERT_RECORDING_CONFIG_SQL, ("off", False)),
            ],
        )
        # The dialplan reads one row with a fixed id, so every write updates it instead of adding another.
        self.assertIn("liwan_recording_config (id, policy, announce) VALUES (1, %s, %s)", UPSERT_RECORDING_CONFIG_SQL)
        self.assertIn("ON CONFLICT (id) DO UPDATE", UPSERT_RECORDING_CONFIG_SQL)

    def test_os_error_wraps_into_pbx_store_error_without_leaking_dsn_or_password(self) -> None:
        def broken_connect(_dsn: str, **_kw):
            raise OSError(f"connection to {TEST_DSN} failed")

        store = PostgresPbxStore(TEST_DSN, connect=broken_connect)
        with self.assertLogs("pbx_agent.pbx_db", level=logging.WARNING) as logs, self.assertRaises(PbxStoreError) as caught:
            store.delete_extension(extension="101", auth_ids=[])

        self.assertEqual(str(caught.exception), "pbx database write failed")
        self.assertIsNone(caught.exception.__cause__)
        self.assertTrue(caught.exception.__suppress_context__)
        self.assertNotIn(SECRET_PASSWORD, str(caught.exception))
        self.assertNotIn("pbx-db", str(caught.exception))
        for record in logs.output:
            self.assertNotIn(SECRET_PASSWORD, record)
            self.assertNotIn("pbx-db", record)

    def test_psycopg_error_rolls_back_and_never_leaks_dsn_or_password(self) -> None:
        class FakePsycopgError(Exception):
            pass

        conn = FakeConnection(fail_on_execute=FakePsycopgError(f"auth failed for {TEST_DSN}"))
        class FakePsycopg(types.ModuleType):
            Error = FakePsycopgError

            @staticmethod
            def connect(_dsn: str, **_kw) -> FakeConnection:
                return conn

        fake_psycopg = FakePsycopg("psycopg")

        store = PostgresPbxStore(TEST_DSN)
        patched = mock.patch.dict(sys.modules, {"psycopg": fake_psycopg})
        with patched, self.assertLogs("pbx_agent.pbx_db", level=logging.WARNING) as logs, self.assertRaises(PbxStoreError) as caught:
            store.upsert_extension_session(
                extension="101",
                auth_id="101_a1b2c3d4",
                auth_username="101-a1b2c3d4",
                password="session-password",
                auth_ids=["101_a1b2c3d4"],
                session_seconds=120,
                transport="transport-ws",
                context="from-extension",
                from_domain="acme.example.test",
            )

        self.assertEqual(str(caught.exception), "pbx database write failed")
        self.assertEqual(conn.transactions_rolled_back, 1)
        self.assertEqual(conn.transactions_committed, 0)
        self.assertTrue(conn.closed)
        self.assertIsNone(caught.exception.__cause__)
        self.assertTrue(caught.exception.__suppress_context__)
        self.assertNotIn(SECRET_PASSWORD, str(caught.exception))
        for record in logs.output:
            self.assertNotIn(SECRET_PASSWORD, record)
            self.assertNotIn("session-password", record)

    def test_missing_psycopg_raises_pbx_store_error(self) -> None:
        store = PostgresPbxStore(TEST_DSN)
        patched = mock.patch.dict(sys.modules, {"psycopg": None})
        with patched, self.assertLogs("pbx_agent.pbx_db", level=logging.WARNING) as logs, self.assertRaises(PbxStoreError) as caught:
            store.delete_extension(extension="101", auth_ids=[])
        self.assertEqual(str(caught.exception), "pbx database write failed")
        for record in logs.output:
            self.assertNotIn(SECRET_PASSWORD, record)

    def test_upsert_line_mode_a_credentials_writes_registration_routes_and_outbound_in_one_transaction(self) -> None:
        conn = FakeConnection()
        store = PostgresPbxStore(TEST_DSN, connect=lambda _dsn, **_kw: conn)
        store.upsert_line(
            line_id=7,
            kind="sip_trunk",
            mode="a",
            auth_method="credentials",
            provider_host="sip.provider.example",
            provider_port=5060,
            auth_username="acme-trunk",
            auth_password="trunk-password",
            outbound_format="9",
            caller_id="+966112345678",
            max_concurrent=20,
            active=True,
            is_default_outbound=True,
            sip_host="sip.acme.example",
            routes=[("+966112345678", "101"), ("+966112345679", "102")],
        )

        self.assertEqual(conn.transactions_started, 1)
        self.assertEqual(conn.transactions_committed, 1)
        self.assertEqual(
            conn.statements,
            [
                (UPSERT_AUTH_SQL, ("line_7_auth", "acme-trunk", "trunk-password")),
                (UPSERT_LINE_AOR_STATIC_SQL, ("line_7", "sip:sip.provider.example:5060")),
                (
                    UPSERT_LINE_ENDPOINT_SQL,
                    ("line_7", "line_7", None, "line_7_auth", "acme-trunk", "sip.provider.example", "ip", None, None),
                ),
                (UPSERT_IDENTIFY_SQL, ("line_7_id", "line_7", "sip.provider.example")),
                (
                    UPSERT_REGISTRATION_SQL,
                    (
                        "line_7_reg",
                        "line_7_auth",
                        "sip:sip.provider.example:5060",
                        "sip:acme-trunk@sip.provider.example:5060",
                        "+966112345678",
                        "line_7",
                    ),
                ),
                (DELETE_INBOUND_ROUTES_SQL, (7,)),
                (UPSERT_INBOUND_ROUTE_SQL, ("+966112345678", 7, "101")),
                (UPSERT_INBOUND_ROUTE_SQL, ("+966112345679", 7, "102")),
                (UPSERT_OUTBOUND_CONFIG_SQL, ("line_7", "+966112345678", "9", 20)),
            ],
        )

    def test_upsert_line_mode_a_credentials_without_password_keeps_existing_password(self) -> None:
        conn = FakeConnection()
        store = PostgresPbxStore(TEST_DSN, connect=lambda _dsn, **_kw: conn)
        store.upsert_line(
            line_id=7,
            kind="sip_trunk",
            mode="a",
            auth_method="credentials",
            provider_host="sip.provider.example",
            provider_port=5061,
            auth_username="renamed-user",
            auth_password=None,
            outbound_format=None,
            caller_id=None,
            max_concurrent=10,
            active=True,
            is_default_outbound=False,
            sip_host="sip.acme.example",
            routes=[],
        )

        self.assertIn((UPDATE_AUTH_USERNAME_SQL, ("renamed-user", "line_7_auth")), conn.statements)
        self.assertNotIn(UPSERT_AUTH_SQL, [sql for sql, _ in conn.statements])
        self.assertIn((DELETE_OUTBOUND_CONFIG_SQL, ("line_7",)), conn.statements)

    def test_upsert_line_mode_a_ip_writes_identify_and_removes_auth_and_registration(self) -> None:
        conn = FakeConnection()
        store = PostgresPbxStore(TEST_DSN, connect=lambda _dsn, **_kw: conn)
        store.upsert_line(
            line_id=3,
            kind="sip_trunk",
            mode="a",
            auth_method="ip",
            provider_host="203.0.113.5",
            provider_port=5060,
            auth_username=None,
            auth_password=None,
            outbound_format=None,
            caller_id="+966110000001",
            max_concurrent=15,
            active=True,
            is_default_outbound=True,
            sip_host="sip.acme.example",
            routes=[("+966110000001", "105")],
        )

        self.assertEqual(
            conn.statements,
            [
                (DELETE_REGISTRATION_SQL, ("line_3_reg",)),
                (DELETE_AUTH_SQL, ("line_3_auth",)),
                (UPSERT_LINE_AOR_STATIC_SQL, ("line_3", "sip:203.0.113.5:5060")),
                (
                    UPSERT_LINE_ENDPOINT_SQL,
                    ("line_3", "line_3", None, None, None, "203.0.113.5", "ip", None, None),
                ),
                (UPSERT_IDENTIFY_SQL, ("line_3_id", "line_3", "203.0.113.5")),
                (DELETE_INBOUND_ROUTES_SQL, (3,)),
                (UPSERT_INBOUND_ROUTE_SQL, ("+966110000001", 3, "105")),
                (UPSERT_OUTBOUND_CONFIG_SQL, ("line_3", "+966110000001", None, 15)),
            ],
        )

    def test_upsert_line_mode_a_without_provider_host_deletes_stale_aor_identify_and_registration(self) -> None:
        for auth_method in ("credentials", "ip"):
            with self.subTest(auth_method=auth_method):
                conn = FakeConnection()
                store = PostgresPbxStore(TEST_DSN, connect=lambda _dsn, _conn=conn, **_kw: _conn)
                store.upsert_line(
                    line_id=8,
                    kind="sip_trunk",
                    mode="a",
                    auth_method=auth_method,
                    provider_host=None,
                    provider_port=5060,
                    auth_username="acme-trunk" if auth_method == "credentials" else None,
                    auth_password=None,
                    outbound_format=None,
                    caller_id=None,
                    max_concurrent=10,
                    active=True,
                    is_default_outbound=False,
                    sip_host="sip.acme.example",
                    routes=[],
                )
                self.assertIn((DELETE_AOR_SQL, ("line_8",)), conn.statements)
                self.assertIn((DELETE_IDENTIFY_SQL, ("line_8_id",)), conn.statements)
                self.assertIn((DELETE_REGISTRATION_SQL, ("line_8_reg",)), conn.statements)
                self.assertNotIn(UPSERT_LINE_AOR_STATIC_SQL, [sql for sql, _ in conn.statements])
                self.assertNotIn(UPSERT_IDENTIFY_SQL, [sql for sql, _ in conn.statements])
                self.assertNotIn(UPSERT_REGISTRATION_SQL, [sql for sql, _ in conn.statements])
                endpoint_params = next(params for sql, params in conn.statements if sql == UPSERT_LINE_ENDPOINT_SQL)
                # identify_by must always be "ip" on mode-a trunks so unknown hosts cannot spoof From username.
                self.assertEqual(endpoint_params[6], "ip")

    def test_upsert_line_mode_b_writes_dynamic_aor_and_inbound_auth(self) -> None:
        conn = FakeConnection()
        store = PostgresPbxStore(TEST_DSN, connect=lambda _dsn, **_kw: conn)
        store.upsert_line(
            line_id=9,
            kind="analog_gateway",
            mode="b",
            auth_method="credentials",
            provider_host=None,
            provider_port=5060,
            auth_username="line_9",
            auth_password="generated-password",
            outbound_format=None,
            caller_id=None,
            max_concurrent=4,
            active=True,
            is_default_outbound=False,
            sip_host="sip.acme.example",
            routes=[],
        )

        self.assertEqual(
            conn.statements,
            [
                (DELETE_REGISTRATION_SQL, ("line_9_reg",)),
                (DELETE_IDENTIFY_SQL, ("line_9_id",)),
                (UPSERT_AUTH_SQL, ("line_9_auth", "line_9", "generated-password")),
                (UPSERT_LINE_AOR_DYNAMIC_SQL, ("line_9",)),
                (
                    UPSERT_LINE_ENDPOINT_SQL,
                    ("line_9", "line_9", "line_9_auth", None, None, "sip.acme.example", None, "rfc4733", "yes"),
                ),
                (DELETE_INBOUND_ROUTES_SQL, (9,)),
                (DELETE_OUTBOUND_CONFIG_SQL, ("line_9",)),
            ],
        )

    def test_upsert_line_inactive_and_delete_line_remove_all_rows_atomically(self) -> None:
        expected = [
            (DELETE_IDENTIFY_SQL, ("line_5_id",)),
            (DELETE_REGISTRATION_SQL, ("line_5_reg",)),
            (DELETE_ENDPOINT_SQL, ("line_5",)),
            (DELETE_AOR_SQL, ("line_5",)),
            (DELETE_AUTH_SQL, ("line_5_auth",)),
            (DELETE_INBOUND_ROUTES_SQL, (5,)),
            (DELETE_OUTBOUND_CONFIG_SQL, ("line_5",)),
        ]
        conn_inactive = FakeConnection()
        store_inactive = PostgresPbxStore(TEST_DSN, connect=lambda _dsn, **_kw: conn_inactive)
        store_inactive.upsert_line(
            line_id=5,
            kind="sip_trunk",
            mode="a",
            auth_method="credentials",
            provider_host="sip.provider.example",
            provider_port=5060,
            auth_username="u",
            auth_password="p",
            outbound_format=None,
            caller_id=None,
            max_concurrent=10,
            active=False,
            is_default_outbound=True,
            sip_host="sip.acme.example",
            routes=[("+966112345678", "101")],
        )
        self.assertEqual(conn_inactive.statements, expected)

        conn_del = FakeConnection()
        store_del = PostgresPbxStore(TEST_DSN, connect=lambda _dsn, **_kw: conn_del)
        store_del.delete_line(line_id=5)
        self.assertEqual(conn_del.transactions_committed, 1)
        self.assertEqual(conn_del.statements, expected)


if __name__ == "__main__":
    unittest.main()
