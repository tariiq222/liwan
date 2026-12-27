# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The shared compose stack as a restore command drives it from the host.

``restore-original`` (``deploy/backup/tenant_restore.py``) and the restore of one workspace beside its live database
(``deploy/restore``) both use it: the runtime configuration, the one-off containers and the refusals they answer with,
and the way a termination signal ends a run through its own clean-up. What a script restores is not known here.
"""
from __future__ import annotations

import json
import re
import secrets
import signal
import subprocess
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from deploy.backup.capture import RTO_SECONDS
from deploy.backup.errors import (
    BackupError,
    NamedRefusalError,
    StorageInsufficientError,
    require,
)
from deploy.release.tenant_postgres import ODOO_RUNTIME_ROLE, POSTGRES_ADMIN_ROLE

if TYPE_CHECKING:
    from collections.abc import Callable

# The two PostgreSQL services of the stack a restore may target: the live one, and the isolated restore profile.
DB_SERVICE = 'db'
RESTORE_DB_SERVICE = 'restore-db'
DB_SERVICES = (DB_SERVICE, RESTORE_DB_SERVICE)
ODOO_SERVICE, AI_SERVICE = 'odoo', 'ai'
FILESTORE_ROOT = '/var/lib/odoo/filestore'
RUNTIME_CONFIG_KEYS = frozenset({'schemaVersion', 'projectName', 'composeFile', 'envFile', 'stateDir', 'domainSuffix'})
PROJECT_NAME_RE = re.compile(r'^liwan-(?:saas|shared)-[a-z0-9-]{3,48}$')
# Services whose container, in any state that can run, means somebody may be served from, or writing into, the tenant:
# the shared Odoo picks its databases from `CONNECT` grants, not from the registry, so a disabled tenant is no protection.
SERVING_SERVICES = (ODOO_SERVICE, 'proxy')
COMPOSE_PROJECT_LABEL = 'com.docker.compose.project'
COMPOSE_SERVICE_LABEL = 'com.docker.compose.service'
# Every other container state (running, restarting, paused, created, removing) is one that can run or come back.
STOPPED_STATES = ('exited', 'dead')
TERMINATION_SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
# One stage may take the whole recovery budget: at 50 MB/s that is a database or a filestore of 700 GB.
STAGE_TIMEOUT_SECONDS = RTO_SECONDS
# The PostgreSQL clients run inside a `db` container, so the password reaches libpq through the service environment only.
ADMIN_CLIENT_SCRIPT = 'set -eu; export PGPASSWORD="$POSTGRES_PASSWORD"; exec "$@"'
RUNTIME_CLIENT_SCRIPT = 'set -eu; export PGPASSWORD="$ODOO_DB_PASSWORD"; exec "$@"'
AI_CLIENT_SCRIPT = 'set -eu; export PGPASSWORD="$AI_DB_PASSWORD"; exec "$@"'
# The role that owns the schema of the same name in every tenant database; Odoo's role cannot read it.
AI_ROLE = 'liwan_ai'
CLIENT_SCRIPTS = {POSTGRES_ADMIN_ROLE: ADMIN_CLIENT_SCRIPT, ODOO_RUNTIME_ROLE: RUNTIME_CLIENT_SCRIPT, AI_ROLE: AI_CLIENT_SCRIPT}
# What the CREATE of a copy says when the server refused it: no database was made (``create_database_script``).
CREATE_REFUSED = 'create_refused'
# The only stderr words that reach a record: what a stage says on purpose, never the text around them.
REFUSAL_WORDS = ('ai_password_missing', 'ai_data_without_role', 'ai_archive_unreadable', 'attachment_path',
                 'attachment_missing', 'attachment_bytes', 'target_exists', 'archive_limit', 'path_invalid',
                 'database_not_a_copy', CREATE_REFUSED, StorageInsufficientError.CODE)


class RestoreTerminated(BaseException):
    """A termination signal arrived; the run removes what it created, records it and ends.

    Not an ``Exception``: it is a request to stop, which no handler of errors may swallow.
    """

    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.signal_name = signal.Signals(signum).name


class RestoreStageError(BackupError):
    """One stage of the restore ended badly; ``stage`` and ``reason`` are stable words, never command output."""

    def __init__(self, stage: str, reason: str) -> None:
        super().__init__(f'restore stage {stage} failed: {reason}')
        self.stage, self.reason = stage, reason


class CodedRefusalError(NamedRefusalError):
    """A refusal whose stable word is said where it is raised: one check has many ways to refuse."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.CODE = code


