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

    def test_a_queue_call_is_one_call_however_many_agents_it_is_offered_to(self) -> None:
        (self.recordings / "acme" / "caller.wav").write_bytes(b"audio")
        domain = {"variable_domain_name": "acme.example.test"}
        caller = {**domain, "Unique-ID": "caller", "variable_liwan_queue_id": "4"}

        def offer(uuid: str, extension: str, name: str) -> dict[str, str]:
            return {
                **domain,
                "Event-Name": name,
                "Unique-ID": uuid,
                "Channel-Call-UUID": uuid,
                "variable_cc_side": "agent",
                "variable_cc_agent": f"{extension}@acme.example.test",
                "variable_cc_member_session_uuid": "caller",
            }

        events = (
            {**domain, "Event-Name": "CHANNEL_CREATE", "Unique-ID": "caller"},
            {**caller, "Event-Name": "CHANNEL_ANSWER"},
            offer("offer-1", "1001", "CHANNEL_CREATE"),
            offer("offer-1", "1001", "CHANNEL_HANGUP_COMPLETE"),
            offer("offer-2", "1002", "CHANNEL_CREATE"),
            offer("offer-2", "1002", "CHANNEL_ANSWER"),
            offer("offer-2", "1002", "CHANNEL_HANGUP_COMPLETE"),
        )
        for event in events:
            self.ingest.handle(event, now=self.now)
        self.assertTrue(self.ingest.live_call("acme", "caller"))
        self.ingest.handle({**caller, "Event-Name": "CHANNEL_HANGUP_COMPLETE"}, now=self.now)

        calls = [json.loads(e.body)["call"] for e in self.queue.due(now=int(self.now))]
        self.assertEqual({call["linkedid"] for call in calls}, {"caller"})
        self.assertEqual([call["state"] for call in calls], ["ringing", "answered", "ended", "ended"])
        self.assertEqual(calls[1]["dialed_exten"], "1002")
        self.assertEqual((calls[3]["recording"], calls[3]["queue_id"]), ("ready", 4))

    def test_a_leg_hung_up_under_its_own_uuid_still_ends_its_call(self) -> None:
        def leg(name: str, uniqueid: str, call: str) -> dict[str, str]:
            return {"Event-Name": name, "Unique-ID": uniqueid, "Channel-Call-UUID": call, "variable_domain_name": "acme.example.test"}

        for callee_ends_first in (True, False):
            with self.subTest(callee_ends_first=callee_ends_first):
                caller, callee = f"caller-{callee_ends_first}", f"callee-{callee_ends_first}"
                (self.recordings / "acme" / f"{caller}.wav").write_bytes(b"audio")
                hangups = [leg("CHANNEL_HANGUP_COMPLETE", callee, callee), leg("CHANNEL_HANGUP_COMPLETE", caller, caller)]
                events = [
                    leg("CHANNEL_CREATE", caller, caller),
                    leg("CHANNEL_CREATE", callee, caller),
                    leg("CHANNEL_ANSWER", callee, caller),
                    *(hangups if callee_ends_first else reversed(hangups)),
                ]
                for event in events:
                    self.ingest.handle(event, now=self.now)
                bodies = [json.loads(e.body)["call"] for e in self.queue.due(now=int(self.now), limit=100)]
                calls = [call for call in bodies if call["uniqueid"] in (caller, callee)]
                self.assertEqual({call["linkedid"] for call in calls}, {caller})
                self.assertEqual([call["linkedid"] for call in calls if call.get("recording") == "ready"], [caller])
                self.assertFalse(self.ingest.live_call("acme", caller))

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
