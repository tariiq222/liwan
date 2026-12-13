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

Queue and agent routes: the same queue id, queue number and extension in both tenants never cross, and neither
tenant's key reads or writes the other's queues, queue config or agent status.

Queue engine: a tenant never resolves, joins or receives another tenant's queue or agent by name, number or DID.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest import mock

from fakes import (
    FakeCellStore,
    FakeEsl,
    FakeObjectStore,
    Recorder,
    make_bucket,
    make_settings,
    make_tenant,
    queue_payload,
    queue_row,
    registration_listing,
)
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.app import create_app  # noqa: E402
from pbx_agent.callcenter import CallCenter  # noqa: E402
from pbx_agent.cell_db import LineRouteRow, PostgresCellStore  # noqa: E402
from pbx_agent.delivery import Delivery  # noqa: E402
from pbx_agent.esl import EslClient  # noqa: E402
from pbx_agent.ingest import EslIngest  # noqa: E402
from pbx_agent.queue import EventQueue  # noqa: E402
from pbx_agent.reconcile import Reconciler  # noqa: E402
from pbx_agent.recordings import RecordingUploader  # noqa: E402
from pbx_agent.settings import Settings, SettingsError  # noqa: E402
from pbx_agent.signing import (  # noqa: E402
    EVENT_SIGNATURE_HEADER,
    event_signature,
    recording_token,
    reverse_headers,
)
from pbx_agent.tenants import TenantRegistry  # noqa: E402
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
            routes=[LineRouteRow("+966119999999", "extension", "1001")],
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
        self.assertEqual(del_from_a.json(), {"deleted": [], "missing": ["call-b"], "failed": []})
        self.assertTrue((self.settings.recordings_dir / "beta" / "call-b.wav").exists())

        # Tenant A's /recordings/usage and /recordings/sweep only see and touch Tenant A's directory!
        usage_a = signed_request(self.client, "GET", "/recordings/usage", key=REVERSE_KEY_A, database="liwan_acme")
        self.assertEqual(usage_a.status_code, 200)
        self.assertEqual(usage_a.json(), {"bytes": len(b"SECRET-AUDIO-ACME"), "files": 1})

        old_a = self.settings.recordings_dir / "acme" / "old-a.wav"
        old_b = self.settings.recordings_dir / "beta" / "old-b.wav"
        old_a.write_bytes(b"old-acme")
        old_b.write_bytes(b"old-beta")
        os.utime(old_a, (NOW - 300000, NOW - 300000))
        os.utime(old_b, (NOW - 300000, NOW - 300000))
        sweep_a = signed_request(
            self.client,
            "POST",
            "/recordings/sweep",
            key=REVERSE_KEY_A,
            database="liwan_acme",
            payload={"database": "liwan_acme", "older_than": NOW - 200000},
        )
        self.assertEqual(sweep_a.status_code, 200)
        self.assertEqual(sweep_a.json(), {"deleted": ["old-a"], "failed": []})
        self.assertFalse(old_a.exists())
        self.assertTrue(old_b.exists())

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

            def close(self):
                return None

            @contextlib.contextmanager
            def transaction(self):
                yield

            def execute(self, _sql, _params=()):
                if not db_up[0]:
                    raise OSError("cell-db unreachable")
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
            {"section": "directory", "domain": "acme.example.test", "user": "1001-a", "action": "sip_auth"},
            settings=self.settings,
            store=pg_store,
            clock=lambda: self.now,
        )
        dir_b_cross = render_xml_curl(
            {"section": "directory", "domain": "beta.example.test", "user": "1001-a", "action": "sip_auth"},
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
            routes=[LineRouteRow("+966112223333", "extension", "1001")],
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
            routes=[LineRouteRow("+966112223333", "extension", "2001")],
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

    # Guarantee 9: Per-tenant OCI Object Storage bucket isolation
    def test_9_oci_bucket_isolation_upload_retry_stream_stop_and_delete(self) -> None:
        bucket_a = make_bucket("acme", bucket="liwan-acme-rec", access_key="ak-acme", secret_key="sk-acme-secret")
        bucket_b = make_bucket("beta", bucket="liwan-beta-rec", access_key="ak-beta", secret_key="sk-beta-secret")

        # Duplicate (endpoint, bucket) across two tenants MUST be rejected at startup (including :443 default port)!
        for dup_endpoint in (bucket_a.endpoint.upper(), f"{bucket_a.endpoint}:443", f"{bucket_a.endpoint}:443/"):
            dup_bucket_b = make_bucket(
                "beta",
                endpoint=dup_endpoint,
                bucket=bucket_a.bucket.upper(),
                access_key="ak-beta",
                secret_key="sk-beta-secret",
            )
            with self.assertRaises(SettingsError) as dup_ctx:
                TenantRegistry(
                    [
                        make_tenant("acme", events_key=EVENTS_KEY_A, reverse_key=REVERSE_KEY_A, recording_storage=bucket_a),
                        make_tenant("beta", events_key=EVENTS_KEY_B, reverse_key=REVERSE_KEY_B, recording_storage=dup_bucket_b),
                    ]
                )
            self.assertEqual(dup_ctx.exception.variable, "PBX_TENANTS_FILE")

        # HTTP :80 default port normalization also detects duplicates
        http_a = make_bucket("acme", endpoint="http://s3.internal", bucket="shared-rec")
        http_b = make_bucket("beta", endpoint="http://s3.internal:80/", bucket="shared-rec")
        with self.assertRaises(SettingsError) as http_dup_ctx:
            TenantRegistry(
                [
                    make_tenant("acme", events_key=EVENTS_KEY_A, reverse_key=REVERSE_KEY_A, recording_storage=http_a),
                    make_tenant("beta", events_key=EVENTS_KEY_B, reverse_key=REVERSE_KEY_B, recording_storage=http_b),
                ]
            )
        self.assertEqual(http_dup_ctx.exception.variable, "PBX_TENANTS_FILE")

        # Build isolated multi-tenant app backed by per-tenant OCI buckets
        oci_root = self.root / "oci_cell"
        oci_root.mkdir()
        tenant_a = make_tenant("acme", events_key=EVENTS_KEY_A, reverse_key=REVERSE_KEY_A, recording_storage=bucket_a)
        tenant_b = make_tenant("beta", events_key=EVENTS_KEY_B, reverse_key=REVERSE_KEY_B, recording_storage=bucket_b)
        oci_settings = make_settings(oci_root, tenants=[tenant_a, tenant_b])
        (oci_settings.recordings_dir / "acme").mkdir(parents=True, exist_ok=True)
        (oci_settings.recordings_dir / "beta").mkdir(parents=True, exist_ok=True)

        fake_oci = FakeObjectStore()
        oci_esl = FakeEsl()
        oci_store = FakeCellStore(clock=lambda: self.now)
        oci_queue = EventQueue(oci_settings.queue_path)
        self.addCleanup(oci_queue.close)
        oci_ingest = EslIngest(
            oci_queue,
            tenants=oci_settings.tenants,
            recordings_dir=oci_settings.recordings_dir,
            clock=lambda: self.now,
        )
        uploader = RecordingUploader(
            oci_queue,
            tenants=oci_settings.tenants,
            recordings_dir=oci_settings.recordings_dir,
            object_store=fake_oci,
            clock=lambda: self.now,
        )

        # 1. Failed OCI upload keeps local temp file on disk, schedules retry, and does NOT announce ready!
        fake_oci.fail_on.add("put_file")
        rec_a = oci_settings.recordings_dir / "acme" / "call-a1.wav"
        rec_a.write_bytes(b"RIFF-ACME-OCI-AUDIO")
        oci_ingest.handle(
            {
                "Event-Name": "CHANNEL_HANGUP_COMPLETE",
                "Unique-ID": "u-a1",
                "Channel-Call-UUID": "call-a1",
                "variable_domain_name": "acme.example.test",
                "Caller-Context": "tenant_acme",
            },
            now=self.now,
        )
        self.assertEqual(oci_queue.pending_upload_count(), 1)
        due_before = [json.loads(e.body) for e in oci_queue.due(now=int(self.now))]
        self.assertFalse(any(b["call"].get("recording") == "ready" for b in due_before))

        self.assertEqual(uploader.run_once(), 0)
        self.assertTrue(rec_a.exists())
        self.assertEqual(oci_queue.pending_upload_count(), 1)
        due_after_fail = [json.loads(e.body) for e in oci_queue.due(now=int(self.now + 10))]
        self.assertFalse(any(b["call"].get("recording") == "ready" for b in due_after_fail))

        # 2. Retry succeeds: uploads strictly to Tenant A's bucket with Tenant A's creds, unlinks local, announces ready!
        fake_oci.fail_on.clear()
        self.now += 10
        self.assertEqual(uploader.run_once(), 1)
        self.assertFalse(rec_a.exists())
        self.assertEqual(oci_queue.pending_upload_count(), 0)
        self.assertEqual(fake_oci.objects[(bucket_a.endpoint.lower(), bucket_a.bucket.lower(), "call-a1")], b"RIFF-ACME-OCI-AUDIO")
        self.assertNotIn((bucket_b.endpoint.lower(), bucket_b.bucket.lower(), "call-a1"), fake_oci.objects)
        put_calls = [c for c in fake_oci.calls if c["op"] == "put_file" and c["call_id"] == "call-a1"]
        self.assertTrue(
            all(
                c["bucket"] == "liwan-acme-rec" and c["access_key"] == "ak-acme" and c["secret_key"] == "sk-acme-secret"
                for c in put_calls
            )
        )
        due_after_ok = [json.loads(e.body) for e in oci_queue.due(now=int(self.now))]
        self.assertTrue(any(b["database"] == "liwan_acme" and b["call"].get("recording") == "ready" for b in due_after_ok))

        # Seed Tenant B's own recording in Tenant B's bucket
        fake_oci.objects[(bucket_b.endpoint.lower(), bucket_b.bucket.lower(), "call-b1")] = b"RIFF-BETA-OCI-AUDIO"

        # Mount app with background upload and delivery loops paused so we control them deterministically
        with (
            mock.patch("pbx_agent.app._upload_loop", side_effect=lambda _u, stop, _l: stop.wait()),
            mock.patch("pbx_agent.app._delivery_loop", side_effect=lambda _d, _q, stop, _l: stop.wait()),
            contextlib.ExitStack() as stack,
        ):
            oci_app = create_app(
                oci_settings,
                EslClient(oci_esl),
                cell_store=oci_store,
                ingest=oci_ingest,
                object_store=fake_oci,
                clock=lambda: self.now,
            )
            oci_client = stack.enter_context(TestClient(oci_app))

            # 3. Tenant A streams from its own OCI bucket; Tenant B cannot link, stream, or delete Tenant A's OCI recording!
            link_a = signed_request(
                oci_client,
                "POST",
                "/recordings/link",
                key=REVERSE_KEY_A,
                database="liwan_acme",
                payload={"database": "liwan_acme", "linkedid": "call-a1", "expires_at": int(self.now) + 60},
                timestamp=int(self.now),
            )
            self.assertEqual(link_a.status_code, 200)
            token_a = link_a.json()["url"].rsplit("/", 1)[1]

            stream_a = oci_client.get(f"/pbx/recordings/{token_a}", headers={"Host": "acme.example.test"})
            self.assertEqual(stream_a.status_code, 200)
            self.assertEqual(stream_a.content, b"RIFF-ACME-OCI-AUDIO")
            self.assertEqual(stream_a.headers.get("cache-control"), "no-store")
            self.assertEqual(stream_a.headers.get("content-length"), str(len(b"RIFF-ACME-OCI-AUDIO")))

            # Tenant B token or Host cannot stream Tenant A's recording
            self.assertEqual(oci_client.get(f"/pbx/recordings/{token_a}", headers={"Host": "beta.example.test"}).status_code, 404)
            forged_b_token = recording_token(
                REVERSE_KEY_B, tenant_id="beta", call_id="call-a1", host="beta.example.test", expires_at=int(self.now) + 60
            )
            self.assertEqual(oci_client.get(f"/pbx/recordings/{forged_b_token}", headers={"Host": "beta.example.test"}).status_code, 404)

            # Tenant B cannot mint a link or delete Tenant A's OCI recording
            link_a_by_b = signed_request(
                oci_client,
                "POST",
                "/recordings/link",
                key=REVERSE_KEY_B,
                database="liwan_beta",
                payload={"database": "liwan_beta", "linkedid": "call-a1", "expires_at": int(self.now) + 60},
                timestamp=int(self.now),
            )
            self.assertEqual(link_a_by_b.status_code, 404)

            del_a_by_b = signed_request(
                oci_client,
                "POST",
                "/recordings/delete",
                key=REVERSE_KEY_B,
                database="liwan_beta",
                payload={"database": "liwan_beta", "linkedids": ["call-a1"]},
                timestamp=int(self.now),
            )
            self.assertEqual(del_a_by_b.status_code, 200)
            self.assertEqual(del_a_by_b.json(), {"deleted": [], "missing": ["call-a1"], "failed": []})
            self.assertIn((bucket_a.endpoint.lower(), bucket_a.bucket.lower(), "call-a1"), fake_oci.objects)

            # 4. POST /recordings/stop cancels pending upload & deletes partial local file so nothing uploads to OCI!
            partial_a = oci_settings.recordings_dir / "acme" / "call-stop-a.wav"
            partial_a.write_bytes(b"PARTIAL-AUDIO")
            oci_queue.enqueue_upload(
                "acme",
                "call-stop-a",
                {"database": "liwan_acme", "source": "esl", "reconciled": False, "call": {"linkedid": "call-stop-a", "state": "ended"}},
                now=int(self.now),
            )
            oci_esl.answers["show channels as json"] = json.dumps(
                {
                    "row_count": 1,
                    "rows": [{"uuid": "ch-stop-a", "call_uuid": "call-stop-a", "context": "tenant_acme", "accountcode": "acme"}],
                }
            )
            stop_resp = signed_request(
                oci_client,
                "POST",
                "/recordings/stop",
                key=REVERSE_KEY_A,
                database="liwan_acme",
                payload={"database": "liwan_acme"},
                timestamp=int(self.now),
            )
            self.assertEqual(stop_resp.status_code, 200)
            self.assertEqual(stop_resp.json(), {"stopped": ["call-stop-a"]})
            self.assertFalse(partial_a.exists())
            self.assertEqual(oci_queue.pending_upload_count(), 0)
            self.assertEqual(uploader.run_once(), 0)
            self.assertNotIn((bucket_a.endpoint.lower(), bucket_a.bucket.lower(), "call-stop-a"), fake_oci.objects)

            # 5. POST /recordings/delete fails closed with 502 on OCI error (preserving pending upload & local file),
            # and removes strictly from A's bucket when healthy
            pending_local = oci_settings.recordings_dir / "acme" / "call-pending-del.wav"
            pending_local.write_bytes(b"RIFF-PENDING")
            oci_queue.enqueue_upload(
                "acme",
                "call-pending-del",
                {"database": "liwan_acme", "source": "esl", "reconciled": False, "call": {"linkedid": "call-pending-del", "state": "ended"}},
                now=int(self.now),
            )
            fake_oci.fail_on.add("delete")
            del_err = signed_request(
                oci_client,
                "POST",
                "/recordings/delete",
                key=REVERSE_KEY_A,
                database="liwan_acme",
                payload={"database": "liwan_acme", "linkedids": ["call-pending-del"]},
                timestamp=int(self.now),
            )
            self.assertEqual(del_err.status_code, 502)
            self.assertEqual(oci_queue.pending_upload_count(), 1)
            self.assertTrue(pending_local.exists())
            self.assertIn((bucket_a.endpoint.lower(), bucket_a.bucket.lower(), "call-a1"), fake_oci.objects)

            fake_oci.fail_on.clear()
            del_ok = signed_request(
                oci_client,
                "POST",
                "/recordings/delete",
                key=REVERSE_KEY_A,
                database="liwan_acme",
                payload={"database": "liwan_acme", "linkedids": ["call-a1", "call-pending-del"]},
                timestamp=int(self.now),
            )
            self.assertEqual(del_ok.status_code, 200)
            self.assertEqual(del_ok.json(), {"deleted": ["call-a1", "call-pending-del"], "missing": [], "failed": []})
            self.assertEqual(oci_queue.pending_upload_count(), 0)
            self.assertFalse(pending_local.exists())
            self.assertNotIn((bucket_a.endpoint.lower(), bucket_a.bucket.lower(), "call-a1"), fake_oci.objects)
            self.assertIn((bucket_b.endpoint.lower(), bucket_b.bucket.lower(), "call-b1"), fake_oci.objects)

        # 6. Concurrent cancel during in-flight put_file emits NO ready event and removes the uploaded object from OCI
        race_rec = oci_settings.recordings_dir / "acme" / "call-race-a.wav"
        race_rec.write_bytes(b"RIFF-RACE-A")
        oci_queue.enqueue_upload(
            "acme",
            "call-race-a",
            {"database": "liwan_acme", "source": "esl", "reconciled": False, "call": {"linkedid": "call-race-a", "state": "ended"}},
            now=int(self.now),
        )
        orig_put = fake_oci.put_file

        def _put_with_concurrent_cancel(bucket_cfg, call_id, local_path) -> None:
            orig_put(bucket_cfg, call_id, local_path)
            oci_queue.cancel_upload("acme", call_id)

        fake_oci.put_file = _put_with_concurrent_cancel  # type: ignore[method-assign]
        try:
            self.assertEqual(uploader.run_once(), 0)
        finally:
            fake_oci.put_file = orig_put  # type: ignore[method-assign]
        self.assertFalse(race_rec.exists())
        self.assertNotIn((bucket_a.endpoint.lower(), bucket_a.bucket.lower(), "call-race-a"), fake_oci.objects)
        due_after_race = [json.loads(e.body) for e in oci_queue.due(now=int(self.now + 100))]
        self.assertFalse(any(b["call"].get("linkedid") == "call-race-a" for b in due_after_race))

    # Guarantee 10: Queue, queue config and agent status isolation
    def test_10_queue_and_agent_routes_never_cross_tenants(self) -> None:
        acme = {"key": REVERSE_KEY_A, "database": "liwan_acme"}
        beta = {"key": REVERSE_KEY_B, "database": "liwan_beta"}

        def config(database: str, ring_seconds: int) -> dict:
            return {"database": database, "ring_seconds": ring_seconds, "wrap_up_seconds": 10, "auto_unavailable_missed_calls": 3}

        # B owns queue 4 / number 700 with agent 1001.
        for method, path, payload in (
            ("PUT", "/queues/4", queue_payload("liwan_beta", name="Beta sales", members=[{"extension": "1001", "position": 1}])),
            ("PUT", "/queues/config", config("liwan_beta", 30)),
            ("PUT", "/agents/1001/status", {"database": "liwan_beta", "status": "available"}),
        ):
            self.assertEqual(signed_request(self.client, method, path, payload=payload, **beta).status_code, 200)
        beta_queue = self.store.get_queue("beta", queue_id=4)

        def assert_beta_untouched() -> None:
            self.assertEqual(self.store.list_queues("beta"), [beta_queue])
            self.assertEqual(self.store.get_queue_config("beta").ring_seconds, 30)
            self.assertEqual(self.store.list_agent_statuses("beta"), {"1001": "available"})

        writes = (
            ("PUT", "/queues/4", lambda db: queue_payload(db)),
            ("PUT", "/queues/config", lambda db: config(db, 5)),
            ("PUT", "/agents/1001/status", lambda db: {"database": db, "status": "offline"}),
        )
        for method, path, payload in writes:
            with self.subTest(method=method, path=path):
                # A's key claiming B's database -> 401; A authenticated with B's database in the body -> 403.
                forged = signed_request(
                    self.client, method, path, key=REVERSE_KEY_A, database="liwan_beta", payload=payload("liwan_beta")
                )
                self.assertEqual(forged.status_code, 401)
                mismatched = signed_request(self.client, method, path, payload=payload("liwan_beta"), **acme)
                self.assertEqual(mismatched.status_code, 403)
        for method, path in (("DELETE", "/queues/4"), ("GET", "/agents/state")):
            with self.subTest(method=method, path=path):
                forged = signed_request(self.client, method, path, key=REVERSE_KEY_A, database="liwan_beta")
                self.assertEqual(forged.status_code, 401)
        assert_beta_untouched()
        self.assertEqual(self.store.list_queues("acme"), [])
        self.assertIsNone(self.store.get_queue_config("acme"))
        self.assertEqual(self.store.list_agent_statuses("acme"), {})

        # A never resolves B's queue by id or number, and sees none of B's agents.
        self.assertIsNone(self.store.get_queue("acme", queue_id=4))
        self.assertIsNone(self.store.find_queue_by_number("acme", "700"))
        self.assertEqual(signed_request(self.client, "GET", "/agents/state", **acme).json(), {"agents": []})

        # A's own writes with the same ids land only in A.
        for method, path, payload in writes:
            self.assertEqual(signed_request(self.client, method, path, payload=payload("liwan_acme"), **acme).status_code, 200)
        self.assertEqual(self.store.find_queue_by_number("acme", "700").name, "Support")
        assert_beta_untouched()

        # The switch lists the whole cell: A's phone with the same number never marks B's as registered.
        self.esl.answers["sofia status profile internal reg"] = registration_listing("1001@acme.example.test")
        state_b = signed_request(self.client, "GET", "/agents/state", **beta)
        self.assertEqual(
            [(agent["extension"], agent["device_registered"]) for agent in state_b.json()["agents"]], [("1001", False)]
        )

        self.assertEqual(signed_request(self.client, "DELETE", "/queues/4", **acme).status_code, 200)
        self.assertEqual(self.store.list_queues("acme"), [])
        assert_beta_untouched()

    # Guarantee 11: The queue engine never resolves, joins or delivers another tenant's queue or agent
    def test_11_queue_engine_never_crosses_tenants_by_name_number_or_did(self) -> None:
        # Only B owns queue 4 / number 700 with agent 1001, and DID +966119999999 rings it.
        self.store.upsert_queue(queue_row("beta"))
        self.store.upsert_agent_status("beta", extension="1001", status="available")
        for tenant_id, line_id, did in (("beta", 10, "+966119999999"), ("acme", 7, "+966112223333")):
            self.store.upsert_line(
                tenant_id,
                line_id=line_id,
                kind="sip_trunk",
                mode="a",
                auth_method="credentials",
                provider_host="sip.provider.sa",
                provider_port=5060,
                auth_username="trunk",
                auth_password="password",
                outbound_format=None,
                caller_id=None,
                max_concurrent=20,
                active=True,
                is_default_outbound=False,
                routes=[LineRouteRow(did, "queue", "4")],
            )
        inside = {"section": "dialplan", "Caller-Context": "tenant_acme", "variable_domain_name": "acme.example.test"}
        public = {"section": "dialplan", "Caller-Context": "public"}
        render = partial(render_xml_curl, settings=self.settings, store=self.store, clock=lambda: self.now)

        # By number, by A's own DID naming queue id 4, by the no-answer step, and by B's DID on A's gateway.
        for params in (
            {**inside, "Caller-Destination-Number": "700"},
            {**public, "Caller-Destination-Number": "+966112223333", "variable_sip_gateway_name": "t_acme_line_7"},
            {**inside, "Caller-Destination-Number": "liwan_noanswer_4", "variable_liwan_queue_id": "4"},
            {**public, "Caller-Destination-Number": "+966119999999", "variable_sip_gateway_name": "t_acme_line_7"},
        ):
            with self.subTest(params=params):
                xml = render(params)
                self.assertNotIn("callcenter", xml)
                self.assertNotIn("beta", xml)
        own = render({**public, "Caller-Destination-Number": "+966119999999", "variable_sip_gateway_name": "t_beta_line_10"})
        self.assertIn("q4@beta.example.test", own)

        # A's sync neither removes B's live objects nor adds B's agent.
        self.store.upsert_queue(replace(queue_row("acme"), members=()))
        self.esl.answers.update(
            {
                "module_exists mod_callcenter": "true",
                "callcenter_config queue list": "name|strategy\nq4@beta.example.test|ring-all\n+OK\n",
                "callcenter_config tier list": "queue|agent\nq4@beta.example.test|1001@beta.example.test\n+OK\n",
                "callcenter_config agent list": "name|state\n1001@beta.example.test|Waiting\n+OK\n",
            }
        )
        engine = CallCenter(self.settings, self.store, EslClient(self.esl), self.queue, clock=lambda: self.now)
        engine.sync_tenant(self.tenant_a)
        self.assertEqual([c for c in self.esl.commands if "beta" in c], [])
        self.assertEqual(engine.agent_states(self.tenant_a), {})

        # An event naming one tenant's queue and another's agent is dropped; counts stay per tenant.
        self.store.upsert_recording_config("beta", policy="always", announce=False)
        event = {"Event-Subclass": "callcenter::info", "CC-Member-Session-UUID": "caller-1", "CC-Queue": "q4@beta.example.test"}
        engine.handle_event({**event, "CC-Action": "member-queue-start"})
        self.assertEqual((engine.waiting_count("beta", 4), engine.waiting_count("acme", 4)), (1, 0))
        self.esl.commands.clear()
        engine.handle_event({**event, "CC-Action": "bridge-agent-start", "CC-Agent": "1001@acme.example.test"})
        self.assertEqual(self.esl.commands, [])


if __name__ == "__main__":
    unittest.main()
