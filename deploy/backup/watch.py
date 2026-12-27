# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""How long a backup job may take: never for standing still, never past the time its size allows.

:func:`follow` watches how far a child is: the bytes it wrote, and whatever else its caller can see move. It ends a
child that moved nothing for :data:`STALL_SECONDS`, that wrote more than its caller allows, or that is about to fill the
disk it writes on. :func:`run` is ``subprocess.run`` with that watch on the programs a backup writes large files with.

Movement alone never keeps a job alive: a stage that trickles a few bytes a minute would. :func:`ceiling` gives the whole
job a total time, :func:`ceiling_seconds` of the largest workspace size :func:`cover` was told, and ends it at that time
wherever it is, in a child, a request to the bucket or its own hashing, with ``stage_ceiling``. :func:`moved` is how the
job's own work, bytes it hashed, packed or unpacked, is reported as progress; time spent without moving bytes is not.
"""
from __future__ import annotations

import shutil
import signal
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from deploy.backup.disk_space import STORAGE_RESERVE_BYTES
from deploy.backup.errors import CaptureLimitError, StageCeilingError, StageStalledError, StorageInsufficientError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

# A stage that moved nothing for this long is stuck, below the control plane's own limit of 30 minutes of silence. The
# longest silence of a healthy one is a single index of pg_restore.
STALL_SECONDS = 1200
PROGRESS_SECONDS = 30  # how often a stage that moves is reported
POLL_SECONDS = 0.1
# The slowest a job may move its workspace, whatever it does: capture, encrypt and upload, or fetch, open and restore. Ten
# times below what one ordinary host measured (3 GiB in under three minutes either way). A job gets the floor and one more
# second for each such amount of bytes: 10 GiB of files and a 2 GiB database may take two hours and 42 minutes.
SLOWEST_BYTES_PER_SECOND = 2 * 1024 * 1024
CEILING_FLOOR_SECONDS = 3600
# The longest any job may take, whatever its size: 162 GiB at that slowest speed. The final deletion of a workspace relies on
# no capture living longer: it purges the off-site backups only once every capture that began before access was stopped is
# over (`CAPTURE_DRAIN_SECONDS` in apps/control-plane/src/commercial/tenant-deletion-run.ts, which must stay above this).
MAXIMUM_JOB_SECONDS = 24 * 3600
# The argument after which each program of a backup names the one file it writes.
OUTPUT_FLAGS = {'pg_dump': '-f', 'pg_restore': '-f', 'openssl': '-out'}


def ceiling_seconds(size: int) -> float:
    """The total time a job on a workspace of ``size`` bytes may take, never above :data:`MAXIMUM_JOB_SECONDS`."""
    return min(CEILING_FLOOR_SECONDS + size / SLOWEST_BYTES_PER_SECOND, MAXIMUM_JOB_SECONDS)


_job_started: float | None = None
_reporter: Callable[[], None] = lambda: None
_reported_at = 0.0


def report_progress_to(reporter: Callable[[], None]) -> None:
    """Where this process reports that it still moves (the console effect's progress line); by default nowhere."""
    global _reporter
    _reporter = reporter


def moved() -> None:
    """The job moved bytes of its own: reported, at most once every :data:`PROGRESS_SECONDS`."""
    global _reported_at
    now = time.monotonic()
    if now - _reported_at >= PROGRESS_SECONDS:
        _reported_at = now
        _reporter()


def _expired(_signum, _frame) -> None:
    raise StageCeilingError


@contextmanager
def ceiling() -> Iterator[None]:
    """Run the job, from the main thread, under its total time: the floor until :func:`cover` names its size.

    The time runs on ``SIGALRM``; a job inside a job keeps the outer one's.
    """
    global _job_started
    if _job_started is not None:
        yield
        return
    previous = signal.signal(signal.SIGALRM, _expired)
    _job_started = time.monotonic()
    try:
        cover(0)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
        _job_started = None


def cover(size: int) -> None:
    """Let the running job take as long as a workspace of ``size`` bytes may; a smaller size never shortens it."""
    if _job_started is None:
        return
    remaining = _job_started + ceiling_seconds(size) - time.monotonic()
    if remaining > signal.getitimer(signal.ITIMER_REAL)[0]:
        signal.setitimer(signal.ITIMER_REAL, max(remaining, 0.001))


def follow(
    child: subprocess.Popen,
    position: Callable[[], tuple[int, ...]],
    *,
    written_to: Path | None = None,
    limit: int | None = None,
    progressed: Callable[[], None] | None = None,
) -> None:
    """Wait for ``child``, or raise a named refusal while it still runs; the caller ends it.

    ``position`` says how far the child is, the bytes it wrote first. ``written_to`` is the directory of its output,
    whose disk keeps its reserve; ``limit`` is the most it may write. Its movement is reported to ``progressed``, by
    default where :func:`report_progress_to` said.
    """
    last = position()
    moved = reported = time.monotonic()
    while True:
        try:
            child.wait(timeout=POLL_SECONDS)
            return
        except subprocess.TimeoutExpired:
            now, current = time.monotonic(), position()
        if current != last:
            last, moved = current, now
            if now - reported >= PROGRESS_SECONDS:
                (progressed or _reporter)()
                reported = now
        if now - moved >= STALL_SECONDS:
            raise StageStalledError
        if limit is not None and current[0] > limit:
            raise CaptureLimitError
        if written_to is not None and shutil.disk_usage(written_to).free < STORAGE_RESERVE_BYTES:
            raise StorageInsufficientError


def run(argv, **options) -> subprocess.CompletedProcess:
    """``subprocess.run``, watched when ``argv`` is a program that writes one large file and nothing but text to its pipes."""
    output = _output_file([str(argument) for argument in argv])
    if output is None:
        return subprocess.run(argv, **options)
    with tempfile.TemporaryFile('w+') as stdout, tempfile.TemporaryFile('w+') as stderr:
        child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr)
        try:
            follow(child, lambda: (output.stat().st_size if output.exists() else 0,), written_to=output.parent)
        except BaseException:
            child.kill()
            child.wait()
            raise
        stdout.seek(0)
        stderr.seek(0)
        return subprocess.CompletedProcess(argv, child.returncode, stdout.read(), stderr.read())


def _output_file(argv: list[str]) -> Path | None:
    flag = OUTPUT_FLAGS.get(Path(argv[0]).name)
    return Path(argv[argv.index(flag) + 1]) if flag in argv else None
