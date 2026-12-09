from __future__ import annotations

import http.client
import sys
import tempfile
import unittest
from pathlib import Path

from fakes import Recorder, make_tenant

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.delivery import (  # noqa: E402
    BACKOFF_MAX_SECONDS,
    BATCH_SIZE,
    REQUEST_TIMEOUT_SECONDS,
    WORKER_STALE_SECONDS,
    Delivery,
    backoff_seconds,
)
from pbx_agent.queue import EventQueue  # noqa: E402
from pbx_agent.signing import EVENT_SIGNATURE_HEADER, EVENT_TIMESTAMP_HEADER, event_signature  # noqa: E402
from pbx_agent.tenants import TenantRegistry  # noqa: E402

KEY_A = bytes.fromhex("11" * 32)
KEY_B = bytes.fromhex("22" * 32)


class DeliveryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.queue = EventQueue(Path(self.tmp.name) / "queue.sqlite3")
        self.addCleanup(self.queue.close)
        self.tenant_a = make_tenant("acme", events_key=KEY_A, reverse_key=bytes.fromhex("33" * 32))
        self.tenant_b = make_tenant("beta", events_key=KEY_B, reverse_key=bytes.fromhex("44" * 32))
        self.tenants = TenantRegistry([self.tenant_a, self.tenant_b])

    def test_posts_each_event_to_its_own_tenant_url_signed_with_its_own_key(self) -> None:
        self.queue.enqueue("acme", {"database": "liwan_acme", "call": {"linkedid": "a1"}}, now=100)
        self.queue.enqueue("beta", {"database": "liwan_beta", "call": {"linkedid": "b1"}}, now=100)
        recorder = Recorder([200, 200])
        delivery = Delivery(self.queue, tenants=self.tenants, post=recorder, clock=lambda: 100.0)
        self.assertEqual(delivery.run_once(), 2)
        self.assertEqual(self.queue.depth(), 0)
        self.assertEqual(len(recorder.calls), 2)

        call_a, call_b = recorder.calls
        self.assertEqual(call_a["url"], self.tenant_a.odoo_events_url)
        self.assertEqual(call_a["headers"][EVENT_SIGNATURE_HEADER], event_signature(KEY_A, 100, call_a["body"]))
        self.assertEqual(call_b["url"], self.tenant_b.odoo_events_url)
        self.assertEqual(call_b["headers"][EVENT_SIGNATURE_HEADER], event_signature(KEY_B, 100, call_b["body"]))
        self.assertNotEqual(call_b["headers"][EVENT_SIGNATURE_HEADER], event_signature(KEY_A, 100, call_b["body"]))

    def test_unknown_tenant_row_is_deferred_and_never_sent_to_another_tenant(self) -> None:
        self.queue.enqueue("ghost", {"database": "liwan_ghost"}, now=100)
        recorder = Recorder([])
        delivery = Delivery(self.queue, tenants=self.tenants, post=recorder, clock=lambda: 100.0)
        self.assertEqual(delivery.run_once(), 0)
        self.assertEqual(recorder.calls, [])
        self.assertEqual(self.queue.depth(), 1)

    def test_retries_every_failure_class_with_same_body_and_fresh_timestamp(self) -> None:
        self.queue.enqueue("acme", {"database": "liwan_acme", "call": {"linkedid": "c1"}}, now=100)
        now = [100.0]
        recorder = Recorder([500, ConnectionRefusedError("down"), http.client.BadStatusLine(""), 200])
        delivery = Delivery(self.queue, tenants=self.tenants, post=recorder, clock=lambda: now[0])

        self.assertEqual(delivery.run_once(), 0)
        now[0] += 10
        self.assertEqual(delivery.run_once(), 0)
        now[0] += 20
        self.assertEqual(delivery.run_once(), 0)
        now[0] += 40
        self.assertEqual(delivery.run_once(), 1)
        self.assertEqual(self.queue.depth(), 0)
        bodies = {call["body"] for call in recorder.calls}
        self.assertEqual(len(bodies), 1)
        timestamps = [call["headers"][EVENT_TIMESTAMP_HEADER] for call in recorder.calls]
        self.assertEqual(len(set(timestamps)), 4)

    def test_backoff_and_stale_bounds(self) -> None:
        self.assertEqual(backoff_seconds(0), 0)
        self.assertEqual(backoff_seconds(1), 2)
        self.assertEqual(backoff_seconds(2), 4)
        self.assertEqual(backoff_seconds(20), BACKOFF_MAX_SECONDS)
        self.assertGreater(WORKER_STALE_SECONDS, BATCH_SIZE * REQUEST_TIMEOUT_SECONDS)


if __name__ == "__main__":
    unittest.main()
