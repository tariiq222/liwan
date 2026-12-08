from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from fakes import FakeEsl, make_tenant

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.esl import EslClient  # noqa: E402
from pbx_agent.queue import EventQueue  # noqa: E402
from pbx_agent.recordings import (  # noqa: E402
    announce_recording,
    delete_recording,
    recording_path,
    stop_recordings,
    tenant_recording_usage_bytes,
)


class RecordingsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "recordings"
        self.root.mkdir()
        (self.root / "acme").mkdir()
        (self.root / "beta").mkdir()

    def test_recording_path_isolates_tenants_and_blocks_traversal_and_symlinks(self) -> None:
        acme_file = self.root / "acme" / "call-1.wav"
        beta_file = self.root / "beta" / "call-1.wav"
        acme_file.write_bytes(b"RIFF-acme")
        beta_file.write_bytes(b"RIFF-beta")

        self.assertEqual(recording_path(self.root, "acme", "call-1"), acme_file.resolve())
        self.assertEqual(recording_path(self.root, "beta", "call-1"), beta_file.resolve())
        self.assertIsNone(recording_path(self.root, "acme", "../beta/call-1"))
        self.assertIsNone(recording_path(self.root, "../beta", "call-1"))

        escaped = self.root / "acme" / "sneaky.wav"
        escaped.symlink_to(beta_file)
        self.assertIsNone(recording_path(self.root, "acme", "sneaky"))

    def test_tenant_recording_usage_bytes_counts_only_regular_files_of_that_tenant(self) -> None:
        (self.root / "acme" / "a1.wav").write_bytes(b"12345")
        (self.root / "acme" / "a2.wav").write_bytes(b"1234567890")
        (self.root / "beta" / "b1.wav").write_bytes(b"x" * 100)
        (self.root / "acme" / "link.wav").symlink_to(self.root / "beta" / "b1.wav")

        self.assertEqual(tenant_recording_usage_bytes(self.root, "acme"), 15)
        self.assertEqual(tenant_recording_usage_bytes(self.root, "beta"), 100)
        self.assertEqual(tenant_recording_usage_bytes(self.root, "unknown"), 0)

    def test_stop_recordings_only_stops_and_deletes_requested_tenant(self) -> None:
        tenant_a = make_tenant("acme")
        (self.root / "acme" / "call-a.wav").write_bytes(b"acme-audio")
        (self.root / "beta" / "call-b.wav").write_bytes(b"beta-audio")

        channels_json = json.dumps(
            {
                "row_count": 2,
                "rows": [
                    {"uuid": "chan-a", "call_uuid": "call-a", "domain": "acme.example.test", "context": "tenant_acme"},
                    {"uuid": "chan-b", "call_uuid": "call-b", "domain": "beta.example.test", "context": "tenant_beta"},
                ],
            }
        )
        fake_esl = FakeEsl({"show channels as json": channels_json})
        stopped = stop_recordings(EslClient(fake_esl), self.root, tenant_a)
        self.assertEqual(stopped, ["call-a"])
        self.assertIn("uuid_record chan-a stop all", fake_esl.commands)
        self.assertNotIn("uuid_record chan-b stop all", fake_esl.commands)
        self.assertFalse((self.root / "acme" / "call-a.wav").exists())
        self.assertTrue((self.root / "beta" / "call-b.wav").exists())

    def test_delete_and_announce_recording_are_scoped_per_tenant(self) -> None:
        queue = EventQueue(Path(self.tmp.name) / "queue.sqlite3")
        self.addCleanup(queue.close)
        (self.root / "acme" / "call-1.wav").write_bytes(b"audio")
        ended = {"database": "liwan_acme", "source": "esl", "reconciled": False, "call": {"linkedid": "call-1", "state": "ended"}}
        self.assertIsNotNone(announce_recording(queue, self.root, "acme", ended, now=100.0))
        self.assertIsNone(announce_recording(queue, self.root, "acme", ended, now=101.0))
        self.assertIsNone(announce_recording(queue, self.root, "beta", ended, now=101.0))
        self.assertTrue(delete_recording(self.root, "acme", "call-1"))
        self.assertFalse(delete_recording(self.root, "acme", "call-1"))


if __name__ == "__main__":
    unittest.main()
