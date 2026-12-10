from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from fakes import make_tenant

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.queue import EventQueue  # noqa: E402
from pbx_agent.reconcile import LIVE_RACE_SETTLE_SECONDS, Reconciler  # noqa: E402
from pbx_agent.tenants import TenantRegistry  # noqa: E402


def write_cdr(path: Path, payload: dict, *, mtime: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    os.utime(path, (mtime, mtime))


class ReconcilerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cdr_dir = self.root / "cdr"
        self.cdr_dir.mkdir()
        self.recordings = self.root / "recordings"
        (self.recordings / "acme").mkdir(parents=True)
        (self.recordings / "beta").mkdir(parents=True)
        self.queue = EventQueue(self.root / "queue.sqlite3")
        self.addCleanup(self.queue.close)
        self.now = 1700001000.0
        self.tenants = TenantRegistry(
            [
                make_tenant("acme"),
                make_tenant("beta", events_key=bytes.fromhex("33" * 32), reverse_key=bytes.fromhex("44" * 32)),
            ]
        )
        self.reconciler = Reconciler(
            self.queue,
            tenants=self.tenants,
            cdr_dir=self.cdr_dir,
            recordings_dir=self.recordings,
            clock=lambda: self.now,
        )

    def test_recovers_missed_cdr_once_and_announces_recording(self) -> None:
        (self.recordings / "acme" / "call-1.wav").write_bytes(b"wav")
        cdr = {
            "variables": {
                "uuid": "leg-1",
                "call_uuid": "call-1",
                "domain_name": "acme.example.test",
                "liwan_tenant_id": "acme",
                "direction": "outbound",
                "start_epoch": str(int(self.now - 200)),
                "answer_epoch": str(int(self.now - 190)),
                "end_epoch": str(int(self.now - 120)),
            },
            "callflow": [{"caller_profile": {"context": "tenant_acme", "caller_id_number": "1001", "destination_number": "+966501234567"}}],
        }
        write_cdr(self.cdr_dir / "acme" / "leg-1.json", cdr, mtime=self.now - 120)

        self.assertEqual(self.reconciler.run_once(), 1)
        # Second pass is idempotent
        self.assertEqual(self.reconciler.run_once(), 0)

        due = self.queue.due(now=int(self.now))
        self.assertEqual(len(due), 2)
        self.assertEqual(due[0].tenant_id, "acme")
        body0 = json.loads(due[0].body)
        self.assertEqual(body0["source"], "cdr")
        self.assertTrue(body0["reconciled"])
        body1 = json.loads(due[1].body)
        self.assertEqual(body1["call"]["recording"], "ready")

    def test_recovers_a_queue_call_from_the_callers_cdr_and_ignores_offered_legs(self) -> None:
        shared = {"domain_name": "acme.example.test", "end_epoch": str(int(self.now - 120))}
        caller = {
            **shared,
            "uuid": "caller",
            "liwan_line_id": "7",
            "liwan_queue_id": "4",
            "liwan_queue_joined_epoch": str(int(self.now - 200)),
            "liwan_queue_left_epoch": str(int(self.now - 170)),
            "cc_cause": "answered",
            "cc_agent": "1001@acme.example.test",
        }
        offer = {**shared, "uuid": "offer", "cc_side": "agent", "cc_member_session_uuid": "caller"}
        write_cdr(self.cdr_dir / "caller.json", {"variables": caller}, mtime=self.now - 120)
        write_cdr(self.cdr_dir / "offer.json", {"variables": offer}, mtime=self.now - 120)

        self.assertEqual(self.reconciler.run_once(), 1)
        [event] = self.queue.due(now=int(self.now))
        call = json.loads(event.body)["call"]
        self.assertEqual(
            (call["linkedid"], call["line_id"], call["queue_id"], call["wait_seconds"], call["queue_outcome"]),
            ("caller", 7, 4, 30, "answered"),
        )
        self.assertEqual(call["dialed_exten"], "1001")

    def test_skips_fresh_cdr_already_seen_leg_and_mismatched_tenant_subdir(self) -> None:
        fresh = {
            "variables": {
                "uuid": "fresh-leg",
                "call_uuid": "fresh-call",
                "domain_name": "acme.example.test",
                "end_epoch": str(int(self.now - 10)),
            }
        }
        write_cdr(self.cdr_dir / "fresh.json", fresh, mtime=self.now - (LIVE_RACE_SETTLE_SECONDS - 5))

        # Already marked by live ESL
        self.queue.mark_leg("acme", "seen-leg", now=int(self.now - 100))
        seen = {
            "variables": {
                "uuid": "seen-leg",
                "call_uuid": "seen-call",
                "domain_name": "acme.example.test",
                "end_epoch": str(int(self.now - 120)),
            }
        }
        write_cdr(self.cdr_dir / "seen.json", seen, mtime=self.now - 120)

        # Mismatch: placed in beta/ subdir but claims acme domain
        mismatch = {
            "variables": {
                "uuid": "spoof-leg",
                "call_uuid": "spoof-call",
                "domain_name": "acme.example.test",
                "end_epoch": str(int(self.now - 120)),
            }
        }
        write_cdr(self.cdr_dir / "beta" / "spoof.json", mismatch, mtime=self.now - 120)

        self.assertEqual(self.reconciler.run_once(), 0)
        self.assertEqual(self.queue.depth(), 0)


if __name__ == "__main__":
    unittest.main()
