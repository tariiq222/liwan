"""Per-tenant call recording storage, quota accounting, OCI bucket upload, streaming lookup, stopping and deletion (design D2, 4.4).

FreeSWITCH writes temporary recordings into the tenant's isolated directory ``<root>/<tenant_id>/<linkedid>.wav``.
Strict name validation and resolved-path containment checks on BOTH ``tenant_id`` and ``call_id`` prevent path
traversal, symlinks escaping the tenant directory, and cross-tenant file access.

When a tenant configures ``recording_storage`` (OCI Object Storage / S3-compatible bucket), finished recordings
are durably queued in SQLite (``pending_uploads``), uploaded strictly to that tenant's bucket with that tenant's
credentials, unlinked locally ONLY after upload succeeds, and announced ``ready`` to Odoo ONLY after upload succeeds.
"""

from __future__ import annotations

import contextlib
import logging
import os
import time
from typing import TYPE_CHECKING

from pbx_agent.events import recording_ready_event
from pbx_agent.object_storage import ObjectStorageError
from pbx_agent.signing import CALL_ID, TENANT_ID

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from pbx_agent.cell_db import CellStore, RecordingConfigRow
    from pbx_agent.esl import EslClient
    from pbx_agent.object_storage import RecordingDeletions, RecordingObjectStore
    from pbx_agent.queue import EventQueue
    from pbx_agent.tenants import TenantConfig, TenantRegistry

log = logging.getLogger(__name__)

RECORDING_SUFFIX = ".wav"
UPLOAD_TICK_SECONDS = 2
UPLOAD_STALE_SECONDS = 120


def _tenant_dir(root: Path, tenant_id: str) -> Path | None:
    if not isinstance(tenant_id, str) or not TENANT_ID.fullmatch(tenant_id):
        return None
    root_dir = root.resolve()
    expected = root_dir / tenant_id
    if expected.is_symlink():
        return None
    tenant_dir = expected.resolve()
    if tenant_dir != expected:
        return None
    return tenant_dir


def recording_path(root: Path, tenant_id: str, call_id: str) -> Path | None:
    """The recording file of ``(tenant_id, call_id)``, or ``None`` when unsafe or absent."""
    tenant_dir = _tenant_dir(root, tenant_id)
    if tenant_dir is None or not isinstance(call_id, str) or not CALL_ID.fullmatch(call_id):
        return None
    candidate = (tenant_dir / f"{call_id}{RECORDING_SUFFIX}").resolve()
    if candidate.parent != tenant_dir or not candidate.is_file():
        return None
    return candidate


def tenant_recording_usage_bytes(root: Path, tenant_id: str) -> int:
    """Total bytes currently stored in ``<root>/<tenant_id>/`` (regular files only, symlinks ignored)."""
    tenant_dir = _tenant_dir(root, tenant_id)
    if tenant_dir is None or not tenant_dir.is_dir():
        return 0
    total = 0
    try:
        for entry in tenant_dir.iterdir():
            try:
                if entry.is_symlink() or not entry.is_file():
                    continue
                total += entry.lstat().st_size
            except OSError:
                continue
    except OSError:
        return 0
    return total


def recording_target(root: Path, tenant_id: str, call_id: str) -> str:
    """The path FreeSWITCH is told to record ``call_id`` into."""
    return f"{str(root).rstrip('/')}/{tenant_id}/{call_id}{RECORDING_SUFFIX}"


def recording_gate(root: Path, tenant: TenantConfig, store: CellStore) -> RecordingConfigRow | None:
    """The fail-closed gate every recording passes: the tenant's recording config only when a call may be recorded now.

    Ensures the tenant's directory exists and enforces its disk quota.
    """
    config = store.get_recording_config(tenant.tenant_id)
    if config is None or config.policy != "always" or type(config.announce) is not bool:
        return None
    try:
        (root / tenant.tenant_id).mkdir(mode=0o750, parents=True, exist_ok=True)
    except OSError:
        return None
    if tenant_recording_usage_bytes(root, tenant.tenant_id) >= tenant.max_recording_bytes:
        return None
    return config


def announce_recording(queue: EventQueue, root: Path, tenant_id: str, ended: dict, *, now: float) -> str | None:
    """Queue the recording-ready event of the call an ``ended`` event closed; ``None`` when absent or already announced."""
    linkedid = ended["call"]["linkedid"]
    if recording_path(root, tenant_id, linkedid) is None:
        return None
    return queue.enqueue_for_recording(tenant_id, linkedid, recording_ready_event(ended, now=now), now=int(now))


def handle_call_recording(
    queue: EventQueue,
    root: Path,
    tenant: TenantConfig,
    ended: dict,
    *,
    now: float,
) -> str | None:
    """Handle a finished call's recording: announce directly in local mode, or queue durable upload in bucket mode."""
    linkedid = ended["call"]["linkedid"]
    if recording_path(root, tenant.tenant_id, linkedid) is None:
        return None
    if tenant.recording_storage is None:
        return announce_recording(queue, root, tenant.tenant_id, ended, now=now)
    queue.enqueue_upload(tenant.tenant_id, linkedid, ended, now=int(now))
    return None


