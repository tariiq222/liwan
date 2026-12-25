"""One backup and one restored copy per database at a time, and a release that fences both out.

Three ``flock`` files per database live in one lock directory that every party on the host sees:

* ``<db>.lock``: an exclusive, non-blocking lock a capture holds for the length of its dump, so a second capture of the
  same database is refused at once (:class:`BackupBusyError`).
* ``<db>.hold``: a capture takes it shared and non-blocking before the lock above; a release takes it exclusive from
  before its snapshot until it commits or rolls back, and ``restore-original`` for its whole run. A capture that meets the
  hold exits as held and writes nothing; a release that meets a running capture waits a bounded time and then refuses
  before it stops anything. The captures a release starts itself inherit its hold and skip the shared step
  (``holds_exclusively``). A run that builds or removes a copy beside the live database takes holds shared too
  (:func:`copy_run`), so captures go on meanwhile and a release does not start.
* ``<db>.restore``: an exclusive, non-blocking lock of whoever makes or removes the restored copy of the database
  (:func:`restore_lock`), so two runs on one tenant never overlap: the shared hold lets them both through.

* ``<db>.helpers``: held by a run that builds or upgrades the copy of the database, and by every process it starts
  (:func:`helpers_hold`): the descriptor is passed on, so the hold outlives a killed run for as long as one of them lives.

One more file is not of a database: ``host.prepare``, the exclusive, non-blocking lock of the one run on the host that builds a
copy (:func:`prepare_run`).

A lock lives as long as its file descriptor, so it is released on every exit path (a return, an exception, or the process
dying, a SIGKILL included; for ``<db>.helpers`` the last of the processes): no hold is ever stale. Runs for other databases do not wait on each other.
"""
from __future__ import annotations

import fcntl
import os
import stat
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import TYPE_CHECKING

