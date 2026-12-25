# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""How the modules of an artifact compare with the code this host runs, before a database is made from the artifact.

The installed versions come from the artifact's own dump. The running ones come from the ``odoo`` image, read as Odoo reads
them: the manifest a module name finds on the addons path, with its version in Odoo's own full form. That is the rule of
the release's check of a restored database (``deploy/odoo/restored_version_check.py``), which needs a database and an Odoo
shell on it; here neither exists yet.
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
from deploy.restore.stack import RestoreStageError

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from deploy.restore.stack import Stack

STAGE = 'module-versions'
NEWER, OLDER = 'newer', 'older'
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
answer={'newer':[],'older':[]}
for name,installed in json.load(sys.stdin).items():
 manifest=Manifest.for_addon(name,display_warning=False)
 running=manifest['version'] if manifest else None
 have,code=(parse_version(value,adapt_version) for value in (installed,running))
 if have is None or code is None or have>code: answer['newer'].append([name,installed,running])
 elif have<code: answer['older'].append([name,installed,running])
print(json.dumps(answer))
"""


class ArtifactNewerError(NamedRefusalError):
    """A module of the artifact is newer than the running code, or unknown to it: Odoo never downgrades."""

    CODE = 'artifact_newer'

    def __init__(self, modules: list[list[str | None]]) -> None:
        named = ', '.join(f'{name} {installed or "none"} (running {running or "none"})' for name, installed, running in modules[:NAMED_MODULES])
        super().__init__(f'{len(modules)} module(s) of the artifact are newer than the code this host runs: {named}')


@dataclass(frozen=True)
class ArtifactModules:
    """The modules installed in the artifact, and those among them that the running code has a newer version of."""

    installed: list[str]
    behind: list[str]


def artifact_modules(stack: Stack, artifact_dir: Path, work: Path) -> ArtifactModules:
    """Compare every installed module of the artifact with the running code, or refuse as :class:`ArtifactNewerError`."""
    with dump_table(stack, artifact_dir, work, MODULE_TABLE, stage='inspect-modules') as script:
        installed = {name: version for name, state, version in copy_rows(script, MODULE_TABLE, VERSION_COLUMNS) if state == 'installed'}
    compared = _compare(stack, installed)
    if compared[NEWER]:
        raise ArtifactNewerError(compared[NEWER])
    return ArtifactModules(sorted(installed), sorted(name for name, _installed, _running in compared[OLDER]))


def _compare(stack: Stack, installed: Mapping[str, str | None]) -> dict[str, list[list[str | None]]]:
    answer = stack.odoo_script(STAGE, MODULE_VERSIONS_SCRIPT, input=json.dumps(installed))
    try:
        compared = json.loads(answer)
        rows = [row for group in (NEWER, OLDER) for row in compared[group]]
        readable = all(len(row) == 3 and row[0] in installed for row in rows)
    except (ValueError, TypeError, KeyError):
        readable = False
    if not readable:
        raise RestoreStageError(STAGE, 'unreadable_answer')
    return compared
