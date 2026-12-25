# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What the release command's own records say: whether a release of this host is unfinished, and which one it serves.

A release that was killed or halted holds no lock, and its next step, a resume or a rollback, takes the hold of every tenant. A
restore that began meanwhile would keep that step waiting, with every tenant on the maintenance page.

A copy is made for the release the host serves and upgraded to it, so that one has to be proven: every record a release writes when it
activates a commit must name the same one, and the code that runs here must be that release's own checkout.

What the release ships, requires and removed is a fact here and judged in ``release_difference.py`` alone.
"""
from __future__ import annotations

import ast
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from deploy.backup.errors import BackupError, ReleaseUnfinishedError
from deploy.backup.verify import expected_modules
from deploy.release import pools
from deploy.release.common import ReleaseError
from deploy.release.release import (
    AI_DATABASE_URL_KEY,
    ENVIRONMENT_NAME,
    ROOT,
    Paths,
    load_config,
    release_env_text,
    status_report,
)
from deploy.release.source import COMMIT
from deploy.restore.release_difference import (
    WORKSPACE_MODULES,
    AiVersions,
    ReleaseFacts,
)
from deploy.restore.sealed_keys import KEY_ID_RE
from deploy.restore.stack import (
    AI_SERVICE,
    ODOO_SERVICE,
    CodedRefusalError,
    RestoreStageError,
)

if TYPE_CHECKING:
    from pathlib import Path

    from deploy.restore.release_difference import CopyFacts
    from deploy.restore.stack import Stack

CONFIG_SUFFIX = '.env'
# The words of the refusals.
SERVED_RELEASE_UNREADABLE, SERVED_RELEASE_UNKNOWN, NO_SERVED_RELEASE = 'served_release_unreadable', 'served_release_unknown', 'no_served_release'
SERVED_RELEASE_INCONSISTENT, NOT_SERVED_CHECKOUT = 'served_release_inconsistent', 'not_served_checkout'
STACK_NOT_SERVED_RELEASE = 'stack_not_served_release'

# Where the release says which addons it removed, and the name of that list.
REMOVED_ADDONS_FILE, REMOVED_ADDONS_NAME = 'odoo-addons/liwan_api/models/removed_addons.py', 'REMOVED_ADDONS'
MODULES_STAGE, SERVICES_STAGE, AI_STAGE = 'module-versions', 'stack-services', 'ai-versions'
# Runs in the `odoo` image with module names on stdin, opens no database and judges nothing: the version, in Odoo's own full form,
# and the `installable` of the manifest each name finds on the addons path, which is the one of deploy/odoo/entrypoint.sh.
MODULES_SCRIPT = """
import json,subprocess,sys
sys.path.insert(0,'/opt/odoo')
from odoo.modules.module import Manifest
from odoo.tools import config
oca=subprocess.run([sys.executable,'/opt/liwan/tools/oca_addons.py','path','--dest','/opt/oca'],capture_output=True,text=True,check=True)
config.parse_config(['--addons-path=/opt/odoo/addons,/opt/liwan/addons,'+oca.stdout.strip()],setup_logging=False)
manifests={name:Manifest.for_addon(name,display_warning=False) for name in json.load(sys.stdin)}
print(json.dumps({name:manifest and [manifest['version'],bool(manifest['installable'])] for name,manifest in manifests.items()}))
"""
# Runs in the `ai` image, which it only imports: the service is not started and the container has no network at all.
AI_VERSIONS_SCRIPT = """
import json
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from liwan_ai_service.contracts import AI_STATE_VERSION
from liwan_ai_service.store import schema_version
print(json.dumps([AI_STATE_VERSION,len(AsyncPostgresSaver.MIGRATIONS)-1,schema_version()]))
"""
# The key ring of Odoo in the environment of its service: `id:secret` pairs, of which only the ids are read.
SECRET_KEYS = 'LIWAN_SECRET_KEYS'
# The image the release builds for each service whose code these commands run.
IMAGES = {ODOO_SERVICE: 'liwan-odoo', AI_SERVICE: 'liwan-ai-service'}
NO_NETWORK_OVERRIDE = f'services:\n  {AI_SERVICE}:\n    networks: !reset null\n    network_mode: none\n'


@dataclass(frozen=True)
class ServedRelease:
    """The release this host serves: its commit, the commit of its Odoo, and its checkout."""

    commit: str
    odoo_commit: str
    checkout: Path

    @property
    def identity(self) -> tuple[str, str]:
        """What a copy it upgraded records."""
        return self.commit, self.odoo_commit


@dataclass(frozen=True)
class ServedStack:
    """What the stack of the served release runs with: the versions of its AI service, None on a host that serves no AI, and the ids of
    the keys Odoo opens stored secrets with.
    """

    ai: AiVersions | None
    key_ids: frozenset[str]


def require_no_unfinished_release() -> None:
    """Refuse while a pool of any environment of this host has a run or a halt record, or when that cannot be read.

    An empty record is a record, and a link to nothing is one nobody can read: only a name that is not there says that no release is
    unfinished.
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
    return ServedRelease(commit, odoo_commit, checkout)


