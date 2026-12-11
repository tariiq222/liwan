"""Company business hours against a real PostgreSQL server: the queue-era upgrade, revisions and tenant isolation.

The test starts its own throwaway cluster (``initdb``/``pg_ctl`` in a temporary directory, a unix socket and nothing
else) and creates one disposable database per test; it never opens an Odoo database or any other server. It skips
when PostgreSQL's binaries or psycopg are missing, unless ``PBX_REQUIRE_POSTGRES`` is set (CI sets it), then it fails.
"""
from __future__ import annotations

import glob
import os
import random
import shutil
import subprocess
import tempfile
import unittest
import uuid
from dataclasses import replace
from pathlib import Path

from fakes import make_tenant, queue_row

from pbx_agent.cell_db import LineRouteRow, PostgresCellStore
from pbx_agent.hours import BusinessHoursRequest

try:
    import psycopg
    from psycopg import sql
except ImportError:
    psycopg = None

SCHEMA = Path(__file__).resolve().parents[3] / "deploy/telephony/postgres/01-schema.sql"
REQUIRE_POSTGRES = "PBX_REQUIRE_POSTGRES"
BINARY_DIRECTORIES = ("/usr/lib/postgresql/*/bin/", "/opt/homebrew/opt/postgresql@*/bin/", "/usr/local/opt/postgresql@*/bin/")


