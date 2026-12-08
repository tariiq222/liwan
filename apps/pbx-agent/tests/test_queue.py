from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.queue import ACKED_RETENTION_SECONDS, LEG_RETENTION_SECONDS, EventQueue  # noqa: E402


class EventQueueTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.queue = EventQueue(Path(self.tmp.name) / "queue.sqlite3")
        self.addCleanup(self.queue.close)

    def test_enqueue_persists_tenant_id_and_stable_event_id(self) -> None:
        eid = self.queue.enqueue("acme", {"database": "liwan_acme", "call": {"linkedid": "c1"}}, now=100)
        due = self.queue.due(now=100)
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0].event_id, eid)
        self.assertEqual(due[0].tenant_id, "acme")
        self.assertEqual(json.loads(due[0].body)["event_id"], eid)

    def test_leg_and_recording_claims_are_scoped_per_tenant(self) -> None:
        self.assertIsNotNone(self.queue.enqueue_for_leg("acme", "leg-1", {"database": "liwan_acme"}, now=100))
        self.assertIsNone(self.queue.enqueue_for_leg("acme", "leg-1", {"database": "liwan_acme"}, now=101))
        # Different tenant can claim the exact same leg id independently
        self.assertIsNotNone(self.queue.enqueue_for_leg("beta", "leg-1", {"database": "liwan_beta"}, now=102))

        self.assertIsNotNone(self.queue.enqueue_for_recording("acme", "call-1", {"database": "liwan_acme"}, now=100))
        self.assertIsNone(self.queue.enqueue_for_recording("acme", "call-1", {"database": "liwan_acme"}, now=101))
        self.assertIsNotNone(self.queue.enqueue_for_recording("beta", "call-1", {"database": "liwan_beta"}, now=102))

    def test_acknowledge_retry_and_prune(self) -> None:
        eid1 = self.queue.enqueue("acme", {"database": "liwan_acme"}, now=100)
        eid2 = self.queue.enqueue("beta", {"database": "liwan_beta"}, now=100)
        self.queue.mark_leg("acme", "old-leg", now=100)
        self.assertEqual(self.queue.depth(), 2)
        self.queue.acknowledge(eid1, now=110)
        self.queue.retry(eid2, attempts=1, next_attempt_at=200)
        self.assertEqual(self.queue.depth(), 1)
        self.assertEqual(self.queue.due(now=150), [])
        self.assertEqual(len(self.queue.due(now=200)), 1)

        events_pruned, legs_pruned, _ = self.queue.prune(now=110 + max(ACKED_RETENTION_SECONDS, LEG_RETENTION_SECONDS) + 1)
        self.assertEqual(events_pruned, 1)
        self.assertEqual(legs_pruned, 1)


if __name__ == "__main__":
    unittest.main()
