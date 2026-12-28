# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The restored copy of one tenant's workspace beside its live one: its names, what proves it, and its removal.

Every name derives from the live database's, so a tenant has at most one copy and whoever knows the tenant finds all of it: a
database, a filestore, a state file and decrypted work directories in the state directory, and the helper containers.

The state file comes first and goes last: it names the tenant before anything of the artifact is decrypted, and stays while any
part is left. Two things prove that a database of the copy's name is a copy these commands made: a state file that says
the run got as far as creating it, and the comment on the database, which carries the same restore id and is written right after. The two
statements are not one transaction, so a copy that is not finished may have no comment yet; a comment that says anything
else is somebody else's database, and it is never dropped.

Every caller holds :func:`deploy.backup.lock.restore_lock` of the live database.
"""
from __future__ import annotations

import fcntl
import json
import os
import pwd
import re
import stat
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from hashlib import sha256
from typing import TYPE_CHECKING

from deploy.backup.errors import (
    BackupError,
    NamedRefusalError,
    RestoreBusyError,
    require,
)
from deploy.backup.lock import databases_with_helpers, helpers_hold, prepare_run
from deploy.backup.recover import PinnedArtifact, strict_json
from deploy.backup.tenant_restore import bound_database, drop_template_script
from deploy.release.tenant_postgres import POSTGRES_ADMIN_ROLE, identifier
from deploy.restore.record import (
    disk_is_full,
    remove_work_directories,
    replace_record,
    replacement_path,
    work_directories,
)
from deploy.restore.release_difference import Decision
from deploy.restore.stack import (
    DB_SERVICE,
    STOPPED_STATES,
    RestoreStageError,
    remove_filestore_script,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping
    from pathlib import Path

    from deploy.restore.stack import Stack

STATE_SCHEMA_VERSION = 2
# `fetching` is a run that has decrypted files and has made neither database nor filestore, `preparing` a copy that is being
# built, `upgrading` one whose upgrade is running or did not end well, `removing` one whose removal was interrupted. The next
# `prepare` removes each of them when its own run is gone. Only `ready` is a copy to keep.
FETCHING, PREPARING, READY, UPGRADING, REMOVING = 'fetching', 'preparing', 'ready', 'upgrading', 'removing'
STATUSES = (FETCHING, PREPARING, READY, UPGRADING, REMOVING)
# A copy that was finished once: its database carries the comment.
FINISHED_ONCE = (READY, UPGRADING)
# What a helper container of `status` carries in its name, whichever copy it looks at: no removal matches it.
RESTORE_CONTAINER_MARK = '-restore-'
STATUS_CONTAINER_MARK = f'{RESTORE_CONTAINER_MARK}status-'
RESTORE_ID_RE = re.compile(r'[0-9a-f]{32}')
# What the names of a copy begin with, each followed by the digest of the live database's name.
DATABASE_PREFIX, STATE_FILE_PREFIX, WORK_DIRECTORY_PREFIX = 'liwan_copy_', 'restore-copy-', '.restore-copy-'
DIGEST_CHARACTERS = 16
DIGEST = rf'[0-9a-f]{{{DIGEST_CHARACTERS}}}'
# A helper container of a copy, after the project's name. The stack's own `restore-db` and `restore-odoo` services are not one.
COPY_CONTAINER_RE = re.compile(rf'{RESTORE_CONTAINER_MARK}({DIGEST})-')
DATABASE_NAME = rf'{DATABASE_PREFIX}{DIGEST}'  # the pattern of every such database, and of nothing else
# A database, a state file or a work directory of a copy; not the file a state is written to before it takes its name.
COPY_NAME_RE = re.compile(rf'(?:{DATABASE_PREFIX}(?=\w+$)|{STATE_FILE_PREFIX}(?=\w+\.json$)|{re.escape(WORK_DIRECTORY_PREFIX)}(?=\w+-))'
                          rf'({DIGEST})(?!\w)')
# The parts of a copy a run may find or leave behind, as records and reports name them.
DATABASE, FILESTORE, CONTAINERS, WORK_DIRECTORY = 'database', 'filestore', 'containers', 'work_directory'
STATE_FILE = 'state_file'
# Stages, as a failure names them.
LOOKUP, CONTAINER_CHECK, WRITER_CHECK = 'exists-copy', 'container-check', 'writer-check'
# The copies a server process works for now: one that is busy in a copy, or that is still making one. An idle session writes nothing.
WRITERS_SQL = f"""SELECT coalesce(json_agg(DISTINCT found.copy), '[]') FROM (
SELECT datname AS copy FROM pg_stat_activity WHERE backend_type = 'client backend' AND starts_with(datname, '{DATABASE_PREFIX}')
AND (state IS NULL OR state NOT LIKE 'idle%')
UNION SELECT (regexp_match(query, '^CREATE DATABASE "({DATABASE_NAME})"'))[1] FROM pg_stat_activity WHERE state = 'active'
) found WHERE found.copy IS NOT NULL"""
# Docker can still be removing a container somebody else asked it to remove.
CONTAINER_REMOVAL_ATTEMPTS = 5
CONTAINER_REMOVAL_WAIT_SECONDS = 1


class CopyExistsError(NamedRefusalError):
    """The tenant has a finished copy already: it is kept until somebody discards it."""

    CODE = 'copy_exists'


class CopyUnprovenError(NamedRefusalError):
    """Something carries the copy's name and nothing proves these commands made it: it is left as it is."""

    CODE = 'copy_unproven'


