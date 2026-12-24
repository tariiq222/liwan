# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The restored copy of one tenant's workspace beside its live one: its names, what proves it, and its removal.

Every name derives from the live database's, so a tenant has at most one copy and whoever knows the tenant finds all of it: a
database, a filestore, a state file and decrypted work directories in the state directory, and the helper containers.

Two things prove that a database of the copy's name is a copy these commands made: the state file, written before the
database is created, and the comment on the database, which carries the same restore id and is written right after. The two
statements are not one transaction, so a copy that is not finished may have no comment yet; a comment that says anything
else is somebody else's database, and it is never dropped.

Every caller holds :func:`deploy.backup.lock.restore_lock` of the live database.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from hashlib import sha256
from typing import TYPE_CHECKING

from deploy.backup.errors import BackupError, NamedRefusalError, require
from deploy.backup.recover import PinnedArtifact, strict_json
from deploy.backup.tenant_restore import drop_template_script
from deploy.release.tenant_postgres import POSTGRES_ADMIN_ROLE, identifier
from deploy.restore.record import (
    remove_work_directories,
    replace_record,
    replacement_path,
    work_directories,
)
from deploy.restore.stack import (
    DB_SERVICE,
    RestoreStageError,
    remove_filestore_script,
)

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from deploy.restore.stack import Stack

STATE_SCHEMA_VERSION = 1
# `preparing` is a copy that is being built or whose run was killed, `removing` one whose removal was interrupted: both are
# removed by the next run. Only `ready` is a copy to keep.
PREPARING, READY, REMOVING = 'preparing', 'ready', 'removing'
STATUSES = (PREPARING, READY, REMOVING)
RESTORE_ID_RE = re.compile(r'[0-9a-f]{32}')
# What the names of a copy begin with, each followed by the digest of the live database's name.
DATABASE_PREFIX, STATE_FILE_PREFIX, WORK_DIRECTORY_PREFIX = 'liwan_copy_', 'restore-copy-', '.restore-copy-'
DIGEST_CHARACTERS = 16
# The parts of a copy a run may find or leave behind, as records and reports name them.
DATABASE, FILESTORE, CONTAINERS, WORK_DIRECTORY = 'database', 'filestore', 'containers', 'work_directory'
# Stages, as a failure names them.
LOOKUP, CONTAINER_CHECK = 'exists-copy', 'container-check'
# Docker can still be removing a container somebody else asked it to remove.
CONTAINER_REMOVAL_ATTEMPTS = 5
CONTAINER_REMOVAL_WAIT_SECONDS = 1


class CopyExistsError(NamedRefusalError):
    """The tenant has a finished copy already: it is kept until somebody discards it."""

    CODE = 'copy_exists'


class CopyUnprovenError(NamedRefusalError):
    """Something carries the copy's name and nothing proves these commands made it: it is left as it is."""

    CODE = 'copy_unproven'


@dataclass(frozen=True)
class CopyNames:
    """Everything the copy of the live database ``live`` is called."""

    live: str

    @property
    def digest(self) -> str:
        return sha256(self.live.encode()).hexdigest()[:DIGEST_CHARACTERS]

    @property
    def database(self) -> str:
        """The copy's database, and the directory of its filestore."""
        return f'{DATABASE_PREFIX}{self.digest}'

    @property
    def container_mark(self) -> str:
        """What a helper container of this copy carries in its name. Never ``-effect-``: other jobs wait for those."""
        return f'-restore-{self.digest}-'

    @property
    def work_prefix(self) -> str:
        return f'{WORK_DIRECTORY_PREFIX}{self.digest}-'

    def state_path(self, state_dir: Path) -> Path:
        return state_dir / f'{STATE_FILE_PREFIX}{self.digest}.json'


def require_unbound(names: CopyNames, bound: Iterable[str]) -> None:
    """Refuse when the registry binds the copy's name to a tenant: it would be that tenant's live database."""
    require(names.database not in bound, f'the registry binds {names.database}, the name of this copy, to a tenant')


def _is_moment(value: object) -> bool:
    """Whether ``value`` is a time with its zone, in ISO 8601."""
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except (TypeError, ValueError):
        return False


