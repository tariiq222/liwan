# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The hourly run of ``liwan-tenant-backup.timer``: capture every active tenant, prune, check freshness.

``python3 -B -m deploy.backup.schedule`` lists the tenants the published registry still binds
(the same list the release captures from; retired tenants are not in it), then for each one in
turn captures an hourly artifact (and a daily one in the daily hour), prunes it with the
retention rule and checks that its newest complete artifact is within the RPO. The freshness
check runs after the capture, so it reports a tenant whose capture did not produce a new
artifact, never the normal hourly gap. The target is one hour of data loss (RPO), with no
point-in-time recovery.

A tenant whose database a release holds is skipped for that run (the capture exits ``cli.EXIT_HELD``): not a failure,
no alert, no effect on the exit code. A tenant that fails does not stop the others.
Tenants are captured oldest-backup-first, so one a run did not reach (or a release held) is first in the next. The run stops
starting captures once ``NEW_CAPTURE_DEADLINE_SECONDS`` have passed, and every tenant it did not reach is reported.
A stop signal (the unit's timeout) raises the same alerts for the tenant in flight and the rest before the run exits 1.
After its captures each tenant's duration and sizes are written to ``runs.py``'s record, which ``status --work-root`` reads.
The unit's kill time and the code's ceiling have one source: ``UNIT_TIMEOUT_SECONDS``, asserted equal to the unit file. Every failure raises ``backup_failed`` (or
``backup_stale``) through ``deploy/alerts.py`` with a closed reason, and the run exits 1.
Configuration is the environment in ``control-plane/tenant-backup.env.example``.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import signal
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from deploy import alerts
from deploy.backup import cli, runs
from deploy.backup.capture import RPO_SECONDS
from deploy.backup.errors import BackupError, require
from deploy.backup.manifest import KIND_DAILY, KIND_HOURLY

if TYPE_CHECKING:
    from collections.abc import Mapping

EXIT_OK = 0
EXIT_FAILED = 1

# ``TimeoutStartSec`` of liwan-tenant-backup.service; test_backup_schedule asserts the unit file holds this same number.
UNIT_TIMEOUT_SECONDS = 3300
# The run stops starting captures after this long, leaving the rest of the unit's time for the capture in flight, its prune and
# the freshness checks.
NEW_CAPTURE_DEADLINE_SECONDS = UNIT_TIMEOUT_SECONDS - 900
# The daily artifact is captured in the run that starts in this UTC hour (02:15, as the control plane's).
DAILY_CAPTURE_HOUR_UTC = 2
# A daily capture a release held is not lost: a marker per tenant under the work root asks for it again at each later run, until
# one succeeds. (The hourly one is not retried: the next hour takes it.)
DAILY_HELD_DIRECTORY = 'daily-held'

ENV_WORK_ROOT = 'LIWAN_TENANT_BACKUP_WORK_ROOT'
ENV_DATA_DIR = 'LIWAN_TENANT_BACKUP_DATA_DIR'
ENV_PG_DUMP = 'LIWAN_TENANT_BACKUP_PG_DUMP'
ENV_PG_HOST = 'LIWAN_TENANT_BACKUP_PG_HOST'
ENV_PG_PORT = 'LIWAN_TENANT_BACKUP_PG_PORT'
ENV_PG_USER = 'LIWAN_TENANT_BACKUP_PG_USER'
ENV_STORE_ROOT = 'LIWAN_TENANT_BACKUP_STORE_ROOT'

# The alert target when no tenant can be named: the list itself could not be read.
REGISTRY_TARGET = 'tenant-registry'
RUNS_TARGET = 'tenant-runs'
REASON_REGISTRY = 'tenant list unavailable'
REASON_NO_BACKUP = 'no complete backup exists'
REASON_PRUNE = 'retention prune failed'
REASON_AGE_CHECK = 'freshness check could not run'
REASON_DAILY_MARKER = 'daily capture marker could not be written'
REASON_RUN_RECORD = 'run record could not be written'
REASON_RECORD_CLEANUP = 'run records could not be cleaned'
REASON_NOT_REACHED = 'not reached before the run ceiling'



class RunTerminated(BaseException):
    """The unit's stop signal arrived (``TimeoutStartSec`` ran out): the run must name what it did not finish before it exits.

    A ``BaseException`` so that no ``except Exception`` between the signal and ``run`` can swallow it.
    """


Invoke = Callable[[list[str]], tuple[int, str]]
Alert = Callable[[list[str]], int]


@dataclass(frozen=True)
class ScheduleConfig:
    """Where the captures read from and work in; every path is the operator's, none is a secret."""

    work_root: Path
    data_dir: Path
    pg_dump: Path
    pg_host: str | None = None
    pg_port: str | None = None
    pg_user: str | None = None
    store_root: Path | None = None

    @classmethod
    def from_environment(cls, environ: Mapping[str, str]) -> ScheduleConfig:
        def required(name: str) -> str:
            value = environ.get(name, '').strip()
            require(bool(value), f'{name} is required')
            return value

        def optional(name: str) -> str | None:
            return environ.get(name, '').strip() or None

        store_root = optional(ENV_STORE_ROOT)
        return cls(
            work_root=Path(required(ENV_WORK_ROOT)),
            data_dir=Path(required(ENV_DATA_DIR)),
            pg_dump=Path(required(ENV_PG_DUMP)),
            pg_host=optional(ENV_PG_HOST),
            pg_port=optional(ENV_PG_PORT),
            pg_user=optional(ENV_PG_USER),
            store_root=Path(store_root) if store_root else None,
        )

    def daily_marker(self, tenant: str) -> Path:
        return self.work_root / DAILY_HELD_DIRECTORY / tenant

    def store_arguments(self) -> list[str]:
        return ['--store-root', str(self.store_root)] if self.store_root else []

    def capture_arguments(self, tenant: str, kind: str) -> list[str]:
        arguments = [
            'capture', '--tenant', tenant, '--kind', kind,
            '--work-root', str(self.work_root), '--data-dir', str(self.data_dir),
            '--pg-dump', str(self.pg_dump),
        ]
        for flag, value in (('--pg-host', self.pg_host), ('--pg-port', self.pg_port), ('--pg-user', self.pg_user)):
            if value:
                arguments += [flag, value]
        return arguments + self.store_arguments()


def capture_kinds(now: datetime, daily_held: bool = False) -> tuple[str, ...]:
    """The kinds one run captures: hourly always, daily as well in the daily hour or while a held daily is still owed."""
    return (KIND_HOURLY, KIND_DAILY) if now.hour == DAILY_CAPTURE_HOUR_UTC or daily_held else (KIND_HOURLY,)


def invoke_cli(argv: list[str]) -> tuple[int, str]:
    """Run one backup command in this process; its JSON report is returned, not printed."""
    stdout = io.StringIO()
    with contextlib.redirect_stdout(stdout):
        code = cli.main(argv)
    return code, stdout.getvalue()


def send_alert(argv: list[str]) -> int:
    return alerts.main(argv)


def run(
    config: ScheduleConfig,
    *,
    now: datetime | None = None,
    tenants: Callable[[], list[str]] = cli.registry_tenants,
    invoke: Invoke = invoke_cli,
    alert: Alert = send_alert,
    clock: Callable[[], float] = time.monotonic,
    stop: threading.Event | None = None,
) -> int:
    """Back up every active tenant once, oldest backup first; the exit code is 0 only when every tenant is fresh and reached."""
    started = clock()
    stopped = stop or threading.Event()
    current = now or datetime.now(timezone.utc)
    failures = 0

    def fail(target: str, reason: str, alert_arguments: list[str] | None = None) -> None:
        nonlocal failures
        failures += 1
        sys.stderr.write(f'tenant-backup: {target}: {reason}\n')
        arguments = alert_arguments or ['backup_failed', '--database', target, '--reason', reason]
        if alert(arguments) != alerts.EXIT_OK:
            sys.stderr.write('tenant-backup: the alert was not delivered\n')

    try:
        active = tenants()
    except BackupError:
        fail(REGISTRY_TARGET, REASON_REGISTRY)
        return EXIT_FAILED

    try:
        runs.remove_stale_runs(config.work_root, active)
    except OSError:
        fail(RUNS_TARGET, REASON_RECORD_CLEANUP)

    def expired() -> bool:
        # Once the stop signal came, no capture may start, even if something between the signal and here swallowed the
        # exception (a failing upload abort turns it into a storage error).
        return stopped.is_set() or clock() - started >= NEW_CAPTURE_DEADLINE_SECONDS

    # Every tenant is "not reached" until its captures finish; a stop signal names exactly those still in this list.
    pending: list[tuple[str, float | None]] = [(tenant, None) for tenant in active]
    try:
        ordered, ages_complete = oldest_first(config, active, invoke, expired)
        pending = ordered
        if not ages_complete:
            raise _CeilingPassed
        while pending:
            if expired():
                raise _CeilingPassed
            tenant = pending[0][0]
            capture_tenant(config, tenant, current, clock, invoke, fail, expired)
            pending.pop(0)
    except _CeilingPassed:
        pass
    except RunTerminated:
        sys.stderr.write('tenant-backup: stopped by the unit timeout\n')
    for unreached, unreached_age in pending:
        if current.hour == DAILY_CAPTURE_HOUR_UTC:
            # The daily was not captured: keep it owed so a later run takes it instead of losing the day's daily.
            mark_daily(config.daily_marker(unreached), fail, unreached, owed=True)
        report_not_reached(unreached, unreached_age, fail)
    return EXIT_FAILED if failures else EXIT_OK


class _CeilingPassed(Exception):
    """Control flow of ``run`` only: the ceiling passed, so no capture starts and the rest are reported."""


def capture_tenant(
    config: ScheduleConfig,
    tenant: str,
    current: datetime,
    clock: Callable[[], float],
    invoke: Invoke,
    fail: Callable[..., None],
    expired: Callable[[], bool],
) -> None:
    """Capture, record, prune and check one tenant; a kind the ceiling leaves no time for is skipped (a daily stays owed)."""
    tenant_started = clock()
    captured = True
    outcomes: set[str] = set()
    database_bytes: int | None = 0
    object_bytes: int | None = None
    marker = config.daily_marker(tenant)
    kinds = capture_kinds(current, marker.exists())
    for index, kind in enumerate(kinds):
        if index and expired():
            sys.stderr.write(f'tenant-backup: {tenant}: {", ".join(kinds[index:])} capture not started, ceiling passed\n')
            if KIND_DAILY in kinds[index:]:
                mark_daily(marker, fail, tenant, owed=True)
            break
        code, report = invoke(config.capture_arguments(tenant, kind))
        if code == cli.EXIT_HELD:
            # A release holds this tenant's database. That is no failure and raises no alert; its backup stays the oldest,
            # so the next run captures it first, and the freshness check below still reports a tenant that stays without
            # a new artifact past the RPO.
            sys.stderr.write(f'tenant-backup: {tenant}: {kind} capture skipped, held by a release\n')
            outcomes.add(runs.OUTCOME_HELD)
            if kind == KIND_DAILY:
                mark_daily(marker, fail, tenant, owed=True)
        elif code != cli.EXIT_OK:
            captured = False
            outcomes.add(runs.OUTCOME_FAILED)
            fail(tenant, f'{kind} capture failed')
        else:
            outcomes.add(runs.OUTCOME_CAPTURED)
            sizes = capture_sizes(report)
            database_bytes = None if sizes is None or database_bytes is None else database_bytes + sizes[0]
            object_bytes = None if sizes is None else sizes[1]
            if kind == KIND_DAILY:
                mark_daily(marker, fail, tenant, owed=False)
    # One outcome for the run: a failure outranks a hold, which outranks a clean capture.
    outcome = next(o for o in (runs.OUTCOME_FAILED, runs.OUTCOME_HELD, runs.OUTCOME_CAPTURED) if o in outcomes)
    try:
        runs.write_run(config.work_root, tenant, {
            'run_at': current.isoformat(), 'outcome': outcome,
            'duration_seconds': round(clock() - tenant_started, 1),
            'database_bytes': database_bytes, 'object_bytes': object_bytes,
        })
    except OSError:
        fail(tenant, REASON_RUN_RECORD)
    # A failed capture leaves the previous artifacts; the retention rule always keeps the newest of each kind.
    code, _report = invoke(['prune', '--tenant', tenant, *config.store_arguments()])
    if code != cli.EXIT_OK:
        fail(tenant, REASON_PRUNE)
    if captured:
        check_freshness(config, tenant, invoke, fail)


def oldest_first(
    config: ScheduleConfig,
    active: list[str],
    invoke: Invoke,
    expired: Callable[[], bool],
) -> tuple[list[tuple[str, float | None]], bool]:
    """Each tenant with the age of its newest complete artifact, in capture order, and whether every age was read in time.

    The oldest comes first; a tenant that has no artifact, or whose age cannot be read, sorts first (age ``None``): it is
    the one most in need. A tenant whose last run failed goes after all the others (a capture that fails slowly keeps the
    oldest backup and would otherwise lead every run and starve the rest). The order among equals is the registry's. When the
    ceiling passes during the reads, the tenants not yet read keep age ``None`` and the flag is false.
    """
    ages: list[tuple[str, float | None]] = []
    for tenant in active:
        if expired():
            ages.extend((rest, None) for rest in active[len(ages):])
            return ages, False
        ages.append((tenant, newest_age(config, tenant, invoke)))

    def order(item: tuple[str, float | None]) -> tuple[bool, float]:
        failed = runs.last_outcome(config.work_root, item[0]) == runs.OUTCOME_FAILED
        return failed, -(float('inf') if item[1] is None else item[1])

    return sorted(ages, key=order), True


def newest_age(config: ScheduleConfig, tenant: str, invoke: Invoke) -> float | None:
    code, report = invoke(['age', '--tenant', tenant, *config.store_arguments()])
    if code not in (cli.EXIT_OK, cli.EXIT_NOT_VERIFIED):
        return None
    try:
        age = json.loads(report)['age_seconds']
    except (ValueError, KeyError, TypeError):
        return None
    return float(age) if isinstance(age, (int, float)) else None


def capture_sizes(report: str) -> tuple[int, int] | None:
    """(encrypted database bytes this capture wrote, total bytes of all the tenant's objects in its index at that capture)."""
    try:
        manifest = json.loads(report)
        return int(manifest['ciphertext_bytes']), int(manifest['contents_object_bytes'])
    except (ValueError, KeyError, TypeError):
        return None


def report_not_reached(tenant: str, age: float | None, fail: Callable[..., None]) -> None:
    """Name a tenant the run left uncaptured: ``backup_stale`` once its newest artifact is past the RPO, else ``backup_failed``.

    ``backup_stale`` raises nothing for an artifact still inside the RPO, and an uncaptured tenant must always be heard.
    """
    if age is not None and age > RPO_SECONDS:
        fail(tenant, f'{REASON_NOT_REACHED}; newest backup is {int(age)} seconds old',
             ['backup_stale', '--database', tenant, '--age-seconds', str(int(age)), '--rpo-seconds', str(RPO_SECONDS)])
    else:
        fail(tenant, REASON_NOT_REACHED)


def mark_daily(marker: Path, fail: Callable[..., None], tenant: str, *, owed: bool) -> None:
    """Record that this tenant's daily capture is still owed (a release held it), or that it is done."""
    try:
        if owed:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
        else:
            marker.unlink(missing_ok=True)
    except OSError:
        fail(tenant, REASON_DAILY_MARKER)


def check_freshness(
    config: ScheduleConfig,
    tenant: str,
    invoke: Invoke,
    fail: Callable[..., None],
) -> None:
    """Report a tenant whose newest complete artifact is older than the RPO, or absent."""
    code, report = invoke(['age', '--tenant', tenant, *config.store_arguments()])
    if code == cli.EXIT_OK:
        return
    if code != cli.EXIT_NOT_VERIFIED:
        fail(tenant, REASON_AGE_CHECK)
        return
    try:
        age = json.loads(report)['age_seconds']
    except (ValueError, KeyError, TypeError):
        fail(tenant, REASON_AGE_CHECK)
        return
    if age is None:
        fail(tenant, REASON_NO_BACKUP)
        return
    fail(tenant, f'newest backup is {int(age)} seconds old',
         ['backup_stale', '--database', tenant, '--age-seconds', str(int(age)), '--rpo-seconds', str(RPO_SECONDS)])


def main(environ: Mapping[str, str] | None = None) -> int:
    try:
        config = ScheduleConfig.from_environment(environ if environ is not None else os.environ)
    except BackupError as error:
        sys.stderr.write(f'tenant-backup: {error}\n')
        return cli.EXIT_REFUSED

    stop = threading.Event()

    def terminate(_signal: int, _frame: object) -> None:
        stop.set()
        raise RunTerminated

    # systemd sends SIGTERM when TimeoutStartSec runs out: turn it into a report of every tenant not finished.
    signal.signal(signal.SIGTERM, terminate)
    return run(config, stop=stop)


if __name__ == '__main__':
    raise SystemExit(main())