def postgres_binary(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for pattern in BINARY_DIRECTORIES:
        for directory in sorted(glob.glob(pattern), reverse=True):
            if os.access(directory + name, os.X_OK):
                return directory + name
    return None


class Cluster:
    """A throwaway server on a unix socket in a temporary directory."""

    def __init__(self, initdb: str, pg_ctl: str) -> None:
        # A short path: a unix socket path is limited to about 100 bytes, which the default temporary directory can exceed.
        self.root = Path(tempfile.mkdtemp(prefix="pbx-pg-", dir="/tmp"))
        self.pg_ctl = pg_ctl
        self.port = str(random.randint(20000, 60000))
        (self.root / "sock").mkdir()
        environment = {**os.environ, "LC_ALL": "C", "LANG": "C"}
        try:
            subprocess.run([initdb, "-D", str(self.root / "data"), "-U", "postgres", "--auth=trust", "-E", "UTF8", "--locale=C"],
                           check=True, capture_output=True, env=environment)
            options = f"-c listen_addresses='' -c unix_socket_directories='{self.root / 'sock'}' -p {self.port} -c fsync=off"
            subprocess.run([pg_ctl, "-D", str(self.root / "data"), "-o", options, "-w", "-l", str(self.root / "log"), "start"],
                           check=True, capture_output=True, env=environment)
        except BaseException:
            self.stop()
            raise

    def dsn(self, database: str) -> str:
        return f"host={self.root / 'sock'} port={self.port} user=postgres dbname={database}"

    def stop(self) -> None:
        subprocess.run([self.pg_ctl, "-D", str(self.root / "data"), "-m", "immediate", "-w", "stop"], capture_output=True, check=False)
        shutil.rmtree(self.root, ignore_errors=True)


def policy(tenant: str = "acme", company_id: int = 1, revision: int = 1):
    return BusinessHoursRequest.model_validate({
        "database": f"liwan_{tenant}", "revision": revision, "timezone": "Asia/Riyadh", "weekly": [], "exceptions": [],
        "closed_destination": {"type": "hangup", "target": None},
    }).snapshot(tenant, company_id)


def schema_shape(conn) -> dict[str, list]:
    """Columns, constraints (with their definitions) and indexes of every table, independent of creation order."""
    return {
        "columns": conn.execute("SELECT table_name, column_name, data_type, is_nullable, column_default FROM information_schema.columns "
                                "WHERE table_schema = 'public' ORDER BY 1, 2").fetchall(),
        "constraints": conn.execute("SELECT conrelid::regclass::text, contype, pg_get_constraintdef(oid) FROM pg_constraint "
                                    "WHERE connamespace = 'public'::regnamespace ORDER BY 1, 2, 3").fetchall(),
        "indexes": conn.execute("SELECT tablename, indexdef FROM pg_indexes WHERE schemaname = 'public' ORDER BY 1, 2").fetchall(),
    }


def check_constraint_counts(conn) -> dict[str, int]:
    return dict(conn.execute("SELECT conrelid::regclass::text, count(*) FROM pg_constraint "
                             "WHERE connamespace = 'public'::regnamespace AND contype = 'c' GROUP BY 1").fetchall())


class HoursPostgresTest(unittest.TestCase):
    cluster: Cluster

    @classmethod
    def setUpClass(cls) -> None:
        binaries = {name: postgres_binary(name) for name in ("initdb", "pg_ctl")}
        missing = [name for name, path in binaries.items() if path is None] + (["psycopg"] if psycopg is None else [])
        if missing:
            if os.environ.get(REQUIRE_POSTGRES):
                raise AssertionError(f"{REQUIRE_POSTGRES} is set but {', '.join(missing)} not available")
            raise unittest.SkipTest(f"{', '.join(missing)} not available")  # a local run without PostgreSQL; CI requires it
        cls.cluster = Cluster(binaries["initdb"], binaries["pg_ctl"])
        cls.addClassCleanup(cls.cluster.stop)

    def setUp(self) -> None:
        self.admin = psycopg.connect(self.cluster.dsn("postgres"), autocommit=True)
        self.addCleanup(self.admin.close)
        self.dbname = f"test_pbx_hours_{uuid.uuid4().hex[:12]}"
        self.admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(self.dbname)))
        self.addCleanup(lambda: self.admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(self.dbname))))
        dsn = self.cluster.dsn(self.dbname)
        self.dsn = dsn
        self.conn = psycopg.connect(dsn, autocommit=True)
        self.addCleanup(self.conn.close)
        self.conn.execute(SCHEMA.read_text())
        self.connection_enabled = True

        def connect(*args, **kwargs):
            if not self.connection_enabled:
                raise OSError("simulated cell-db outage")
            return psycopg.connect(*args, **kwargs)

        self.store = PostgresCellStore(dsn, connect=connect)
        self.addCleanup(self.store.close)

    def seed_legacy(self) -> None:
        self.store.sync_tenants([make_tenant("acme"), make_tenant("beta")])
        self.conn.execute("INSERT INTO fs_lines (tenant_id,line_id,kind,mode,auth_method,auth_password) "
                          "VALUES ('acme',9,'sip_trunk','a','ip','keep-secret')")
        self.conn.execute("INSERT INTO fs_inbound_routes (tenant_id,did,line_id,target_type,target_ref) "
                          "VALUES ('acme','+966112223333',9,'extension','1001')")
        self.store.upsert_queue(queue_row("acme"))
        self.store.upsert_recording_config("acme", policy="always", announce=True)
        self.conn.execute("INSERT INTO fs_extensions (tenant_id,extension) VALUES ('acme','1001')")
        self.conn.execute("INSERT INTO fs_extension_sessions VALUES ('1001_auth','acme','1001','1001-auth','keep-session',9999999999)")

    def test_fresh_schema_defaults_and_upgraded_queue_schema_preserve_data(self) -> None:
        self.seed_legacy()
        self.assertEqual(self.conn.execute("SELECT follow_business_hours FROM fs_inbound_routes").fetchone(), (False,))
        fresh = schema_shape(self.conn)
        fresh_checks = check_constraint_counts(self.conn)
        # Remove only the hours additions inside this newly created disposable database to reproduce the queue-era schema.
        self.conn.execute("DROP TABLE fs_business_hours")
        self.conn.execute("ALTER TABLE fs_lines DROP COLUMN company_id")
        self.conn.execute("ALTER TABLE fs_lines DROP COLUMN gateway_reload_pending")
        self.conn.execute("ALTER TABLE fs_lines DROP COLUMN gateway_token")
        self.conn.execute("ALTER TABLE fs_extensions DROP COLUMN company_id")
        self.conn.execute("ALTER TABLE fs_queues DROP COLUMN company_id")
        self.conn.execute("ALTER TABLE fs_inbound_routes DROP COLUMN follow_business_hours")
        self.assertNotEqual(schema_shape(self.conn), fresh)
        for _ in range(3):
            self.store.check_schema()
        self.assertEqual(schema_shape(self.conn), fresh)
        self.assertEqual(check_constraint_counts(self.conn), fresh_checks)
        line = self.store.get_line("acme", line_id=9)
        self.assertIsNone(line.company_id)
        self.assertFalse(line.routes[0].follow_business_hours)
        self.assertEqual(line.auth_password, "keep-secret")
        self.assertEqual(self.conn.execute("SELECT gateway_reload_pending FROM fs_lines").fetchone(), (False,))
        self.assertEqual(self.store.get_queue("acme", queue_id=4).members[0].extension, "1001")
        self.assertEqual(self.store.get_recording_config("acme").policy, "always")
        self.assertEqual(self.store.list_active_sessions("acme", extension="1001")[0].password, "keep-session")
        self.assertEqual(self.store.find_inbound_route("acme", "+966112223333"), (9, "extension", "1001"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM cell_tenants").fetchone(), (2,))

    def test_repeated_startup_upgrades_do_not_accumulate_constraints(self) -> None:
        fresh = schema_shape(self.conn)
        fresh_checks = check_constraint_counts(self.conn)
        for _ in range(3):
            self.store.check_schema()
        self.assertEqual(check_constraint_counts(self.conn), fresh_checks)
        self.assertEqual(schema_shape(self.conn), fresh)

    def test_persisted_policy_revision_ownership_and_tenant_isolation(self) -> None:
        self.store.check_schema()
        self.seed_legacy()
        self.store.set_extension_active("acme", extension="1001", active=True, company_id=1)
        self.assertTrue(self.store.destination_belongs_to_company("acme", company_id=1, target_type="extension", target="1001"))
        self.assertFalse(self.store.destination_belongs_to_company("beta", company_id=1, target_type="extension", target="1001"))
        self.store.upsert_queue(replace(queue_row("acme"), company_id=1))
        self.assertTrue(self.store.destination_belongs_to_company("acme", company_id=1, target_type="queue", target="4"))
        self.assertEqual(self.store.upsert_business_hours(policy(revision=2)), (True, 2))
        self.assertEqual(self.store.upsert_business_hours(policy(revision=2)), (False, 2))
        self.assertEqual(self.store.upsert_business_hours(policy(revision=1)), (False, 2))
        self.assertEqual(self.store.upsert_business_hours(policy("beta", revision=3)), (True, 3))
        microseconds = 1_786_000_000_123_456  # revisions are microseconds since the epoch, far beyond 32 bits
        self.assertEqual(self.store.upsert_business_hours(policy(company_id=3, revision=microseconds)), (True, microseconds))
        self.assertEqual(self.store.upsert_business_hours(policy(company_id=3, revision=microseconds)), (False, microseconds))
        self.assertEqual(self.store.get_business_hours("acme", company_id=3).revision, microseconds)
        self.assertEqual(self.store.get_business_hours("acme", company_id=1).revision, 2)
        self.assertEqual(self.store.get_business_hours("beta", company_id=1).revision, 3)
        self.assertIsNone(self.store.get_business_hours("acme", company_id=2))
        trunk = {"kind": "sip_trunk", "mode": "a", "auth_method": "ip", "provider_host": "192.0.2.5", "provider_port": 5060,
                 "auth_username": None, "auth_password": None, "outbound_format": None, "caller_id": None, "max_concurrent": 2,
                 "active": True, "is_default_outbound": False, "company_id": 1,
                 "routes": [LineRouteRow("+966112223333", "extension", "1001", True)]}
        # The legacy line had no provider host; a stored password is kept when none is sent.
        self.store.clear_gateway_reload("acme", line_id=9, token=self.store.upsert_line("acme", line_id=9, **trunk))
        self.assertIsNone(self.store.upsert_line("acme", line_id=9, **trunk))
        moved = self.store.upsert_line("acme", line_id=9, **{**trunk, "provider_host": "192.0.2.6"})
        self.store.clear_gateway_reload("acme", line_id=9, token=moved)
        self.assertIsNotNone(self.store.upsert_line("acme", line_id=9, **trunk))
        line = self.store.get_line("acme", line_id=9)
        self.assertEqual(line.company_id, 1)
        self.assertTrue(line.routes[0].follow_business_hours)
        self.assertEqual(line.auth_password, "keep-secret")
        self.store.list_active_gateways()
        self.store.close()
        self.connection_enabled = False
        with self.assertLogs("pbx_agent.cell_db", level="WARNING"):
            cached = self.store.get_line("acme", line_id=9)
        self.assertTrue(any(route.follow_business_hours for route in cached.routes))
        self.connection_enabled = True
        self.store.upsert_business_hours(policy(revision=4).model_copy(update={"closed_destination": None}))
        self.store.upsert_business_hours(policy(revision=2))
        restarted = PostgresCellStore(self.dsn)
        self.addCleanup(restarted.close)
        self.assertIsNone(restarted.get_business_hours("acme", company_id=1).closed_destination)
        self.assertEqual(restarted.get_business_hours("acme", company_id=1).revision, 4)
        self.conn.execute("UPDATE fs_business_hours SET policy = '{}'::jsonb WHERE tenant_id='acme'")
        with self.assertLogs("pbx_agent.cell_db", level="WARNING"):
            self.assertIsNone(self.store.get_business_hours("acme", company_id=1))
        self.store.purge_tenant("acme")
        self.assertIsNone(self.store.get_business_hours("acme", company_id=1))
        self.assertEqual(self.store.get_business_hours("beta", company_id=1).revision, 3)

    def reload_flags(self) -> dict[tuple[str, int], bool]:
        return {(tenant, line): flag for tenant, line, flag in
                self.conn.execute("SELECT tenant_id, line_id, gateway_reload_pending FROM fs_lines").fetchall()}

    def test_the_gateway_reload_flag_is_set_with_the_write_and_cleared_only_on_request(self) -> None:
        self.store.sync_tenants([make_tenant("acme"), make_tenant("beta")])
        trunk = {"kind": "sip_trunk", "mode": "a", "auth_method": "credentials", "provider_host": "sip.provider.sa", "provider_port": 5060,
                 "auth_username": "acct", "auth_password": "pw", "outbound_format": None, "caller_id": None, "max_concurrent": 2,
                 "active": True, "is_default_outbound": False, "routes": []}
        acme = self.store.upsert_line("acme", line_id=1, **trunk)
        self.assertIsNotNone(acme)
        self.assertIsNotNone(self.store.upsert_line("beta", line_id=1, **trunk))
        self.assertEqual(self.reload_flags(), {("acme", 1): True, ("beta", 1): True})
        # An identical write keeps the reload owed until it is cleared, for this tenant's line only.
        again = self.store.upsert_line("acme", line_id=1, **trunk)
        self.assertNotIn(again, (None, acme))  # every write replaces the token
        self.store.clear_gateway_reload("acme", line_id=1, token=again)
        self.assertEqual(self.reload_flags(), {("acme", 1): False, ("beta", 1): True})
        self.assertIsNone(self.store.upsert_line("acme", line_id=1, **{**trunk, "caller_id": "+966112223333"}))
        # A new password sets it again, and so does a gateway that stops being rendered.
        changed = self.store.upsert_line("acme", line_id=1, **{**trunk, "auth_password": "other"})
        self.assertIsNotNone(changed)
        self.store.clear_gateway_reload("acme", line_id=1, token=changed)
        stopped = self.store.upsert_line("acme", line_id=1, **{**trunk, "active": False})
        self.assertIsNotNone(stopped)
        self.store.clear_gateway_reload("acme", line_id=1, token=stopped)
        self.assertIsNone(self.store.upsert_line("acme", line_id=1, **{**trunk, "active": False}))
        # A line that never rendered a gateway is not pending.
        self.assertIsNone(self.store.upsert_line("acme", line_id=2, **{**trunk, "mode": "b"}))
        self.assertFalse(self.reload_flags()[("acme", 2)])

    def test_a_reload_of_an_older_write_cannot_clear_a_newer_write_even_when_the_row_returns_to_its_values(self) -> None:
        self.store.sync_tenants([make_tenant("acme")])
        trunk = {"kind": "sip_trunk", "mode": "a", "auth_method": "credentials", "provider_host": "h1.provider.sa", "provider_port": 5060,
                 "auth_username": "acct", "auth_password": "pw", "outbound_format": None, "caller_id": None, "max_concurrent": 2,
                 "active": True, "is_default_outbound": False, "routes": []}
        reloading = self.store.upsert_line("acme", line_id=1, **trunk)  # request A: h1, its reload is running
        self.store.upsert_line("acme", line_id=1, **{**trunk, "provider_host": "h3.provider.sa"})  # request B
        self.store.clear_gateway_reload("acme", line_id=1, token=reloading)  # A finishes first
        self.assertEqual(self.reload_flags(), {("acme", 1): True})
        returned = self.store.upsert_line("acme", line_id=1, **trunk)  # request C puts the row back to A's values
        self.store.clear_gateway_reload("acme", line_id=1, token=reloading)
        self.assertEqual(self.reload_flags(), {("acme", 1): True})
        self.store.clear_gateway_reload("acme", line_id=1, token=returned)
        self.assertEqual(self.reload_flags(), {("acme", 1): False})
        # A line deleted and written again is a new write: the old token does not match it.
        self.store.delete_line("acme", line_id=1)
        self.store.upsert_line("acme", line_id=1, **trunk)
        self.store.clear_gateway_reload("acme", line_id=1, token=returned)
        self.assertEqual(self.reload_flags(), {("acme", 1): True})
