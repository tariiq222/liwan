# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Limited backup evidence for the vendor API. This directory grants no backup authority."""
from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import stat
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from deploy.backup.errors import BackupError, require
from deploy.backup.lock import is_current_file, open_lock_file
from deploy.backup.manifest import CONTROL_PLANE_SOURCE, is_real_sha256, require_tenant

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

REPORT_DIR_ENV = 'LIWAN_BACKUP_REPORT_DIR'
REPORT_MAX_BYTES = 8192


def binding_digest(source: str, binding: Mapping[str, object]) -> str | None:
    if source == CONTROL_PLANE_SOURCE:
        return None
    require_tenant(source)
    values = (binding.get('database'), binding.get('filestore'))
    require(all(isinstance(value, str) and value and '\n' not in value for value in values),
            'backup report source binding is malformed')
    return hashlib.sha256('\n'.join((source, *values)).encode('utf-8')).hexdigest()


def atomic_json(path: Path, payload: Mapping[str, object], *, mode: int = 0o600) -> None:
    data = (json.dumps(payload, sort_keys=True, allow_nan=False) + '\n').encode('utf-8')
    require(len(data) <= REPORT_MAX_BYTES, 'backup report exceeds its size limit')
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'wb') as handle:
            os.fchmod(handle.fileno(), mode)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
        _sync_directory(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def _sync_directory(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _report_path(directory: Path, source: str, suffix: str) -> Path:
    require_tenant(source)
    require(directory.is_absolute() and directory.resolve() == directory, 'backup report directory must be absolute without links')
    info = directory.stat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid in (0, os.geteuid())
            and not info.st_mode & (stat.S_IWGRP | stat.S_IWOTH), 'backup report directory is not trusted')
    return directory / f'{source}{suffix}.json'


def _write_report(directory: Path, source: str, suffix: str, payload: Mapping[str, object]) -> None:
    atomic_json(_report_path(directory, source, suffix), {'version': 1, 'source': source, **payload}, mode=0o644)


@contextmanager
def drill_report_lock(directory: Path, source: str) -> Iterator[bool]:
    """Serialize one source's exercises across processes for as long as they own the report."""
    descriptor = None
    try:
        try:
            path = _report_path(directory, source, '.drill').with_name(f'.{source}.drill.lock')
            descriptor = open_lock_file(path)
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            require(is_current_file(descriptor, path), 'the backup drill lock changed')
        except (OSError, BackupError, ValueError):
            # Reporting has no authority to refuse the restore. The caller can exercise
            # without issuing evidence if the report directory or lock is unavailable.
            locked = False
        else:
            locked = True
        yield locked
    finally:
        if descriptor is not None:
            os.close(descriptor)


def clear_drill_report(directory: Path, source: str) -> None:
    """While a new exercise runs, the previous result no longer speaks to its outcome."""
    _report_path(directory, source, '.drill').unlink(missing_ok=True)
    _sync_directory(directory)


def _timestamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    require(value.utcoffset() is not None, 'backup report timestamps must include a timezone')
    return value.astimezone(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def write_schedule_report(
    directory: Path, source: str, *, binding_sha256: str | None, reported_at: datetime,
    captured_at: datetime | None, outcome: str, daily: str, prune: str, rpo_breached: bool | None, storage: str,
) -> None:
    _write_report(directory, source, '', {
        'binding_sha256': binding_sha256, 'reported_at': _timestamp(reported_at), 'captured_at': _timestamp(captured_at),
        'outcome': outcome, 'daily': daily, 'prune': prune, 'rpo_breached': rpo_breached, 'storage': storage,
    })


def write_drill_report(
    directory: Path, source: str, *, binding_sha256: str | None, finished_at: datetime,
    captured_at: datetime | None, verified: bool, elapsed_seconds: float | None,
) -> None:
    require(elapsed_seconds is None or math.isfinite(elapsed_seconds) and elapsed_seconds >= 0,
            'backup drill duration must be finite and nonnegative')
    _write_report(directory, source, '.drill', {
        'binding_sha256': binding_sha256, 'finished_at': _timestamp(finished_at), 'captured_at': _timestamp(captured_at),
        'verified': verified, 'elapsed_seconds': elapsed_seconds,
    })


def write_watch_report(
    directory: Path, source: str, *, binding_sha256: str | None, checked_at: datetime, status: str,
) -> None:
    require(status in ('fresh', 'stale', 'unknown', 'uncovered'), 'backup watch evidence status is invalid')
    require(binding_sha256 is None if source == CONTROL_PLANE_SOURCE else is_real_sha256(binding_sha256),
            'backup watch evidence requires the tenant binding digest')
    _write_report(directory, source, '.watch', {
        'binding_sha256': binding_sha256, 'checked_at': _timestamp(checked_at), 'status': status,
    })
