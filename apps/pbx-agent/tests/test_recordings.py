from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from fakes import FakeEsl, FakeObjectStore, make_bucket, make_tenant

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.esl import EslClient  # noqa: E402
from pbx_agent.object_storage import ObjectStorageError  # noqa: E402
from pbx_agent.queue import EventQueue  # noqa: E402
from pbx_agent.recordings import (  # noqa: E402
    RecordingUploader,
    announce_recording,
    delete_recording,
    delete_tenant_recording,
    handle_call_recording,
    recording_available,
    recording_path,
    recording_usage,
    stop_recordings,
    sweep_recordings,
    tenant_recording_usage_bytes,
)
from pbx_agent.tenants import TenantRegistry  # noqa: E402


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

    def test_sibling_tenant_directory_symlink_is_refused(self) -> None:
        beta_file = self.root / "beta" / "call-1.wav"
        beta_file.write_bytes(b"RIFF-beta-secret")
        (self.root / "acme").rmdir()
        (self.root / "acme").symlink_to(self.root / "beta")

        self.assertIsNone(recording_path(self.root, "acme", "call-1"))
        self.assertEqual(tenant_recording_usage_bytes(self.root, "acme"), 0)
        self.assertFalse(delete_recording(self.root, "acme", "call-1"))
        with self.assertRaises(ValueError):
            recording_usage(self.root, "acme")
        with self.assertRaises(ValueError):
            sweep_recordings(
                self.root,
                make_tenant("acme"),
                older_than=9999999999,
                live_call=lambda _t, _c: False,
                limit=500,
            )
        self.assertTrue(beta_file.exists())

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

    def test_handle_call_recording_and_uploader_lifecycle(self) -> None:
        queue = EventQueue(Path(self.tmp.name) / "queue.sqlite3")
        self.addCleanup(queue.close)
        bucket = make_bucket("acme")
        tenant = make_tenant("acme", recording_storage=bucket)
        tenants = TenantRegistry([tenant])
        store = FakeObjectStore()
        now = [1000.0]
        uploader = RecordingUploader(
            queue,
            tenants=tenants,
            recordings_dir=self.root,
            object_store=store,
            clock=lambda: now[0],
        )

        rec = self.root / "acme" / "call-u1.wav"
        rec.write_bytes(b"RIFF-data")
        ended = {"database": "liwan_acme", "source": "esl", "reconciled": False, "call": {"linkedid": "call-u1", "state": "ended"}}

        # Bucket mode enqueues pending upload without announcing ready or deleting local file
        self.assertIsNone(handle_call_recording(queue, self.root, tenant, ended, now=now[0]))
        self.assertEqual(queue.pending_upload_count(), 1)
        self.assertEqual(queue.depth(), 0)
        self.assertTrue(rec.exists())

        # Failure applies exponential backoff (attempt 0 -> +5s, attempt 1 -> +10s)
        store.fail_on.add("put_file")
        self.assertEqual(uploader.run_once(), 0)
        self.assertTrue(rec.exists())
        self.assertEqual(queue.due_uploads(now=1004), [])
        self.assertEqual(len(queue.due_uploads(now=1005)), 1)

        now[0] = 1005.0
        self.assertEqual(uploader.run_once(), 0)
        self.assertEqual(queue.due_uploads(now=1014), [])
        self.assertEqual(len(queue.due_uploads(now=1015)), 1)

        # Recovery uploads, unlinks local file, announces ready, clears pending row
        store.fail_on.clear()
        now[0] = 1015.0
        self.assertEqual(uploader.run_once(), 1)
        self.assertFalse(rec.exists())
        self.assertEqual(queue.pending_upload_count(), 0)
        self.assertEqual(queue.depth(), 1)
        self.assertEqual(json.loads(queue.due(now=1015)[0].body)["call"]["recording"], "ready")

        # Crash recovery: local file already unlinked, object exists in bucket -> announces ready and marks done
        store.objects[(bucket.endpoint.lower(), bucket.bucket.lower(), "call-crash")] = b"RIFF-crash"
        ended_crash = {"database": "liwan_acme", "source": "esl", "reconciled": False, "call": {"linkedid": "call-crash", "state": "ended"}}
        queue.enqueue_upload("acme", "call-crash", ended_crash, now=1020)
        now[0] = 1020.0
        self.assertEqual(uploader.run_once(), 1)
        self.assertEqual(queue.pending_upload_count(), 0)
        self.assertEqual(queue.depth(), 2)

        # Missing in both local and bucket -> cleans up pending row without announcing
        ended_gone = {"database": "liwan_acme", "source": "esl", "reconciled": False, "call": {"linkedid": "call-gone", "state": "ended"}}
        queue.enqueue_upload("acme", "call-gone", ended_gone, now=1025)
        now[0] = 1025.0
        self.assertEqual(uploader.run_once(), 0)
        self.assertEqual(queue.pending_upload_count(), 0)
        self.assertEqual(queue.depth(), 2)

        # recording_available and delete_tenant_recording check both local and remote and propagate OCI errors
        self.assertTrue(recording_available(self.root, tenant, "call-u1", store))
        self.assertFalse(recording_available(self.root, tenant, "call-absent", store))
        self.assertTrue(delete_tenant_recording(self.root, tenant, "call-u1", object_store=store, queue=queue))
        self.assertFalse(recording_available(self.root, tenant, "call-u1", store))

        store.fail_on.add("delete")
        with self.assertRaises(ObjectStorageError):
            delete_tenant_recording(self.root, tenant, "call-crash", object_store=store, queue=queue)

    def test_in_flight_cancel_during_upload_emits_no_ready_and_deletes_remote(self) -> None:
        queue = EventQueue(Path(self.tmp.name) / "race_queue.sqlite3")
        self.addCleanup(queue.close)
        bucket = make_bucket("acme")
        tenant = make_tenant("acme", recording_storage=bucket)
        tenants = TenantRegistry([tenant])
        rec = self.root / "acme" / "call-race.wav"
        rec.write_bytes(b"RIFF-race-audio")
        ended = {"database": "liwan_acme", "source": "esl", "reconciled": False, "call": {"linkedid": "call-race", "state": "ended"}}
        handle_call_recording(queue, self.root, tenant, ended, now=2000.0)

        class _CancellingObjectStore(FakeObjectStore):
            def put_file(self, bucket_cfg, call_id, local_path) -> None:
                super().put_file(bucket_cfg, call_id, local_path)
                # Simulate delete/stop cancelling pending_uploads while PUT was in flight
                queue.cancel_upload("acme", call_id)

        store = _CancellingObjectStore()
        uploader = RecordingUploader(
            queue,
            tenants=tenants,
            recordings_dir=self.root,
            object_store=store,
            clock=lambda: 2000.0,
        )
        self.assertEqual(uploader.run_once(), 0)
        self.assertEqual(queue.depth(), 0)
        self.assertEqual(queue.pending_upload_count(), 0)
        self.assertNotIn((bucket.endpoint.lower(), bucket.bucket.lower(), "call-race"), store.objects)
        self.assertFalse(rec.exists())
        self.assertIn("delete", [c["op"] for c in store.calls])

    def test_delete_failure_preserves_pending_upload_and_local_file(self) -> None:
        queue = EventQueue(Path(self.tmp.name) / "del_fail_queue.sqlite3")
        self.addCleanup(queue.close)
        bucket = make_bucket("acme")
        tenant = make_tenant("acme", recording_storage=bucket)
        rec = self.root / "acme" / "call-keep.wav"
        rec.write_bytes(b"RIFF-keep-audio")
        ended = {"database": "liwan_acme", "source": "esl", "reconciled": False, "call": {"linkedid": "call-keep", "state": "ended"}}
        handle_call_recording(queue, self.root, tenant, ended, now=3000.0)

        store = FakeObjectStore(fail_on={"delete"})
        with self.assertRaises(ObjectStorageError):
            delete_tenant_recording(self.root, tenant, "call-keep", object_store=store, queue=queue)

        self.assertEqual(queue.pending_upload_count(), 1)
        self.assertTrue(rec.exists())


if __name__ == "__main__":
    unittest.main()