class CopyOfAnotherTenantError(CopyUnprovenError):
    """The state of the copy names another tenant: this one can neither replace nor remove it."""

    CODE = 'copy_of_another_tenant'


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
        return f'{RESTORE_CONTAINER_MARK}{self.digest}-'

    @property
    def work_prefix(self) -> str:
        return f'{WORK_DIRECTORY_PREFIX}{self.digest}-'

    def state_path(self, state_dir: Path) -> Path:
        return state_dir / f'{STATE_FILE_PREFIX}{self.digest}.json'

    def lifecycle_path(self, state_dir: Path) -> Path:
        return state_dir / 'reservations' / f'.workspace-lifecycle-{self.digest}.lock'


@contextmanager
def workspace_lifecycle_lock(state_dir: Path, names: CopyNames) -> Iterator[int]:
    """Exclude copy writers and deletion using the same protected state directory, regardless of backup-lock roots.

    The persistent file in effect-owned ``reservations`` is opened read-only (flock needs no write permission), allowing
    root and the effect account to share it. The sticky shared state root protects that directory from the worker.
    Neither party unlinks it. Root or the directory owner creates it; writable directories, links,
    foreign-owned files, hard links and replacement during acquisition refuse instead of locking a different inode.
    """
    require(state_dir.is_absolute() and state_dir.resolve() == state_dir, 'unsafe workspace lifecycle directory')
    for ancestor in state_dir.parents:
        metadata = ancestor.stat()
        require(metadata.st_uid in (0, os.geteuid())
                and (not metadata.st_mode & 0o022 or metadata.st_mode & stat.S_ISVTX),
                'workspace lifecycle ancestor permits replacement by another user')
    root = state_dir.stat()
    require(root.st_uid in (0, os.geteuid()) and not root.st_mode & 0o002
            and (not root.st_mode & 0o020 or root.st_mode & stat.S_ISVTX),
            'workspace state directory permits replacement by another user')
    path = names.lifecycle_path(state_dir)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    descriptor = None
    try:
        info = os.fstat(directory)
        owners = {0, os.geteuid()}
        if os.geteuid() == 0 and info.st_uid != 0:
            effect_user = os.environ.get('LIWAN_EFFECT_USER') or 'liwan-effect'
            try:
                owners.add(pwd.getpwnam(effect_user).pw_uid)
            except KeyError as error:
                message = 'workspace lifecycle directory requires the deployment LIWAN_EFFECT_USER identity'
                raise BackupError(message) from error
        require(not info.st_mode & 0o022 and info.st_uid in owners,
                'workspace lifecycle directory has unsafe ownership or write permissions')
        name = path.name
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        try:
            descriptor = os.open(name, flags | os.O_CREAT | os.O_EXCL, 0o644, dir_fd=directory)
        except FileExistsError:
            descriptor = os.open(name, flags, dir_fd=directory)
        else:
            os.fchmod(descriptor, 0o644)
        held = os.fstat(descriptor)
        require(stat.S_ISREG(held.st_mode) and held.st_nlink == 1 and held.st_uid in (0, info.st_uid)
                and stat.S_IMODE(held.st_mode) == 0o644, 'unsafe workspace lifecycle lock')
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            message = 'another workspace lifecycle operation holds this database'
            raise RestoreBusyError(message) from error
        current = os.stat(name, dir_fd=directory, follow_symlinks=False)
        parent = path.parent.stat()
        require((held.st_dev, held.st_ino) == (current.st_dev, current.st_ino)
                and (info.st_dev, info.st_ino) == (parent.st_dev, parent.st_ino), 'workspace lifecycle lock was replaced')
        yield descriptor
    finally:
        if descriptor is not None:
            os.close(descriptor)
        os.close(directory)


