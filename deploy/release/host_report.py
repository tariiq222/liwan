#!/usr/bin/env python3
"""Writes the host's release state as one file the control plane reads: ``host-release.<host-id>.json``.

    host_report.py --environment <name> --host-id <id> --out-dir <dir>

The state is the host's own ``status_report`` (what ``release.py status`` prints), cut down to commits, refs, phases,
instants and codes. The script only reads state and writes that one file, atomically (mode 0644, same directory): it takes
no lock, runs no release and never touches a pool's state. The contract is ``hostReleaseFileSchema`` in
``packages/commercial-contracts/src/platform/read/releases.ts``. Nothing installs or schedules it.

Exit codes: 0 written, 2 refused (bad host id or output directory), 4 the state could not be read (nothing is written)."""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from deploy.release import pools  # noqa: E402 - path set just above
from deploy.release.common import EXIT_FAILED, EXIT_OK, EXIT_REFUSED, ReleaseError, write_atomic  # noqa: E402
from deploy.release.release import Paths, load_config, status_report  # noqa: E402

CONTRACT = 1
# The backup evidence files `<slug>.drill.json` and `<slug>.watch.json` share the report directory, so `host-release.drill.json` could be one
# of them: these two ids are never hosts (the contract's HOST_ID_RESERVED).
RESERVED_HOST_IDS = ('drill', 'watch')
HOST_ID = re.compile(rf'^(?!(?:{"|".join(RESERVED_HOST_IDS)})$)[a-z0-9][a-z0-9-]{{0,62}}$')
COMMIT = re.compile(r'^[0-9a-f]{40}$')
REF = re.compile(r'^[A-Za-z0-9._/-]{1,200}$')
PHASE = re.compile(r'^[a-z][a-z0-9_]{0,47}$')
CODE = re.compile(r'^[a-z][a-z0-9_]{0,63}$')
UNKNOWN_CODE = 'unknown'


def file_name(host_id: str) -> str:
    return f'host-release.{host_id}.json'


def instant(value: object) -> str:
    """An ISO instant with an offset, as the state files write it, as UTC with a ``Z``."""
    if not isinstance(value, str):
        raise ReleaseError('status_invalid', EXIT_FAILED)
    try:
        parsed = datetime.fromisoformat(value[:-1] + '+00:00' if value.endswith('Z') else value)
    except ValueError:
        raise ReleaseError('status_invalid', EXIT_FAILED) from None
    if parsed.tzinfo is None:
        raise ReleaseError('status_invalid', EXIT_FAILED)
    return parsed.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def matching(pattern: re.Pattern, value: object) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ReleaseError('status_invalid', EXIT_FAILED)
    return value


def served_entry(record: dict | None) -> dict | None:
    return record and {'commit': matching(COMMIT, record['commit']), 'ref': matching(REF, record['ref']), 'at': instant(record['at'])}


def run_entry(record: dict | None) -> dict | None:
    return record and {'commit': matching(COMMIT, record['commit']), 'ref': matching(REF, record['ref']),
                       'phase': matching(PHASE, record['phase']), 'updatedAt': instant(record['updatedAt'])}


def halted_entry(record: dict | None) -> dict | None:
    """The halt record's reason is a code the release command chose; anything else becomes ``unknown``, never free text."""
    if not record:
        return None
    reason = record.get('reason')
    return {'code': reason if isinstance(reason, str) and CODE.fullmatch(reason) else UNKNOWN_CODE}


def grace_entry(record: dict | None) -> dict | None:
    """The contract has no word for a damaged record or for a state that records nothing, and ``null`` would say that nothing is kept:
    the report is refused by name."""
    if record and 'invalid' in record:
        raise ReleaseError('grace_record_invalid', EXIT_FAILED)
    if record and 'unknown' in record:
        raise ReleaseError('no_release_recorded', EXIT_FAILED)
    return record and {'commit': matching(COMMIT, record['commit']), 'previous': matching(COMMIT, record['previous']),
                       'committedAt': instant(record['committedAt']), 'expiresAt': instant(record['expiresAt'])}


def pool_entry(entry: dict) -> dict:
    return {'served': served_entry(entry['served']), 'run': run_entry(entry['run']), 'halted': halted_entry(entry['halted']),
            'grace': grace_entry(entry['grace'])}


def build_report(status: dict, host_id: str, observed_at: datetime) -> dict:
    """The file's content: only the allow-listed fields of ``status_report``, whatever else the state files hold."""
    try:
        return {'contract': CONTRACT, 'host_id': host_id, 'observed_at': instant(observed_at.isoformat()),
                'order': [matching(pools.POOL_ID, pool_id) for pool_id in status['order']],
                'pools': {matching(pools.POOL_ID, pool_id): pool_entry(entry) for pool_id, entry in status['pools'].items()}}
    except (KeyError, TypeError) as error:
        raise ReleaseError('status_invalid', EXIT_FAILED) from error


def read_status(environment: str, paths: Paths) -> dict:
    try:
        config = load_config(paths, environment)
        return status_report(environment, pools.plan(config, environment, paths.state_root))
    except ReleaseError:
        raise
    except (OSError, ValueError, KeyError, TypeError) as error:  # json.JSONDecodeError is a ValueError
        raise ReleaseError('status_unreadable', EXIT_FAILED) from error


def write_report(out_dir: Path, host_id: str, report: dict) -> Path:
    target = out_dir / file_name(host_id)
    write_atomic(target, json.dumps(report, indent=2, sort_keys=True) + '\n', mode=0o644)
    return target


def host_report(environment: str, host_id: str, out_dir: Path, paths: Paths, clock=lambda: datetime.now(timezone.utc)) -> Path:
    if not HOST_ID.fullmatch(host_id):
        raise ReleaseError('invalid_host_id', EXIT_REFUSED, 'a host id is lowercase letters, digits and hyphens, at most 63 characters, and is not drill or watch')
    if not out_dir.is_dir() or out_dir.is_symlink():
        raise ReleaseError('invalid_out_dir', EXIT_REFUSED, f'{out_dir} is not an existing directory')
    report = build_report(read_status(environment, paths), host_id, clock())
    return write_report(out_dir, host_id, report)


def main(argv=None, paths: Paths | None = None, clock=lambda: datetime.now(timezone.utc)) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or '').split('\n', 1)[0])
    parser.add_argument('--environment', required=True)
    parser.add_argument('--host-id', required=True)
    parser.add_argument('--out-dir', required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        host_report(args.environment, args.host_id, args.out_dir, paths or Paths(), clock)
    except ReleaseError as error:
        sys.stderr.write(f'host_report: {error.reason}\n')
        return error.exit_code
    return EXIT_OK


if __name__ == '__main__':
    raise SystemExit(main())