@dataclass(frozen=True)
class RuntimeConfig:
    """``shared-runtime.json``: the compose project the shared stack runs as, and where its state lives."""

    project_name: str
    compose_file: Path
    env_file: Path
    state_dir: Path

    def compose(self) -> list[str]:
        return ['docker', 'compose', '--project-name', self.project_name, '--env-file', str(self.env_file),
                '--file', str(self.compose_file)]


def _require_plain_path(path: Path, what: str) -> Path:
    require(path.is_absolute() and path.resolve() == path, f'{what} must be an absolute path without links')
    return path


def load_runtime_config(path: Path) -> RuntimeConfig:
    """Read ``shared-runtime.json`` as the control plane does: exact keys, absolute link-free paths that exist."""
    _require_plain_path(path, '--runtime-config')
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        message = '--runtime-config is not a readable JSON file'
        raise BackupError(message) from error
    require(isinstance(payload, dict) and set(payload) == RUNTIME_CONFIG_KEYS and payload['schemaVersion'] == 1,
            '--runtime-config is not a schema version 1 shared runtime file')
    name = payload['projectName']
    require(isinstance(name, str) and bool(PROJECT_NAME_RE.fullmatch(name)), '--runtime-config names an invalid compose project')
    paths = {key: payload[key] for key in ('composeFile', 'envFile', 'stateDir')}
    require(all(isinstance(value, str) for value in paths.values()), '--runtime-config paths must be text')
    compose_file, env_file, state_dir = (_require_plain_path(Path(paths[key]), key) for key in ('composeFile', 'envFile', 'stateDir'))
    require(compose_file.is_file() and env_file.is_file() and state_dir.is_dir(),
            '--runtime-config names a compose file, an env file or a state directory that does not exist')
    return RuntimeConfig(name, compose_file, env_file, state_dir)


def filestore_exists_script(database: str) -> str:
    """The ``odoo`` container script that prints whether the target filestore, or a link in its place, exists."""
    return ('import json;from pathlib import Path;p=Path(' + repr(FILESTORE_ROOT + '/' + database)
            + ');print(json.dumps(p.exists() or p.is_symlink()))')


def remove_filestore_script(database: str) -> str:
    """The ``odoo`` container script that removes the filestore THIS run created, and nothing else."""
    return 'database=' + repr(database) + '''
import shutil
from pathlib import Path
root=Path(''' + repr(FILESTORE_ROOT) + ''') / database
if root.is_symlink() or root.parent.is_symlink() or root.parent.resolve()!=root.parent: raise Exception('path_invalid')
if root.exists(): shutil.rmtree(root)
'''


