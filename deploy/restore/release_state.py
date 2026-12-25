# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What the release command's own records say: whether a release of this host is unfinished, and which one it serves.

A release that was killed or halted holds no lock, and its next step, a resume or a rollback, takes the hold of every tenant. A
restore that began meanwhile would keep that step waiting, with every tenant on the maintenance page.

A copy is upgraded to the release the host serves, so that one has to be proven: every record a release writes when it
activates a commit must name the same one, and the code that runs here must be that release's own checkout.
"""
from __future__ import annotations

import ast
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from deploy.backup.errors import BackupError, ReleaseUnfinishedError
from deploy.release import pools
from deploy.release.common import ReleaseError
from deploy.release.release import (
    ENVIRONMENT_NAME,
    ROOT,
    Paths,
    load_config,
    release_env_text,
    status_report,
)
from deploy.release.source import COMMIT
from deploy.restore.stack import CodedRefusalError

if TYPE_CHECKING:
    from pathlib import Path

CONFIG_SUFFIX = '.env'
MANIFEST = '__manifest__.py'
# The words of the refusals.
SERVED_RELEASE_UNREADABLE, SERVED_RELEASE_UNKNOWN, NO_SERVED_RELEASE = 'served_release_unreadable', 'served_release_unknown', 'no_served_release'
SERVED_RELEASE_INCONSISTENT, NOT_SERVED_CHECKOUT = 'served_release_inconsistent', 'not_served_checkout'


@dataclass(frozen=True)
class ServedRelease:
    """The release this host serves: its commit, its checkout, the ``modules`` its upgrade of a tenant names, which are all its addon
    folders, and those among them that Odoo then installs.
    """

    commit: str
    odoo_commit: str
    checkout: Path
    modules: list[str]
    installable: list[str]


def require_no_unfinished_release() -> None:
    """Refuse while a pool of any environment of this host has a run or a halt record, or when that cannot be read.

    An empty record and a link to nothing are records: only a name that is not there says that no release is unfinished.
    """
    paths = Paths()
    try:
        unfinished = [release for environment in _environments(paths) for release in _unfinished(paths, environment)]
    except ReleaseError as error:
        message = f'the state of the releases on this host cannot be read: {error.reason}'
        raise BackupError(message) from error
    except (OSError, ValueError, KeyError, TypeError) as error:
        message = f'the state of the releases on this host cannot be read: {type(error).__name__}'
        raise BackupError(message) from error
    if unfinished:
        raise ReleaseUnfinishedError(f'a release is not finished: {", ".join(unfinished)}; end it with release.py first')


def served_release(project_name: str) -> ServedRelease:
    """The release the stack ``project_name`` serves, or a refusal; asked after :func:`require_no_unfinished_release`, under the same lock."""
    try:
        return _served_release(Paths(), project_name)
    except ReleaseError as error:
        reason = error.reason
    except (OSError, ValueError, KeyError, TypeError, AttributeError, SyntaxError) as error:
        reason = type(error).__name__
    raise CodedRefusalError(SERVED_RELEASE_UNREADABLE, f'the release this host serves cannot be read: {reason}')


def _served_release(paths: Paths, project_name: str) -> ServedRelease:
    configs = {environment: load_config(paths, environment) for environment in _environments(paths)}
    serving = [environment for environment, config in configs.items() if config['LIWAN_RELEASE_PROJECT'] == project_name]
    if len(serving) != 1:
        raise CodedRefusalError(SERVED_RELEASE_UNKNOWN, f'{len(serving)} environments of the release command on this host run the project {project_name}')
    pool = pools.plan(configs[serving[0]], serving[0], paths.state_root).owner_paths
    if not _is_there(pool.state / 'served.json'):
        raise CodedRefusalError(NO_SERVED_RELEASE, f'the environment {serving[0]} has served no release yet')
    served = json.loads((pool.state / 'served.json').read_text(encoding='utf-8'))
    commit, odoo_commit = served['commit'], served['odooCommit']
    if not COMMIT.fullmatch(commit):
        raise CodedRefusalError(NO_SERVED_RELEASE, f'the served record of {serving[0]} names no commit')
    checkout = (paths.releases / commit).resolve(strict=True)
    if (not pool.current.is_symlink() or pool.current.resolve(strict=True) != checkout
            or pool.release_env.read_text(encoding='utf-8') != release_env_text(commit, odoo_commit)):
        raise CodedRefusalError(SERVED_RELEASE_INCONSISTENT, f'the records of {serving[0]} do not all name the release {commit}')
    if checkout != ROOT:
        raise CodedRefusalError(NOT_SERVED_CHECKOUT, f'this command runs from {ROOT} and the host serves {checkout}: run it from there')
    addons = _addons(checkout / 'odoo-addons')
    if not addons:
        raise CodedRefusalError(SERVED_RELEASE_UNREADABLE, f'the checkout {checkout} has no addon')
    return ServedRelease(commit, odoo_commit, checkout, sorted(addons), sorted(name for name, installable in addons.items() if installable))


def _addons(directory: Path) -> dict[str, bool]:
    """Every addon folder of ``directory`` and whether Odoo installs it; a manifest that cannot be read is raised, never left out."""
    manifests = {folder.name: folder / MANIFEST for folder in directory.iterdir() if _is_there(folder / MANIFEST)}
    return {name: bool(ast.literal_eval(path.read_text(encoding='utf-8')).get('installable', True)) for name, path in manifests.items()}


def _is_there(path: Path) -> bool:
    """Whether something has this name; an error that does not say that nothing has it is raised, never read as an absence."""
    try:
        path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return True


def _environments(paths: Paths) -> list[str]:
    """The environments the release command knows on this host: none where it was never set up."""
    try:
        files = sorted(paths.config_root.iterdir())
    except FileNotFoundError:
        return []
    return [path.stem for path in files if path.suffix == CONFIG_SUFFIX and ENVIRONMENT_NAME.fullmatch(path.stem)]


def _unfinished(paths: Paths, environment: str) -> list[str]:
    """The pools of ``environment`` with a halt or a run record, each with what the record says."""
    plan = pools.plan(load_config(paths, environment), environment, paths.state_root)
    entries, found = status_report(plan)['pools'], []
    for pool in plan.ordered_paths():
        records = [name for name in ('halted', 'run') if _is_there(pool.state / f'{name}.json')]
        if records:
            found.append(f'{environment} ({pool.id}: {_what(records[0], entries[pool.id][records[0]])})')
    return found


def _what(name: str, record: dict | None) -> str:
    if not record:
        return f'a {name} record that says nothing'
    return f'halted, {record["reason"]}' if name == 'halted' else f'unfinished in phase {record["phase"]}'