def require_unbound(names: CopyNames, bound: Iterable[str]) -> None:
    """Refuse when the registry binds the copy's name to a tenant: it would be that tenant's live database."""
    require(names.database not in bound, f'the registry binds {names.database}, the name of this copy, to a tenant')


def require_still_bound(names: CopyNames, tenant: str, binding: Mapping[str, object], bound: Iterable[str]) -> None:
    """Refuse unless the registry, read again, still binds ``tenant`` to the live database and the copy's name to nobody.

    The registry is how this host learns of a deletion: it marks the tenant retired before the deletion removes anything.
    """
    require(bound_database(tenant, binding) == names.live, f'the registry no longer binds tenant {tenant} to database {names.live}')
    require_unbound(names, bound)


def _is_moment(value: object) -> bool:
    """Whether ``value`` is a time with its zone, in ISO 8601."""
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except (TypeError, ValueError):
        return False


@dataclass(frozen=True)
class UpgradeRun:
    """The run that has begun to upgrade a copy, and what it changes of it beside Odoo's own upgrade; written before the first change."""

    id: str
    target_commit: str
    odoo_commit: str
    started_at: str
    storage_suspended: list[str]  # the storages that take no new attachment while Odoo runs
    work: str  # the directory, beside the state file, of its compose override and logs

    def __post_init__(self) -> None:
        require(isinstance(self.id, str) and bool(RESTORE_ID_RE.fullmatch(self.id)) and _is_moment(self.started_at)
                and all(isinstance(value, str) for value in (self.target_commit, self.odoo_commit, self.work))
                and isinstance(self.storage_suspended, list) and all(isinstance(code, str) for code in self.storage_suspended),
                'the upgrade of the copy is malformed')


@dataclass(frozen=True)
class Upgraded:
    """The release a copy was brought to, once every check of the upgrade had passed."""

    commit: str
    odoo_commit: str
    at: str

    def __post_init__(self) -> None:
        require(isinstance(self.commit, str) and isinstance(self.odoo_commit, str) and _is_moment(self.at),
                'the release of the copy is malformed')


