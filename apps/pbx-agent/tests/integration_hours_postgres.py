"""Explicit scratch-PostgreSQL checks: run with psycopg and PBX_TEST_ADMIN_DSN=dbname=postgres.

Creates and removes its own random database; never opens an Odoo database.
"""
from __future__ import annotations

import os
import unittest
import uuid
from dataclasses import replace
from pathlib import Path

import psycopg
from fakes import make_tenant, queue_row
from psycopg import sql

from pbx_agent.cell_db import LineRouteRow, PostgresCellStore
from pbx_agent.hours import BusinessHoursRequest

SCHEMA = Path(__file__).resolve().parents[3] / "deploy/telephony/postgres/01-schema.sql"


def policy(tenant: str = "acme", company_id: int = 1, revision: int = 1):
    return BusinessHoursRequest.model_validate({
        "database": f"liwan_{tenant}", "revision": revision, "timezone": "Asia/Riyadh", "weekly": [], "exceptions": [],
        "closed_destination": {"type": "hangup", "target": None},
    }).snapshot(tenant, company_id)


class HoursPostgresTest(unittest.TestCase):
    def setUp(self) -> None:
        admin_dsn = os.environ["PBX_TEST_ADMIN_DSN"]
        self.admin = psycopg.connect(admin_dsn, autocommit=True)
        self.addCleanup(self.admin.close)
        self.dbname = f"test_pbx_hours_{uuid.uuid4().hex[:12]}"
        self.admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(self.dbname)))
        self.addCleanup(lambda: self.admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(self.dbname))))
        dsn = psycopg.conninfo.make_conninfo(admin_dsn, dbname=self.dbname)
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
        # Remove only the hours additions inside this newly created disposable database to reproduce the queue-era schema.
        self.conn.execute("DROP TABLE fs_business_hours")
        self.conn.execute("ALTER TABLE fs_lines DROP COLUMN company_id")
        self.conn.execute("ALTER TABLE fs_extensions DROP COLUMN company_id")
        self.conn.execute("ALTER TABLE fs_queues DROP COLUMN company_id")
        self.conn.execute("ALTER TABLE fs_inbound_routes DROP COLUMN follow_business_hours")
        for _ in range(2):
            self.store.check_schema()
        line = self.store.get_line("acme", line_id=9)
        self.assertIsNone(line.company_id)
        self.assertFalse(line.routes[0].follow_business_hours)
        self.assertEqual(line.auth_password, "keep-secret")
        self.assertEqual(self.store.get_queue("acme", queue_id=4).members[0].extension, "1001")
        self.assertEqual(self.store.get_recording_config("acme").policy, "always")
        self.assertEqual(self.store.list_active_sessions("acme", extension="1001")[0].password, "keep-session")
        self.assertEqual(self.store.find_inbound_route("acme", "+966112223333"), (9, "extension", "1001"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM cell_tenants").fetchone(), (2,))

    def test_persisted_policy_revision_ownership_and_tenant_isolation(self) -> None:
        self.store.check_schema()
        self.seed_legacy()
        self.store.set_extension_active("acme", extension="1001", active=True, company_id=1)
        self.assertTrue(self.store.destination_belongs_to_company("acme", company_id=1, target_type="extension", target="1001"))
        self.assertFalse(self.store.destination_belongs_to_company("beta", company_id=1, target_type="extension", target="1001"))
        self.store.upsert_queue(replace(queue_row("acme"), company_id=1))
        self.assertTrue(self.store.destination_belongs_to_company("acme", company_id=1, target_type="queue", target="4"))
        self.store.upsert_business_hours(policy(revision=2))
        self.store.upsert_business_hours(policy(revision=1))
        self.store.upsert_business_hours(policy("beta", revision=3))
        self.assertEqual(self.store.get_business_hours("acme", company_id=1).revision, 2)
        self.assertEqual(self.store.get_business_hours("beta", company_id=1).revision, 3)
        self.assertIsNone(self.store.get_business_hours("acme", company_id=2))
        self.store.upsert_line("acme", line_id=9, kind="sip_trunk", mode="a", auth_method="ip", provider_host="192.0.2.5",
                               provider_port=5060, auth_username=None, auth_password=None, outbound_format=None, caller_id=None,
                               max_concurrent=2, active=True, is_default_outbound=False, company_id=1,
                               routes=[LineRouteRow("+966112223333", "extension", "1001", True)])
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