def served_stack(stack: Stack, served: ServedRelease) -> ServedStack:
    """What the stack runs, once each service whose code these commands run is proven to be the one of the served release.

    A stack without an ``ai`` service, or without a database for it, serves no AI, as the release command reads it. The whole stack is
    rendered for that: an answer that shows Odoo's service is one that would show this one. It holds the secrets of the stack, and
    nothing of it but the ids of the key ring is kept or shown.
    """
    try:
        services = json.loads(stack.run([*stack.runtime.compose(), '--profile', '*', 'config', '--format', 'json'], SERVICES_STAGE))['services']
        odoo, ai = services[ODOO_SERVICE], services.get(AI_SERVICE)
        odoo_image, key_ids = odoo['image'], [entry.partition(':')[0].strip() for entry in odoo['environment'][SECRET_KEYS].split(',')]
        readable = all(map(KEY_ID_RE.fullmatch, key_ids))
        serves = ai is not None and bool(ai['environment'].get(AI_DATABASE_URL_KEY))
        image = ai['image'] if serves else None
    except (ValueError, TypeError, KeyError, AttributeError):
        readable = False
    if not readable:
        raise RestoreStageError(SERVICES_STAGE, 'unreadable_answer')
    require_served_image(ODOO_SERVICE, odoo_image, served)
    if serves:
        require_served_image(AI_SERVICE, image, served)
    return ServedStack(_ai_versions(stack) if serves else None, frozenset(key_ids))


def _ai_versions(stack: Stack) -> AiVersions:
    """The versions of an AI state the ``ai`` service works with, read in its image."""
    name = stack.container_name(AI_STAGE)
    argv = [*stack.runtime.compose(), '--file', '-', 'run', '--rm', '--no-deps', '--pull', 'never', '-T', '--name', name,
            '--entrypoint', 'python', AI_SERVICE, '-c', AI_VERSIONS_SCRIPT]
    try:
        state, checkpoint, schema = json.loads(stack.run(argv, AI_STAGE, input=NO_NETWORK_OVERRIDE, name=name))
        readable = isinstance(state, str) and type(checkpoint) is int and type(schema) is int
    except (ValueError, TypeError):
        readable = False
    if not readable:
        raise RestoreStageError(AI_STAGE, 'unreadable_answer')
    return AiVersions(state, checkpoint, schema)


def require_served_image(service: str, image: object, served: ServedRelease) -> None:
    """Refuse a stack that runs another image of ``service`` than the one the served release built."""
    if image != f'{IMAGES[service]}:{served.commit}':
        raise CodedRefusalError(STACK_NOT_SERVED_RELEASE, f'the compose file of the stack does not run the {service} image of the served release {served.commit}')


def release_facts(stack: Stack, served: ServedRelease, copy: CopyFacts, ai: AiVersions | None) -> ReleaseFacts:
    """The facts of the served release about every module that ``copy`` uses, that the release requires or that it removed."""
    required, removed = expected_modules(), _removed_addons(served.checkout)
    names = sorted({*WORKSPACE_MODULES, *copy.in_use, *required, *(removed or ())})
    try:
        answer = json.loads(stack.odoo_script(MODULES_STAGE, MODULES_SCRIPT, input=json.dumps(names)))
        shipped = {name: manifest and (manifest[0], manifest[1]) for name, manifest in answer.items()}
        readable = sorted(shipped) == names and all(
            manifest is None or (len(answer[name]) == 2 and isinstance(manifest[0], str) and type(manifest[1]) is bool) for name, manifest in shipped.items())
    except (ValueError, TypeError, AttributeError, IndexError):
        readable = False
    if not readable:
        raise RestoreStageError(MODULES_STAGE, 'unreadable_answer')
    return ReleaseFacts(served.commit, served.odoo_commit, shipped, required, removed, ai)


def _removed_addons(checkout: Path) -> dict[str, str] | None:
    """The removed addons of the release by the version that forgets each, None when the file does not say them in the one form it has."""
    try:
        module = ast.parse((checkout / REMOVED_ADDONS_FILE).read_text(encoding='utf-8'))
        (value,) = (node.value for node in module.body if isinstance(node, ast.Assign)
                    and [getattr(target, 'id', None) for target in node.targets] == [REMOVED_ADDONS_NAME])
        removed = ast.literal_eval(value)
    except (OSError, ValueError, SyntaxError, TypeError, MemoryError, RecursionError):  # what a malformed literal raises
        return None
    if isinstance(removed, dict) and all(isinstance(name, str) and isinstance(version, str) for name, version in removed.items()):
        return removed
    return None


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
    entries, found = status_report(environment, plan)['pools'], []
    for pool in plan.ordered_paths():
        records = [name for name in ('halted', 'run') if _is_there(pool.state / f'{name}.json')]
        if records:
            found.append(f'{environment} ({pool.id}: {_what(records[0], entries[pool.id][records[0]])})')
    return found


def _what(name: str, record: dict | None) -> str:
    if not record:
        return f'a {name} record that says nothing'
    return f'halted, {record["reason"]}' if name == 'halted' else f'unfinished in phase {record["phase"]}'
