"""Where a call recording lives, how it is served, stopped, deleted, and how Odoo learns it exists (design 4.4).

Asterisk's MixMonitor writes ``<linkedid>.wav`` into the mounted recordings directory. The only name this module
accepts is that call id; the resolved file must stay directly inside the directory, so a traversal, a symlink out of
the directory and a directory listing are all impossible. Once a call's legs are gone, the file's presence is what
makes the agent tell Odoo the recording is ready, and the same rule is what lets Odoo delete that file by call id.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from pbx_agent.events import recording_ready_event
from pbx_agent.signing import CALL_ID

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from pbx_agent.ari import AriClient
    from pbx_agent.queue import EventQueue

RECORDING_SUFFIX = ".wav"


def recording_path(root: Path, call_id: str) -> Path | None:
    """The recording file of ``call_id``, or ``None`` when the name is unsafe or the file is absent."""
    if not isinstance(call_id, str) or not CALL_ID.fullmatch(call_id):
        return None
    directory = root.resolve()
    candidate = (directory / f"{call_id}{RECORDING_SUFFIX}").resolve()
    if candidate.parent != directory or not candidate.is_file():
        return None
    return candidate


def announce_recording(queue: EventQueue, root: Path, ended: dict, *, now: float) -> str | None:
    """Queue the recording-ready event of the call an ``ended`` event closed; ``None`` when there is nothing to announce.

    It answers ``None`` when MixMonitor left no file for the call and when the call's recording was already announced:
    a later end of the same call, from the stream or from CEL, changes nothing. The event is queued like every other
    one, so it reaches Odoo with the same signature and retries.
    """
    linkedid = ended["call"]["linkedid"]
    if recording_path(root, linkedid) is None:
        return None
    return queue.enqueue_for_recording(linkedid, recording_ready_event(ended, now=now), now=int(now))


def delete_recording(root: Path, call_id: str) -> bool:
    """Unlink ``call_id``'s recording; ``False`` when there is no file to delete.

    ``recording_path`` owns both the name rule and the containment check, so a traversal, a symlink out of the
    directory and a directory named like a recording delete nothing. A file that vanishes between the check and the
    unlink is ``False``; any other OS error propagates, so Odoo retries instead of being told a kept file is gone.
    """
    path = recording_path(root, call_id)
    if path is None:
        return False
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    return True


def _recording_files(root: Path) -> Iterator[tuple[str, os.stat_result]]:
    """``(call id, stat)`` of every recording: the regular ``<call id>.wav`` files of the directory and nothing else."""
    with os.scandir(root) as entries:
        for entry in entries:
            call_id = entry.name.removesuffix(RECORDING_SUFFIX)
            if call_id == entry.name or not CALL_ID.fullmatch(call_id):
                continue
            try:
                if entry.is_file(follow_symlinks=False):
                    yield call_id, entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue


def recording_usage(root: Path) -> tuple[int, int]:
    """``(bytes, files)`` the company's recordings hold. An unreadable directory raises: it is never reported empty."""
    sizes = [stat.st_size for _call_id, stat in _recording_files(root)]
    return sum(sizes), len(sizes)


def sweep_recordings(
    root: Path, *, older_than: int, live_call: Callable[[str], bool], limit: int
) -> tuple[list[str], list[str]]:
    """Delete the oldest recordings last written before ``older_than``, at most ``limit``; ``(deleted, failed)`` ids.

    It reads the directory instead of a list of calls, so it also reaches the file of a call Odoo never learned of. A
    call the stream still has a leg of is left alone. A file the system refuses to delete is reported in ``failed``
    and takes none of the ``limit``, so it never holds back the files behind it.
    """
    expired = sorted(
        (stat.st_mtime, call_id)
        for call_id, stat in _recording_files(root)
        if stat.st_mtime < older_than and not live_call(call_id)
    )
    deleted: list[str] = []
    failed: list[str] = []
    for _mtime, call_id in expired:
        if len(deleted) == limit:
            break
        try:
            if delete_recording(root, call_id):
                deleted.append(call_id)
        except OSError:
            failed.append(call_id)
    return deleted, failed[:limit]


def stop_recordings(ari: AriClient, root: Path) -> list[str]:
    """Stop the recorder of every live channel of the tenant and delete what each live call wrote (design 4.4).

    The dialplan reads the recording policy when a call starts, so a call already up keeps recording after Odoo turns
    recording off: this is the request that ends it, and the tenant's one policy is why it names no calls — every
    channel the stream knows is one the policy no longer allows. The channel list is read once, every channel stops
    its recorder, and each live call's file goes with it, so the end event that follows announces no recording Odoo
    would keep. Returns the calls it stopped.
    """
    channels = ari.channels_by_call()
    for call_id, call_channels in channels.items():
        for channel in call_channels:
            ari.stop_mixmonitor(channel)
        delete_recording(root, call_id)
    return list(channels)
