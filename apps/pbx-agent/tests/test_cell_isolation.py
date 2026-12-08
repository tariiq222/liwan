"""MANDATORY cross-company isolation gate inside a shared multi-tenant FreeSWITCH cell (design D2 2026-12-08, Section 14).

Proves all 7 mandatory cross-company isolation guarantees when Tenant A (``acme``) and Tenant B (``beta``)
coexist inside the exact same FreeSWITCH cell agent:

1. Outbound trunk isolation (Tenant A can never dial through Tenant B's gateway).
2. SIP directory, domain, and internal dialing isolation (same extension ``1001`` in both tenants never crosses).
3. Recording token, streaming, stop, and deletion isolation (A cannot play, mint, stop, or delete B's recordings).
4. Reverse-direction HMAC & database isolation (A's derived reverse key never authorizes B's routes or body).
5. Live ESL event, CDR reconciliation, and Odoo delivery isolation (events sign & deliver strictly per tenant;
   unknown or conflicting domains are dropped; live-leg retention locks are tenant-scoped).
6. Noisy-neighbor limits & per-tenant recording disk quota isolation (exhausting A's limits/quota never impacts B).
7. Transient ``cell-db`` cache resilience & single-company (``non_saas``/government) parity on the exact same code path.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

from fakes import FakeCellStore, FakeEsl, Recorder, make_settings, make_tenant
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.app import create_app  # noqa: E402
from pbx_agent.cell_db import PostgresCellStore  # noqa: E402
from pbx_agent.delivery import Delivery  # noqa: E402
from pbx_agent.esl import EslClient  # noqa: E402
from pbx_agent.ingest import EslIngest  # noqa: E402
from pbx_agent.queue import EventQueue  # noqa: E402
from pbx_agent.reconcile import Reconciler  # noqa: E402
from pbx_agent.settings import Settings  # noqa: E402
from pbx_agent.signing import (  # noqa: E402
    EVENT_SIGNATURE_HEADER,
    event_signature,
    recording_token,
    reverse_headers,
)
from pbx_agent.xml_curl import render_xml_curl  # noqa: E402

EVENTS_KEY_A = bytes.fromhex("11" * 32)
REVERSE_KEY_A = bytes.fromhex("22" * 32)
EVENTS_KEY_B = bytes.fromhex("33" * 32)
REVERSE_KEY_B = bytes.fromhex("44" * 32)
NOW = 1700000000


def signed_request(
    client: TestClient,
    method: str,
    path: str,
    *,
    key: bytes,
    database: str,
    payload: dict | None = None,
    timestamp: int = NOW,
):
    raw_body = b"" if payload is None else json.dumps(payload, separators=(",", ":")).encode("utf-8")
    headers = reverse_headers(key, method=method, path=path, body=raw_body, database=database, timestamp=timestamp)
    if payload is not None:
        headers["Content-Type"] = "application/json"
    return client.request(method, path, content=raw_body, headers=headers)


class MultiTenantCellIsolationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch("pbx_agent.app.EslListener.run_forever", side_effect=lambda stop: stop.wait())
        patcher.start()
        self.addCleanup(patcher.stop)

        self.root = Path(self.tmp.name)
        self.now = float(NOW)
        self.tenant_a = make_tenant(
            "acme",
            events_key=EVENTS_KEY_A,
            reverse_key=REVERSE_KEY_A,
            static_address="198.51.100.11",
            max_concurrent_calls=5,
            max_outbound_per_minute=10,
            max_recording_bytes=128,
            international_calls=False,
        )
        self.tenant_b = make_tenant(
            "beta",
            events_key=EVENTS_KEY_B,
            reverse_key=REVERSE_KEY_B,
            static_address="198.51.100.22",
            max_concurrent_calls=50,
            max_outbound_per_minute=100,
            max_recording_bytes=1024 * 1024,
            international_calls=True,
        )
        self.cdr_dir = self.root / "cdr"
        self.cdr_dir.mkdir()
        self.settings = make_settings(self.root, tenants=[self.tenant_a, self.tenant_b], cdr_dir=self.cdr_dir)
        (self.settings.recordings_dir / "acme").mkdir(parents=True, exist_ok=True)
        (self.settings.recordings_dir / "beta").mkdir(parents=True, exist_ok=True)

        self.esl = FakeEsl()
        self.store = FakeCellStore(clock=lambda: self.now)
        self.queue = EventQueue(self.settings.queue_path)
        self.addCleanup(self.queue.close)
        self.ingest = EslIngest(
            self.queue,
            tenants=self.settings.tenants,
            recordings_dir=self.settings.recordings_dir,
            clock=lambda: self.now,
        )
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        app = create_app(
            self.settings,
            EslClient(self.esl),
            cell_store=self.store,
            ingest=self.ingest,
            clock=lambda: self.now,
        )
        self.client = stack.enter_context(TestClient(app))

    # Guarantee 1: Outbound trunk isolation
    def test_1_tenant_a_cannot_dial_through_tenant_b_gateway(self) -> None:
        # Only Tenant B has an active default outbound line
        self.store.upsert_line(
            "beta",
            line_id=10,
            kind="sip_trunk",
            mode="a",
            auth_method="credentials",
            provider_host="sip.beta-provider.sa",
            provider_port=5060,
            auth_username="beta_trunk",
            auth_password="beta_password",
            outbound_format=None,
            caller_id="+966119999999",
            max_concurrent=20,
            active=True,
            is_default_outbound=True,
            routes=[("+966119999999", "1001")],
        )
        # Tenant A tries to dial a valid Saudi number: MUST be rejected, NEVER routed via t_beta_line_10!
        xml_a = render_xml_curl(
            {
                "section": "dialplan",
                "Caller-Context": "tenant_acme",
                "variable_domain_name": "acme.example.test",
                "Caller-Destination-Number": "+966501234567",
                "Caller-Caller-ID-Number": "1001",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertNotIn("t_beta_line_10", xml_a)
        self.assertNotIn("bridge", xml_a)
        self.assertIn("NORMAL_TEMPORARY_FAILURE", xml_a)

        # Even if Tenant A spoofs Caller-Context=tenant_beta while its channel domain is acme.example.test:
        spoofed = render_xml_curl(
            {
                "section": "dialplan",
                "Caller-Context": "tenant_beta",
                "variable_domain_name": "acme.example.test",
                "Caller-Destination-Number": "+966501234567",
                "Caller-Caller-ID-Number": "1001",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertIn('status="not found"', spoofed)
        self.assertNotIn("t_beta_line_10", spoofed)

        # Tenant B's own outbound call succeeds through its own gateway
        xml_b = render_xml_curl(
            {
                "section": "dialplan",
                "Caller-Context": "tenant_beta",
                "variable_domain_name": "beta.example.test",
                "Caller-Destination-Number": "+966501234567",
                "Caller-Caller-ID-Number": "1001",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertIn("sofia/gateway/t_beta_line_10/+966501234567", xml_b)

    # Guarantee 2: SIP directory & domain isolation
    def test_2_directory_auth_and_internal_extensions_never_cross_domains(self) -> None:
        reg_a = signed_request(
            self.client, "POST", "/registration", key=REVERSE_KEY_A, database="liwan_acme", payload={"extension": "1001", "database": "liwan_acme"}
        ).json()
        reg_b = signed_request(
            self.client, "POST", "/registration", key=REVERSE_KEY_B, database="liwan_beta", payload={"extension": "1001", "database": "liwan_beta"}
        ).json()

        # Tenant A's auth_username MUST be rejected in Tenant B's domain!
        cross_a_in_b = self.client.post(
            "/fs/xml-curl",
            content=f"section=directory&domain=beta.example.test&user={reg_a['auth_username']}&action=sip_auth".encode(),
            headers={"X-Liwan-FS-Secret": self.settings.xml_curl_secret},
        )
        self.assertEqual(cross_a_in_b.status_code, 200)
        self.assertIn('status="not found"', cross_a_in_b.text)
        self.assertNotIn(reg_a["password"], cross_a_in_b.text)

        # Tenant B's auth_username MUST be rejected in Tenant A's domain!
        cross_b_in_a = self.client.post(
            "/fs/xml-curl",
            content=f"section=directory&domain=acme.example.test&user={reg_b['auth_username']}&action=sip_auth".encode(),
            headers={"X-Liwan-FS-Secret": self.settings.xml_curl_secret},
        )
        self.assertIn('status="not found"', cross_b_in_a.text)
        self.assertNotIn(reg_b["password"], cross_b_in_a.text)

        # Intra-tenant hijack prevention: 1001-<slot> attempting REGISTER with sip_to_user=1002 MUST be rejected!
        hijack_reg = self.client.post(
            "/fs/xml-curl",
            content=(
                f"section=directory&domain=acme.example.test&user={reg_a['auth_username']}"
                "&action=sip_auth&sip_auth_method=REGISTER&sip_to_user=1002"
            ).encode(),
            headers={"X-Liwan-FS-Secret": self.settings.xml_curl_secret},
        )
        self.assertEqual(hijack_reg.status_code, 200)
        self.assertIn('status="not found"', hijack_reg.text)
        self.assertNotIn(reg_a["password"], hijack_reg.text)

        # Intra-tenant INVITE from 1001-<slot> with spoofed sip_from_user=1002 MUST be rejected!
        hijack_inv = self.client.post(
            "/fs/xml-curl",
            content=(
                f"section=directory&domain=acme.example.test&user={reg_a['auth_username']}"
                "&action=sip_auth&sip_auth_method=INVITE&sip_from_user=1002&sip_to_user=1003"
            ).encode(),
            headers={"X-Liwan-FS-Secret": self.settings.xml_curl_secret},
        )
        self.assertIn('status="not found"', hijack_inv.text)

        # Legitimate JsSIP REGISTER (sip_to_user=1001) and INVITE (sip_from_user=1001, sip_to_user=1002) SUCCEED
        valid_reg = self.client.post(
            "/fs/xml-curl",
            content=(
                f"section=directory&domain=acme.example.test&user={reg_a['auth_username']}"
                "&action=sip_auth&sip_auth_method=REGISTER&sip_to_user=1001"
            ).encode(),
            headers={"X-Liwan-FS-Secret": self.settings.xml_curl_secret},
        )
        self.assertIn(reg_a["password"], valid_reg.text)
        valid_inv = self.client.post(
            "/fs/xml-curl",
            content=(
                f"section=directory&domain=acme.example.test&user={reg_a['auth_username']}"
                "&action=sip_auth&sip_auth_method=INVITE&sip_from_user=1001&sip_to_user=1002"
            ).encode(),
            headers={"X-Liwan-FS-Secret": self.settings.xml_curl_secret},
        )
        self.assertIn(reg_a["password"], valid_inv.text)

        # Tenant A dialing internal ext 1001 bridges ONLY to user/1001@acme.example.test
        dial_a = render_xml_curl(
            {
                "section": "dialplan",
                "Caller-Context": "tenant_acme",
                "variable_domain_name": "acme.example.test",
                "Caller-Destination-Number": "1001",
                "Caller-Caller-ID-Number": "1002",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertIn("user/1001@acme.example.test", dial_a)
        self.assertNotIn("beta.example.test", dial_a)

        # Tenant B has ext 2002; Tenant A dialing 2002 MUST NOT reach Tenant B's 2002!
        self.store.set_extension_active("beta", extension="2002", active=True)
        dial_a_2002 = render_xml_curl(
            {
                "section": "dialplan",
                "Caller-Context": "tenant_acme",
                "variable_domain_name": "acme.example.test",
                "Caller-Destination-Number": "2002",
                "Caller-Caller-ID-Number": "1001",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertNotIn("beta.example.test", dial_a_2002)
        self.assertIn("CALL_REJECTED", dial_a_2002)

    # Guarantee 3: Recording token, streaming, stop, and deletion isolation
    def test_3_recordings_cannot_be_linked_streamed_stopped_or_deleted_across_tenants(self) -> None:
        (self.settings.recordings_dir / "acme" / "call-a.wav").write_bytes(b"SECRET-AUDIO-ACME")
        (self.settings.recordings_dir / "beta" / "call-b.wav").write_bytes(b"SECRET-AUDIO-BETA")

        # Tenant A cannot mint a link for Tenant B's call id
        link_b_from_a = signed_request(
            self.client,
            "POST",
            "/recordings/link",
            key=REVERSE_KEY_A,
            database="liwan_acme",
            payload={"database": "liwan_acme", "linkedid": "call-b", "expires_at": NOW + 60},
        )
        self.assertEqual(link_b_from_a.status_code, 404)

        # Valid token for Tenant B works on beta host, FAILS on acme host
        link_b = signed_request(
            self.client,
            "POST",
            "/recordings/link",
            key=REVERSE_KEY_B,
            database="liwan_beta",
            payload={"database": "liwan_beta", "linkedid": "call-b", "expires_at": NOW + 60},
        )
        token_b = link_b.json()["url"].rsplit("/", 1)[1]
        self.assertEqual(self.client.get(f"/pbx/recordings/{token_b}", headers={"Host": "beta.example.test"}).content, b"SECRET-AUDIO-BETA")
        self.assertEqual(self.client.get(f"/pbx/recordings/{token_b}", headers={"Host": "acme.example.test"}).status_code, 404)

        # Forged token signed with A's key claiming tenant="beta" or call="call-b" fails on both hosts
        forged_b = recording_token(REVERSE_KEY_A, tenant_id="beta", call_id="call-b", host="beta.example.test", expires_at=NOW + 60)
        self.assertEqual(self.client.get(f"/pbx/recordings/{forged_b}", headers={"Host": "beta.example.test"}).status_code, 404)
        self.assertEqual(self.client.get(f"/pbx/recordings/{forged_b}", headers={"Host": "acme.example.test"}).status_code, 404)

        # Tenant A calling POST /recordings/delete with B's linkedid leaves B's file intact!
        del_from_a = signed_request(
            self.client,
            "POST",
            "/recordings/delete",
            key=REVERSE_KEY_A,
            database="liwan_acme",
            payload={"database": "liwan_acme", "linkedids": ["call-b"]},
        )
        self.assertEqual(del_from_a.status_code, 200)
        self.assertEqual(del_from_a.json(), {"deleted": [], "missing": ["call-b"]})
        self.assertTrue((self.settings.recordings_dir / "beta" / "call-b.wav").exists())

        # Realistic FreeSWITCH show channels as json inbound rows (context=public, accountcode=<tenant_id>, no domain col)
        self.esl.answers["show channels as json"] = json.dumps(
            {
                "row_count": 2,
                "rows": [
                    {"uuid": "ch-a", "call_uuid": "call-a", "context": "public", "accountcode": "acme"},
                    {"uuid": "ch-b", "call_uuid": "call-b", "context": "public", "accountcode": "beta"},
                ],
            }
        )
        stop_a = signed_request(
            self.client,
            "POST",
            "/recordings/stop",
            key=REVERSE_KEY_A,
            database="liwan_acme",
            payload={"database": "liwan_acme"},
        )
        self.assertEqual(stop_a.status_code, 200)
        self.assertEqual(stop_a.json(), {"stopped": ["call-a"]})
        self.assertIn("uuid_record ch-a stop all", self.esl.commands)
        self.assertNotIn("uuid_record ch-b stop all", self.esl.commands)
        self.assertFalse((self.settings.recordings_dir / "acme" / "call-a.wav").exists())
        self.assertTrue((self.settings.recordings_dir / "beta" / "call-b.wav").exists())

    # Guarantee 4: Reverse-direction HMAC & database isolation
    def test_4_tenant_a_reverse_key_never_authorizes_tenant_b_routes(self) -> None:
        # A's key with B's header database -> 401
        r1 = signed_request(
            self.client,
            "PUT",
            "/recording/config",
            key=REVERSE_KEY_A,
            database="liwan_beta",
            payload={"database": "liwan_beta", "policy": "always", "announce": True},
        )
        self.assertEqual(r1.status_code, 401)
        self.assertIsNone(self.store.get_recording_config("beta"))

        # A's key + A's header database, but B's database in JSON body -> 403
        r2 = signed_request(
            self.client,
            "PUT",
            "/recording/config",
            key=REVERSE_KEY_A,
            database="liwan_acme",
            payload={"database": "liwan_beta", "policy": "always", "announce": True},
        )
        self.assertEqual(r2.status_code, 403)
        self.assertIsNone(self.store.get_recording_config("beta"))
        self.assertIsNone(self.store.get_recording_config("acme"))

        # Unknown database -> 403
        r3 = signed_request(self.client, "GET", "/lines/info", key=REVERSE_KEY_A, database="liwan_ghost")
        self.assertEqual(r3.status_code, 403)

    # Guarantee 5: Live ESL event, CDR reconciliation, and Odoo delivery isolation
    def test_5_events_and_cdrs_deliver_strictly_to_owning_tenant_with_owning_key(self) -> None:
        self.ingest.handle(
            {
                "Event-Name": "CHANNEL_CREATE",
                "Unique-ID": "u-a",
                "Channel-Call-UUID": "shared-id",
                "variable_domain_name": "acme.example.test",
                "Caller-Context": "tenant_acme",
            },
            now=self.now,
        )
        self.ingest.handle(
            {
                "Event-Name": "CHANNEL_CREATE",
                "Unique-ID": "u-b",
                "Channel-Call-UUID": "shared-id",
                "variable_domain_name": "beta.example.test",
                "Caller-Context": "tenant_beta",
            },
            now=self.now,
        )
        # Spoofed cross-tenant event (acme domain + beta context) MUST be dropped!
        self.ingest.handle(
            {
                "Event-Name": "CHANNEL_CREATE",
                "Unique-ID": "u-bad",
                "Channel-Call-UUID": "bad-id",
                "variable_domain_name": "acme.example.test",
                "Caller-Context": "tenant_beta",
            },
            now=self.now,
        )

        # Unauthenticated SIP scanner INVITE in public with variable_sip_req_host=acme.example.test MUST be dropped!
        self.ingest.handle(
            {
                "Event-Name": "CHANNEL_CREATE",
                "Unique-ID": "u-scanner",
                "Channel-Call-UUID": "scanner-id",
                "Caller-Context": "public",
                "variable_sip_req_host": "acme.example.test",
                "variable_sip_from_host": "acme.example.test",
            },
            now=self.now,
        )

        # Live-leg retention lock is tenant-scoped even with identical linkedid
        self.ingest.handle(
            {
                "Event-Name": "CHANNEL_HANGUP_COMPLETE",
                "Unique-ID": "u-a",
                "Channel-Call-UUID": "shared-id",
                "variable_domain_name": "acme.example.test",
                "Caller-Context": "tenant_acme",
            },
            now=self.now + 5,
        )
        self.assertFalse(self.ingest.live_call("acme", "shared-id"))
        self.assertTrue(self.ingest.live_call("beta", "shared-id"))

        # Mismatched CDR placed under acme/ claiming beta domain is dropped by Reconciler
        bad_cdr = self.cdr_dir / "acme" / "spoof.json"
        bad_cdr.parent.mkdir(parents=True, exist_ok=True)
        bad_cdr.write_text(
            json.dumps({"variables": {"uuid": "cdr-bad", "domain_name": "beta.example.test", "end_epoch": str(NOW - 200)}}),
            encoding="utf-8",
        )
        os.utime(bad_cdr, (NOW - 200, NOW - 200))
        reconciler = Reconciler(
            self.queue,
            tenants=self.settings.tenants,
            cdr_dir=self.cdr_dir,
            recordings_dir=self.settings.recordings_dir,
            clock=lambda: self.now,
        )
        self.assertEqual(reconciler.run_once(), 0)

        # Delivery posts every event ONLY to its owning tenant's URL signed with its owning events_key
        recorder = Recorder([200, 200, 200])
        delivery = Delivery(self.queue, tenants=self.settings.tenants, post=recorder, clock=lambda: self.now + 10)
        self.assertEqual(delivery.run_once(), 3)
        for sent in recorder.calls:
            body_json = json.loads(sent["body"])
            if body_json["database"] == "liwan_acme":
                self.assertEqual(sent["url"], self.tenant_a.odoo_events_url)
                self.assertEqual(sent["headers"][EVENT_SIGNATURE_HEADER], event_signature(EVENTS_KEY_A, int(self.now + 10), sent["body"]))
            else:
                self.assertEqual(body_json["database"], "liwan_beta")
                self.assertEqual(sent["url"], self.tenant_b.odoo_events_url)
                self.assertEqual(sent["headers"][EVENT_SIGNATURE_HEADER], event_signature(EVENTS_KEY_B, int(self.now + 10), sent["body"]))

    # Guarantee 6: Noisy-neighbor limits & per-tenant recording disk quota isolation
    def test_6_noisy_neighbor_limits_and_disk_quota_isolate_tenant_a_from_tenant_b(self) -> None:
        for tid, lid in (("acme", 1), ("beta", 2)):
            self.store.upsert_line(
                tid,
                line_id=lid,
                kind="sip_trunk",
                mode="a",
                auth_method="credentials",
                provider_host=f"sip.{tid}.sa",
                provider_port=5060,
                auth_username=tid,
                auth_password="pw",
                outbound_format=None,
                caller_id=None,
                max_concurrent=100,
                active=True,
                is_default_outbound=True,
                routes=[],
            )
            self.store.upsert_recording_config(tid, policy="always", announce=False)

        # Fill Tenant A past its 128-byte recording quota
        (self.settings.recordings_dir / "acme" / "full.wav").write_bytes(b"x" * 200)

        xml_a = render_xml_curl(
            {
                "section": "dialplan",
                "Caller-Context": "tenant_acme",
                "variable_domain_name": "acme.example.test",
                "Caller-Destination-Number": "+966501234567",
                "Caller-Caller-ID-Number": "1001",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        xml_b = render_xml_curl(
            {
                "section": "dialplan",
                "Caller-Context": "tenant_beta",
                "variable_domain_name": "beta.example.test",
                "Caller-Destination-Number": "+966501234567",
                "Caller-Caller-ID-Number": "1001",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )

        # Tenant A is capped at its own limits (5 calls, 10/60 rate) AND recording is suppressed by A's quota
        actions_a = [(a.attrib["application"], a.attrib.get("data", "")) for a in ET.fromstring(xml_a).findall(".//action")]
        self.assertIn(("limit", "hash liwan_co_calls acme 5 !USER_BUSY"), actions_a)
        self.assertIn(("limit", "hash liwan_co_rate acme 10/60 !USER_BUSY"), actions_a)
        self.assertFalse(any(app == "record_session" for app, _ in actions_a))

        # Tenant B retains its own limits (50 calls, 100/60 rate) AND keeps recording normally!
        actions_b = [(a.attrib["application"], a.attrib.get("data", "")) for a in ET.fromstring(xml_b).findall(".//action")]
        self.assertIn(("limit", "hash liwan_co_calls beta 50 !USER_BUSY"), actions_b)
        self.assertIn(("limit", "hash liwan_co_rate beta 100/60 !USER_BUSY"), actions_b)
        self.assertTrue(any(app == "record_session" and "/beta/${uuid}.wav" in data for app, data in actions_b))

    # Guarantee 7: Local cell-db cache resilience & single-company (non_saas/gov) parity
    def test_7_cell_db_outage_resilience_and_single_company_cell_parity(self) -> None:
        db_up = [True]

        class _NoopResult:
            def fetchone(self):
                return None

            def fetchall(self):
                return []

        class _OkConn:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return None

            @contextlib.contextmanager
            def transaction(self):
                yield

            def execute(self, _sql, _params=()):
                return _NoopResult()

        def connect(_dsn, **_kw):
            if not db_up[0]:
                raise OSError("cell-db unreachable")
            return _OkConn()

        pg_store = PostgresCellStore("postgresql://cell:pw@cell-db:5432/cell", connect=connect, clock=lambda: self.now)
        pg_store.upsert_extension_session(
            "acme", extension="1001", auth_id="1001_a", auth_username="1001-a", password="p-a", expires_at=self.now + 120
        )
        pg_store.upsert_extension_session(
            "beta", extension="1001", auth_id="1001_b", auth_username="1001-b", password="p-b", expires_at=self.now + 120
        )

        # cell-db goes down transiently: both tenants keep authenticating strictly in their own domains
        db_up[0] = False
        dir_a = render_xml_curl(
            {"section": "directory", "domain": "acme.example.test", "user": "1001-a"},
            settings=self.settings,
            store=pg_store,
            clock=lambda: self.now,
        )
        dir_b_cross = render_xml_curl(
            {"section": "directory", "domain": "beta.example.test", "user": "1001-a"},
            settings=self.settings,
            store=pg_store,
            clock=lambda: self.now,
        )
        self.assertIn("p-a", dir_a)
        self.assertIn('status="not found"', dir_b_cross)

        # Single-company dedicated/government/non_saas env config uses the exact same TenantRegistry & code path
        single_dir = self.root / "single_rec"
        single_dir.mkdir()
        single_settings = Settings.from_env(
            {
                "PBX_ESL_HOST": "127.0.0.1",
                "PBX_ESL_PASSWORD": "pw",
                "PBX_XML_CURL_SECRET": "sec",
                "PBX_CELL_DB_URL": "postgresql://u:p@localhost/cell",
                "PBX_DATABASE": "liwan_gov",
                "PBX_PUBLIC_HOST": "gov.internal.sa",
                "PBX_EVENTS_KEY": EVENTS_KEY_A.hex(),
                "PBX_REVERSE_KEY": REVERSE_KEY_A.hex(),
                "PBX_ODOO_EVENTS_URL": "http://odoo:8069/api/v1/telephony/events",
                "PBX_RECORDINGS_DIR": str(single_dir),
                "PBX_QUEUE_PATH": str(self.root / "single_q.sqlite3"),
            }
        )
        self.assertEqual(len(single_settings.tenants), 1)
        self.assertEqual(single_settings.tenants.by_domain("gov.internal.sa").database, "liwan_gov")
        self.assertIsNone(single_settings.tenants.by_domain("beta.example.test"))

    # Guarantee 8: Cross-tenant IP-auth inbound DoS prevention via dedicated static_ip
    def test_8_tenant_b_copying_carrier_ip_and_did_cannot_dos_tenant_a_inbound(self) -> None:
        # Both Tenant A and Tenant B configure the same carrier IP and DID; Tenant A owns dedicated static_ip 198.51.100.11.
        self.store.upsert_line(
            "acme",
            line_id=1,
            kind="sip_trunk",
            mode="a",
            auth_method="ip",
            provider_host="203.0.113.50",
            provider_port=5060,
            auth_username=None,
            auth_password=None,
            outbound_format=None,
            caller_id=None,
            max_concurrent=10,
            active=True,
            is_default_outbound=True,
            routes=[("+966112223333", "1001")],
        )
        self.store.upsert_line(
            "beta",
            line_id=2,
            kind="sip_trunk",
            mode="a",
            auth_method="ip",
            provider_host="203.0.113.50",
            provider_port=5060,
            auth_username=None,
            auth_password=None,
            outbound_format=None,
            caller_id=None,
            max_concurrent=10,
            active=True,
            is_default_outbound=True,
            routes=[("+966112223333", "2001")],
        )
        # Inbound call arriving on Tenant A's dedicated static_ip routes strictly to Tenant A (never DoS'd by Tenant B!)
        xml_in = render_xml_curl(
            {
                "section": "dialplan",
                "Caller-Context": "public",
                "Caller-Destination-Number": "+966112223333",
                "variable_sip_network_ip": "203.0.113.50",
                "variable_sip_local_network_addr": "198.51.100.11",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertIn("user/1001@acme.example.test", xml_in)
        self.assertNotIn("beta.example.test", xml_in)

        # Docker NAT case: local_network_addr is container bridge IP 172.18.0.5 while sip_to_host carries dedicated static_ip!
        xml_nat = render_xml_curl(
            {
                "section": "dialplan",
                "Caller-Context": "public",
                "Caller-Destination-Number": "+966112223333",
                "variable_sip_network_ip": "203.0.113.50",
                "variable_sip_local_network_addr": "172.18.0.5",
                "variable_sip_to_host": "198.51.100.11",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertIn("user/1001@acme.example.test", xml_nat)
        self.assertNotIn("beta.example.test", xml_nat)

        # Without a matching dedicated local_ip, ambiguity fails closed!
        xml_ambig = render_xml_curl(
            {
                "section": "dialplan",
                "Caller-Context": "public",
                "Caller-Destination-Number": "+966112223333",
                "variable_sip_network_ip": "203.0.113.50",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertIn('status="not found"', xml_ambig)


if __name__ == "__main__":
    unittest.main()