@dataclass(frozen=True)
class CopyState:
    """What a copy is: which run made it, from which artifact, and how far it is. The artifact names tenant and database."""

    restore_id: str
    status: str
    artifact: PinnedArtifact
    started_at: str
    ready_at: str | None = None
    upgrade_required: Decision | None = None  # what `prepare` found its upgrade has to do; None before that and once it is done
    upgrade: UpgradeRun | None = None  # there exactly while the copy is `upgrading`
    upgraded: Upgraded | None = None

    def __post_init__(self) -> None:
        require(isinstance(self.restore_id, str) and bool(RESTORE_ID_RE.fullmatch(self.restore_id)), 'the restore id is malformed')
        require(self.status in STATUSES and (self.ready_at is not None or self.status not in FINISHED_ONCE)
                and (self.upgrade is not None) == (self.status == UPGRADING), 'the copy status is malformed')
        require(_is_moment(self.started_at) and (self.ready_at is None or _is_moment(self.ready_at)), 'the copy times are malformed')

    @property
    def comment(self) -> str:
        """The comment on the copy's database; hexadecimal digits in a fixed shape, so it needs no quoting."""
        return json.dumps({'liwan_restore': self.restore_id, 'manifest_sha256': self.artifact.manifest_sha256}, sort_keys=True)

    @property
    def loaded_by(self) -> tuple[str, str] | None:
        """The release that upgraded this copy, None when none did."""
        return self.upgraded and (self.upgraded.commit, self.upgraded.odoo_commit)

    def payload(self) -> dict[str, object]:
        return {'schema_version': STATE_SCHEMA_VERSION, **asdict(self)}

    @classmethod
    def from_payload(cls, payload: object) -> CopyState:
        require(isinstance(payload, dict) and payload.pop('schema_version', None) == STATE_SCHEMA_VERSION, 'the state is of another version')
        try:
            parts = {name: kind(**payload[name]) for name, kind in (('upgrade_required', Decision), ('upgrade', UpgradeRun), ('upgraded', Upgraded))
                     if payload.get(name) is not None}
            return cls(**{**payload, **parts, 'artifact': PinnedArtifact.from_payload(payload.get('artifact'))})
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


def _digests(names: Iterable[str]) -> set[str]:
    return {match[1] for match in map(COPY_NAME_RE.match, names) if match}


def _digests_in(state_dir: Path) -> set[str]:
    return _digests(path.name for path in (*work_directories(state_dir, WORK_DIRECTORY_PREFIX), *state_files(state_dir)))


def copy_digests(stack: Stack) -> set[str]:
    """The digest of every copy this host has a trace of: a state file, a work directory or a database."""
    names = stack.psql(LOOKUP, POSTGRES_ADMIN_ROLE, 'postgres', f"SELECT datname FROM pg_database WHERE starts_with(datname, '{DATABASE_PREFIX}')")
    return _digests(names.splitlines()) | _digests_in(stack.runtime.state_dir)


def unclaimed_digests(state_dir: Path) -> list[str]:
    """The digests of the state files and work directories that no readable state names a tenant for: they could be anybody's."""
    def claimed(digest: str) -> bool:
        try:
            return read_copy_state(state_dir / f'{STATE_FILE_PREFIX}{digest}.json') is not None
        except CopyUnprovenError:
            return False

    unclaimed = {digest for digest in _digests_in(state_dir) if not claimed(digest)}
    return sorted(unclaimed & _digests_in(state_dir))  # without those of a run that ended meanwhile: its state file goes last


@contextmanager
def writing_run(copy: WorkspaceCopy) -> Iterator[None]:
    """Everything a run that builds or upgrades ``copy`` holds; it then asks :meth:`WorkspaceCopy.require_no_other_writer`."""
    with prepare_run(copy.names.live), helpers_hold(copy.names.live) as descriptor, \
            workspace_lifecycle_lock(copy.state_dir, copy.names) as lifecycle:
        copy.stack.passed_on = (descriptor, lifecycle)
        yield


