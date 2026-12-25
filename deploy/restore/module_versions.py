# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""How the modules of an artifact, or of the copy made from it, compare with the code this host runs.

The installed versions come from the artifact's own dump, before a database is made from it, and later from the copy itself.
The running ones come from the ``odoo`` image, read as Odoo reads them: the manifest a module name finds on the addons path,
with its version in Odoo's own full form. That is the rule of the release's check of a restored database
(``deploy/odoo/restored_version_check.py``), which needs an Odoo shell on a database; before the copy is made there is none,
and no Odoo is started on the copy only to look at it.
"""
from __future__ import annotations

import inspect
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from deploy.backup.dump import copy_rows
from deploy.backup.errors import NamedRefusalError
from deploy.backup.snapshot import MODULE_TABLE
from deploy.backup.tenant_restore import dump_table
from deploy.odoo.restored_version_check import parse_version
from deploy.release.tenant_postgres import ODOO_RUNTIME_ROLE
from deploy.restore.stack import CodedRefusalError, RestoreStageError

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

    from deploy.restore.stack import Stack

STAGE, COPY_STAGE = 'module-versions', 'copy-modules'
NEWER, OLDER, CURRENT = 'newer', 'older', 'current'
VERSION_COLUMNS = ('name', 'state', 'latest_version')
# How many modules a refusal names; all of them can be hundreds.
NAMED_MODULES = 5
# Runs in the `odoo` image with the installed versions on stdin. The addons path is the one of deploy/odoo/entrypoint.sh. It
# opens no database. A module without a manifest, or with a version that is no version, is one this code cannot run.
MODULE_VERSIONS_SCRIPT = inspect.getsource(parse_version) + """
import json,subprocess,sys
sys.path.insert(0,'/opt/odoo')
from odoo.modules.module import Manifest,adapt_version
from odoo.tools import config
oca=subprocess.run([sys.executable,'/opt/liwan/tools/oca_addons.py','path','--dest','/opt/oca'],capture_output=True,text=True,check=True)
config.parse_config(['--addons-path=/opt/odoo/addons,/opt/liwan/addons,'+oca.stdout.strip()],setup_logging=False)
answer={'newer':[],'older':[],'current':[]}
for name,installed in json.load(sys.stdin).items():
 manifest=Manifest.for_addon(name,display_warning=False)
 running=manifest['version'] if manifest else None
 have,code=(parse_version(value,adapt_version) for value in (installed,running))
 group='newer' if have is None or code is None or have>code else 'older' if have<code else 'current'
 answer[group].append([name,installed,running])
print(json.dumps(answer))
"""
# The words of the refusals.
COPY_UNSETTLED, COPY_NEWER = 'copy_unsettled', 'copy_newer'
MODULES_SQL = "SELECT coalesce(json_agg(json_build_array(name, state, latest_version) ORDER BY name), '[]') FROM ir_module_module"
INSTALLED = 'installed'
# Any other state is one Odoo writes on a module it has begun to change, and a run that ended half way leaves.
SETTLED_STATES = (INSTALLED, 'uninstalled', 'uninstallable')


def _named(modules: list[list[str | None]]) -> str:
    return ', '.join(f'{name} {installed or "none"} (running {running or "none"})' for name, installed, running in modules[:NAMED_MODULES])


class ArtifactNewerError(NamedRefusalError):
    """A module of the artifact is newer than the running code, or unknown to it: Odoo never downgrades."""

    CODE = 'artifact_newer'

    def __init__(self, modules: list[list[str | None]]) -> None:
        super().__init__(f'{len(modules)} module(s) of the artifact are newer than the code this host runs: {_named(modules)}')


@dataclass(frozen=True)
class ArtifactModules:
    """The modules installed in the artifact, and those among them that the running code has a newer version of."""

    installed: list[str]
    behind: list[str]


def artifact_modules(stack: Stack, artifact_dir: Path, work: Path) -> ArtifactModules:
    """Compare every installed module of the artifact with the running code, or refuse as :class:`ArtifactNewerError`."""
    with dump_table(stack, artifact_dir, work, MODULE_TABLE, stage='inspect-modules') as script:
        installed = {name: version for name, state, version in copy_rows(script, MODULE_TABLE, VERSION_COLUMNS) if state == INSTALLED}
    compared = _compare(stack, installed)
    if compared[NEWER]:
        raise ArtifactNewerError(compared[NEWER])
    return ArtifactModules(sorted(installed), sorted(name for name, _installed, _running in compared[OLDER]))


@dataclass(frozen=True)
class CopyModules:
    """What an upgrade of the copy has to do: raise the ``older`` modules and install the ``missing`` ones."""

    installed: int
    older: list[str]
    missing: list[str]

    @property
    def current(self) -> bool:
        return not self.older and not self.missing


def copy_modules(stack: Stack, database: str, required: Iterable[str]) -> CopyModules:
    """Compare the modules of the copy ``database`` with the running code; ``required`` are those its upgrade installs.

    Refused are a module Odoo has begun to change (``copy_unsettled``), one that is newer than the running code or unknown to
    it (``copy_newer``), and an answer that is not the whole table.
    """
    states = _module_rows(stack, database)
    unsettled = [name for name, (state, _version) in states.items() if state not in SETTLED_STATES]
    if unsettled:
        raise CodedRefusalError(COPY_UNSETTLED, f'{len(unsettled)} module(s) of the copy are half changed: {", ".join(unsettled[:NAMED_MODULES])}; '
                                                'discard the copy and prepare it again')
    installed = {name: version for name, (state, version) in states.items() if state == INSTALLED}
    compared = _compare(stack, installed)
    if compared[NEWER]:
        raise CodedRefusalError(COPY_NEWER, f'{len(compared[NEWER])} module(s) of the copy are newer than the code this host runs: {_named(compared[NEWER])}')
    return CopyModules(len(installed), sorted(name for name, _installed, _running in compared[OLDER]), sorted(set(required) - set(installed)))


def _module_rows(stack: Stack, database: str) -> dict[str, tuple[str, str | None]]:
    """State and version of every module of ``database`` by its name; an empty table is no answer."""
    try:
        rows = json.loads(stack.psql(COPY_STAGE, ODOO_RUNTIME_ROLE, database, MODULES_SQL))
        states = {name: (state, version) for name, state, version in rows}
        readable = bool(states) and len(states) == len(rows) and all(
            isinstance(name, str) and isinstance(state, str) and isinstance(version, str | None) for name, (state, version) in states.items())
    except (ValueError, TypeError):
        readable = False
    if not readable:
        raise RestoreStageError(COPY_STAGE, 'unreadable_answer')
    return states


def _compare(stack: Stack, installed: Mapping[str, str | None]) -> dict[str, list[list[str | None]]]:
    """Every installed module in the one group it belongs to: an answer that leaves one out is no answer."""
    answer = stack.odoo_script(STAGE, MODULE_VERSIONS_SCRIPT, input=json.dumps(installed))
    try:
        compared = json.loads(answer)
        rows = [row for group in (NEWER, OLDER, CURRENT) for row in compared[group]]
        readable = all(len(row) == 3 for row in rows) and sorted(row[0] for row in rows) == sorted(installed)
    except (ValueError, TypeError, KeyError):
        readable = False
    if not readable:
        raise RestoreStageError(STAGE, 'unreadable_answer')
    return compared