class Stack:
    """The shared compose project, driven through one process seam; every call names the stage it belongs to."""

    def __init__(self, runtime: RuntimeConfig, runner: Callable[..., object], *, container_mark: str) -> None:
        self.runtime, self.runner, self.container_mark = runtime, runner, container_mark
        self.attempt = secrets.token_hex(4)
        self.passed_on: tuple[int, ...] = ()  # the descriptors every process of this run gets (``lock.helpers_hold``)

    def _finished(self, argv: list[str], stage: str, *, name: str | None, **options):
        """The finished process of one command; its container ``name`` goes with a command that does not finish."""
        try:
            return self.runner(argv, text=True, check=False, shell=False, timeout=STAGE_TIMEOUT_SECONDS,
                               pass_fds=self.passed_on, **options)
        except subprocess.TimeoutExpired:
            self.remove_container(name)
            raise RestoreStageError(stage, 'timeout') from None
        except OSError:
            raise RestoreStageError(stage, 'command_unavailable') from None
        except BaseException:
            # A termination signal: the compose client dies with the run, but its named container would keep writing.
            self.remove_container(name)
            raise

    def run(self, argv: list[str], stage: str, *, input: str | None = None, stdin=None, name: str | None = None) -> str:
        done = self._finished(argv, stage, name=name, input=input, stdin=stdin, capture_output=True)
        if done.returncode != 0:
            words = [word for word in REFUSAL_WORDS if word in (getattr(done, 'stderr', '') or '')]
            raise RestoreStageError(stage, words[0] if words else f'exit_{done.returncode}')
        return done.stdout or ''

    def run_logged(self, argv: list[str], stage: str, *, input: str | None = None, name: str | None = None) -> tuple[int, str]:
        """The exit code of one command and all it said, stdout and stderr in one: Odoo writes its log to stderr."""
        done = self._finished(argv, stage, name=name, input=input, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return done.returncode, done.stdout or ''

    def container_name(self, stage: str) -> str:
        return f'{self.runtime.project_name}{self.container_mark}{self.attempt}-{stage}'

    def remove_container(self, name: str | None) -> None:
        """Force-remove the named stage container; best effort, the container is usually gone already."""
        if name is not None:
            with suppress(OSError, subprocess.TimeoutExpired):
                self.runner(['docker', 'rm', '--force', name], capture_output=True, text=True, check=False, shell=False)

    def helper(self, service: str, stage: str, entrypoint: str, command: list[str], *,
               input: str | None = None, stdin=None) -> str:
        """One ``compose run`` container. Its name carries the caller's mark, by which other jobs and a release tell what it is:
        they wait for a container marked ``-effect-`` and for no other.
        """
        name = self.container_name(stage)
        argv = [*self.runtime.compose(), 'run', '--rm', '--no-deps', '-T', '--name', name,
                '--entrypoint', entrypoint, service, *command]
        return self.run(argv, stage, input=input, stdin=stdin, name=name)

    def db_script(self, stage: str, script: str, database: str, *, stdin=None) -> str:
        return self.helper(DB_SERVICE, stage, '/bin/sh', ['-c', script, 'liwan-restore', database], stdin=stdin)

    def odoo_script(self, stage: str, script: str, *, input: str | None = None, stdin=None) -> str:
        return self.helper(ODOO_SERVICE, stage, '/opt/venv/bin/python', ['-c', script], input=input, stdin=stdin)

    def psql(self, stage: str, role: str, database: str, sql: str) -> str:
        argv = ['psql', '-h', DB_SERVICE, '-U', role, '-d', database, '-At', '-v', 'ON_ERROR_STOP=1', '-c', sql]
        return self.helper(DB_SERVICE, stage, '/bin/sh', ['-c', CLIENT_SCRIPTS[role], 'sh', *argv])

    def containers(self) -> list[tuple[str, str, str]]:
        """``(name, compose service, state)`` of every container of the project, in any state."""
        argv = ['docker', 'ps', '-a', '--filter', f'label={COMPOSE_PROJECT_LABEL}={self.runtime.project_name}', '--format',
                '{{.Names}}|{{.Label "' + COMPOSE_SERVICE_LABEL + '"}}|{{.State}}']
        found = []
        for line in self.run(argv, 'container-check').splitlines():
            if not line.strip():
                continue
            parts = line.split('|')
            require(len(parts) == 3, 'the container list could not be read')
            found.append(tuple(parts))
        return found

    def containers_that_can_run(self) -> list[tuple[str, str]]:
        """``(name, compose service)`` of every container of the project that is not exited or dead."""
        return [(name, service) for name, service, state in self.containers() if state not in STOPPED_STATES]

    def serving_containers(self) -> list[str]:
        return [name for name, service in self.containers_that_can_run() if service in SERVING_SERVICES]

    def database_exists(self, database: str) -> bool:
        answer = self.psql('exists-db', POSTGRES_ADMIN_ROLE, 'postgres',
                           f"SELECT count(*) FROM pg_database WHERE datname = '{database}'").strip()
        require(answer in ('0', '1'), 'the database list could not be read')
        return answer == '1'

    def filestore_exists(self, database: str) -> bool:
        try:
            answer = json.loads(self.odoo_script('exists-files', filestore_exists_script(database)) or 'null')
        except ValueError:
            answer = None
        require(isinstance(answer, bool), 'the filestore could not be inspected')
        return answer


def ignore_termination() -> None:
    """Further termination signals are ignored, so the clean-up that follows the first one is never cut short."""
    for number in TERMINATION_SIGNALS:
        signal.signal(number, signal.SIG_IGN)


@contextmanager
def terminating_on_signal():
    """SIGTERM, SIGHUP (a dropped ssh session) and SIGINT raise :class:`RestoreTerminated` instead of ending the process.

    The first one ends the run through its own clean-up (a ``finally`` that removes the decrypted work directory, the
    rollback, the record); every later one is ignored. The previous handlers come back when the block ends.
    """
    def terminate(signum, _frame):
        ignore_termination()
        raise RestoreTerminated(signum)

    previous = {number: signal.signal(number, terminate) for number in TERMINATION_SIGNALS}
    try:
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler if handler is not None else signal.SIG_DFL)