@dataclass(frozen=True)
class CopyState:
    """What a copy is: which run made it, from which artifact, and how far it is. The artifact names tenant and database."""

    restore_id: str
    status: str
    artifact: PinnedArtifact
    started_at: str
    ready_at: str | None = None
    upgrade_required: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        require(isinstance(self.restore_id, str) and bool(RESTORE_ID_RE.fullmatch(self.restore_id)), 'the restore id is malformed')
        require(self.status in STATUSES and (self.ready_at is not None or self.status != READY), 'the copy status is malformed')
        require(_is_moment(self.started_at) and (self.ready_at is None or _is_moment(self.ready_at)), 'the copy times are malformed')
        require(isinstance(self.upgrade_required, list) and all(isinstance(name, str) for name in self.upgrade_required),
                'the modules to upgrade are malformed')

    @property
    def comment(self) -> str:
        """The comment on the copy's database; hexadecimal digits in a fixed shape, so it needs no quoting."""
        return json.dumps({'liwan_restore': self.restore_id, 'manifest_sha256': self.artifact.manifest_sha256}, sort_keys=True)

    def payload(self) -> dict[str, object]:
        return {'schema_version': STATE_SCHEMA_VERSION, **asdict(self)}

    @classmethod
    def from_payload(cls, payload: object) -> CopyState:
        require(isinstance(payload, dict) and payload.pop('schema_version', None) == STATE_SCHEMA_VERSION, 'the state is of another version')
        try:
            return cls(**{**payload, 'artifact': PinnedArtifact.from_payload(payload.get('artifact'))})
        except TypeError as error:
            message = 'the state has other fields than this command writes'
            raise BackupError(message) from error


def read_copy_state(path: Path) -> CopyState | None:
    """The state at ``path``, None without one. A file that is not the state of the copy it is named after proves nothing."""
    try:
        text = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        message = f'{path} cannot be read: {error.strerror}'
        raise CopyUnprovenError(message) from error
    try:
        state = CopyState.from_payload(strict_json(text))
    except BackupError as error:
        message = f'{path} is not the state of a copy: {error}'
        raise CopyUnprovenError(message) from error
    if CopyNames(state.artifact.scope).state_path(path.parent) != path:
        raise CopyUnprovenError(f'{path} is the state of another database')
    return state


def state_files(state_dir: Path) -> list[Path]:
    """The state files of every tenant's copy."""
    return sorted(state_dir.glob(f'{STATE_FILE_PREFIX}*.json'))


def copy_digests(stack: Stack) -> set[str]:
    """The digest of every copy this host has a trace of: a state file, a work directory or a database."""
    names = stack.psql(LOOKUP, POSTGRES_ADMIN_ROLE, 'postgres', f"SELECT datname FROM pg_database WHERE starts_with(datname, '{DATABASE_PREFIX}')")
    state_dir = stack.runtime.state_dir
    names = [*names.splitlines(), *(path.name for path in (*state_files(state_dir), *work_directories(state_dir, WORK_DIRECTORY_PREFIX)))]
    named = re.compile(f'(?:{DATABASE_PREFIX}|{re.escape(WORK_DIRECTORY_PREFIX)}|{STATE_FILE_PREFIX})([0-9a-f]{{{DIGEST_CHARACTERS}}})(?![0-9a-z_])')
    return {match[1] for match in map(named.match, names) if match}


