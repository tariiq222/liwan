from __future__ import annotations

import contextlib
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from fakes import FakeCellStore, FakeEsl, make_settings
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.app import _sync_freeswitch_config_when_ready, _wait_http_ready, create_app  # noqa: E402
from pbx_agent.cell_db import CellSchemaError, CellStoreError  # noqa: E402
from pbx_agent.esl import EslClient  # noqa: E402
from pbx_agent.health import DELIVERY_STALE_SECONDS, Liveness, snapshot  # noqa: E402

FRESH_WORKERS = {
    "delivery": {"last_beat_seconds": 0.5, "stale": False},
    "reconcile": {"last_beat_seconds": 10.0, "stale": False},
    "sessions": {"last_beat_seconds": 1.0, "stale": False},
    "uploads": {"last_beat_seconds": 1.0, "stale": False},
}


class HealthTest(unittest.TestCase):
    def _report(self, **overrides):
        params = {
            "cell_id": "cell-1",
            "esl_reachable": True,
            "esl_connected": True,
            "cell_db_reachable": True,
            "tenant_count": 2,
            "recordings_free_bytes": 10**9,
            "recordings_min_free_bytes": 10**8,
            "queue_depth": 0,
            "delivery_last_success_at": None,
            "workers": FRESH_WORKERS,
            "now": 1700000000.0,
        }
        params.update(overrides)
        return snapshot(**params)

    def test_healthy_cell_reports_ok(self) -> None:
        report = self._report()
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["cell_id"], "cell-1")
        self.assertEqual(report["esl"], {"reachable": True, "connected": True})
        self.assertEqual(report["cell_db"], {"reachable": True})
        self.assertEqual(report["tenants"], {"count": 2})
        self.assertEqual(report["recordings"]["pending_uploads"], 0)
        self.assertIn("uploads", report["workers"])

    def test_unreachable_esl_disconnected_stream_or_down_cell_db_degrades(self) -> None:
        self.assertEqual(self._report(esl_reachable=False)["status"], "degraded")
        self.assertEqual(self._report(esl_connected=False)["status"], "degraded")
        self.assertEqual(self._report(cell_db_reachable=False)["status"], "degraded")

    def test_low_storage_stale_backlog_or_stale_worker_degrades(self) -> None:
        self.assertEqual(self._report(recordings_free_bytes=10, recordings_min_free_bytes=100)["status"], "degraded")
        self.assertEqual(self._report(queue_depth=5, delivery_last_success_at=None)["status"], "degraded")
        self.assertEqual(
            self._report(queue_depth=5, delivery_last_success_at=1700000000.0 - DELIVERY_STALE_SECONDS - 1)["status"],
            "degraded",
        )
        self.assertEqual(
            self._report(workers={**FRESH_WORKERS, "sessions": {"last_beat_seconds": 99.0, "stale": True}})["status"],
            "degraded",
        )
        self.assertEqual(
            self._report(workers={**FRESH_WORKERS, "uploads": {"last_beat_seconds": 150.0, "stale": True}})["status"],
            "degraded",
        )
        self.assertEqual(self._report(pending_uploads=None)["status"], "degraded")
        self.assertEqual(self._report(pending_uploads=3)["recordings"]["pending_uploads"], 3)


class BootTest(unittest.TestCase):
    def test_boot_fails_on_an_old_cell_db_schema(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = FakeCellStore()
        app = create_app(make_settings(Path(tmp.name)), EslClient(FakeEsl()), cell_store=store)
        error = CellSchemaError("cell-db has the old schema")
        boot = mock.patch.object(store, "check_schema", side_effect=error)
        with boot, self.assertRaises(CellSchemaError), TestClient(app):
            pass

    def test_boot_fails_while_the_cell_db_schema_cannot_be_checked(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = FakeCellStore()
        store.fail_on.add("check_schema")
        app = create_app(make_settings(Path(tmp.name)), EslClient(FakeEsl()), cell_store=store)
        with self.assertRaises(CellStoreError), TestClient(app):
            pass
        self.assertNotIn("sync_tenants", [name for name, _args in store.calls])


class LivenessTest(unittest.TestCase):
    def test_fresh_vs_stale_worker(self) -> None:
        liveness = Liveness(stale_after=60)
        liveness.beat(1000.0)
        self.assertFalse(liveness.report(1059.0)["stale"])
        self.assertTrue(liveness.report(1061.0)["stale"])


class BootSyncTest(unittest.TestCase):
    def test_sync_waits_for_http_readiness_before_reloading_acl_and_gateways(self) -> None:
        events: list[str] = []
        attempts = [0]

        @contextlib.contextmanager
        def fake_connect(addr: tuple[str, int], _timeout: float):
            attempts[0] += 1
            events.append(f"probe:{addr[0]}:{addr[1]}:{attempts[0]}")
            if attempts[0] < 2:
                raise OSError("not listening yet")
            yield None

        class _TrackingEsl(FakeEsl):
            def __call__(self, cmd: str) -> str:
                events.append(f"esl:{cmd}")
                return super().__call__(cmd)

        fake_esl = _TrackingEsl()
        stop = threading.Event()
        ok = _sync_freeswitch_config_when_ready(
            EslClient(fake_esl),
            "0.0.0.0",
            8601,
            stop,
            wait_ready=lambda h, p, s: _wait_http_ready(h, p, s, timeout=1.0, poll_seconds=0.01, connect=fake_connect),
        )
        self.assertTrue(ok)
        self.assertEqual(
            events,
            [
                "probe:127.0.0.1:8601:1",
                "probe:127.0.0.1:8601:2",
                "esl:reloadacl",
                "esl:sofia profile external rescan",
            ],
        )

    def test_sync_skips_esl_calls_when_stopped_before_http_ready(self) -> None:
        fake_esl = FakeEsl()
        stop = threading.Event()
        stop.set()
        ok = _sync_freeswitch_config_when_ready(EslClient(fake_esl), "127.0.0.1", 8601, stop)
        self.assertFalse(ok)
        self.assertEqual(fake_esl.commands, [])


if __name__ == "__main__":
    unittest.main()
