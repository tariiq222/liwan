"""Tests for private control-plane tenant purge route (``DELETE /internal/tenants/{tenant_id}``)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from fakes import FakeCellStore, FakeEsl, make_settings, make_tenant
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.admin_routes import ADMIN_TOKEN_HEADER  # noqa: E402
from pbx_agent.app import create_app  # noqa: E402
from pbx_agent.esl import EslClient  # noqa: E402
from pbx_agent.ingest import EslIngest  # noqa: E402
from pbx_agent.queue import EventQueue  # noqa: E402
from pbx_agent.sessions import SessionManager  # noqa: E402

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
                routes=[("+966112223333", "1001")],
            )
            store.upsert_recording_config(tenant.tenant_id, policy="always", announce=True)

        # Populate SQLite EventQueue + SessionManager + live legs + local recording files for both tenants.
        q = EventQueue(settings.queue_path)
        sess = SessionManager(settings, store, clock=lambda: float(now))
        try:
            for tenant in (self.acme, self.beta):
                q.enqueue_for_leg(tenant.tenant_id, "leg-1", {"type": "call"}, now=now)
                q.enqueue_for_recording(tenant.tenant_id, "call-1", {"type": "rec"}, now=now)
                q.enqueue_upload(tenant.tenant_id, "call-2", {"call": {"linkedid": "call-2"}}, now=now)
                sess.issue(tenant, "1001", now=float(now))
                ingest._live.started(tenant.tenant_id, f"live-{tenant.tenant_id}", now=float(now))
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


if __name__ == "__main__":
    unittest.main()
