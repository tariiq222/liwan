from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path

from fakes import FakeCellStore, make_settings, make_tenant

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.cell_db import CellStoreError  # noqa: E402
from pbx_agent.sessions import SessionManager  # noqa: E402


class SessionManagerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.tenant_a = make_tenant("acme")
        self.tenant_b = make_tenant("beta", events_key=bytes.fromhex("33" * 32), reverse_key=bytes.fromhex("44" * 32))
        self.now = 1700000000.0
        self.settings = make_settings(self.root, tenants=[self.tenant_a, self.tenant_b])
        self.store = FakeCellStore(clock=lambda: self.now)
        self.sessions = SessionManager(self.settings, self.store, clock=lambda: self.now)
        self.addCleanup(self.sessions.close)

    def test_issue_writes_tenant_scoped_session_and_mints_turn_credentials(self) -> None:
        issued = self.sessions.issue(self.tenant_a, "1001", now=self.now)
        self.assertEqual(issued.ws_url, self.tenant_a.public_ws_url)
        self.assertEqual(issued.extension, "1001")
        self.assertTrue(issued.auth_username.startswith("1001-"))
        self.assertEqual(issued.expires_in_seconds, 120)
        self.assertEqual(len(issued.ice_servers), 2)
        self.assertEqual(len(self.store.list_active_sessions("acme", extension="1001", now=self.now)), 1)
        self.assertEqual(len(self.store.list_active_sessions("beta", extension="1001", now=self.now)), 0)

    def test_same_extension_in_two_tenants_stays_completely_isolated(self) -> None:
        a = self.sessions.issue(self.tenant_a, "1001", now=self.now)
        b = self.sessions.issue(self.tenant_b, "1001", now=self.now)
        self.assertEqual(a.ws_url, self.tenant_a.public_ws_url)
        self.assertEqual(b.ws_url, self.tenant_b.public_ws_url)
        self.assertEqual(len(self.sessions.active_sessions("acme", "1001")), 1)
        self.assertEqual(len(self.sessions.active_sessions("beta", "1001")), 1)

        self.sessions.revoke(self.tenant_a, "1001")
        self.assertEqual(len(self.sessions.active_sessions("acme", "1001")), 0)
        self.assertEqual(len(self.store.list_active_sessions("acme", extension="1001", now=self.now)), 0)
        # Tenant B's extension 1001 is completely untouched!
        self.assertEqual(len(self.sessions.active_sessions("beta", "1001")), 1)
        self.assertEqual(len(self.store.list_active_sessions("beta", extension="1001", now=self.now)), 1)

    def test_signed_company_seeds_legacy_extension_atomically_with_session(self):
        self.store.set_extension_active("acme", extension="1001", active=True)
        issued = self.sessions.issue(self.tenant_a, "1001", company_id=7, now=self.now)
        self.assertEqual(self.store.get_extension_company("acme", extension="1001"), 7)
        self.assertEqual(self.store.list_active_sessions("acme", auth_username=issued.auth_username)[0].extension, "1001")
        self.assertIsNone(self.store.get_extension_company("beta", extension="1001"))

    def test_session_cannot_reassign_known_company_or_issue_foreign_credentials(self):
        from pbx_agent.cell_db import SessionOwnershipConflict
        self.store.set_extension_active("acme", extension="1001", active=True, company_id=7)
        with self.assertRaises(SessionOwnershipConflict):
            self.sessions.issue(self.tenant_a, "1001", company_id=8, now=self.now)
        self.assertEqual(self.store.get_extension_company("acme", extension="1001"), 7)
        self.assertEqual(self.store.list_active_sessions("acme", extension="1001"), [])

    def test_rotation_keeps_one_preceding_live_session_and_drops_older(self) -> None:
        first = self.sessions.issue(self.tenant_a, "1001", now=self.now)
        second = self.sessions.issue(self.tenant_a, "1001", now=self.now + 10)
        third = self.sessions.issue(self.tenant_a, "1001", now=self.now + 20)
        rows = self.sessions.active_sessions("acme", "1001")
        usernames = [r["auth_username"] for r in rows]
        self.assertEqual(usernames, [third.auth_username, second.auth_username])
        self.assertNotIn(first.auth_username, usernames)

    def test_db_failure_leaves_the_existing_session_and_a_row_the_reaper_removes(self) -> None:
        first = self.sessions.issue(self.tenant_a, "1001", now=self.now)
        first_id = self.sessions.active_sessions("acme", "1001")[0]["auth_id"]

        self.store.fail_on.add("upsert_extension_session")
        with self.assertRaises(CellStoreError):
            self.sessions.issue(self.tenant_a, "1001", now=self.now + 20)

        self.assertEqual(
            [s.auth_username for s in self.store.list_active_sessions("acme", extension="1001", now=self.now + 20)],
            [first.auth_username],
        )
        self.assertEqual(
            [r["expires_at"] for r in self.sessions.active_sessions("acme", "1001")],
            [self.now + 20, self.now + 120],
        )

        self.store.fail_on.clear()
        self.assertEqual(self.sessions.reap(now=self.now + 20), 1)
        self.assertEqual([r["auth_id"] for r in self.sessions.active_sessions("acme", "1001")], [first_id])
        self.assertEqual(
            [s.auth_username for s in self.store.list_active_sessions("acme", extension="1001", now=self.now + 20)],
            [first.auth_username],
        )

    def test_a_password_in_cell_db_is_already_known_to_the_reaper(self) -> None:
        """A crash right after the cell-db write leaves a session with an expiry, so the reaper still removes it."""

        class Crash(RuntimeError):
            pass

        class CrashingStore(FakeCellStore):
            def upsert_extension_session(self, tenant_id: str, **kwargs) -> None:
                super().upsert_extension_session(tenant_id, **kwargs)
                raise Crash

        store = CrashingStore(clock=lambda: self.now)
        manager = SessionManager(self.settings, store, clock=lambda: self.now)
        self.addCleanup(manager.close)

        with self.assertRaises(Crash):
            manager.issue(self.tenant_a, "1001", now=self.now)

        self.assertEqual(len(store.sessions), 1)
        self.assertEqual(manager.reap(now=self.now + 200), 1)
        self.assertEqual(store.sessions, {})
        self.assertEqual(manager.active_sessions("acme", "1001"), [])

    def test_a_write_that_committed_and_then_reported_failure_is_reaped(self) -> None:
        class LostAnswerStore(FakeCellStore):
            def upsert_extension_session(self, tenant_id: str, **kwargs) -> None:
                super().upsert_extension_session(tenant_id, **kwargs)
                raise CellStoreError("cell database operation failed")

        store = LostAnswerStore(clock=lambda: self.now)
        manager = SessionManager(self.settings, store, clock=lambda: self.now)
        self.addCleanup(manager.close)

        with self.assertRaises(CellStoreError):
            manager.issue(self.tenant_a, "1001", now=self.now)

        self.assertEqual(len(store.sessions), 1)
        self.assertEqual(manager.reap(now=self.now), 1)
        self.assertEqual(store.sessions, {})
        self.assertEqual(manager.active_sessions("acme", "1001"), [])

    def test_reap_drops_expired_sessions_and_defers_on_db_error(self) -> None:
        self.sessions.issue(self.tenant_a, "1001", now=self.now)
        self.sessions.issue(self.tenant_a, "1001", now=self.now + 10)
        # At +45, first session (overlap_until = +40) is expired, second (+130) is live
        self.store.fail_on.add("revoke_extension_sessions")
        self.assertEqual(self.sessions.reap(now=self.now + 45), 0)
        self.assertEqual(len(self.sessions.active_sessions("acme", "1001")), 2)

        self.store.fail_on.clear()
        self.assertEqual(self.sessions.reap(now=self.now + 45), 1)
        self.assertEqual(len(self.sessions.active_sessions("acme", "1001")), 1)
        self.assertEqual(self.sessions.reap(now=self.now + 200), 1)
        self.assertEqual(self.sessions.active_sessions("acme", "1001"), [])

    def test_concurrent_issues_serialize_per_tenant_extension(self) -> None:
        errors: list[Exception] = []

        def worker(tenant):
            try:
                for i in range(5):
                    self.sessions.issue(tenant, "1001", now=self.now + i)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(self.tenant_a,)), threading.Thread(target=worker, args=(self.tenant_b,))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(self.sessions.active_sessions("acme", "1001")), 2)
        self.assertEqual(len(self.sessions.active_sessions("beta", "1001")), 2)


if __name__ == "__main__":
    unittest.main()
