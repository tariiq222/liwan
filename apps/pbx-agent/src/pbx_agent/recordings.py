"""Per-tenant call recording storage, quota accounting, streaming lookup, stopping and deletion (design D2, 4.4).

FreeSWITCH writes temporary recordings into the tenant's isolated directory ``<root>/<tenant_id>/<linkedid>.wav``.
Strict name validation and resolved-path containment checks on BOTH ``tenant_id`` and ``call_id`` prevent path
traversal, symlinks escaping the tenant directory, and cross-tenant file access.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pbx_agent.events import recording_ready_event
from pbx_agent.signing import CALL_ID, TENANT_ID

if TYPE_CHECKING:
    from pathlib import Path

    from pbx_agent.esl import EslClient
    from pbx_agent.queue import EventQueue
    from pbx_agent.tenants import TenantConfig

RECORDING_SUFFIX = ".wav"


def _tenant_dir(root: Path, tenant_id: str) -> Path | None:
    if not isinstance(tenant_id, str) or not TENANT_ID.fullmatch(tenant_id):
        return None
    root_dir = root.resolve()
    tenant_dir = (root_dir / tenant_id).resolve()
    if tenant_dir.parent != root_dir:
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


def announce_recording(queue: EventQueue, root: Path, tenant_id: str, ended: dict, *, now: float) -> str | None:
    """Queue the recording-ready event of the call an ``ended`` event closed; ``None`` when absent or already announced."""
    linkedid = ended["call"]["linkedid"]
    if recording_path(root, tenant_id, linkedid) is None:
        return None
    return queue.enqueue_for_recording(tenant_id, linkedid, recording_ready_event(ended, now=now), now=int(now))


def delete_recording(root: Path, tenant_id: str, call_id: str) -> bool:
    """Unlink ``(tenant_id, call_id)``'s recording; ``False`` when absent or outside the tenant directory."""
    path = recording_path(root, tenant_id, call_id)
    if path is None:
        return False
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    return True


def stop_recordings(esl: EslClient, root: Path, tenant: TenantConfig) -> list[str]:
    """Stop recording on every live channel belonging strictly to ``tenant`` and delete its partial files.

    Never inspects or touches channels or files of any other tenant sharing the same FreeSWITCH cell.
    """
    channels = esl.channels_by_call(tenant.domain, tenant_id=tenant.tenant_id)
    for call_id, call_channels in channels.items():
        for channel_uuid in call_channels:
            esl.stop_recording(channel_uuid)
        delete_recording(root, tenant.tenant_id, call_id)
    return list(channels)
