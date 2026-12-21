# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Offsite control drill evidence shared by the restore tool and release rehearsal."""
from __future__ import annotations

import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from deploy.backup.capture import RetentionPolicy, recovery_objectives
from deploy.backup.drill_report import REASON_REPORT, REASON_UNVERIFIED, alert_drill_failure
from deploy.backup.errors import BackupError
from deploy.backup.manifest import CONTROL_PLANE_SOURCE, as_utc
from deploy.backup.reports import REPORT_DIR_ENV, clear_drill_report, drill_report_lock, write_drill_report


@dataclass
class ControlExercise:
    captured_at: datetime | None = None
    verified: bool = False


@contextmanager
def control_exercise(environ, *, enabled: bool):
    """Replace old success before running, and publish success only after the whole exercise passes."""
    attempt = ControlExercise()
    configured = environ.get(REPORT_DIR_ENV, '').strip()
    if not enabled or not configured:
        yield attempt
        return
    directory = Path(configured)
    with drill_report_lock(directory, CONTROL_PLANE_SOURCE) as locked:
        if not locked:
            alert_drill_failure(CONTROL_PLANE_SOURCE, REASON_REPORT, environ)
            yield attempt
            return
        try:
            clear_drill_report(directory, CONTROL_PLANE_SOURCE)
        except (OSError, BackupError, ValueError):
            alert_drill_failure(CONTROL_PLANE_SOURCE, REASON_REPORT, environ)
        started = as_utc(None)
        began = time.monotonic()
        completed = False
        try:
            yield attempt
            completed = True
        finally:
            elapsed = time.monotonic() - began
            rpo, rto = recovery_objectives(attempt.captured_at, started, elapsed, RetentionPolicy())
            verified = completed and attempt.verified and rpo and rto
            try:
                write_drill_report(directory, CONTROL_PLANE_SOURCE, binding_sha256=None, finished_at=as_utc(None),
                                   captured_at=attempt.captured_at, verified=verified, elapsed_seconds=elapsed)
            except (OSError, BackupError, ValueError):
                alert_drill_failure(CONTROL_PLANE_SOURCE, REASON_REPORT, environ)
            else:
                if not verified:
                    alert_drill_failure(CONTROL_PLANE_SOURCE, REASON_UNVERIFIED, environ)
