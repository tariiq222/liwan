# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Scheduled capture, retention, and freshness for one trusted source at a time.

The tenant unit selects active published bindings and preserves the budget for
other tenants. The control units run with independent credentials and timing.
The control check and the cross-host watcher can measure age without write access.
"""
from __future__ import annotations

import contextlib
import fcntl
import io
import json
import math
import os
import signal
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from deploy import alerts
from deploy.backup import cli, daily, reports, runs
from deploy.backup.capture import RPO_SECONDS
from deploy.backup.errors import BackupError, require
from deploy.backup.lock import open_lock_file
from deploy.backup.manifest import CONTROL_PLANE_SOURCE, KIND_DAILY, KIND_HOURLY, parse_stamp, require_tenant

if TYPE_CHECKING:
    from collections.abc import Mapping

EXIT_OK = 0
EXIT_FAILED = 1
UNIT_TIMEOUT_SECONDS = 3300
NEW_CAPTURE_DEADLINE_SECONDS = UNIT_TIMEOUT_SECONDS - 900
CONTROL_CAPTURE_DEADLINE_SECONDS = 1200
DAILY_CAPTURE_HOUR_UTC = daily.DAILY_CAPTURE_HOUR_UTC

ENV_WORK_ROOT = 'LIWAN_TENANT_BACKUP_WORK_ROOT'
ENV_DATA_DIR = 'LIWAN_TENANT_BACKUP_DATA_DIR'
ENV_PG_DUMP = 'LIWAN_TENANT_BACKUP_PG_DUMP'
ENV_PG_HOST = 'LIWAN_TENANT_BACKUP_PG_HOST'
ENV_PG_PORT = 'LIWAN_TENANT_BACKUP_PG_PORT'
ENV_PG_USER = 'LIWAN_TENANT_BACKUP_PG_USER'
ENV_STORE_ROOT = 'LIWAN_TENANT_BACKUP_STORE_ROOT'
ENV_START_DEADLINE = 'LIWAN_TENANT_BACKUP_START_DEADLINE_SECONDS'
CONTROL_PREFIX = 'LIWAN_CONTROL_BACKUP_'

REGISTRY_TARGET = 'tenant-registry'
RUNS_TARGET = 'tenant-runs'
REASON_REGISTRY = 'tenant list unavailable'
REASON_NO_BACKUP = 'no complete backup exists'
REASON_PRUNE = 'retention prune failed'
REASON_AGE_CHECK = 'freshness check could not run'
REASON_DAILY_MARKER = 'UTC daily state could not be read or written'
REASON_RUN_RECORD = 'run record could not be written'
REASON_RECORD_CLEANUP = 'run records could not be cleaned'
REASON_NOT_REACHED = 'not reached before the run ceiling'
REASON_DAILY_FAILED = 'UTC daily capture remains failed'
REASON_REPORT = 'scheduled evidence report could not be published'
OUTCOME_UNKNOWN = 'unknown'

Invoke = Callable[[list[str]], tuple[int, str]]
Alert = Callable[[list[str]], int]
Clock = Callable[[], float]
Binding = Callable[[str], dict[str, object]]


class RunTerminated(BaseException):
    """A stop signal interrupts work even when a subprocess or store is in flight."""


@dataclass(frozen=True)
class ScheduleConfig:
    work_root: Path
    data_dir: Path | None
    pg_dump: Path
    pg_host: str | None = None
    pg_port: str | None = None
    pg_user: str | None = None
    store_root: Path | None = None
    state_root: Path | None = None
    control_db: str | None = None
    report_dir: Path | None = None
    start_deadline: int = NEW_CAPTURE_DEADLINE_SECONDS

    @classmethod
    def from_environment(cls, environ: Mapping[str, str], *, control: bool = False) -> ScheduleConfig:
        prefix = CONTROL_PREFIX if control else 'LIWAN_TENANT_BACKUP_'

        def optional(name: str) -> str | None:
            return environ.get(name, '').strip() or None

        def required(suffix: str) -> str:
            name = prefix + suffix
            value = optional(name)
            require(value is not None, f'{name} is required')
            return value

        work = Path(required('WORK_ROOT'))
        state = optional(CONTROL_PREFIX + 'STATE_DIR') if control else None
        store = optional(prefix + 'STORE_ROOT')
        report = optional(reports.REPORT_DIR_ENV)
        deadline = optional(ENV_START_DEADLINE) if not control else None
        if deadline is not None:
            require(deadline.isascii() and deadline.isdecimal() and len(deadline) <= 4
                    and 0 < int(deadline) <= NEW_CAPTURE_DEADLINE_SECONDS, f'invalid {ENV_START_DEADLINE}')
        return cls(
            work_root=work,
            data_dir=None if control else Path(required('DATA_DIR')),
            pg_dump=Path(required('PG_DUMP')),
            pg_host=optional(prefix + 'PG_HOST'),
            pg_port=optional(prefix + 'PG_PORT'),
            pg_user=optional(prefix + 'PG_USER'),
            store_root=Path(store) if store else None,
            state_root=(Path(state) if state else work.with_name(work.name + '.state')) if control else None,
            control_db=required('DB_NAME') if control else None,
            report_dir=Path(report) if report else None,
            start_deadline=(CONTROL_CAPTURE_DEADLINE_SECONDS if control
                            else (int(deadline) if deadline else NEW_CAPTURE_DEADLINE_SECONDS)),
        )

    @property
    def records(self) -> Path:
        return self.state_root or self.work_root

    def daily_path(self, source: str) -> Path:
        return self.records / daily.DAILY_DIRECTORY / f'{require_tenant(source)}.json'

    def store_arguments(self) -> list[str]:
        return ['--store-root', str(self.store_root)] if self.store_root else []

    def capture_arguments(self, source: str, kind: str) -> list[str]:
        arguments = ['capture', *_source_arguments(source), '--kind', kind, '--work-root', str(self.work_root),
                     '--pg-dump', str(self.pg_dump)]
        arguments += ['--db-name', str(self.control_db)] if source == CONTROL_PLANE_SOURCE else ['--data-dir', str(self.data_dir)]
        for flag, value in (('--pg-host', self.pg_host), ('--pg-port', self.pg_port), ('--pg-user', self.pg_user)):
            if value:
                arguments += [flag, value]
        return arguments + self.store_arguments()


def _source_arguments(source: str) -> list[str]:
    return ['--control-plane'] if source == CONTROL_PLANE_SOURCE else ['--tenant', require_tenant(source)]


def invoke_cli(argv: list[str]) -> tuple[int, str]:
    """Run one backup command in this process; its JSON report is returned, not printed."""
    stdout = io.StringIO()
    with contextlib.redirect_stdout(stdout):
        code = cli.main(argv)
    return code, stdout.getvalue()


def send_alert(argv: list[str]) -> int:
    return alerts.main(argv)


def _document(report: str) -> dict[str, object]:
    try:
        value = json.loads(report)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.utcoffset() is not None else None


def _retired(document: Mapping[str, object], source: str) -> bool:
    return source != CONTROL_PLANE_SOURCE and document.get('source') == source and document.get('status') == 'skipped' \
        and document.get('reason') == 'retired'


@dataclass(frozen=True)
class Age:
    age: float | None = None
    captured_at: datetime | None = None
    daily_at: datetime | None = None
    known: bool = False
    retired: bool = False
    checked: float = 0
    measured_at: datetime | None = None


def read_age(config, source: str, invoke: Invoke, clock: Clock = time.monotonic) -> Age:
    code, raw = invoke(['age', *_source_arguments(source), *config.store_arguments()])
    checked = clock()
    if code not in (cli.EXIT_OK, cli.EXIT_NOT_VERIFIED):
        return Age()
    payload = _document(raw)
    if _retired(payload, source):
        return Age(retired=True)

    age = payload.get('age_seconds')
    captured_at = _timestamp(payload.get('newest_captured_at'))
    daily_at = _timestamp(payload.get('newest_daily_captured_at'))
    measured_at = _timestamp(payload.get('measured_at'))
    if isinstance(age, (float, int)) and type(age) is not bool and math.isfinite(age) and age >= 0:
        if measured_at and (captured_at is None or captured_at > measured_at or (daily_at and daily_at > captured_at)
                            or not math.isclose(age, (measured_at - captured_at).total_seconds(), rel_tol=0, abs_tol=1)):
            return Age()
        return Age(float(age), captured_at, daily_at, known=True, checked=checked, measured_at=measured_at)
    if 'age_seconds' in payload and age is None and captured_at is None and daily_at is None:
        return Age(known=True, checked=checked, measured_at=measured_at)
    return Age()


def _alert_age(source: str, age: float, fail: Callable[..., None], reason: str = 'newest backup is stale') -> None:
    fail(source, reason, ['backup_stale', '--database', source, '--age-seconds', str(max(RPO_SECONDS + 1, int(age))),
                          '--rpo-seconds', str(RPO_SECONDS)])


def _report_freshness(source: str, current: Age, fail: Callable[..., None], *, prior_gap: float | None = None) -> None:
    if current.retired:
        return
    gaps = [age for age in (current.age, prior_gap) if age is not None]
    if gaps and max(gaps) > RPO_SECONDS:
        _alert_age(source, max(gaps), fail, 'the newest available copy exceeded the RPO during this run')
    if not current.known:
        fail(source, REASON_AGE_CHECK)
    elif current.age is None:
        fail(source, REASON_NO_BACKUP)


def check_freshness(config, source: str, invoke: Invoke, fail: Callable[..., None]) -> Age:
    measurement = read_age(config, source, invoke)
    _report_freshness(source, measurement, fail)
    return measurement


@dataclass
class Run:
    config: ScheduleConfig
    invoke: Invoke
    fail: Callable[..., bool]
    now: Callable[[], datetime]
    clock: Clock
    expired: Callable[[], bool]
    stopped: threading.Event
    binding: Binding

    def publish(
        self, source: str, digest: str | None, *, age: Age, outcome: str, daily_status: str, prune: str, gap: float | None,
    ) -> None:
        if self.config.report_dir is None:
            return
        try:
            if source != CONTROL_PLANE_SOURCE:
                current = self.binding(source)
                if current.get('retired'):
                    return
                require(digest == reports.binding_digest(source, current), 'the backup report binding changed')
            breaches = [value for value in (age.age, gap) if value is not None]
            breached = True if any(value > RPO_SECONDS for value in breaches) else (
                False if age.known and age.age is not None and gap is not None else None)
            reports.write_schedule_report(
                self.config.report_dir, source, binding_sha256=digest, reported_at=self.now(),
                captured_at=age.captured_at, outcome=outcome, daily=daily_status, prune=prune, rpo_breached=breached,
                storage='local' if self.config.store_root is not None else 'offsite',
            )
        except (BackupError, OSError, ValueError):
            self.fail(source, REASON_REPORT)

    def digest(self, source: str) -> str | None:
        if self.config.report_dir is not None and source != CONTROL_PLANE_SOURCE:
            try:
                return reports.binding_digest(source, self.binding(source))
            except BackupError:
                # Failure is reported on publication; report I/O never prevents capture.
                return None
        return None

    def due_daily(self, source: str, prior: Age, instant: datetime, *, notify: bool = True) -> tuple[daily.Daily | None, str]:
        try:
            path = self.config.daily_path(source)
            old = daily.read(path)
            owed = daily.obligation(instant, old, prior.daily_at)
            missed = daily.missed_day(instant, old, prior.daily_at) if prior.known else None
            if missed is not None:
                pending = (*old.pending_missed_days, missed) if old else (missed,)
                checkpoint = old if old and old.day >= missed else daily.Daily(missed, 'failed')
                old = replace(checkpoint, missed_day=missed, pending_missed_days=pending)
                daily.write(path, old)
            while notify and old and old.pending_missed_days:
                missed, *remaining = old.pending_missed_days
                if not self.fail(source, f'{REASON_DAILY_FAILED} ({missed.isoformat()} UTC)'):
                    break
                old = replace(old, pending_missed_days=tuple(remaining))
                daily.write(path, old)
            if owed is not None:
                if old is not None:
                    owed = replace(owed, missed_day=old.missed_day, pending_missed_days=old.pending_missed_days)
                if owed.state == 'owed' and owed != old:
                    daily.write(path, owed)
        except (OSError, BackupError):
            self.fail(source, REASON_DAILY_MARKER)
            return None, OUTCOME_UNKNOWN
        if owed is None:
            return None, OUTCOME_UNKNOWN
        if owed.state == 'ok':
            if not prior.known:
                return owed, OUTCOME_UNKNOWN
            if prior.measured_at and (prior.daily_at is None or prior.daily_at.date() != owed.day):
                return owed, 'failed'
        return owed, owed.report_state

    def capture_source(self, source: str, prior: Age, *, hourly: bool) -> None:
        if prior.retired:
            return
        started, instant = self.clock(), self.now()
        digest = self.digest(source)
        daily_path = self.config.daily_path(source)
        owed, daily_status = self.due_daily(source, prior, instant)

        outcomes: set[str] = set()
        database_bytes: int | None = 0
        object_bytes: int | None = None
        gap: float | None = None
        kinds = [KIND_HOURLY] if hourly else []
        if owed and owed.day == instant.date() and owed.state in ('owed', 'retry') and prior.known:
            kinds.append(KIND_DAILY)
        daily_failed_now = False

        for kind in kinds:
            if self.expired():
                break
            if kind == KIND_DAILY:
                if self.now().date() != owed.day:
                    daily_status = 'failed'
                    break
                try:
                    daily.write(daily_path, replace(owed, state='attempting', attempts=owed.attempts + 1))
                except (OSError, BackupError):
                    self.fail(source, REASON_DAILY_MARKER)
                    daily_status = OUTCOME_UNKNOWN
                    break
            code, raw = self.invoke(self.config.capture_arguments(source, kind))
            payload = _document(raw)
            if code == cli.EXIT_OK and _retired(payload, source):
                return
            if code == cli.EXIT_OK:
                outcomes.add(runs.OUTCOME_CAPTURED)
                try:
                    database_bytes += int(payload['ciphertext_bytes'])
                    object_bytes = int(payload['contents_object_bytes'])
                except (ValueError, KeyError, TypeError):
                    database_bytes = object_bytes = None
                if gap is None and prior.age is not None:
                    gap = prior.age + self.clock() - prior.checked
            elif code == cli.EXIT_HELD:
                outcomes.add(runs.OUTCOME_HELD)
                sys.stderr.write(f'backup-schedule: {source}: {kind} held by a release\n')
            else:
                outcomes.add(runs.OUTCOME_FAILED)
                self.fail(source, f'{kind} capture failed')
                daily_failed_now = kind == KIND_DAILY

            if kind == KIND_DAILY:
                attempts = owed.attempts + 1
                if code == cli.EXIT_OK:
                    try:
                        capture_day = parse_stamp(payload['captured_at']).date() if 'captured_at' in payload else owed.day
                    except (BackupError, TypeError):
                        capture_day = None
                    state = replace(owed, state='ok' if capture_day == owed.day else 'failed', attempts=attempts)
                elif code == cli.EXIT_HELD:
                    state = owed
                else:
                    transient = code == cli.EXIT_TRANSIENT
                    state = replace(owed, state='retry' if transient and attempts == 1 else 'failed', attempts=attempts)
                daily_status = state.report_state
                try:
                    daily.write(daily_path, state)
                except (OSError, BackupError):
                    self.fail(source, REASON_DAILY_MARKER)
                    daily_status = OUTCOME_UNKNOWN

        if daily_status == 'failed' and not daily_failed_now and (owed is None or owed.missed_day != owed.day):
            self.fail(source, REASON_DAILY_FAILED)
        outcome = next((item for item in (runs.OUTCOME_FAILED, runs.OUTCOME_HELD, runs.OUTCOME_CAPTURED)
                        if item in outcomes), OUTCOME_UNKNOWN)
        if outcomes:
            try:
                runs.write_run(self.config.records, source, {
                    'run_at': instant.isoformat(), 'outcome': outcome, 'duration_seconds': round(self.clock() - started, 1),
                    'database_bytes': database_bytes, 'object_bytes': object_bytes,
                })
            except (OSError, BackupError):
                self.fail(source, REASON_RUN_RECORD)
        if self.stopped.is_set():
            self.fail(source, REASON_NOT_REACHED)
            self.publish(source, digest, age=Age(), outcome=outcome, daily_status=OUTCOME_UNKNOWN if daily_status == 'ok' else daily_status,
                         prune=OUTCOME_UNKNOWN, gap=gap)
            return
        prune = OUTCOME_UNKNOWN
        if outcomes:
            code, raw = self.invoke(['prune', *_source_arguments(source), *self.config.store_arguments()])
            if code == cli.EXIT_OK and _retired(_document(raw), source):
                return
            prune = 'ok' if code == cli.EXIT_OK else 'failed'
            if prune == 'failed':
                self.fail(source, REASON_PRUNE)
        current = Age() if self.stopped.is_set() else read_age(self.config, source, self.invoke, self.clock)
        if current.retired:
            return
        if gap is None and prior.age is not None and current.known:
            gap = prior.age + self.clock() - prior.checked
        if daily_status == 'ok':
            if not current.known:
                daily_status = OUTCOME_UNKNOWN
            elif current.measured_at and (current.daily_at is None or current.daily_at.date() != owed.day):
                daily_status = 'failed'
                self.fail(source, REASON_DAILY_FAILED)
        _report_freshness(source, current, self.fail, prior_gap=gap)
        self.publish(source, digest, age=current, outcome=outcome, daily_status=daily_status, prune=prune, gap=gap)


def run(
    config: ScheduleConfig,
    *,
    now: datetime | None = None,
    tenants: Callable[[], list[str]] = cli.registry_tenants,
    invoke: Invoke = invoke_cli,
    alert: Alert = send_alert,
    clock: Clock = time.monotonic,
    stop: threading.Event | None = None,
    binding: Binding = cli.registry_binding,
    control_mode: str | None = None,
) -> int:
    """Capture every active source once, with failed tenants behind other tenants on the next pass."""
    started = clock()
    stopped = stop or threading.Event()
    failures = 0

    def current() -> datetime:
        return now.astimezone(timezone.utc) + timedelta(seconds=clock() - started) if now else datetime.now(timezone.utc)

    def fail(target: str, reason: str, alert_arguments: list[str] | None = None) -> bool:
        nonlocal failures
        failures += 1
        sys.stderr.write(f'backup-schedule: {target}: {reason}\n')
        delivered = alert(alert_arguments or ['backup_failed', '--database', target, '--reason', reason]) == alerts.EXIT_OK
        if not delivered:
            sys.stderr.write('backup-schedule: the alert was not delivered\n')
        return delivered

    try:
        active = [CONTROL_PLANE_SOURCE] if control_mode else tenants()
        require(control_mode or CONTROL_PLANE_SOURCE not in active, 'tenant source cannot name the control database')
        require(len(set(active)) == len(active), 'the tenant list contains duplicate sources')
        for source in active:
            require_tenant(source)
    except BackupError:
        fail(REGISTRY_TARGET, REASON_REGISTRY)
        return EXIT_FAILED
    if not active:
        # Still remove local run records for retired tenants.
        try:
            runs.remove_stale_runs(config.records, active)
        except OSError:
            fail(RUNS_TARGET, REASON_RECORD_CLEANUP)
        return EXIT_FAILED if failures else EXIT_OK

    def expired() -> bool:
        return stopped.is_set() or clock() - started >= config.start_deadline

    pending = dict.fromkeys(active, Age())
    runner = Run(config, invoke, fail, current, clock, expired, stopped, binding)
    lock_fd = None
    locked = False
    try:
        config.records.mkdir(parents=True, exist_ok=True)
        lock_fd = open_lock_file(config.records / '.schedule.lock')
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except BlockingIOError:
            # In particular the control hourly and daily unit instances share
            # one state lock. The winner takes a due daily; a later hourly
            # tick catches it if the losing unit triggered just after 02:15.
            return EXIT_OK
        try:
            runs.remove_stale_runs(config.records, active)
            for path in (config.records / daily.DAILY_DIRECTORY).glob('*.json'):
                if path.stem not in pending:
                    path.unlink()
        except OSError:
            fail(RUNS_TARGET, REASON_RECORD_CLEANUP)
        for source in active:
            if expired():
                break
            pending[source] = read_age(config, source, invoke, clock)
        if not expired():
            def order(source: str) -> tuple[bool, float]:
                prior_age = pending[source].age
                return (runs.last_outcome(config.records, source) == runs.OUTCOME_FAILED,
                        -math.inf if prior_age is None else -prior_age)

            for source in sorted(pending, key=order):
                if expired():
                    break
                runner.capture_source(source, pending[source], hourly=control_mode != KIND_DAILY)
                del pending[source]
    except RunTerminated:
        sys.stderr.write('backup-schedule: stopped by the unit timeout\n')
    except (OSError, BackupError):
        fail(CONTROL_PLANE_SOURCE if control_mode else RUNS_TARGET, REASON_RUN_RECORD)
    finally:
        try:
            for source, age in pending.items():
                if age.retired or (lock_fd is not None and not locked):
                    continue
                gap = age.age + clock() - age.checked if age.age is not None else None
                if gap is not None and gap > RPO_SECONDS:
                    _alert_age(source, gap, fail, REASON_NOT_REACHED)
                else:
                    fail(source, REASON_NOT_REACHED)
                if locked:
                    _, daily_status = runner.due_daily(source, age, current(), notify=False)
                    runner.publish(source, runner.digest(source), age=Age(), outcome=OUTCOME_UNKNOWN,
                                   daily_status=daily_status, prune=OUTCOME_UNKNOWN, gap=gap)
        finally:
            if lock_fd is not None:
                os.close(lock_fd)
    return EXIT_FAILED if failures else EXIT_OK


def main(environ: Mapping[str, str] | None = None, argv: list[str] | None = None) -> int:
    environ = environ if environ is not None else os.environ
    arguments = argv if argv is not None else []
    mode = arguments[1] if len(arguments) == 2 and arguments[0] == 'control' else None
    if arguments and mode not in (KIND_DAILY, KIND_HOURLY, 'check'):
        sys.stderr.write('usage: python3 -B -m deploy.backup.schedule [control hourly|daily|check]\n')
        return cli.EXIT_REFUSED
    if mode == 'check':
        raw = environ.get(CONTROL_PREFIX + 'STORE_ROOT', '').strip()

        @dataclass(frozen=True)
        class CheckStore:
            def store_arguments(self) -> list[str]:
                return ['--store-root', raw] if raw else []

        reported = False

        def fail(source: str, reason: str, arguments: list[str] | None = None) -> None:
            nonlocal reported
            reported = True
            sys.stderr.write(f'backup-schedule: {source}: {reason}\n')
            if send_alert(arguments or ['backup_failed', '--database', source, '--reason', reason]) != alerts.EXIT_OK:
                sys.stderr.write('backup-schedule: the alert was not delivered\n')

        check_freshness(CheckStore(), CONTROL_PLANE_SOURCE, invoke_cli, fail)
        return EXIT_FAILED if reported else EXIT_OK
    try:
        config = ScheduleConfig.from_environment(environ, control=mode is not None)
    except BackupError as error:
        sys.stderr.write(f'backup-schedule: {error}\n')
        return cli.EXIT_REFUSED

    stop = threading.Event()

    def terminate(_signal: int, _frame: object) -> None:
        stop.set()
        raise RunTerminated

    signal.signal(signal.SIGTERM, terminate)
    return run(config, stop=stop, control_mode=mode)


if __name__ == '__main__':
    raise SystemExit(main(argv=sys.argv[1:]))
