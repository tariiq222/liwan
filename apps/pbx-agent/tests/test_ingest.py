from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from fakes import make_tenant

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.ingest import LIVE_LEG_WINDOW_SECONDS, EslIngest  # noqa: E402
from pbx_agent.queue import EventQueue  # noqa: E402
from pbx_agent.tenants import TenantRegistry  # noqa: E402


class EslIngestTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.recordings = self.root / "recordings"
        (self.recordings / "acme").mkdir(parents=True)
        (self.recordings / "beta").mkdir(parents=True)
        self.queue = EventQueue(self.root / "queue.sqlite3")
        self.addCleanup(self.queue.close)
        self.now = 1700000000.0
        self.tenants = TenantRegistry(
            [
                make_tenant("acme"),
                make_tenant("beta", events_key=bytes.fromhex("33" * 32), reverse_key=bytes.fromhex("44" * 32)),
            ]
        )
        self.ingest = EslIngest(self.queue, tenants=self.tenants, recordings_dir=self.recordings, clock=lambda: self.now)

    def test_routes_events_strictly_by_domain_and_drops_unknown_or_conflicting(self) -> None:
        self.ingest.handle(
            {
                "Event-Name": "CHANNEL_CREATE",
                "Unique-ID": "u-a",
                "Channel-Call-UUID": "c-a",
                "variable_domain_name": "acme.example.test",
                "Caller-Context": "tenant_acme",
            },
            now=self.now,
        )
        # Unknown domain is dropped
        self.ingest.handle(
            {
                "Event-Name": "CHANNEL_CREATE",
                "Unique-ID": "u-ghost",
                "Channel-Call-UUID": "c-ghost",
                "variable_domain_name": "evil.example.test",
            },
            now=self.now,
        )
        # Conflicting domain vs context is dropped (fail closed!)
        self.ingest.handle(
            {
                "Event-Name": "CHANNEL_CREATE",
                "Unique-ID": "u-spoof",
                "Channel-Call-UUID": "c-spoof",
                "variable_domain_name": "acme.example.test",
                "Caller-Context": "tenant_beta",
            },
            now=self.now,
        )

        due = self.queue.due(now=int(self.now))
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0].tenant_id, "acme")
        self.assertEqual(json.loads(due[0].body)["database"], "liwan_acme")

    def test_live_call_tracking_and_recording_announcement_are_scoped_per_tenant(self) -> None:
        (self.recordings / "acme" / "shared-call").with_suffix(".wav").write_bytes(b"audio-a")
        self.ingest.handle(
            {"Event-Name": "CHANNEL_CREATE", "Unique-ID": "leg-1", "Channel-Call-UUID": "shared-call", "variable_domain_name": "acme.example.test"},
            now=self.now,
        )
        self.assertTrue(self.ingest.live_call("acme", "shared-call"))
        self.assertFalse(self.ingest.live_call("beta", "shared-call"))

        self.ingest.handle(
            {
                "Event-Name": "CHANNEL_HANGUP_COMPLETE",
                "Unique-ID": "leg-1",
                "Channel-Call-UUID": "shared-call",
                "variable_domain_name": "acme.example.test",
            },
            now=self.now + 5,
        )
        self.assertFalse(self.ingest.live_call("acme", "shared-call"))
        due = self.queue.due(now=int(self.now + 10))
        bodies = [json.loads(e.body) for e in due]
        self.assertEqual(len(bodies), 3)  # ringing, ended, recording ready
        self.assertEqual(bodies[2]["call"]["recording"], "ready")

    def test_live_window_expires_and_reconnect_clears(self) -> None:
        self.ingest.handle(
            {"Event-Name": "CHANNEL_CREATE", "Unique-ID": "leg-a", "Channel-Call-UUID": "call-a", "variable_domain_name": "acme.example.test"},
            now=self.now,
        )
        self.now += LIVE_LEG_WINDOW_SECONDS - 1
        self.assertTrue(self.ingest.live_call("acme", "call-a"))
        self.now += 2
        self.assertFalse(self.ingest.live_call("acme", "call-a"))

        self.ingest.handle(
            {"Event-Name": "CHANNEL_CREATE", "Unique-ID": "leg-b", "Channel-Call-UUID": "call-b", "variable_domain_name": "acme.example.test"},
            now=self.now,
        )
        self.ingest.stream_connected()
        self.assertFalse(self.ingest.live_call("acme", "call-b"))


if __name__ == "__main__":
    unittest.main()
