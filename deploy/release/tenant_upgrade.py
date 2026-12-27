"""The upgrade of one tenant database: Odoo's own upgrade run, the guard on its log, then the smoke script.

One implementation, two callers: the release command (``release.py``) upgrades every tenant with it, and
``deploy.restore upgrade`` brings an older copy of one tenant to the served release. Each caller binds its own compose
prefix, environment and log path, so nothing here starts a process itself.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from deploy.release.common import CommandFailed, ReleaseError, write_atomic

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

CLASSIFICATION_DIR = '/run/liwan-runtime/classifications'
SMOKE_MARKER = 'UPGRADE_SMOKE_OK'
UPGRADE_ALL_MODULES = 'base'  # Odoo's own "every installed module" (-u base): stock and OCA modules are raised with the LiwanOS ones


def odoo_run_argv(database: str, args: list[str], options: Sequence[str] = ()) -> list[str]:
    """What follows the compose prefix in a one-off Odoo run on ``database``; ``options`` are more options of ``run``."""
    return [
        'run', '--rm', '--no-deps', '--pull', 'never', '-T', *options, '-e', f'LIWAN_COMMERCIAL_CONFIG={CLASSIFICATION_DIR}/{database}.json',
        '--entrypoint', '/usr/local/bin/liwan-odoo', 'odoo', *args]


def shell_args(database: str) -> list[str]:
    """The arguments of an Odoo shell on ``database``, which reads its script from standard input."""
    return ['shell', '-c', '/etc/odoo/odoo.conf', '-d', database, '--no-http']


def upgrade(odoo: Callable[..., str], check: Callable[[list[str]], int], checkout: Path, database: str, modules: str,
            log: Path) -> None:
    """``odoo(args, stdin=None)`` runs Odoo on ``database`` and returns its output, or raises ``CommandFailed``;
    ``check(argv)`` runs a command and returns its exit code. The scripts are those of ``checkout``."""
    try:
        output = odoo(['-c', '/etc/odoo/odoo.conf', '-d', database, '-u',
                       UPGRADE_ALL_MODULES, '-i', modules, '--stop-after-init', '--no-http'])
    except CommandFailed:
        raise ReleaseError('upgrade_failed') from None
    write_atomic(log, output)
    code = check(['python3', '-B', str(checkout / 'tools/upgrade_log_guard.py'), str(log)])
    if code != 0:
        raise ReleaseError('upgrade_log_rejected')
    smoke = (checkout / 'deploy/odoo/upgrade_smoke.py').read_text(encoding='utf-8')
    try:
        output = odoo(shell_args(database), stdin=smoke)
    except CommandFailed:
        raise ReleaseError('upgrade_smoke_failed') from None
    if SMOKE_MARKER not in output:
        raise ReleaseError('upgrade_smoke_failed')
