# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The latest scheduled run of each tenant: how long its captures took and how many bytes they wrote.

``deploy.backup.schedule`` writes one small JSON file per tenant under ``<work-root>/tenant-runs/`` after its captures (the
newest run replaces the previous one, so the record stays bounded by the tenant count) and ``status --work-root`` reads them
back, so the growth of a tenant's capture time is visible long before the run ceiling is hit.
"""
from __future__ import annotations

import json
from pathlib import Path

from deploy.backup.errors import BackupError

RUNS_DIRECTORY = 'tenant-runs'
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
    temporary.write_text(json.dumps(record, sort_keys=True) + '\n', encoding='utf-8')
    temporary.replace(path)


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