class RecordingUploader:
    """Uploads buffered per-tenant recordings to each tenant's own object storage bucket, then unlinks & announces."""

    def __init__(
        self,
        queue: EventQueue,
        *,
        tenants: TenantRegistry,
        recordings_dir: Path,
        object_store: RecordingObjectStore,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._queue = queue
        self._tenants = tenants
        self._recordings_dir = recordings_dir
        self._object_store = object_store
        self._clock = clock

    def run_once(self) -> int:
        now = self._clock()
        moment = int(now)
        completed = 0
        for tenant_id, linkedid, ended_payload, attempts in self._queue.due_uploads(now=moment):
            tenant = self._tenants.by_tenant_id(tenant_id)
            if tenant is None or tenant.recording_storage is None or self._queue.is_tenant_purged(tenant_id):
                self._queue.mark_upload_done(tenant_id, linkedid)
                continue
            path = recording_path(self._recordings_dir, tenant_id, linkedid)
            if path is None:
                try:
                    exists_remote = self._object_store.exists(tenant.recording_storage, linkedid)
                except ObjectStorageError as exc:
                    delay = min(600, 5 * (2 ** min(attempts, 7)))
                    self._queue.retry_upload(tenant_id, linkedid, now=moment, delay=delay)
                    log.warning("recording upload check failed: tenant %s call %s (%s)", tenant_id, linkedid, exc)
                    continue
                if exists_remote:
                    if self._queue.complete_upload(
                        tenant_id,
                        linkedid,
                        recording_ready_event(ended_payload, now=now),
                        now=moment,
                    ):
                        completed += 1
                    else:
                        try:
                            self._object_store.delete(tenant.recording_storage, linkedid)
                        except ObjectStorageError as exc:
                            log.warning(
                                "cancelled recording cleanup failed: tenant %s call %s (%s)",
                                tenant_id,
                                linkedid,
                                exc,
                            )
                else:
                    self._queue.mark_upload_done(tenant_id, linkedid)
                continue

            try:
                self._object_store.put_file(tenant.recording_storage, linkedid, path)
            except ObjectStorageError as exc:
                delay = min(600, 5 * (2 ** min(attempts, 7)))
                self._queue.retry_upload(tenant_id, linkedid, now=moment, delay=delay)
                log.warning(
                    "recording upload failed: tenant %s call %s attempt %d (%s)",
                    tenant_id,
                    linkedid,
                    attempts + 1,
                    exc,
                )
                continue

            committed = self._queue.complete_upload(
                tenant_id,
                linkedid,
                recording_ready_event(ended_payload, now=now),
                now=moment,
            )
            if committed:
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    log.warning(
                        "local recording cleanup deferred: tenant %s call %s (%s)",
                        tenant_id,
                        linkedid,
                        type(exc).__name__,
                    )
                completed += 1
            else:
                try:
                    self._object_store.delete(tenant.recording_storage, linkedid)
                except ObjectStorageError as exc:
                    log.warning(
                        "cancelled recording cleanup failed: tenant %s call %s (%s)",
                        tenant_id,
                        linkedid,
                        exc,
                    )
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    log.warning(
                        "local recording cleanup deferred: tenant %s call %s (%s)",
                        tenant_id,
                        linkedid,
                        type(exc).__name__,
                    )
        return completed


def recording_available(
    root: Path,
    tenant: TenantConfig,
    call_id: str,
    object_store: RecordingObjectStore,
) -> bool:
    """Return ``True`` when the recording exists locally or in ``tenant``'s object storage bucket."""
    if not isinstance(call_id, str) or not CALL_ID.fullmatch(call_id):
        return False
    if recording_path(root, tenant.tenant_id, call_id) is not None:
        return True
    if tenant.recording_storage is not None:
        return object_store.exists(tenant.recording_storage, call_id)
    return False


def delete_recording(root: Path, tenant_id: str, call_id: str) -> bool:
    """Unlink ``(tenant_id, call_id)``'s local recording; ``False`` when absent or outside the tenant directory.

    ``recording_path`` owns both the name rule and the containment check, so a traversal, a symlink out of the
    tenant directory and a directory named like a recording delete nothing. A file that vanishes between the check and
    the unlink is ``False``; any other OS error propagates, so the caller never reports a kept file as gone.
    """
    path = recording_path(root, tenant_id, call_id)
    if path is None:
        return False
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    return True


def _recording_files(tenant_dir: Path) -> Iterator[tuple[str, os.stat_result]]:
    """``(call id, stat)`` of every recording: regular ``<call id>.wav`` files in ``tenant_dir`` and nothing else."""
    with os.scandir(tenant_dir) as entries:
        for entry in entries:
            call_id = entry.name.removesuffix(RECORDING_SUFFIX)
            if call_id == entry.name or not CALL_ID.fullmatch(call_id):
                continue
            try:
                if entry.is_file(follow_symlinks=False):
                    yield call_id, entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue


def recording_usage(root: Path, tenant_id: str) -> tuple[int, int]:
    """``(bytes, files)`` of ``tenant_id``'s local recordings. An unreadable directory raises: never reported empty."""
    tenant_dir = _tenant_dir(root, tenant_id)
    if tenant_dir is None:
        raise ValueError("invalid tenant_id")
    sizes = [stat.st_size for _call_id, stat in _recording_files(tenant_dir)]
    return sum(sizes), len(sizes)


def sweep_recordings(
    root: Path,
    tenant: TenantConfig,
    *,
    older_than: int,
    live_call: Callable[[str, str], bool],
    limit: int,
    object_store: RecordingObjectStore | None = None,
    queue: EventQueue | None = None,
) -> tuple[list[str], list[str]]:
    """Delete ``tenant``'s oldest local recordings last written before ``older_than``, at most ``limit``.

    Scans strictly ``<root>/<tenant.tenant_id>/``, reaching orphan files whose calls Odoo never learned of. Calls the
    ESL stream still observes AND recordings still queued/in-flight for object storage upload in ``queue`` are left
    alone. When ``tenant.recording_storage`` is configured, the remote object is deleted BEFORE unlinking the local
    file; an ``ObjectStorageError`` leaves the local file untouched and reports the call in ``failed`` without
    stopping the rest of the batch. A local ``OSError`` is likewise reported in ``failed`` and takes none of ``limit``.
    """
    tenant_id = tenant.tenant_id
    tenant_dir = _tenant_dir(root, tenant_id)
    if tenant_dir is None:
        raise ValueError("invalid tenant_id")
    if tenant.recording_storage is not None and object_store is None:
        raise ValueError("object_store is required when tenant.recording_storage is configured")
    expired = sorted(
        (stat.st_mtime, call_id)
        for call_id, stat in _recording_files(tenant_dir)
        if stat.st_mtime < older_than
        and not live_call(tenant_id, call_id)
        and (queue is None or not queue.has_pending_upload(tenant_id, call_id))
    )
    deleted: list[str] = []
    failed: list[str] = []
    with contextlib.nullcontext() if object_store is None else object_store.deletions() as deletions:
        for _mtime, call_id in expired:
            if len(deleted) == limit:
                break
            if live_call(tenant_id, call_id) or (queue is not None and queue.has_pending_upload(tenant_id, call_id)):
                continue
            try:
                if tenant.recording_storage is not None:
                    assert deletions is not None
                    removed = delete_tenant_recording(root, tenant, call_id, object_store=deletions, queue=None)
                else:
                    removed = delete_recording(root, tenant_id, call_id)
            except (ObjectStorageError, OSError):
                failed.append(call_id)
                continue
            if removed:
                deleted.append(call_id)
    return deleted, failed[:limit]


def delete_tenant_recording(
    root: Path,
    tenant: TenantConfig,
    call_id: str,
    *,
    object_store: RecordingDeletions,
    queue: EventQueue | None = None,
) -> bool:
    """Delete from the tenant's bucket (if configured), cancel any pending upload, and unlink local temp file."""
    if not isinstance(call_id, str) or not CALL_ID.fullmatch(call_id):
        return False
    removed_remote = False
    if tenant.recording_storage is not None:
        removed_remote = object_store.delete(tenant.recording_storage, call_id)
    if queue is not None:
        queue.cancel_upload(tenant.tenant_id, call_id)
    removed_local = delete_recording(root, tenant.tenant_id, call_id)
    return removed_remote or removed_local


def stop_recordings(
    esl: EslClient,
    root: Path,
    tenant: TenantConfig,
    *,
    queue: EventQueue | None = None,
) -> list[str]:
    """Stop recording on every live channel belonging strictly to ``tenant``, cancel pending uploads, and unlink partial files.

    Never inspects or touches channels, uploads, or files of any other tenant sharing the same FreeSWITCH cell.
    """
    channels = esl.channels_by_call(tenant.domain, tenant_id=tenant.tenant_id)
    for call_id, call_channels in channels.items():
        for channel_uuid in call_channels:
            esl.stop_recording(channel_uuid)
        if queue is not None:
            queue.cancel_upload(tenant.tenant_id, call_id)
        delete_recording(root, tenant.tenant_id, call_id)
    return list(channels)


def purge_tenant_recordings(root: Path, tenant_id: str) -> int:
    """Remove every regular ``<call_id>.wav`` file under ``<root>/<tenant_id>/`` and rmdir the dir if empty.

    Idempotent: returns ``0`` when the tenant directory does not exist. Rejects unsafe names or symlinked
    tenant directories with ``ValueError`` / ``OSError`` so deletion never escapes ``root``.
    """
    tenant_dir = _tenant_dir(root, tenant_id)
    if tenant_dir is None:
        raise ValueError("invalid tenant_id")
    if not tenant_dir.exists():
        return 0
    if not tenant_dir.is_dir():
        raise OSError("tenant recordings path is not a directory")
    deleted = 0
    for call_id, _stat in list(_recording_files(tenant_dir)):
        if delete_recording(root, tenant_id, call_id):
            deleted += 1
    with contextlib.suppress(OSError):
        tenant_dir.rmdir()
    return deleted
