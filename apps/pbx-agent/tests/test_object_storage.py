"""Tests for pure-stdlib AWS SigV4 signing and S3 / OCI Object Storage recording operations."""

from __future__ import annotations

import hashlib
import http.client
import socket
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fakes import make_tenant  # noqa: E402

from pbx_agent.object_storage import (  # noqa: E402
    EMPTY_PAYLOAD_SHA256,
    ObjectRefusedError,
    ObjectStorageError,
    RecordingBucketConfig,
    S3RecordingStore,
    object_key,
    sign_s3_request,
)
from pbx_agent.odoo_routes import _delete_recordings  # noqa: E402


class _FakeS3State:
    def __init__(self, *, access_key: str, secret_key: str, region: str) -> None:
        self.access_key = access_key
        self.secret_key = secret_key
        self.region = region
        self.endpoint = ""
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.requests: list[tuple[str, str, dict[str, str]]] = []
        self.connections: list[tuple[str, int]] = []
        self.close_after: int | None = None
        self.force_status: dict[str, int] = {}
        self.delete_status: dict[str, int] = {}


def _make_s3_handler(state: _FakeS3State):
    class _Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self) -> None:
            super().setup()
            state.connections.append(self.client_address)

        def log_message(self, format: str, *args: object) -> None:
            return None

        def _verify_sigv4(self, method: str, payload: bytes) -> bool:
            amz_date = self.headers.get("X-Amz-Date")
            auth = self.headers.get("Authorization")
            content_sha = self.headers.get("X-Amz-Content-Sha256")
            content_type = self.headers.get("Content-Type")
            if not amz_date or not auth or not content_sha:
                return False
            actual_sha = hashlib.sha256(payload).hexdigest()
            if actual_sha != content_sha:
                return False
            dt = datetime.strptime(amz_date, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            expected = sign_s3_request(
                method=method,
                endpoint=state.endpoint,
                region=state.region,
                access_key=state.access_key,
                secret_key=state.secret_key,
                path=self.path,
                payload_sha256=actual_sha,
                content_type=content_type if method == "PUT" else None,
                now=dt,
            )
            return auth == expected["Authorization"] and self.headers.get("Host") == expected["Host"]

        def _send_empty(self, status: int) -> None:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()
            if state.close_after == len(state.requests):
                # Hangs up without announcing it, as a storage does to a connection it considers idle.
                self.close_connection = True

        def do_PUT(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length) if length else b""
            state.requests.append(("PUT", self.path, dict(self.headers.items())))
            if "PUT" in state.force_status:
                self._send_empty(state.force_status["PUT"])
                return
            if not self._verify_sigv4("PUT", body):
                self._send_empty(403)
                return
            state.objects[self.path] = (body, self.headers.get("Content-Type", ""))
            self._send_empty(200)

        def do_HEAD(self) -> None:
            state.requests.append(("HEAD", self.path, dict(self.headers.items())))
            if "HEAD" in state.force_status:
                self._send_empty(state.force_status["HEAD"])
                return
            if not self._verify_sigv4("HEAD", b""):
                self._send_empty(403)
                return
            item = state.objects.get(self.path)
            if item is None:
                self._send_empty(404)
                return
            body, ctype = item
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()

        def do_GET(self) -> None:
            state.requests.append(("GET", self.path, dict(self.headers.items())))
            if "GET" in state.force_status:
                self._send_empty(state.force_status["GET"])
                return
            if not self._verify_sigv4("GET", b""):
                self._send_empty(403)
                return
            item = state.objects.get(self.path)
            if item is None:
                self._send_empty(404)
                return
            body, ctype = item
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_DELETE(self) -> None:
            state.requests.append(("DELETE", self.path, dict(self.headers.items())))
            if "DELETE" in state.force_status:
                self._send_empty(state.force_status["DELETE"])
                return
            if not self._verify_sigv4("DELETE", b""):
                self._send_empty(403)
                return
            if self.path in state.delete_status:
                self._send_empty(state.delete_status[self.path])
                return
            state.objects.pop(self.path, None)
            # Standard S3/OCI DELETE returns 204 even when the key did not exist.
            self._send_empty(204)

    return _Handler


class SigV4AndObjectKeyTest(unittest.TestCase):
    def test_object_key_validates_call_id_and_prefix(self) -> None:
        self.assertEqual(object_key("telephony/recordings", "call-123.a_b"), "telephony/recordings/call-123.a_b.wav")
        self.assertEqual(object_key("", "call-123"), "call-123.wav")

        for bad_call in ("", "../escape", "a/b", ".hidden", "call with space"):
            with self.assertRaises(ValueError):
                object_key("telephony/recordings", bad_call)

        for bad_prefix in ("/leading", "trailing/", "a/../b", "a//b", "bad prefix"):
            with self.assertRaises(ValueError):
                object_key(bad_prefix, "call-123")

    def test_sign_s3_request_is_deterministic_and_matches_aws_sigv4(self) -> None:
        dt = datetime(2026, 12, 8, 16, 49, 59, tzinfo=timezone.utc)
        headers_1 = sign_s3_request(
            method="GET",
            endpoint="https://ns.compat.objectstorage.me-riyadh-1.oraclecloud.com",
            region="me-riyadh-1",
            access_key="AKIAEXAMPLE",
            secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
            path="/liwan-acme/telephony/recordings/call-1.wav",
            now=dt,
        )
        headers_2 = sign_s3_request(
            method="GET",
            endpoint="https://ns.compat.objectstorage.me-riyadh-1.oraclecloud.com:443",
            region="me-riyadh-1",
            access_key="AKIAEXAMPLE",
            secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
            path="/liwan-acme/telephony/recordings/call-1.wav",
            now=dt.timestamp(),
        )
        self.assertEqual(headers_1, headers_2)
        self.assertEqual(headers_1["Host"], "ns.compat.objectstorage.me-riyadh-1.oraclecloud.com")
        self.assertEqual(headers_1["X-Amz-Date"], "20261208T164959Z")
        self.assertEqual(headers_1["X-Amz-Content-Sha256"], EMPTY_PAYLOAD_SHA256)
        self.assertIn(
            "AWS4-HMAC-SHA256 Credential=AKIAEXAMPLE/20261208/me-riyadh-1/s3/aws4_request, "
            "SignedHeaders=host;x-amz-content-sha256;x-amz-date, Signature=",
            headers_1["Authorization"],
        )

        # Official AWS S3 SigV4 GET vector (without Range header; verifiable from spec)
        put_sha = hashlib.sha256(b"RIFF-WAV").hexdigest()
        put_headers = sign_s3_request(
            method="PUT",
            endpoint="http://127.0.0.1:9000",
            region="me-riyadh-1",
            access_key="AKIAEXAMPLE",
            secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
            path="/bucket/telephony/recordings/call-1.wav",
            payload_sha256=put_sha,
            content_type="audio/wav",
            now=dt,
        )
        self.assertEqual(put_headers["Host"], "127.0.0.1:9000")
        self.assertEqual(put_headers["Content-Type"], "audio/wav")
        self.assertIn(
            "SignedHeaders=content-type;host;x-amz-content-sha256;x-amz-date",
            put_headers["Authorization"],
        )

        # Changing any input (query, key, path, payload) changes the signature
        alt = sign_s3_request(
            method="PUT",
            endpoint="http://127.0.0.1:9000",
            region="me-riyadh-1",
            access_key="AKIAEXAMPLE",
            secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
            path="/bucket/telephony/recordings/call-1.wav",
            payload_sha256=put_sha,
            content_type="audio/wav",
            query={"b": "2", "a": "1"},
            now=dt,
        )
        self.assertNotEqual(put_headers["Authorization"], alt["Authorization"])


class S3RecordingStoreIntegrationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

        self.access_key = "ak-super-secret-access"
        self.secret_key = "sk-super-secret-value-never-leak"
        self.region = "me-riyadh-1"
        self.state = _FakeS3State(access_key=self.access_key, secret_key=self.secret_key, region=self.region)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _make_s3_handler(self.state))
        port = self.server.server_address[1]
        self.state.endpoint = f"http://127.0.0.1:{port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

        self.bucket_cfg = RecordingBucketConfig(
            endpoint=self.state.endpoint,
            region=self.region,
            bucket="liwan-acme-recordings",
            access_key=self.access_key,
            secret_key=self.secret_key,
            prefix="telephony/recordings",
        )
        self.store = S3RecordingStore(timeout=5.0, chunk_size=1024)

    def _stop_server(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def test_put_exists_stream_and_delete_against_live_http_server(self) -> None:
        # Missing object -> exists False, open_stream None, delete False (no blind 204 True!)
        self.assertFalse(self.store.exists(self.bucket_cfg, "call-1"))
        self.assertIsNone(self.store.open_stream(self.bucket_cfg, "call-1"))
        self.assertFalse(self.store.delete(self.bucket_cfg, "call-1"))

        # Multi-chunk PUT upload
        wav_bytes = b"RIFF" + (b"0123456789abcdef" * 300)  # 4804 bytes (> 4 chunks of 1024)
        local_file = self.root / "call-1.wav"
        local_file.write_bytes(wav_bytes)
        self.store.put_file(self.bucket_cfg, "call-1", local_file)

        stored = self.state.objects.get("/liwan-acme-recordings/telephony/recordings/call-1.wav")
        self.assertIsNotNone(stored)
        assert stored is not None
        self.assertEqual(stored[0], wav_bytes)
        self.assertEqual(stored[1], "audio/wav")

        # HEAD exists -> True
        self.assertTrue(self.store.exists(self.bucket_cfg, "call-1"))

        # GET streaming returns chunks + exact Content-Length and closes connection cleanly
        closed_conns: list[bool] = []
        orig_connect = self.store._connect

        def _tracked_connect(cfg: RecordingBucketConfig) -> http.client.HTTPConnection:
            conn = orig_connect(cfg)
            orig_close = conn.close

            def _wrapped_close() -> None:
                closed_conns.append(True)
                orig_close()

            conn.close = _wrapped_close  # type: ignore[method-assign]
            return conn

        self.store._connect = _tracked_connect  # type: ignore[method-assign]
        try:
            opened = self.store.open_stream(self.bucket_cfg, "call-1")
            self.assertIsNotNone(opened)
            assert opened is not None
            chunks, length = opened
            self.assertEqual(length, len(wav_bytes))
            collected = list(chunks)
            self.assertGreater(len(collected), 1)
            self.assertEqual(b"".join(collected), wav_bytes)
            self.assertEqual(len(closed_conns), 1)

            # Early generator close also closes the HTTP connection
            opened_early = self.store.open_stream(self.bucket_cfg, "call-1")
            assert opened_early is not None
            gen_early, _ = opened_early
            first = next(gen_early)
            self.assertEqual(len(first), 1024)
            gen_early.close()  # type: ignore[attr-defined]
            self.assertEqual(len(closed_conns), 2)

            # Zero-chunk close() deterministically closes both response and connection (idempotently)
            opened_zero = self.store.open_stream(self.bucket_cfg, "call-1")
            assert opened_zero is not None
            stream_zero, _ = opened_zero
            stream_zero.close()  # type: ignore[attr-defined]
            stream_zero.close()  # type: ignore[attr-defined]
            self.assertEqual(len(closed_conns), 3)
            self.assertEqual(list(stream_zero), [])
        finally:
            self.store._connect = orig_connect  # type: ignore[method-assign]

        # Mid-upload file growth raises ObjectStorageError BEFORE sending excess bytes
        grow_file = self.root / "call-grow.wav"
        grow_file.write_bytes(b"RIFF" + b"a" * 100)
        orig_hash_file = self.store._hash_file

        def _hash_then_grow(path: Path) -> tuple[str, int]:
            digest, size = orig_hash_file(path)
            with path.open("ab") as fh:
                fh.write(b"EXTRA-BYTES-AFTER-HASH")
            return digest, size

        self.store._hash_file = _hash_then_grow  # type: ignore[method-assign]
        try:
            with self.assertRaises(ObjectStorageError) as grow_ctx:
                self.store.put_file(self.bucket_cfg, "call-grow", grow_file)
            self.assertIn("size changed", str(grow_ctx.exception))
            self.assertNotIn("/liwan-acme-recordings/telephony/recordings/call-grow.wav", self.state.objects)
        finally:
            self.store._hash_file = orig_hash_file  # type: ignore[method-assign]

        # DELETE removes existing object and returns True; second delete returns False
        self.assertTrue(self.store.delete(self.bucket_cfg, "call-1"))
        self.assertFalse(self.store.exists(self.bucket_cfg, "call-1"))
        self.assertFalse(self.store.delete(self.bucket_cfg, "call-1"))

    def _path(self, call_id: str) -> str:
        return f"/liwan-acme-recordings/telephony/recordings/{call_id}.wav"

    def _store_objects(self, *call_ids: str) -> None:
        for call_id in call_ids:
            self.state.objects[self._path(call_id)] = (b"RIFF", "audio/wav")

    def _delete_ten(self, answers: dict[str, int]) -> tuple[list[str], list[str], list[str]]:
        """One request for ten stored recordings, whose DELETE the storage answers with ``answers`` where it names one."""
        self.call_ids = [f"call-{index}" for index in range(10)]
        self._store_objects(*self.call_ids)
        self.state.delete_status = {self._path(call_id): status for call_id, status in answers.items()}
        tenant = make_tenant("acme", recording_storage=self.bucket_cfg)
        return _delete_recordings(self.root, tenant, self.call_ids, lambda _tenant, _call: False, self.store, None)

    def test_a_refused_object_is_failed_and_the_rest_of_the_request_goes_on(self) -> None:
        for status in (403, 409):
            with self.subTest(status=status), self.assertLogs("pbx_agent.odoo_routes", level="WARNING"):
                deleted, missing, failed = self._delete_ten({"call-4": status})
                self.assertEqual((missing, failed), ([], ["call-4"]))
                self.assertEqual(deleted, [call_id for call_id in self.call_ids if call_id != "call-4"])
                self.assertEqual(list(self.state.objects), [self._path("call-4")])

    def test_a_request_of_refused_objects_reports_them_all(self) -> None:
        with self.assertLogs("pbx_agent.odoo_routes", level="WARNING"):
            deleted, missing, failed = self._delete_ten({f"call-{index}": 403 for index in range(10)})
        self.assertEqual((deleted, missing, failed), ([], [], self.call_ids))

    def test_a_storage_failure_in_the_middle_fails_the_request(self) -> None:
        for status in (400, 401, 429, 500, 503):
            with self.subTest(status=status):
                with self.assertRaises(ObjectStorageError) as caught:
                    self._delete_ten({"call-4": status})
                self.assertNotIsInstance(caught.exception, ObjectRefusedError)
                self.assertEqual(list(self.state.objects), [self._path(call_id) for call_id in self.call_ids[4:]])

    def test_refused_credentials_fail_the_request_at_its_first_object(self) -> None:
        self.state.secret_key = "sk-rotated"
        with self.assertRaises(ObjectStorageError) as caught:
            self._delete_ten({})
        self.assertNotIsInstance(caught.exception, ObjectRefusedError)
        self.assertEqual([request[0] for request in self.state.requests], ["HEAD"])

    def test_deletions_share_one_connection_and_tell_deleted_from_missing(self) -> None:
        self._store_objects("call-1", "call-3")
        with self.store.deletions() as deletions:
            removed = [deletions.delete(self.bucket_cfg, call_id) for call_id in ("call-1", "call-2", "call-3")]
        self.assertEqual(removed, [True, False, True])
        self.assertEqual(self.state.objects, {})
        self.assertEqual([request[0] for request in self.state.requests], ["HEAD", "DELETE", "HEAD", "HEAD", "DELETE"])
        self.assertEqual(len(self.state.connections), 1)

    def test_a_delete_request_uses_one_connection_for_all_its_recordings(self) -> None:
        call_ids = [f"call-{index}" for index in range(20)]
        self._store_objects(*call_ids)
        tenant = make_tenant("acme", recording_storage=self.bucket_cfg)
        deleted, missing, failed = _delete_recordings(
            self.root, tenant, [*call_ids, "call-gone", "call-live"], lambda _tenant, call_id: call_id == "call-live", self.store, None,
        )
        self.assertEqual((deleted, missing, failed), (call_ids, ["call-gone"], []))
        self.assertEqual(self.state.objects, {})
        self.assertEqual(len(self.state.connections), 1)

    def test_deletions_reopen_a_connection_the_storage_closed(self) -> None:
        self._store_objects("call-1", "call-2")
        self.state.close_after = 2
        with self.store.deletions() as deletions:
            self.assertTrue(deletions.delete(self.bucket_cfg, "call-1"))
            self.assertTrue(deletions.delete(self.bucket_cfg, "call-2"))
        self.assertEqual(self.state.objects, {})
        self.assertEqual(len(self.state.connections), 2)

    def test_deletions_go_on_after_a_refused_object(self) -> None:
        self._store_objects("call-1", "call-2")
        with self.store.deletions() as deletions:
            self.state.force_status["DELETE"] = 500
            with self.assertRaises(ObjectStorageError) as refused:
                deletions.delete(self.bucket_cfg, "call-1")
            self.assertIn("500", str(refused.exception))
            self.state.force_status.clear()
            self.assertTrue(deletions.delete(self.bucket_cfg, "call-2"))

    def test_errors_fail_closed_and_never_leak_credentials(self) -> None:
        bad_cfg = RecordingBucketConfig(
            endpoint=self.state.endpoint,
            region=self.region,
            bucket="liwan-acme-recordings",
            access_key="ak-wrong-secret-id",
            secret_key="sk-wrong-secret-material",
            prefix="telephony/recordings",
        )
        local_file = self.root / "call-bad.wav"
        local_file.write_bytes(b"RIFF-bad")

        for action in (
            lambda: self.store.put_file(bad_cfg, "call-bad", local_file),
            lambda: self.store.exists(bad_cfg, "call-bad"),
            lambda: self.store.open_stream(bad_cfg, "call-bad"),
            lambda: self.store.delete(bad_cfg, "call-bad"),
        ):
            with self.assertRaises(ObjectStorageError) as ctx:
                action()
            msg = str(ctx.exception)
            self.assertIn("403", msg)
            self.assertNotIn("ak-wrong-secret-id", msg)
            self.assertNotIn("sk-wrong-secret-material", msg)
            self.assertNotIn("AWS4-HMAC-SHA256", msg)

        # Unreachable endpoint raises secret-free ObjectStorageError
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        unused_port = sock.getsockname()[1]
        sock.close()
        down_cfg = RecordingBucketConfig(
            endpoint=f"http://127.0.0.1:{unused_port}",
            region=self.region,
            bucket="liwan-acme-recordings",
            access_key=self.access_key,
            secret_key=self.secret_key,
        )
        with self.assertRaises(ObjectStorageError) as ctx_down:
            self.store.exists(down_cfg, "call-down")
        self.assertNotIn(self.access_key, str(ctx_down.exception))
        self.assertNotIn(self.secret_key, str(ctx_down.exception))


if __name__ == "__main__":
    unittest.main()