class WorkspaceCopy:
    """The copy of one live database on this host, for the run of ``tenant``, or for ``status``, which has no tenant and only looks.

    ``stack`` names the containers of a run with ``names.container_mark``: that is how the next run finds what a killed one left.
    """

    def __init__(self, names: CopyNames, stack: Stack, *, tenant: str | None) -> None:
        require(stack.container_mark == (STATUS_CONTAINER_MARK if tenant is None else names.container_mark),
                'the containers of a copy carry its own mark')
        self.names, self.stack, self.tenant = names, stack, tenant
        self.state_dir = stack.runtime.state_dir
        self.state_path = names.state_path(self.state_dir)

    # -- the state file --------------------------------------------------------------------------------------------------

    def read_state(self) -> CopyState | None:
        """The state of the copy, None without one; a copy of another tenant is refused."""
        state = read_copy_state(self.state_path)
        if state is not None and self.tenant not in (None, state.artifact.source):
            raise CopyOfAnotherTenantError(f'the copy of {self.names.live} is of tenant {state.artifact.source}, not of {self.tenant}')
        return state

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
        if state is None or state.status == FETCHING:
            if exists:
                raise CopyUnprovenError(f'database {self.names.database} exists and no state file says that a run made it')
            if self.stack.filestore_exists(self.names.database):
                raise CopyUnprovenError(f'the filestore of {self.names.database} exists and no state file says that a run made it')
        elif exists and comment != state.comment and (comment is not None or state.status in FINISHED_ONCE):
            raise CopyUnprovenError(f'database {self.names.database} does not carry the restore id of {self.state_path}')

    def containers(self) -> list[str]:
        """The helper containers of this copy, in any state: a killed run leaves its container running.

        A list without the database service, which every step works in, is not the list of the project: it proves no absence.
        """
        return [name for name, _state in self._listed() if self._copy_of(name) == self.names.digest]

    def _copy_of(self, container: str) -> str | None:
        """The digest of the copy whose helper ``container`` is, None for any other container of the project."""
        found = COPY_CONTAINER_RE.match(container.removeprefix(self.stack.runtime.project_name))
        return found and found[1]

    def _listed(self) -> list[tuple[str, str]]:
        """The name and the state of every container of the project."""
        listed = self.stack.containers()
        if DB_SERVICE not in {service for _name, service, _state in listed}:
            raise RestoreStageError(CONTAINER_CHECK, 'incomplete_list')
        return [(name, state) for name, _service, state in listed]

    def require_no_other_writer(self) -> None:
        """Refuse while a helper of another copy may still write: what a killed run of another tenant left behind goes on without it.

        A run of ``prepare`` or ``upgrade`` writes through four links, and each can only be started by the one before it: the
        run itself, a process it started, a container that process created, and the server process that a client in the container
        is connected to. They are asked in that order, so nothing can appear behind the question that was just answered:

        1. the caller holds the host's one place (``lock.prepare_run``), so no other such run is alive;
        2. nobody holds the helpers of another database, and the caller holds those of this one alone (``lock.helpers_hold``), so no
           process an earlier run started through :class:`Stack` is alive, and none can still create or start a container;
        3. no container of another copy is in a state other than exited or dead: also one that was created and never started. One of
           this copy is the caller's to remove or to refuse;
        4. no server process works in another copy or creates one. The ``db`` service runs those; no container list shows them.

        Neither command starts a writer with ``compose exec``. One process is outside the rule: the ``openssl`` that decrypts the
        artifact of a killed ``prepare`` (``watch.run`` passes no descriptor on). Nothing stops it; it ends with its input, and
        writes into the work directory of its own copy only.
        """
        busy = {CopyNames(live).database for live in databases_with_helpers(besides=self.names.live)}
        digests = {self._copy_of(name) for name, state in self._listed() if state not in STOPPED_STATES}
        busy.update(f'{DATABASE_PREFIX}{digest}' for digest in digests if digest is not None)
        busy.update(self._server_writers())
        busy.discard(self.names.database)
        if busy:
            raise RestoreBusyError(f'a helper of another copy may still be writing: {", ".join(sorted(busy))}; try again when it has ended, or remove '
                                   'that copy with discard --copy for the tenant `status` names')

    def _server_writers(self) -> set[str]:
        """The copies a server process works for."""
        try:
            writers = json.loads(self.stack.psql(WRITER_CHECK, POSTGRES_ADMIN_ROLE, 'postgres', WRITERS_SQL))
            readable = isinstance(writers, list) and all(isinstance(name, str) for name in writers)
        except ValueError:
            readable = False
        if not readable:
            raise RestoreStageError(WRITER_CHECK, 'unreadable_answer')
        return set(writers)

    def may_be_written(self) -> bool:
        """Whether a helper of this copy may still write into it, asked in the order of :meth:`require_no_other_writer`: a client that
        lost its container can say that it ended, and a server process goes on with its statement after its client is gone.
        """
        return bool(self.containers()) or self.names.database in self._server_writers()

    def is_finished(self, state: CopyState) -> bool:
        """Whether this is a copy to keep. One without its database is not, whatever its state says: a removal that could not mark
        it on a full disk was killed after the drop.
        """
        return state.status == READY and self._database_comment()[0]

    def survey(self) -> dict[str, object]:
        """What there is of the copy and whether a new one would be refused for it; nothing is changed."""
        status = refusal = None
        try:
            state = self.read_state()
            status = state and state.status
            self.require_own(state)
            if state is not None and self.is_finished(state):
                refusal = CopyExistsError.CODE
            elif status == READY or (status == UPGRADING and not self._database_comment()[0]):
                status = REMOVING
        except CopyUnprovenError as error:
            refusal = error.CODE
        return {
            'status': status,
            'refusal': refusal,
            DATABASE: self._database_comment()[0],
            FILESTORE: self.stack.filestore_exists(self.names.database),
            CONTAINERS: len(self.containers()),
            WORK_DIRECTORY: len(work_directories(self.state_dir, self.names.work_prefix)),
        }

    # -- removal -----------------------------------------------------------------------------------------------------------

    def remove(self, state: CopyState | None, *, spared: frozenset[str] = frozenset()) -> list[str]:
        """Remove everything of the copy ``state`` proves, and answer the parts that are still there.

        Raises :class:`CopyUnprovenError`, before anything is changed, when a database of this name is not that copy.
        Containers go first: one that a killed run left behind may still be writing. The filestore stays with a database that
        stays: that one may be somebody else's. The state file goes last, and stays while any part does, so a removal that
        fails or is killed is finished by the next one. ``spared`` names the parts the calling run knows it did not make.
        Without a state, or with one that is ``fetching``, there is neither database nor filestore to remove.
        """
        if DATABASE not in spared:
            self.require_own(state)
        owned = [part for part in (DATABASE, FILESTORE) if state is not None and state.status != FETCHING and part not in spared]
        if state is not None and state.status in FINISHED_ONCE:
            self._mark_removing(state)
        gone = set()

        def removed(part: str, action: Callable[[], None]) -> bool:
            """Whether the part is gone, whatever ``action`` answered: a client that failed may have done its work."""
            try:
                action()
            except (BackupError, OSError):
                if self._may_be_there(part):
                    return False
            gone.add(part)
            return True

        # Nothing is removed under a container that may still be writing.
        if removed(CONTAINERS, self._remove_containers) and (DATABASE not in owned or removed(DATABASE, self._drop_database)) and FILESTORE in owned:
            removed(FILESTORE, self._remove_files)
        removed(WORK_DIRECTORY, lambda: remove_work_directories(self.state_dir, self.names.work_prefix))
        left = [part for part in (CONTAINERS, *owned, WORK_DIRECTORY) if part not in gone and self._may_be_there(part)]
        if not left:
            try:
                self.forget()
            except OSError:
                left.append(STATE_FILE)
        return left

    def _mark_removing(self, state: CopyState) -> None:
        """Say that the copy is not finished any more. A disk too full for that is a reason to go on: the removal frees space."""
        try:
            self.write_state(replace(state, status=REMOVING, upgrade=None))
        except OSError as error:
            if not disk_is_full(error):
                raise

    def _may_be_there(self, part: str) -> bool:
        """Whether the part exists, or nobody can say."""
        look = {
            CONTAINERS: self.containers,
            DATABASE: lambda: self._database_comment()[0],
            FILESTORE: lambda: self.stack.filestore_exists(self.names.database),
            WORK_DIRECTORY: lambda: work_directories(self.state_dir, self.names.work_prefix),
        }[part]
        try:
            return bool(look())
        except (BackupError, OSError):
            return True

    def parts_left(self) -> list[str]:
        """Every part of the copy that is there, or that nobody can say is gone."""
        return [part for part in (CONTAINERS, DATABASE, FILESTORE, WORK_DIRECTORY) if self._may_be_there(part)]

    def forget(self) -> None:
        """Remove the state file, once there is nothing left that it has to name."""
        if work_directories(self.state_dir, self.names.work_prefix):
            return
        for path in (replacement_path(self.state_path), self.state_path):
            path.unlink(missing_ok=True)

    def _remove_containers(self) -> None:
        attempts = 0
        while names := self.containers():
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
