"""Tests for private control-plane tenant purge route (``DELETE /internal/tenants/{tenant_id}``)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from fakes import FakeCellStore, FakeEsl, LineRouteRow, Recorder, make_settings, make_tenant, queue_row
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.admin_routes import ADMIN_TOKEN_HEADER  # noqa: E402
from pbx_agent.app import create_app  # noqa: E402
from pbx_agent.delivery import Delivery  # noqa: E402
from pbx_agent.esl import EslClient  # noqa: E402
from pbx_agent.ingest import EslIngest  # noqa: E402
from pbx_agent.queue import EventQueue  # noqa: E402
from pbx_agent.reconcile import Reconciler  # noqa: E402
from pbx_agent.sessions import SessionManager  # noqa: E402
from pbx_agent.signing import recording_token, reverse_headers  # noqa: E402
from pbx_agent.xml_curl import FS_SECRET_HEADER, NOT_FOUND_XML  # noqa: E402

ADMIN_TOKEN = "pbx-admin-purge-token-" + "x" * 24


class AdminTenantPurgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.acme = make_tenant("acme", database="liwan_acme")
        self.beta = make_tenant("beta", database="liwan_beta")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _build(
        self,
        *,
        tenants=None,
        admin_token: str | None = ADMIN_TOKEN,
        store: FakeCellStore | None = None,
        esl: FakeEsl | None = None,
    ):
        chosen_tenants = tenants if tenants is not None else [self.acme, self.beta]
        settings = make_settings(self.root, tenants=chosen_tenants, admin_token=admin_token)
        cell_store = store if store is not None else FakeCellStore()
        cell_store.sync_tenants(chosen_tenants)
        fake_esl = esl if esl is not None else FakeEsl()
        queue = EventQueue(settings.queue_path)
        ingest = EslIngest(queue, tenants=settings.tenants, recordings_dir=settings.recordings_dir, clock=lambda: 1_700_000_000.0)
        app = create_app(
            settings,
            esl_client=EslClient(fake_esl),
            cell_store=cell_store,
            ingest=ingest,
            clock=lambda: 1_700_000_000.0,
        )
        queue.close()
        return settings, cell_store, fake_esl, ingest, TestClient(app)

    def test_fails_closed_when_token_unset_missing_or_wrong(self) -> None:
        _s, _store, _esl, _ing, client_off = self._build(admin_token=None)
        resp = client_off.delete("/internal/tenants/acme", headers={ADMIN_TOKEN_HEADER: ADMIN_TOKEN})
        self.assertEqual(resp.status_code, 403)

        _s2, _store2, _esl2, _ing2, client_on = self._build(admin_token=ADMIN_TOKEN)
        self.assertEqual(client_on.delete("/internal/tenants/acme").status_code, 403)
        self.assertEqual(
            client_on.delete("/internal/tenants/acme", headers={ADMIN_TOKEN_HEADER: "wrong-token"}).status_code,
            403,
        )

    def test_rejects_invalid_tenant_id_database_or_cross_tenant_mismatch(self) -> None:
        _s, store, _esl, _ing, client = self._build()
        headers = {ADMIN_TOKEN_HEADER: ADMIN_TOKEN}
        self.assertEqual(client.delete("/internal/tenants/123bad", headers=headers).status_code, 400)
        self.assertEqual(client.delete("/internal/tenants/acme?database=BAD-DB", headers=headers).status_code, 400)
        # Cross-tenant database mismatch is strictly refused without modifying either tenant.
        self.assertEqual(client.delete("/internal/tenants/acme?database=liwan_beta", headers=headers).status_code, 409)
        self.assertIn("acme", store.tenants)
        self.assertIn("beta", store.tenants)

    def test_purge_without_database_is_refused_422_and_deletes_nothing(self) -> None:
        _s, store, _esl, _ing, client = self._build()
        headers = {ADMIN_TOKEN_HEADER: ADMIN_TOKEN}
        for url in ("/internal/tenants/acme", "/internal/tenants/acme?database="):
            self.assertEqual(client.delete(url, headers=headers).status_code, 422)
        self.assertIn("acme", store.tenants)
        self.assertIn("beta", store.tenants)

    def test_purge_with_mismatched_database_is_refused_409_and_deletes_nothing(self) -> None:
        _s, store, _esl, _ing, client = self._build()
        headers = {ADMIN_TOKEN_HEADER: ADMIN_TOKEN}
        self.assertEqual(client.delete("/internal/tenants/acme?database=liwan_beta", headers=headers).status_code, 409)
        self.assertIn("acme", store.tenants)
        self.assertIn("beta", store.tenants)

    def test_purge_with_matching_database_removes_only_that_tenant(self) -> None:
        _s, store, _esl, _ing, client = self._build()
        resp = client.delete("/internal/tenants/acme?database=liwan_acme", headers={ADMIN_TOKEN_HEADER: ADMIN_TOKEN})
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("acme", store.tenants)
        self.assertIn("beta", store.tenants)

    def test_purge_of_unknown_tenant_with_unclaimed_database_answers_200_absent(self) -> None:
        _s, store, _esl, _ing, client = self._build()
        resp = client.delete("/internal/tenants/gamma?database=liwan_gamma", headers={ADMIN_TOKEN_HEADER: ADMIN_TOKEN})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["state"], "absent")
        self.assertIn("acme", store.tenants)
        self.assertIn("beta", store.tenants)

    def test_purges_only_target_tenant_across_cell_db_queue_sessions_recordings_and_esl(self) -> None:
        fake_esl = FakeEsl(
            answers={
                "show channels as json": (
                    '{"row_count":2,"rows":['
                    '{"uuid":"ch-acme","call_uuid":"call-acme","accountcode":"acme","domain":"acme.example.test"},'
                    '{"uuid":"ch-beta","call_uuid":"call-beta","accountcode":"beta","domain":"beta.example.test"}'
                    "]}"
                )
            }
        )
        settings, store, esl, ingest, client = self._build(esl=fake_esl)
        now = 1_700_000_000

        # Populate cell_db for both tenants.
        for tenant in (self.acme, self.beta):
            store.set_extension_active(tenant.tenant_id, extension="1001", active=True)
            store.upsert_extension_session(
                tenant.tenant_id,
                extension="1001",
                auth_id=f"{tenant.tenant_id}_1001_aaaa",
                auth_username="1001-aaaa",
                password="secret-password",
                expires_at=now + 120,
            )
            store.upsert_line(
                tenant.tenant_id,
                line_id=7,
                kind="sip_trunk",
                mode="a",
                auth_method="credentials",
                provider_host="sip.carrier.test",
                provider_port=5060,
                auth_username="u",
                auth_password="p",
                outbound_format=None,
                caller_id="+966112223333",
                max_concurrent=5,
                active=True,
                is_default_outbound=True,
                routes=[LineRouteRow("+966112223333", "extension", "1001")],
            )
            store.upsert_recording_config(tenant.tenant_id, policy="always", announce=True)
            store.upsert_queue(queue_row(tenant.tenant_id))
            store.upsert_queue_config(tenant.tenant_id, ring_seconds=20, wrap_up_seconds=10, auto_unavailable_missed_calls=3)
            store.upsert_agent_status(tenant.tenant_id, extension="1001", status="available")

        # Populate SQLite EventQueue + SessionManager + live legs + local recording files for both tenants.
        q = EventQueue(settings.queue_path)
        sess = SessionManager(settings, store, clock=lambda: float(now))
        try:
            for tenant in (self.acme, self.beta):
                q.enqueue_for_leg(tenant.tenant_id, "leg-1", {"type": "call"}, now=now)
                q.enqueue_for_recording(tenant.tenant_id, "call-1", {"type": "rec"}, now=now)
                q.enqueue_upload(tenant.tenant_id, "call-2", {"call": {"linkedid": "call-2"}}, now=now)
                sess.issue(tenant, "1001", now=float(now))
                ingest._live.started(tenant.tenant_id, f"live-{tenant.tenant_id}", f"leg-{tenant.tenant_id}", now=float(now))
                tdir = settings.recordings_dir / tenant.tenant_id
                tdir.mkdir(parents=True, exist_ok=True)
                (tdir / "call-1.wav").write_bytes(b"RIFFdata")
                (tdir / "call-2.wav").write_bytes(b"RIFFdata2")
        finally:
            sess.close()
            q.close()

        headers = {ADMIN_TOKEN_HEADER: ADMIN_TOKEN}
        resp = client.delete("/internal/tenants/acme?database=liwan_acme", headers=headers)
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["state"], "purged")
        self.assertGreater(body["cell_rows_deleted"], 0)
        self.assertGreater(body["queue_rows_deleted"], 0)
        self.assertEqual(body["sessions_deleted"], 1)
        self.assertEqual(body["recordings_deleted"], 2)

        # Verify acme is completely purged from cell_db, recordings, live legs, queue, sessions.
        self.assertNotIn("acme", store.tenants)
        self.assertFalse(store.is_extension_active("acme", extension="1001"))
        self.assertEqual(store.list_active_sessions("acme", now=float(now)), [])
        self.assertIsNone(store.get_line("acme", line_id=7))
        self.assertIsNone(store.get_recording_config("acme"))
        self.assertEqual(store.list_queues("acme"), [])
        self.assertIsNone(store.get_queue_config("acme"))
        self.assertEqual(store.list_agent_statuses("acme"), {})
        self.assertFalse((settings.recordings_dir / "acme").exists())
        self.assertFalse(ingest.live_call("acme", "live-acme"))

        # Verify FreeSWITCH stopped acme's live recording and killed acme's gateway (never beta's).
        self.assertIn("uuid_record ch-acme stop all", esl.commands)
        self.assertNotIn("uuid_record ch-beta stop all", esl.commands)
        self.assertIn("sofia profile external killgw t_acme_line_7", esl.commands)
        self.assertNotIn("sofia profile external killgw t_beta_line_7", esl.commands)
        self.assertIn("reloadacl", esl.commands)
        self.assertIn("sofia profile external rescan", esl.commands)

        # Verify beta is 100% untouched.
        self.assertIn("beta", store.tenants)
        self.assertTrue(store.is_extension_active("beta", extension="1001"))
        self.assertTrue(len(store.list_active_sessions("beta", now=float(now))) >= 1)
        self.assertIsNotNone(store.get_line("beta", line_id=7))
        self.assertIsNotNone(store.get_recording_config("beta"))
        self.assertEqual(len(store.list_queues("beta")), 1)
        self.assertIsNotNone(store.get_queue_config("beta"))
        self.assertEqual(store.list_agent_statuses("beta"), {"1001": "available"})
        self.assertTrue((settings.recordings_dir / "beta" / "call-1.wav").is_file())
        self.assertTrue(ingest.live_call("beta", "live-beta"))

        q_check = EventQueue(settings.queue_path)
        s_check = SessionManager(settings, store, clock=lambda: float(now))
        try:
            self.assertEqual([e.tenant_id for e in q_check.due(now=now + 10)], ["beta", "beta"])
            self.assertEqual(q_check.pending_upload_count(), 1)
            self.assertEqual(s_check.active_sessions("acme", "1001"), [])
            self.assertEqual(len(s_check.active_sessions("beta", "1001")), 1)
        finally:
            s_check.close()
            q_check.close()

        # Idempotent repeat: returns 200 absent with all counts 0.
        repeat = client.delete("/internal/tenants/acme?database=liwan_acme", headers=headers)
        self.assertEqual(repeat.status_code, 200)
        self.assertEqual(
            repeat.json(),
            {
                "state": "absent",
                "cell_rows_deleted": 0,
                "queue_rows_deleted": 0,
                "sessions_deleted": 0,
                "recordings_deleted": 0,
            },
        )

    def test_single_tenant_default_tenant_id_matching_database_is_resolved_safely(self) -> None:
        single = make_tenant("liwan_solo", database="liwan_solo", public_host="solo.example.test")
        _s, store, _esl, _ing, client = self._build(tenants=[single])
        headers = {ADMIN_TOKEN_HEADER: ADMIN_TOKEN}
        resp = client.delete("/internal/tenants/solo?database=liwan_solo", headers=headers)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["state"], "purged")
        self.assertNotIn("liwan_solo", store.tenants)

    def test_fails_closed_502_when_cell_db_is_unavailable(self) -> None:
        store = FakeCellStore(fail_on={"purge_tenant"})
        _s, _store, _esl, _ing, client = self._build(store=store)
        headers = {ADMIN_TOKEN_HEADER: ADMIN_TOKEN}
        resp = client.delete("/internal/tenants/acme?database=liwan_acme", headers=headers)
        self.assertEqual(resp.status_code, 502)

    def test_resolve_target_tenant_cell_db_error_returns_502(self) -> None:
        store = FakeCellStore(fail_on={"find_tenant_database"})
        _s, _store, _esl, _ing, client = self._build(store=store)
        resp = client.delete("/internal/tenants/acme?database=liwan_acme", headers={ADMIN_TOKEN_HEADER: ADMIN_TOKEN})
        self.assertEqual(resp.status_code, 502)

    def test_multi_tenant_cell_refuses_by_database_fallback_even_when_tenant_id_equals_database(self) -> None:
        t_alpha = make_tenant("alpha", database="liwan_alpha", public_host="alpha.example.test")
        t_beta = make_tenant("liwan_beta", database="liwan_beta", public_host="beta.example.test")
        _s, store, _esl, _ing, client = self._build(tenants=[t_alpha, t_beta])
        # Request names unknown tenant "gamma" with beta's database -> must refuse 409 in a multi-tenant cell!
        resp = client.delete("/internal/tenants/gamma?database=liwan_beta", headers={ADMIN_TOKEN_HEADER: ADMIN_TOKEN})
        self.assertEqual(resp.status_code, 409)
        self.assertIn("liwan_beta", store.tenants)
        self.assertIn("alpha", store.tenants)

        # Single-tenant cell where cell_db diverges from registry database also refuses 409.
        single = make_tenant("liwan_solo", database="liwan_solo", public_host="solo.example.test")
        _s2, store2, _esl2, _ing2, client2 = self._build(tenants=[single])
        store2.tenants["liwan_solo"]["database"] = "liwan_other"
        resp2 = client2.delete("/internal/tenants/solo?database=liwan_solo", headers={ADMIN_TOKEN_HEADER: ADMIN_TOKEN})
        self.assertEqual(resp2.status_code, 409)
        self.assertIn("liwan_solo", store2.tenants)

    def test_esl_failure_fails_closed_502_and_preserves_fs_lines_for_retry(self) -> None:
        fake_esl = FakeEsl(answers={"sofia profile external killgw t_acme_line_7": "-ERR gateway busy\n"})
        _s, store, _esl, _ing, client = self._build(esl=fake_esl)
        store.upsert_line(
            "acme",
            line_id=7,
            kind="sip_trunk",
            mode="a",
            auth_method="credentials",
            provider_host="sip.carrier.test",
            provider_port=5060,
            auth_username="u",
            auth_password="p",
            outbound_format=None,
            caller_id="+966112223333",
            max_concurrent=5,
            active=True,
            is_default_outbound=True,
            routes=[LineRouteRow("+966112223333", "extension", "1001")],
        )
        headers = {ADMIN_TOKEN_HEADER: ADMIN_TOKEN}
        fail_resp = client.delete("/internal/tenants/acme?database=liwan_acme", headers=headers)
        self.assertEqual(fail_resp.status_code, 502)
        # fs_lines and cell_tenants remain intact in cell_db so the retry still knows which gateway to kill!
        self.assertIsNotNone(store.get_line("acme", line_id=7))
        self.assertIn("acme", store.tenants)

        # Once ESL recovers, retry succeeds cleanly and deletes cell_db rows.
        fake_esl.answers["sofia profile external killgw t_acme_line_7"] = "+OK\n"
        ok_resp = client.delete("/internal/tenants/acme?database=liwan_acme", headers=headers)
        self.assertEqual(ok_resp.status_code, 200)
        self.assertEqual(ok_resp.json()["state"], "purged")
        self.assertIsNone(store.get_line("acme", line_id=7))
        self.assertNotIn("acme", store.tenants)

    def test_mode_b_line_skips_kill_gateway_and_retry_after_reload_acl_failure_succeeds_when_gateway_gone(self) -> None:
        # 1. Mode-B line is never passed to sofia external killgw.
        fake_esl = FakeEsl()
        _s, store, esl, _ing, client = self._build(esl=fake_esl)
        store.upsert_line(
            "acme",
            line_id=11,
            kind="analog_gateway",
            mode="b",
            auth_method="credentials",
            provider_host=None,
            provider_port=5060,
            auth_username="line_11",
            auth_password="pw",
            outbound_format=None,
            caller_id=None,
            max_concurrent=2,
            active=True,
            is_default_outbound=False,
            routes=[],
        )
        headers = {ADMIN_TOKEN_HEADER: ADMIN_TOKEN}
        resp = client.delete("/internal/tenants/acme?database=liwan_acme", headers=headers)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["state"], "purged")
        self.assertNotIn("sofia profile external killgw t_acme_line_11", esl.commands)
        self.assertIsNone(store.get_line("acme", line_id=11))

        # 2. Retry after kill_gateway succeeds on attempt 1 and reload_acl fails on attempt 1 succeeds on attempt 2
        # even though FreeSWITCH now reports "-ERR Invalid Gateway!" for the already-killed gateway.
        fake_esl2 = FakeEsl(
            answers={
                "sofia profile external killgw t_beta_line_9": "+OK\n",
                "reloadacl": "-ERR busy\n",
            }
        )
        _s2, store2, _esl2, _ing2, client2 = self._build(esl=fake_esl2)
        store2.upsert_line(
            "beta",
            line_id=9,
            kind="sip_trunk",
            mode="a",
            auth_method="credentials",
            provider_host="sip.carrier.test",
            provider_port=5060,
            auth_username="u",
            auth_password="p",
            outbound_format=None,
            caller_id="+966112223333",
            max_concurrent=5,
            active=True,
            is_default_outbound=True,
            routes=[],
        )
        first = client2.delete("/internal/tenants/beta?database=liwan_beta", headers=headers)
        self.assertEqual(first.status_code, 502)
        self.assertIsNotNone(store2.get_line("beta", line_id=9))

        fake_esl2.answers["sofia profile external killgw t_beta_line_9"] = "-ERR Invalid Gateway!\n"
        fake_esl2.answers["reloadacl"] = "+OK\n"
        second = client2.delete("/internal/tenants/beta?database=liwan_beta", headers=headers)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["state"], "purged")
        self.assertIsNone(store2.get_line("beta", line_id=9))

    def test_purge_recordings_rejects_symlinked_tenant_dir_and_skips_symlinked_wav(self) -> None:
        settings, _store, _esl, _ing, client = self._build()
        outside = self.root / "outside"
        outside.mkdir()
        outside_file = outside / "secret.wav"
        outside_file.write_bytes(b"SENSITIVE")

        # 1. Symlinked tenant recordings dir fails closed with 502 and never touches outside files.
        os.symlink(outside, settings.recordings_dir / "acme")
        resp = client.delete("/internal/tenants/acme?database=liwan_acme", headers={ADMIN_TOKEN_HEADER: ADMIN_TOKEN})
        self.assertEqual(resp.status_code, 502)
        self.assertTrue(outside_file.is_file())

        # 2. Real tenant dir containing a symlinked .wav + a real .wav deletes only the real .wav.
        (settings.recordings_dir / "acme").unlink()
        acme_dir = settings.recordings_dir / "acme"
        acme_dir.mkdir()
        (acme_dir / "real-call.wav").write_bytes(b"RIFFreal")
        os.symlink(outside_file, acme_dir / "linked-call.wav")

        resp2 = client.delete("/internal/tenants/acme?database=liwan_acme", headers={ADMIN_TOKEN_HEADER: ADMIN_TOKEN})
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2.json()["recordings_deleted"], 1)
        self.assertFalse((acme_dir / "real-call.wav").exists())
        self.assertTrue(outside_file.is_file())

    def test_purged_tenant_tombstone_blocks_reconciler_ingest_delivery_and_all_routes_across_restarts(self) -> None:
        now = 1_700_000_000
        cdr_dir = self.root / "cdr"
        cdr_dir.mkdir()
        settings = make_settings(self.root, tenants=[self.acme, self.beta], cdr_dir=cdr_dir, admin_token=ADMIN_TOKEN)
        store = FakeCellStore()
        store.sync_tenants([self.acme, self.beta])
        fake_esl = FakeEsl()
        app = create_app(settings, esl_client=EslClient(fake_esl), cell_store=store, clock=lambda: float(now))
        client = TestClient(app)

        # Write historical CDR files on read-only CDR disk for both acme and beta (older than settle window).
        for tenant, uuid in ((self.acme, "cdr-acme-1"), (self.beta, "cdr-beta-1")):
            cdr_file = cdr_dir / f"{uuid}.json"
            cdr_file.write_text(
                json.dumps(
                    {
                        "variables": {
                            "uuid": uuid,
                            "liwan_tenant_id": tenant.tenant_id,
                            "domain_name": tenant.domain,
                            "direction": "inbound",
                            "start_epoch": str(now - 300),
                            "end_epoch": str(now - 200),
                            "duration": "100",
                            "billsec": "90",
                            "hangup_cause": "NORMAL_CLEARING",
                        },
                        "callflow": [
                            {
                                "caller_profile": {
                                    "caller_id_number": "+966500000001",
                                    "destination_number": "1001",
                                    "context": tenant.context,
                                }
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            os.utime(cdr_file, (now - 200, now - 200))

        # Purge acme via the admin endpoint.
        purge_resp = client.delete("/internal/tenants/acme?database=liwan_acme", headers={ADMIN_TOKEN_HEADER: ADMIN_TOKEN})
        self.assertEqual(purge_resp.status_code, 200)

        # Open a brand-new EventQueue handle (simulating container restart) and verify tombstone persists.
        restarted_q = EventQueue(settings.queue_path)
        try:
            self.assertTrue(restarted_q.is_tenant_purged("acme"))
            self.assertFalse(restarted_q.is_tenant_purged("beta"))

            # 1. Reconciler must NOT resurrect acme's historical CDR, while still recovering beta's CDR.
            reconciler = Reconciler(
                restarted_q,
                tenants=settings.tenants,
                cdr_dir=cdr_dir,
                recordings_dir=settings.recordings_dir,
                clock=lambda: float(now),
            )
            recovered = reconciler.run_once()
            self.assertEqual(recovered, 1)
            self.assertEqual([e.tenant_id for e in restarted_q.due(now=now + 10)], ["beta"])

            # 2. EslIngest must ignore events for purged acme.
            ingest = EslIngest(restarted_q, tenants=settings.tenants, recordings_dir=settings.recordings_dir, clock=lambda: float(now))
            ingest.handle(
                {
                    "Event-Name": "CHANNEL_CREATE",
                    "Unique-ID": "live-acme-new",
                    "Channel-Call-UUID": "live-acme-new",
                    "variable_liwan_tenant_id": "acme",
                    "variable_domain_name": self.acme.domain,
                    "Caller-Direction": "inbound",
                    "Caller-Caller-ID-Number": "+966500000001",
                    "Caller-Destination-Number": "1001",
                },
                now=float(now),
            )
            self.assertEqual([e.tenant_id for e in restarted_q.due(now=now + 10)], ["beta"])

            # 3. Delivery must drop any pre-existing event of a purged tenant without posting to Odoo.
            restarted_q.enqueue("acme", {"type": "call.ended"}, now=now)
            post = Recorder([200])
            delivery = Delivery(restarted_q, tenants=settings.tenants, post=post, clock=lambda: float(now))
            self.assertEqual(delivery.run_once(), 1)
            self.assertEqual(len(post.calls), 1)
            self.assertEqual(post.calls[0]["url"], self.beta.odoo_events_url)
            self.assertEqual(restarted_q.due(now=now + 10), [])
        finally:
            restarted_q.close()

        # 4. Private Odoo routes refuse purged acme with 403 even with a valid reverse signature.
        signed = reverse_headers(
            self.acme.reverse_key,
            method="GET",
            path="/lines/info",
            body=b"",
            database=self.acme.database,
            timestamp=now,
        )
        self.assertEqual(client.get("/lines/info", headers=signed).status_code, 403)

        # 5. Public recording token route refuses purged acme with 404.
        tok = recording_token(
            self.acme.reverse_key,
            tenant_id=self.acme.tenant_id,
            call_id="call-1",
            host=self.acme.public_host,
            expires_at=now + 60,
        )
        self.assertEqual(client.get(f"/pbx/recordings/{tok}", headers={"Host": self.acme.public_host}).status_code, 404)

        # 6. mod_xml_curl returns NOT_FOUND_XML for purged acme directory & dialplan.
        xml_dir = client.post(
            "/fs/xml-curl",
            headers={FS_SECRET_HEADER: settings.xml_curl_secret},
            data={"section": "directory", "domain": self.acme.domain, "user": "1001"},
        )
        self.assertEqual(xml_dir.status_code, 200)
        self.assertEqual(xml_dir.text, NOT_FOUND_XML)

        xml_dp = client.post(
            "/fs/xml-curl",
            headers={FS_SECRET_HEADER: settings.xml_curl_secret},
            data={"section": "dialplan", "Caller-Context": self.acme.context, "Caller-Destination-Number": "1001"},
        )
        self.assertEqual(xml_dp.status_code, 200)
        self.assertEqual(xml_dp.text, NOT_FOUND_XML)


if __name__ == "__main__":
    unittest.main()
