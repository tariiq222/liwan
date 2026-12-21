# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The latest scheduled run of each tenant: how long its captures took and how many bytes they wrote.

``deploy.backup.schedule`` writes one small JSON file per tenant under ``<work-root>/tenant-runs/`` after its captures (the
newest run replaces the previous one, so the record stays bounded by the tenant count) and ``status --work-root`` reads them
back, so the growth of a tenant's capture time is visible long before it fills the hour between two runs.
"""
from __future__ import annotations

import json
import os
from collections.abc import Collection
from pathlib import Path

from deploy.backup.capture import RPO_SECONDS
from deploy.backup.errors import BackupError

RUNS_DIRECTORY = 'tenant-runs'
OUTCOME_STARTED = 'started'  # its captures began; a record that still says so belongs to a run in progress, or to one that was killed
OUTCOME_CAPTURED = 'captured'
OUTCOME_HELD = 'held'
OUTCOME_FAILED = 'failed'


def run_record_path(work_root: Path, tenant: str) -> Path:
    return work_root / RUNS_DIRECTORY / f'{tenant}.json'


def write_run(work_root: Path, tenant: str, record: dict[str, object]) -> None:
    """Replace the tenant's record atomically; raises ``OSError`` when the work root cannot be written."""
    path = run_record_path(work_root, tenant)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    with temporary.open('w', encoding='utf-8') as handle:
        handle.write(json.dumps(record, sort_keys=True) + '\n')
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(path)


def held_up_the_last_run(work_root: Path, tenant: str) -> bool:
    """Whether the tenant's previous run failed, never finished or took longer than the RPO; no or an unreadable record is no."""
    try:
        record = json.loads(run_record_path(work_root, tenant).read_text(encoding='utf-8'))
        return record['outcome'] in (OUTCOME_FAILED, OUTCOME_STARTED) or (record['duration_seconds'] or 0) > RPO_SECONDS
    except (OSError, ValueError, KeyError, TypeError):
        return False


def remove_stale_runs(work_root: Path, active: Collection[str]) -> None:
    """Delete the records of tenants the registry no longer binds, so ``status`` never shows a removed tenant."""
    directory = work_root / RUNS_DIRECTORY
    if not directory.is_dir():
        return
    for path in directory.glob('*.json'):
        if path.stem not in active:
            path.unlink()


def read_runs(work_root: Path) -> dict[str, object]:
    """Every tenant's latest record, by tenant id; an unreadable record is an error, not a missing tenant."""
    directory = work_root / RUNS_DIRECTORY
    if not directory.is_dir():
        return {}
    runs: dict[str, object] = {}
    for path in sorted(directory.glob('*.json')):
        try:
            runs[path.stem] = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as error:
            raise BackupError(f'the run record of {path.stem} is unreadable') from error
    return runs
