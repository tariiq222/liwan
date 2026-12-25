"""Pure-stdlib S3-compatible / OCI Object Storage client with AWS Signature Version 4 (design D2, 4.4).

Every tenant with ``recording_storage`` configured uploads finished call recordings to its own isolated
OCI Object Storage bucket via S3-compatible path-style requests (``/{bucket}/{key}``), signed with
``AWS4-HMAC-SHA256``. Zero third-party dependencies are used; errors never include ``access_key``,
``secret_key`` or the ``Authorization`` header.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import http.client
import ssl
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Protocol
from urllib.parse import quote, urlsplit

from pbx_agent.signing import CALL_ID
from pbx_agent.tenants import RecordingBucketConfig, validate_s3_prefix

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from contextlib import AbstractContextManager
    from pathlib import Path

EMPTY_PAYLOAD_SHA256 = hashlib.sha256(b"").hexdigest()
DEFAULT_TIMEOUT_SECONDS = 30.0
DEFAULT_CHUNK_SIZE = 65536
RECORDING_CONTENT_TYPE = "audio/wav"
# What a DELETE answers when the storage will not delete this object: 403 (``AccessDenied``, S3's answer to an object under
# a retention period or a legal hold) and 409 (OCI's ``Conflict`` and ``ResourceLocked``). OCI documents no status for its
# retention rules in the S3 API; any other one fails the request and Odoo finds the call by asking about fewer at a time.
OBJECT_REFUSED_STATUSES = frozenset({403, 409})

__all__ = [
    "DEFAULT_CHUNK_SIZE",
    "DEFAULT_TIMEOUT_SECONDS",
    "EMPTY_PAYLOAD_SHA256",
    "RECORDING_CONTENT_TYPE",
    "ObjectRefusedError",
    "ObjectStorageError",
    "RecordingBucketConfig",
    "RecordingDeletions",
    "RecordingObjectStore",
    "S3RecordingStore",
    "object_key",
    "sign_s3_request",
]


class ObjectStorageError(RuntimeError):
    """Any network, TLS, or unexpected HTTP failure talking to S3/OCI Object Storage (always secret-free)."""


class ObjectRefusedError(ObjectStorageError):
    """The storage works and will not delete this one object."""


def object_key(prefix: str, call_id: str) -> str:
    """Build the validated object key ``<prefix>/<call_id>.wav`` (or ``<call_id>.wav`` when ``prefix`` is empty)."""
    if not isinstance(call_id, str) or not CALL_ID.fullmatch(call_id):
        raise ValueError("call_id must match CALL_ID")
    clean_prefix = validate_s3_prefix(prefix, "prefix")
    filename = f"{call_id}.wav"
    return f"{clean_prefix}/{filename}" if clean_prefix else filename


def _uri_encode(text: str, *, encode_slash: bool = True) -> str:
    return quote(text, safe="-_.~" if encode_slash else "-_.~/")


def _endpoint_host_header(endpoint: str) -> str:
    parts = urlsplit(endpoint)
    hostname = (parts.hostname or "").lower()
    if ":" in hostname and not hostname.startswith("["):
        hostname = f"[{hostname}]"
    port = parts.port
    default_port = 443 if parts.scheme == "https" else 80
    if port is None or port == default_port:
        return hostname
    return f"{hostname}:{port}"


def _utc_datetime(now: datetime | float | None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        if now.tzinfo is None:
            return now.replace(tzinfo=timezone.utc)
        return now.astimezone(timezone.utc)
    return datetime.fromtimestamp(float(now), tz=timezone.utc)


def _hmac_sha256(key: bytes, message: str) -> bytes:
    return hmac.new(key, message.encode("utf-8"), hashlib.sha256).digest()


def sign_s3_request(
    *,
    method: str,
    endpoint: str,
    region: str,
    access_key: str,
    secret_key: str,
    path: str,
    payload_sha256: str = EMPTY_PAYLOAD_SHA256,
    content_type: str | None = None,
    query: Mapping[str, str] | None = None,
    now: datetime | float | None = None,
    service: str = "s3",
) -> dict[str, str]:
    """Produce deterministic AWS Signature Version 4 headers for a path-style S3 / OCI Object Storage request."""
    verb = method.upper()
    dt = _utc_datetime(now)
    amz_date = dt.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = dt.strftime("%Y%m%d")
    host = _endpoint_host_header(endpoint)

    raw_path = path if path.startswith("/") else f"/{path}"
    canonical_uri = _uri_encode(raw_path, encode_slash=False)

    if query:
        encoded_pairs = sorted(
            (_uri_encode(str(k), encode_slash=True), _uri_encode(str(v), encode_slash=True))
            for k, v in query.items()
        )
        canonical_query = "&".join(f"{k}={v}" for k, v in encoded_pairs)
    else:
        canonical_query = ""

    header_items: dict[str, str] = {
        "host": host,
        "x-amz-content-sha256": payload_sha256,
        "x-amz-date": amz_date,
    }
    if content_type is not None:
        header_items["content-type"] = content_type.strip()

    sorted_headers = sorted(header_items.items())
    canonical_headers = "".join(f"{k}:{v}\n" for k, v in sorted_headers)
    signed_headers = ";".join(k for k, _ in sorted_headers)

    canonical_request = (
        f"{verb}\n"
        f"{canonical_uri}\n"
        f"{canonical_query}\n"
        f"{canonical_headers}\n"
        f"{signed_headers}\n"
        f"{payload_sha256}"
    )

    credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
    canonical_hash = hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()
    string_to_sign = f"AWS4-HMAC-SHA256\n{amz_date}\n{credential_scope}\n{canonical_hash}"

    k_date = _hmac_sha256(f"AWS4{secret_key}".encode(), date_stamp)
    k_region = _hmac_sha256(k_date, region)
    k_service = _hmac_sha256(k_region, service)
    k_signing = _hmac_sha256(k_service, "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    authorization = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )

    headers = {
        "Host": host,
        "X-Amz-Date": amz_date,
        "X-Amz-Content-Sha256": payload_sha256,
        "Authorization": authorization,
    }
    if content_type is not None:
        headers["Content-Type"] = content_type.strip()
    return headers


class RecordingObjectStore(Protocol):
    """Per-tenant object storage operations for call recordings."""

    def put_file(self, bucket_cfg: RecordingBucketConfig, call_id: str, local_path: Path) -> None:
        """Upload ``local_path`` as ``<prefix>/<call_id>.wav`` into ``bucket_cfg``."""

    def exists(self, bucket_cfg: RecordingBucketConfig, call_id: str) -> bool:
        """Return ``True`` when the recording object exists in ``bucket_cfg``, ``False`` on 404."""

    def open_stream(
        self,
        bucket_cfg: RecordingBucketConfig,
        call_id: str,
    ) -> tuple[Iterator[bytes], int | None] | None:
        """Open a streaming download of the recording, or ``None`` when absent (404)."""

    def delete(self, bucket_cfg: RecordingBucketConfig, call_id: str) -> bool:
        """Delete the recording from ``bucket_cfg``; returns ``True`` if it existed and was deleted, ``False`` if missing.

        Raises ``ObjectRefusedError`` when the storage refuses this object, ``ObjectStorageError`` for any other failure.
        """

    def deletions(self) -> AbstractContextManager[RecordingDeletions]:
        """The same ``delete`` for many recordings in a row, over one connection."""


class RecordingDeletions(Protocol):
    """The deletion of recordings; every ``RecordingObjectStore`` is one."""

    def delete(self, bucket_cfg: RecordingBucketConfig, call_id: str) -> bool:
        """See ``RecordingObjectStore.delete``."""


class _S3ResponseStream:
    """Closeable chunk iterator over an open ``http.client`` S3 response with deterministic socket cleanup."""

    def __init__(
        self,
        resp: http.client.HTTPResponse,
        conn: http.client.HTTPConnection,
        *,
        chunk_size: int,
    ) -> None:
        self._resp = resp
        self._conn = conn
        self._chunk_size = chunk_size
        self._closed = False

    def __iter__(self) -> Iterator[bytes]:
        return self

    def __next__(self) -> bytes:
        if self._closed:
            raise StopIteration
        try:
            chunk = self._resp.read(self._chunk_size)
        except (http.client.HTTPException, OSError) as exc:
            self.close()
            raise ObjectStorageError(f"object storage GET stream failed: {type(exc).__name__}") from None
        if not chunk:
            self.close()
            raise StopIteration
        return chunk

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._resp.close()
        finally:
            self._conn.close()

    def __del__(self) -> None:
        with contextlib.suppress(Exception):
            self.close()


class _S3Connection:
    """Bodyless S3 requests over one kept-alive connection, for one thread."""

    def __init__(self, store: S3RecordingStore) -> None:
        self._store = store
        self._conn: http.client.HTTPConnection | None = None
        self._endpoint: str | None = None

    def __enter__(self) -> _S3Connection:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def exists(self, bucket_cfg: RecordingBucketConfig, call_id: str) -> bool:
        status = self._status("HEAD", bucket_cfg, call_id)
        if status == 200:
            return True
        if status == 404:
            return False
        raise ObjectStorageError(f"object storage HEAD failed with HTTP {status}")

    def delete(self, bucket_cfg: RecordingBucketConfig, call_id: str) -> bool:
        # S3 answers 204 whether or not the key existed, so only the HEAD tells a deleted recording from a missing one.
        if not self.exists(bucket_cfg, call_id):
            return False
        status = self._status("DELETE", bucket_cfg, call_id)
        if status in (200, 204):
            return True
        if status == 404:
            return False
        # The HEAD was answered with the same credentials, so it is this deletion that is refused and not the agent. Refused
        # credentials fail the HEAD, and with it the whole request.
        error = ObjectRefusedError if status in OBJECT_REFUSED_STATUSES else ObjectStorageError
        raise error(f"object storage DELETE failed with HTTP {status}")

    def _status(self, method: str, bucket_cfg: RecordingBucketConfig, call_id: str) -> int:
        if self._endpoint != bucket_cfg.endpoint:
            self.close()
            self._endpoint = bucket_cfg.endpoint
        reused = self._conn is not None
        try:
            return self._send(method, bucket_cfg, call_id)
        except (http.client.HTTPException, OSError) as exc:
            self.close()
            # The storage may close an idle connection at any time, and both methods are safe to repeat. A timeout is not
            # repeated: it is the storage being slow, which a new connection does not cure.
            if reused and isinstance(exc, (ConnectionError, ssl.SSLError)):
                return self._status(method, bucket_cfg, call_id)
            raise ObjectStorageError(f"object storage {method} failed: {type(exc).__name__}") from None

    def _send(self, method: str, bucket_cfg: RecordingBucketConfig, call_id: str) -> int:
        store = self._store
        raw_path = store._object_path(bucket_cfg, call_id)
        headers = sign_s3_request(
            method=method,
            endpoint=bucket_cfg.endpoint,
            region=bucket_cfg.region,
            access_key=bucket_cfg.access_key,
            secret_key=bucket_cfg.secret_key,
            path=raw_path,
            payload_sha256=EMPTY_PAYLOAD_SHA256,
            now=store._clock(),
        )
        if self._conn is None:
            self._conn = store._connect(bucket_cfg)
        store._send_headers(self._conn, method, raw_path, headers)
        resp = self._conn.getresponse()
        resp.read()  # An unread body would keep the connection from taking the next request.
        return resp.status


class S3RecordingStore:
    """S3-compatible / OCI Object Storage client built strictly on Python's standard library."""

    def __init__(
        self,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        clock: Callable[[], float] = time.time,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        self._timeout = timeout
        self._chunk_size = chunk_size
        self._clock = clock
        self._ssl_context = ssl_context if ssl_context is not None else ssl.create_default_context()

    def _object_path(self, bucket_cfg: RecordingBucketConfig, call_id: str) -> str:
        parts = urlsplit(bucket_cfg.endpoint)
        base_path = parts.path.rstrip("/")
        key = object_key(bucket_cfg.prefix, call_id)
        return f"{base_path}/{bucket_cfg.bucket}/{key}"

    def _connect(self, bucket_cfg: RecordingBucketConfig) -> http.client.HTTPConnection:
        parts = urlsplit(bucket_cfg.endpoint)
        host = parts.hostname or ""
        if parts.scheme == "https":
            return http.client.HTTPSConnection(
                host,
                parts.port or 443,
                timeout=self._timeout,
                context=self._ssl_context,
            )
        return http.client.HTTPConnection(
            host,
            parts.port or 80,
            timeout=self._timeout,
        )

    def _hash_file(self, local_path: Path) -> tuple[str, int]:
        hasher = hashlib.sha256()
        total = 0
        try:
            with local_path.open("rb") as handle:
                while True:
                    chunk = handle.read(self._chunk_size)
                    if not chunk:
                        break
                    hasher.update(chunk)
                    total += len(chunk)
        except OSError as exc:
            raise ObjectStorageError(f"failed to read local recording file: {type(exc).__name__}") from None
        return hasher.hexdigest(), total

    def _send_headers(
        self,
        conn: http.client.HTTPConnection,
        method: str,
        raw_path: str,
        headers: Mapping[str, str],
    ) -> None:
        encoded_path = _uri_encode(raw_path, encode_slash=False)
        conn.putrequest(method, encoded_path, skip_host=True, skip_accept_encoding=True)
        for name, value in headers.items():
            conn.putheader(name, value)
        conn.endheaders()

    def put_file(self, bucket_cfg: RecordingBucketConfig, call_id: str, local_path: Path) -> None:
        raw_path = self._object_path(bucket_cfg, call_id)
        payload_sha256, content_length = self._hash_file(local_path)
        headers = sign_s3_request(
            method="PUT",
            endpoint=bucket_cfg.endpoint,
            region=bucket_cfg.region,
            access_key=bucket_cfg.access_key,
            secret_key=bucket_cfg.secret_key,
            path=raw_path,
            payload_sha256=payload_sha256,
            content_type=RECORDING_CONTENT_TYPE,
            now=self._clock(),
        )
        headers["Content-Length"] = str(content_length)

        conn = self._connect(bucket_cfg)
        try:
            self._send_headers(conn, "PUT", raw_path, headers)
            sent = 0
            with local_path.open("rb") as handle:
                while True:
                    chunk = handle.read(self._chunk_size)
                    if not chunk:
                        break
                    if sent + len(chunk) > content_length:
                        raise ObjectStorageError("recording file size changed during upload")
                    conn.send(chunk)
                    sent += len(chunk)
            if sent != content_length:
                raise ObjectStorageError("recording file size changed during upload")
            resp = conn.getresponse()
            status = resp.status
            resp.close()
        except ObjectStorageError:
            raise
        except (http.client.HTTPException, OSError) as exc:
            raise ObjectStorageError(f"object storage PUT failed: {type(exc).__name__}") from None
        finally:
            conn.close()

        if not 200 <= status < 300:
            raise ObjectStorageError(f"object storage PUT failed with HTTP {status}")

    def exists(self, bucket_cfg: RecordingBucketConfig, call_id: str) -> bool:
        with _S3Connection(self) as connection:
            return connection.exists(bucket_cfg, call_id)

    def open_stream(
        self,
        bucket_cfg: RecordingBucketConfig,
        call_id: str,
    ) -> tuple[Iterator[bytes], int | None] | None:
        raw_path = self._object_path(bucket_cfg, call_id)
        headers = sign_s3_request(
            method="GET",
            endpoint=bucket_cfg.endpoint,
            region=bucket_cfg.region,
            access_key=bucket_cfg.access_key,
            secret_key=bucket_cfg.secret_key,
            path=raw_path,
            payload_sha256=EMPTY_PAYLOAD_SHA256,
            now=self._clock(),
        )
        conn = self._connect(bucket_cfg)
        resp: http.client.HTTPResponse | None = None
        try:
            self._send_headers(conn, "GET", raw_path, headers)
            resp = conn.getresponse()
            status = resp.status
            if status == 404:
                resp.close()
                conn.close()
                return None
            if status != 200:
                resp.close()
                conn.close()
                raise ObjectStorageError(f"object storage GET failed with HTTP {status}")
            raw_length = resp.getheader("Content-Length")
        except ObjectStorageError:
            raise
        except (http.client.HTTPException, OSError) as exc:
            if resp is not None:
                resp.close()
            conn.close()
            raise ObjectStorageError(f"object storage GET failed: {type(exc).__name__}") from None

        content_length: int | None = None
        if raw_length is not None and raw_length.strip().isdigit():
            content_length = int(raw_length.strip())

        return _S3ResponseStream(resp, conn, chunk_size=self._chunk_size), content_length

    def delete(self, bucket_cfg: RecordingBucketConfig, call_id: str) -> bool:
        with self.deletions() as deletions:
            return deletions.delete(bucket_cfg, call_id)

    def deletions(self) -> AbstractContextManager[RecordingDeletions]:
        return _S3Connection(self)