from deploy.backup.errors import (
    BackupBusyError,
    BackupError,
    BackupHeldError,
    RestoreBusyError,
    require,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping
    from contextlib import AbstractContextManager

LOCK_DIR_ENV = 'LIWAN_BACKUP_LOCK_DIR'
LOCK_DIR_NAME = 'liwan-backup-locks'
# The unit's ``RuntimeDirectory=`` creates it; ``LOCK_DIR_ENV`` only overrides it for a caller that is not root.
DEFAULT_LOCK_DIR = Path('/run') / LOCK_DIR_NAME
LOCK_FILE_MODE = 0o644
LOCK_SUFFIX = '.lock'
HOLD_SUFFIX = '.hold'
RESTORE_SUFFIX = '.restore'
HELPERS_SUFFIX = '.helpers'
# The one database every release holds: it leaves out the retired and unbound tenants, whose copies are still removed.
RELEASE_DATABASE = 'liwan_control'
# One lock for the whole host, whichever tenant the run is for; no database has this name, a dot is not allowed in one.
PREPARE_LOCK = 'host.prepare'
# The descriptor of its own exclusive hold that a release passes to the captures it starts (see `holds_exclusively`).
RELEASE_HOLD_FD_ENV = 'LIWAN_BACKUP_RELEASE_HOLD_FD'
# How long a release waits for a running capture before it refuses. Unmeasured: a staging drill is to time a real dump.
BACKUP_HOLD_WAIT_SECONDS = 600
HOLD_RETRY_SECONDS = 1
# A directory that others can write into would let them plant or replace a lock file.
UNSAFE_DIRECTORY_MODE = stat.S_IWGRP | stat.S_IWOTH


def lock_directory(environ: Mapping[str, str] | None = None) -> Path:
    """The private directory that holds the lock and hold files: ``LOCK_DIR_ENV`` when set, else ``DEFAULT_LOCK_DIR``.

    It is created ``0700`` when absent and refused unless it is a real directory (not a link) owned by this user that no
    group or other can write to, so nobody else can plant a lock directory or a symlink to one. A caller that cannot use
    the default (not root, no ``RuntimeDirectory``) is told to name another one; there is no fallback.
    """
    environ = os.environ if environ is None else environ
    configured = environ.get(LOCK_DIR_ENV, '').strip()
    directory = Path(configured) if configured else DEFAULT_LOCK_DIR
    hint = f'set {LOCK_DIR_ENV} to an absolute directory this user owns'
    require(directory.is_absolute(), f'{LOCK_DIR_ENV} must be an absolute path, not {configured!r}')
    try:
        directory.mkdir(mode=0o700, exist_ok=True)
        info = directory.lstat()
    except OSError as error:
        raise BackupError(f'cannot use the backup lock directory {directory}: {error.strerror}; {hint}') from error
    require(
        stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & UNSAFE_DIRECTORY_MODE,
        f'the backup lock directory {directory} is not a directory owned by this user without group or other '
        f'write access; {hint}',
    )
    return directory


def open_lock_file(path: Path) -> int:
    """Open (creating it if needed) the lock file read-only and return its descriptor.

    ``flock`` needs no write access, and the file holds no data, so it is created ``0644``
    (set explicitly, the umask must not narrow it) and a second user can lock the file the
    first one left behind. A symlink is refused, and so is anything but a regular file; the
    open never blocks, so a FIFO planted in a shared directory cannot hang the run.
    """
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        try:
            descriptor, created = os.open(path, flags | os.O_CREAT | os.O_EXCL, LOCK_FILE_MODE), True
        except FileExistsError:
            descriptor, created = os.open(path, flags), False
    except OSError as error:
        raise BackupError(f'cannot open the backup lock {path}: {error.strerror}') from error
    try:
        if created:
            os.fchmod(descriptor, LOCK_FILE_MODE)
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise BackupError(f'the backup lock {path} is not a regular file')
    except OSError as error:
        os.close(descriptor)
        raise BackupError(f'cannot prepare the backup lock {path}: {error.strerror}') from error
    except BackupError:
        os.close(descriptor)
        raise
    return descriptor


def is_current_file(descriptor: int, path: Path) -> bool:
    """Whether ``path`` still names the file ``descriptor`` has open: a lock on a deleted or replaced file locks nothing."""
    try:
        current = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:
        return False
    except OSError as error:
        raise BackupError(f'cannot check the backup lock {path}: {error.strerror}') from error
    held = os.fstat(descriptor)
    return (held.st_dev, held.st_ino) == (current.st_dev, current.st_ino)


def _flock(descriptor: int, operation: int, path: Path) -> bool:
    """Take a non-blocking lock; False when another process holds a conflicting one."""
    try:
        fcntl.flock(descriptor, operation | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    except OSError as error:
        raise BackupError(f'cannot lock {path}: {error.strerror}') from error
    return True


def holds_exclusively(hold_path: Path, environ: Mapping[str, str] | None = None) -> bool:
    """Whether this process already holds ``hold_path`` exclusively, through a descriptor the release that took the hold passed on.

    This is the only way past the shared step, and it cannot be claimed, only had: the descriptor named by
    ``RELEASE_HOLD_FD_ENV`` must be an open file that is the current ``hold_path`` (not a deleted or replaced one), and a
    non-blocking exclusive ``flock`` on it must succeed. That succeeds on the release's own open file description, which a
    child shares by inheriting the descriptor, and on nothing else: another description of the same file fails while the
    release holds it, so an ordinary caller that sets the variable, or opens the file itself, still meets the hold. If nobody
    holds it, the lock the probe takes is a real exclusive hold of this process, which excludes the release and every other
    capture the same way. Anything else (unset, not a descriptor, another file, a busy lock) answers no.
    """
    raw = (os.environ if environ is None else environ).get(RELEASE_HOLD_FD_ENV, '').strip()
    if not raw.isdecimal():
        return False
    descriptor = int(raw)
    try:
        current = is_current_file(descriptor, hold_path)
    except OSError:  # not an open descriptor of this process: nothing was passed on
        return False
    return current and _flock(descriptor, fcntl.LOCK_EX, hold_path)


@contextmanager
def _locked(path: Path, operation: int, refusal: BackupError) -> Iterator[None]:
    """Hold the ``flock`` of ``path`` for the length of the block, or raise ``refusal`` at once when somebody else has it."""
    descriptor = open_lock_file(path)
    try:
        if not _flock(descriptor, operation, path):
            raise refusal
        require(is_current_file(descriptor, path), f'the backup lock file {path} was replaced while it was locked')
        yield
    finally:
        os.close(descriptor)


def shared_hold(db: str) -> AbstractContextManager[None]:
    """Hold ``db`` shared: captures and other shared holders go on, and no release or ``restore-original`` may take it.

    One of those that holds it already refuses the run as :class:`BackupHeldError`.
    """
    return _locked(lock_directory() / f'{db}{HOLD_SUFFIX}', fcntl.LOCK_SH, BackupHeldError(db))


def restore_lock(db: str) -> AbstractContextManager[None]:
    """The exclusive, non-blocking lock of one run that makes or removes the restored copy of ``db``.

    Another such run refuses this one as :class:`RestoreBusyError`. It keeps out nothing else: take :func:`shared_hold` too.
    """
    path = lock_directory() / f'{db}{RESTORE_SUFFIX}'
    return _locked(path, fcntl.LOCK_EX, RestoreBusyError(f'another restore of database {db} is already running (lock {path})'))


@contextmanager
def copy_run(db: str) -> Iterator[None]:
    """Everything a run that makes or removes the restored copy of ``db`` holds, or its refusal at once.

    No other such run, no ``restore-original`` of ``db`` and no release at all: a release recreates the database service the run
    works in, and holds ``db`` only while the registry lists its tenant. So the run also holds, shared, the database that
    every release holds. Captures of both go on.
    """
    with restore_lock(db), shared_hold(db), shared_hold(RELEASE_DATABASE):
        yield


@contextmanager
def prepare_run(db: str) -> Iterator[None]:
    """What a run that builds the copy of ``db`` holds: :func:`copy_run`, and the host's one place for such a run.

    Two of them, for whichever tenants, would each find room on the disk and fill it together, and a full database volume stops
    every tenant. A run that removes a copy frees room and is not kept out.
    """
    path = lock_directory() / PREPARE_LOCK
    with _locked(path, fcntl.LOCK_EX, RestoreBusyError(f'another prepare or upgrade is running on this host (lock {path}): one at a time')), copy_run(db):
        yield


@contextmanager
def helpers_hold(db: str) -> Iterator[int]:
    """The one hold on the helpers of ``db``, as the descriptor a run hands to every process it starts (``pass_fds``).

    A process that a killed run of ``db`` left behind keeps the next one out: it may still create a container, or write through one.
    """
    path = lock_directory() / f'{db}{HELPERS_SUFFIX}'
    descriptor = open_lock_file(path)
    try:
        if not _flock(descriptor, fcntl.LOCK_EX, path):
            raise RestoreBusyError(f'a process of an earlier prepare or upgrade of database {db} is still running (lock {path}): try again when it '
                                   'has ended; discard --copy removes the container it works in')
        yield descriptor
    finally:
        os.close(descriptor)


def databases_with_helpers(*, besides: str) -> list[str]:
    """The databases, without ``besides``, whose run or a process it started is alive; what cannot be told is a :class:`BackupError`."""
    directory = lock_directory()
    try:
        names = sorted(name for name in os.listdir(directory) if name.endswith(HELPERS_SUFFIX) and name != f'{besides}{HELPERS_SUFFIX}')
    except OSError as error:
        raise BackupError(f'cannot list the backup lock directory {directory}: {error.strerror}') from error
    alive = []
    for name in names:
        descriptor = open_lock_file(directory / name)
        try:
            if not _flock(descriptor, fcntl.LOCK_EX, directory / name):
                alive.append(name.removesuffix(HELPERS_SUFFIX))
        finally:
            os.close(descriptor)
    return alive


@contextmanager
def database_lock(db: str) -> Iterator[None]:
    """Hold this database's capture lock, once no release holds the database.

    The hold file is taken shared first: a release holding it refuses the run as :class:`BackupHeldError`, before anything
    is written. Then the exclusive, non-blocking capture lock: another capture of the database refuses the run as
    :class:`BackupBusyError`. The captures a release starts itself skip the shared step, because the release's hold is exclusive: see
    :func:`holds_exclusively`.
    """
    directory = lock_directory()
    path = directory / f'{db}{LOCK_SUFFIX}'
    busy = BackupBusyError(f'another backup of database {db} is already running (lock {path}); refusing a concurrent run')
    hold = nullcontext() if holds_exclusively(directory / f'{db}{HOLD_SUFFIX}') else shared_hold(db)
    with hold, _locked(path, fcntl.LOCK_EX, busy):
        yield


class ReleaseHold:
    """The exclusive hold a release keeps on every database it is about to snapshot, until it commits or rolls back.

    ``acquire`` is all or nothing; ``require`` is the check the release makes before every statement that terminates the
    sessions of a database, so a database this process does not hold is never touched. The descriptors are not
    inheritable, so no child process (a compose run, a capture) keeps a hold alive, and a killed release frees them all.
    """

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self._held: dict[str, int] = {}

    def _path(self, database: str) -> Path:
        return self.directory / f'{database}{HOLD_SUFFIX}'

    def acquire(
        self,
        databases: Iterable[str],
        *,
        wait_seconds: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> list[str]:
        """Hold every database not yet held, waiting up to ``wait_seconds`` for running captures to end.

        Returns the databases still busy at the deadline (empty on success); on a refusal nothing stays held.
        """
        deadline = clock() + wait_seconds
        pending = [name for name in dict.fromkeys(databases) if name not in self._held]
        while True:
            try:
                pending = [name for name in pending if not self._take(name)]
            except BackupError:
                self.release()  # a lock file that cannot be used ends the attempt: nothing stays held
                raise
            if not pending:
                return []
            remaining = deadline - clock()
            if remaining <= 0:
                self.release()
                return pending
            sleep(min(HOLD_RETRY_SECONDS, remaining))

    def _take(self, database: str) -> bool:
        path = self._path(database)
        descriptor = open_lock_file(path)
        try:
            taken = _flock(descriptor, fcntl.LOCK_EX, path) and is_current_file(descriptor, path)
        except BackupError:
            os.close(descriptor)
            raise
        if taken:
            self._held[database] = descriptor
        else:
            os.close(descriptor)
        return taken

    def require(self, database: str) -> None:
        """Refuse unless this process still holds ``database``: held, and its hold file not deleted or replaced."""
        descriptor = self._held.get(database)
        require(
            descriptor is not None and is_current_file(descriptor, self._path(database)),
            f'the backup hold on database {database} is not held',
        )

    def descriptor(self, database: str) -> int:
        """The open hold file of ``database``, for a child that must inherit the hold (the release's own captures)."""
        self.require(database)
        return self._held[database]

    def release(self) -> None:
        """Drop every hold; calling it again, or with nothing held, does nothing."""
        for descriptor in self._held.values():
            os.close(descriptor)
        self._held.clear()
