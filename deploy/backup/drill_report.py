# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Publish the latest real offsite tenant exercise without changing the restore's outcome."""
from __future__ import annotations

import contextlib
import io
import math
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from deploy import alerts
from deploy.backup import artifact, reports
from deploy.backup.errors import BackupError, require
from deploy.backup.manifest import BACKUP_KINDS, CONTROL_PLANE_SOURCE, TENANT_RE, as_utc, is_real_sha256

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

REASON_DRILL_FAILED = 'the offsite restore drill did not complete'
REASON_UNVERIFIED = 'the offsite restore drill did not verify'
REASON_BINDING = 'the offsite restore drill binding could not be verified'
REASON_REPORT = 'the offsite restore drill report could not be published'

REPORT_ERRORS = (BackupError, OSError, ValueError)


@dataclass(frozen=True)
class Evidence:
    captured_at: datetime | None = None
    elapsed_seconds: float | None = None
    verified: bool = False


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _timestamp(value: object) -> datetime:
    require(isinstance(value, str), 'drill timestamp is missing')
    return as_utc(datetime.fromisoformat(value))


def _exercise_evidence(record: Mapping[str, object], tenant: str, start: datetime, end: datetime) -> Evidence:
    require(record.get('tenant') == tenant and type(record.get('schema_version')) is int and record['schema_version'] == 1
            and is_real_sha256(record.get('source_manifest_sha256')), 'the drill record identity is invalid')
    captured = _timestamp(record.get('artifact_captured_at'))
    started = _timestamp(record.get('started_at'))
    finished = _timestamp(record.get('finished_at'))
    require(start <= started <= finished <= end and captured <= started, 'the drill record timestamps are invalid')
    key = record.get('artifact_key')
    is_retained_artifact = any(
        key == artifact.artifact_prefix(tenant, kind, captured) + artifact.ARTIFACT_CIPHERTEXT_NAME for kind in BACKUP_KINDS
    )
    require(is_retained_artifact, 'the drill record does not name a retention artifact')
    elapsed = record.get('elapsed_seconds')
    require(type(elapsed) in (int, float) and 0 <= elapsed <= (end - start).total_seconds() and math.isfinite(elapsed),
            'the drill duration is invalid')
    verified = all(record.get(field) is True for field in ('restore_verified', 'rpo_ok', 'rto_ok'))
    return Evidence(captured, float(elapsed), verified)


def _active_binding(
    tenant: str, binding: Callable[[str], Mapping[str, object]],
) -> tuple[dict[str, object], str]:
    raw = dict(binding(tenant))
    require(raw.get('retired') is False, 'the restore drill tenant is not currently bound')
    digest = reports.binding_digest(tenant, raw)
    require(digest is not None, 'the restore drill tenant binding is invalid')
    return raw, digest



def _binding_unchanged(
    tenant: str, binding: Callable[[str], Mapping[str, object]], digest: str,
) -> bool:
    try:
        return _active_binding(tenant, binding)[1] == digest
    except Exception:
        return False


def alert_drill_failure(tenant: str, reason: str, environ: Mapping[str, str]) -> None:
    """Deliver an approved fixed reason; callers must not pass exception text or paths."""
    try:
        # The caller owns stdout and prints the drill result as a single JSON document.
        with contextlib.redirect_stdout(io.StringIO()):
            code = alerts.main(['restore_drill_failed', '--database', tenant, '--reason', reason], env=environ)
    except Exception:  # the alert must preserve the drill's result or original exception
        code = alerts.EXIT_DELIVERY_FAILED
    if code != alerts.EXIT_OK:
        sys.stderr.write('backup-drill: the restore drill alert was not delivered\n')


def _publish(directory: Path, tenant: str, digest: str, finished: datetime, evidence: Evidence) -> bool:
    try:
        reports.write_drill_report(
            directory, tenant, binding_sha256=digest, finished_at=finished, captured_at=evidence.captured_at,
            verified=evidence.verified, elapsed_seconds=evidence.elapsed_seconds,
        )
    except REPORT_ERRORS:
        sys.stderr.write(f'backup-drill: {REASON_REPORT}\n')
        return False
    return True


def report_drill(
    tenant: str,
    execute: Callable[[Mapping[str, object]], dict[str, object]],
    binding: Callable[[str], Mapping[str, object]],
    *,
    environ: Mapping[str, str],
) -> dict[str, object]:
    """Wrap an offsite exercise; the operator must exclude local and fixture-clock runs.

    The callback gets the exact initial binding. Re-reading the registry before
    publication prevents evidence for a reassigned tenant from inheriting a pass.
    Earlier evidence is invalidated before work starts, so a crashed process does
    not leave green evidence for an interrupted exercise.
    """
    require(TENANT_RE.fullmatch(tenant) is not None and tenant != CONTROL_PLANE_SOURCE, 'the drill tenant id is invalid')
    configured = environ.get(reports.REPORT_DIR_ENV, '').strip()
    require(bool(configured), 'the offsite drill report directory is not configured')
    directory = Path(configured)
    with reports.drill_report_lock(directory, tenant) as locked:
        if not locked:
            alert_drill_failure(tenant, REASON_REPORT, environ)
            return execute(_active_binding(tenant, binding)[0])
        return _report_locked(directory, tenant, execute, binding, environ)


def _report_locked(
    directory: Path, tenant: str,
    execute: Callable[[Mapping[str, object]], dict[str, object]],
    binding: Callable[[str], Mapping[str, object]], environ: Mapping[str, str],
) -> dict[str, object]:
    started = _now()
    try:
        reports.clear_drill_report(directory, tenant)
    except REPORT_ERRORS:
        sys.stderr.write('backup-drill: previous drill evidence could not be invalidated\n')

    digest = None
    try:
        initial, digest = _active_binding(tenant, binding)
        record = execute(initial)
    except BaseException:
        finished = _now()
        matches = digest is not None and _binding_unchanged(tenant, binding, digest)
        if digest is not None:
            _publish(directory, tenant, digest, finished, Evidence())
        alert_drill_failure(tenant, REASON_DRILL_FAILED if matches else REASON_BINDING, environ)
        raise

    finished = _now()
    evidence = Evidence()
    if not _binding_unchanged(tenant, binding, digest):
        reason = REASON_BINDING
    else:
        reason = REASON_UNVERIFIED
        try:
            evidence = _exercise_evidence(record, tenant, started, finished)
        except (BackupError, AttributeError, TypeError, ValueError):
            # Malformed output cannot act as offsite evidence, even if the restore
            # itself returned normally. Retain the caller's original result.
            evidence = Evidence()
    published = _publish(directory, tenant, digest, finished, evidence)
    if not published or not evidence.verified:
        alert_drill_failure(tenant, reason if published else REASON_REPORT, environ)
    return record
