# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Whether a release of this host is unfinished, as its own records say.

A release that was killed or halted holds no lock, and its next step, a resume or a rollback, takes the hold of every tenant. A
restore that began meanwhile would keep that step waiting, with every tenant on the maintenance page.
"""
from __future__ import annotations

from deploy.backup.errors import BackupError, ReleaseUnfinishedError
from deploy.release import pools
from deploy.release.common import ReleaseError
from deploy.release.release import (
    ENVIRONMENT_NAME,
    Paths,
    load_config,
    status_report,
)

CONFIG_SUFFIX = '.env'


def require_no_unfinished_release() -> None:
    """Refuse while a pool of any environment of this host has a run or a halt record, or when that cannot be read."""
    paths = Paths()
    try:
        unfinished = [f'{environment} ({pool_id}: {_what(entry)})' for environment in _environments(paths)
                      for pool_id, entry in _pools(paths, environment).items() if entry['run'] or entry['halted']]
    except ReleaseError as error:
        message = f'the state of the releases on this host cannot be read: {error.reason}'
        raise BackupError(message) from error
    except (OSError, ValueError, KeyError, TypeError) as error:
        message = f'the state of the releases on this host cannot be read: {type(error).__name__}'
        raise BackupError(message) from error
    if unfinished:
        raise ReleaseUnfinishedError(f'a release is not finished: {", ".join(unfinished)}; end it with release.py first')


def _environments(paths: Paths) -> list[str]:
    """The environments the release command knows on this host: none where it was never set up."""
    try:
        files = sorted(paths.config_root.iterdir())
    except FileNotFoundError:
        return []
    return [path.stem for path in files if path.suffix == CONFIG_SUFFIX and ENVIRONMENT_NAME.fullmatch(path.stem)]


def _pools(paths: Paths, environment: str) -> dict[str, dict]:
    return status_report(environment, pools.plan(load_config(paths, environment), environment, paths.state_root))['pools']


def _what(entry: dict) -> str:
    return f'halted, {entry["halted"]["reason"]}' if entry['halted'] else f'unfinished in phase {entry["run"]["phase"]}'
