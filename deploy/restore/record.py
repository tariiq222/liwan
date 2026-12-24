# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The files a restore command keeps on the host, and the facts every record of one states.

A record or a state file is written whole or not at all, and the decrypted artifact lives in a private work directory that is
gone when the run ends. A run that was killed leaves that directory behind: the next run for the same database removes it.
"""
from __future__ import annotations

import errno
import json
import os
import shutil
import stat
import tempfile
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from deploy.backup.errors import BackupError, require
from deploy.restore.stack import ignore_termination

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from datetime import datetime

RECORD_SCHEMA_VERSION = 1
MAX_OPERATOR_CHARACTERS = 100
MAX_REASON_CHARACTERS = 500
WORK_DIRECTORY_MODE = 0o700
DISK_FULL_ERRORS = (errno.ENOSPC, errno.EDQUOT)


def _sync_directory(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def write_new_file(path: Path, data: bytes, mode: int) -> None:
    """Create ``path`` exclusively with ``data`` and ``mode``, durably; a failure after the create removes it again."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        path.chmod(mode)
        _sync_directory(path.parent)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def disk_is_full(error: BaseException | None) -> bool:
    return isinstance(error, OSError) and error.errno in DISK_FULL_ERRORS


def replacement_path(path: Path) -> Path:
    """Where :func:`replace_record` writes the new content before it takes the place of ``path``."""
    return path.with_name(f'.{path.name}.tmp')


def json_bytes(payload: Mapping[str, object]) -> bytes:
    return (json.dumps(payload, indent=2, sort_keys=True) + '\n').encode()


def replace_record(path: Path, payload: Mapping[str, object]) -> None:
    """Put ``payload`` at ``path``, new or not: a reader sees the old content or the new one, also after a power loss."""
    temporary = replacement_path(path)
    temporary.unlink(missing_ok=True)
    write_new_file(temporary, json_bytes(payload), 0o644)
    os.replace(temporary, path)
    _sync_directory(path.parent)


def require_new_record(path: Path) -> None:
    require(path.is_absolute() and path.parent.is_dir() and not os.path.lexists(path),
            '--record must be a new absolute path in an existing directory')


def require_record_apart(path: Path, *directories: Path) -> None:
    """Refuse a record in a directory whose files the commands and the stack own: it could take the place of one of them."""
    parent = path.parent.resolve()
    for directory in directories:
        require(not parent.is_relative_to(directory.resolve()), f'--record must not be in {directory}, whose files belong to the stack')


def reserve_record(path: Path, payload: Mapping[str, object]) -> None:
    """Create the record before anything is changed, so a run that is killed leaves a trace of itself."""
    try:
        write_new_file(path, json_bytes(payload), 0o644)
    except OSError as error:
        message = 'cannot write the record'
        raise BackupError(message) from error


def complete_record(path: Path, record: dict[str, object]) -> dict[str, object]:
    """Put the final ``record`` in place of the reserved one, and answer it with whether that worked in ``record_written``."""
    try:
        replace_record(path, record)
    except OSError:
        return {**record, 'record_written': False}
    return record


def require_operator(operator: str) -> None:
    require(0 < len(operator) <= MAX_OPERATOR_CHARACTERS and operator.isprintable(),
            f'--operator must be one printable line of at most {MAX_OPERATOR_CHARACTERS} characters')


def require_reason(reason: str) -> None:
    require(0 < len(reason) <= MAX_REASON_CHARACTERS and reason.isprintable(),
            f'--reason must be one printable line of at most {MAX_REASON_CHARACTERS} characters')


def audit_facts(*, operator: str, reason: str, hostname: str, started_at: datetime, elapsed: float) -> dict[str, object]:
    """Who, why, where and when: a part of every record."""
    return {
        'schema_version': RECORD_SCHEMA_VERSION,
        'operator': operator,
        'reason': reason,
        'hostname': hostname,
        'started_at': started_at.isoformat(),
        'finished_at': (started_at + timedelta(seconds=elapsed)).isoformat(),
        'elapsed_seconds': elapsed,
    }


def capture_facts(started_at: datetime, captured_at: datetime) -> dict[str, object]:
    """When the artifact was captured, and how much of the tenant's work it does not hold."""
    return {
        'artifact_captured_at': captured_at.isoformat(),
        'data_loss_window_seconds': (started_at - captured_at).total_seconds(),
    }


def failure_of(error: BaseException) -> dict[str, str]:
    """What a record says about a failure: the stage and a stable reason; for an OS error its type, never its text."""
    if isinstance(error, OSError):
        return {'stage': 'restore', 'reason': type(error).__name__}
    return {'stage': getattr(error, 'stage', 'restore'), 'reason': getattr(error, 'reason', str(error))}


@contextmanager
def private_work_directory(state_dir: Path, prefix: str) -> Iterator[Path]:
    """A new directory only this user can read, removed with everything in it however the block ends.

    Used inside :func:`deploy.restore.stack.terminating_on_signal`: a signal is ignored from the end of the block on, so it
    cannot cut the removal of decrypted customer data short.
    """
    try:
        work = tempfile.TemporaryDirectory(prefix=prefix, dir=state_dir)
    except OSError as error:
        message = 'cannot create the private work directory in the state directory'
        raise BackupError(message) from error
    with work:
        try:
            yield Path(work.name)
        finally:
            ignore_termination()


def work_directories(state_dir: Path, prefix: str) -> list[Path]:
    """What is left in the state directory under ``prefix``, which names one database and holds no glob character."""
    return sorted(state_dir.glob(f'{prefix}*'))


def remove_work_directories(state_dir: Path, prefix: str) -> None:
    """Remove the decrypted work directories under ``prefix``, or refuse and name the one that cannot be removed.

    The caller holds the lock that keeps every other run for this database out, so a directory with its name pattern is an
    earlier crash's, or its own. It is removed only when it is a real directory (no link) owned by the user running this command
    with mode 0700. Anything else with that name is refused, never deleted. A work directory of another database belongs to
    a run that may be alive and is never touched.
    """
    for entry in work_directories(state_dir, prefix):
        info = entry.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == WORK_DIRECTORY_MODE,
                f'{entry} looks like the work directory of an earlier run but is not provably this command\'s: '
                'check it and remove it by hand')
        try:
            shutil.rmtree(entry)
        except OSError as error:
            raise BackupError(f'cannot remove the stale work directory {entry}: {error.strerror}') from error