class WorkspaceCopy:
    """The copy of one live database on this host. ``stack`` names its containers with ``names.container_mark``."""

    def __init__(self, names: CopyNames, stack: Stack) -> None:
        require(stack.container_mark == names.container_mark, 'the containers of a copy carry its own mark')
        self.names, self.stack = names, stack
        self.state_dir = stack.runtime.state_dir
        self.state_path = names.state_path(self.state_dir)

    # -- the state file --------------------------------------------------------------------------------------------------

    def read_state(self) -> CopyState | None:
        return read_copy_state(self.state_path)

    def write_state(self, state: CopyState) -> None:
        replace_record(self.state_path, state.payload())

    # -- what is there -----------------------------------------------------------------------------------------------------

    def _database_comment(self) -> tuple[bool, str | None]:
        """Whether a database of the copy's name exists, and its comment."""
        answer = self.stack.psql(LOOKUP, POSTGRES_ADMIN_ROLE, 'postgres', (
            "SELECT json_build_object('comment', shobj_description(oid, 'pg_database')) "
            f"FROM pg_database WHERE datname = '{self.names.database}'")).strip()
        if not answer:
            return False, None
        try:
            return True, json.loads(answer)['comment']
        except (ValueError, TypeError, KeyError):
            raise RestoreStageError(LOOKUP, 'unreadable_answer') from None

    def stamp(self, state: CopyState) -> None:
        """Say on the database itself which run made it."""
        self.stack.psql('stamp', POSTGRES_ADMIN_ROLE, 'postgres',
                        f"COMMENT ON DATABASE {identifier(self.names.database)} IS '{state.comment}'")

    def require_own(self, state: CopyState | None) -> None:
        """Refuse unless ``state`` proves whatever database and filestore of the copy's name are there."""
        exists, comment = self._database_comment()
        if state is None:
            if exists:
                raise CopyUnprovenError(f'database {self.names.database} exists and no state file says who made it')
            if self.stack.filestore_exists(self.names.database):
                raise CopyUnprovenError(f'the filestore of {self.names.database} exists and no state file says who made it')
        elif exists and comment != state.comment and (comment is not None or state.status == READY):
            raise CopyUnprovenError(f'database {self.names.database} does not carry the restore id of {self.state_path}')

    def _containers(self) -> list[str]:
        """The helper containers of this copy, in any state: a killed run leaves its container running."""
        prefix = f'{self.stack.runtime.project_name}{self.names.container_mark}'
        return [name for name, _service, _state in self.stack.containers() if name.startswith(prefix)]

    def survey(self) -> dict[str, object]:
        """What there is of the copy and whether a new one would be refused for it; nothing is changed."""
        status = refusal = None
        try:
            state = self.read_state()
            status = state and state.status
            self.require_own(state)
            if status == READY:
                refusal = CopyExistsError.CODE
        except CopyUnprovenError as error:
            refusal = error.CODE
        return {
            'status': status,
            'refusal': refusal,
            DATABASE: self._database_comment()[0],
            FILESTORE: self.stack.filestore_exists(self.names.database),
            CONTAINERS: len(self._containers()),
            WORK_DIRECTORY: len(work_directories(self.state_dir, self.names.work_prefix)),
        }

    # -- removal -----------------------------------------------------------------------------------------------------------

    def remove(self, state: CopyState | None, *, spared: frozenset[str] = frozenset()) -> list[str]:
        """Remove everything of the copy ``state`` proves, and answer the parts that could not be removed.

        Raises :class:`CopyUnprovenError`, before anything is changed, when a database of this name is not that copy.
        Containers go first: one that a killed run left behind may still be writing. The state file goes last, and stays
        while the database or the filestore does, so a removal that fails or is killed is finished by the next one. ``spared``
        names the parts the calling run knows it did not make. Without a state there is neither database nor filestore to
        remove, only what a run killed before it wrote its state left.
        """
        if DATABASE not in spared:
            self.require_own(state)
        problems = []

        def attempt(part, action) -> None:
            try:
                action()
            except (BackupError, OSError):
                problems.append(part)

        attempt(CONTAINERS, self._remove_containers)
        if state is not None:
            owned = [part for part in (DATABASE, FILESTORE) if part not in spared]
            if problems:
                problems += owned  # not removed under a container that may still be writing
            else:
                if state.status == READY:
                    self.write_state(replace(state, status=REMOVING))
                for part in owned:
                    attempt(part, self._drop_database if part == DATABASE else self._remove_files)
        proof_needed = bool(problems)
        attempt(WORK_DIRECTORY, lambda: remove_work_directories(self.state_dir, self.names.work_prefix))
        if not proof_needed:
            attempt('state_file', self._remove_state)
        return problems

    def _remove_containers(self) -> None:
        attempts = 0
        while names := self._containers():
            if attempts == CONTAINER_REMOVAL_ATTEMPTS:
                raise RestoreStageError(CONTAINER_CHECK, 'container_not_removed')
            if attempts:
                time.sleep(CONTAINER_REMOVAL_WAIT_SECONDS)
            attempts += 1
            for name in names:
                self.stack.remove_container(name)

    def _drop_database(self) -> None:
        self.stack.db_script('drop', drop_template_script(self.names.database, DB_SERVICE), self.names.database)

    def _remove_files(self) -> None:
        self.stack.odoo_script('remove-files', remove_filestore_script(self.names.database))

    def _remove_state(self) -> None:
        for path in (replacement_path(self.state_path), self.state_path):
            path.unlink(missing_ok=True)
