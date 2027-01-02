"""SQL and filestore helpers of the pre-upgrade snapshot and its rollback (pure functions, no command is run)."""
from __future__ import annotations

import contextlib
import errno
import hashlib
import os
import re
import shutil
import stat
from pathlib import Path
from typing import Iterator

from deploy.release.common import GROUP_WRITE, ReleaseError, sync_path
from deploy.release.tenant_postgres import identifier

FILESTORE_SNAPSHOT_SUFFIX = '.pre'  # <filestore>.pre: the hard-linked copy taken with the snapshot database
FILESTORE_FAILED_SUFFIX = '.failed'  # <filestore>.failed: the live files a rollback set aside, until the copy is live
FILESTORE_DELETING = '.deleting-'  # <any of these>.deleting-<request id>: renamed by a workspace deletion (tenant_drop_files.py)
DELETION_REQUEST_ID = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')  # its UUID_NAME; a test ties the two
# What tells an account that cannot read the release's root-only state which databases a run may hold a plain copy of. A run
# writes `<control state dir>/release-copies/<pool>.<commit>.json` before its first capture and removes it after its work folder.
COPIES_DIRECTORY = 'release-copies'
COPIES_MARKER_SUFFIX = '.json'
# How a run marks each place it makes copies in, before it makes any: a file in `filestore/` and a row in the database `postgres`.
COPIES_TOKEN_PREFIX = '.liwan-copies-'
COPIES_TOKEN_TABLE = 'public.liwan_release_copies'
LOOKED_UP = re.compile(r'([01])\n([0-9]*)\|(copy|other|renamed|)')


def literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def snapshot_name(database: str) -> str:
    return 'liwan_pre_' + hashlib.sha256(database.encode()).hexdigest()[:16]


def copies_marker(state_dir: Path, pool: str, commit: str) -> Path:
    return state_dir / COPIES_DIRECTORY / f'{pool}.{commit}{COPIES_MARKER_SUFFIX}'


def copies_payload(names: list[str]) -> dict:
    return {'databases': names}


def marked_databases(payload: object) -> list[str]:
    """The databases a marker names; ``ValueError`` for anything ``copies_payload`` does not write."""
    if not isinstance(payload, dict) or set(payload) != {'databases'} or not isinstance(payload['databases'], list):
        raise ValueError('copies_marker_rejected')
    for name in payload['databases']:
        identifier(name)
    return payload['databases']


def only_owner_writes(info: os.stat_result, owner: int) -> bool:
    return info.st_uid == owner and not info.st_mode & GROUP_WRITE


def grant_statements(database: str, grants: list[list], owner: str) -> list[str]:
    """Rebuild recorded ``aclexplode`` rows on a database that has PostgreSQL's default ACL (a renamed copy).

    PUBLIC and the owner start from nothing, so a reduced owner entry comes back exactly as it was.
    """
    db = identifier(database)
    statements = [f'REVOKE ALL ON DATABASE {db} FROM PUBLIC', f'REVOKE ALL ON DATABASE {db} FROM {identifier(owner)}']
    for grantee, privilege, grantable in grants:
        target = 'PUBLIC' if grantee == '' else identifier(grantee)
        option = ' WITH GRANT OPTION' if grantable else ''
        statements.append(f'GRANT {privilege} ON DATABASE {db} TO {target}{option}')
    return statements


def terminate_sql(database: str) -> str:
    return ('SELECT pg_terminate_backend(pid) FROM pg_stat_activity '
            f'WHERE datname = {literal(database)} AND pid <> pg_backend_pid();\n')


def reopen_sql(database: str) -> str:
    return f'ALTER DATABASE {identifier(database)} ALLOW_CONNECTIONS true;\n'


def close_sql(database: str) -> str:
    """Closed to new connections and emptied of sessions: a tenant held back from the canary upgrade stays as it is until
    it is reopened, or swapped back by a rollback."""
    return f'ALTER DATABASE {identifier(database)} ALLOW_CONNECTIONS false;\n' + terminate_sql(database)


def snapshot_sql(database: str) -> str:
    """Closed to new connections first, so no client can reconnect between the terminate and the copy."""
    db, snap = identifier(database), identifier(snapshot_name(database))
    return (close_sql(database)
            + f'DROP DATABASE IF EXISTS {snap} WITH (FORCE);\n'
            f'CREATE DATABASE {snap} TEMPLATE {db} STRATEGY FILE_COPY;\n'
            f'ALTER DATABASE {db} ALLOW_CONNECTIONS true;\n')


def swap_sql(database: str, live: bool) -> str:
    """Close and drop the live database only when it still exists; a resumed swap may find it already gone."""
    db, snap = identifier(database), identifier(snapshot_name(database))
    drop = (f'ALTER DATABASE {db} ALLOW_CONNECTIONS false;\n' + terminate_sql(database)
            + f'DROP DATABASE {db} WITH (FORCE);\n') if live else ''
    return drop + f'ALTER DATABASE {snap} RENAME TO {db};\n'


def filestore_inode(path: Path) -> int | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISDIR(info.st_mode):
        raise ReleaseError('invalid_filestore')
    return info.st_ino


def sync_filestore_copy(path: Path) -> None:
    """The source files are already stored; persist the new hard links and directory entries."""
    for directory, _, _ in os.walk(path, topdown=False):
        sync_path(Path(directory))
    sync_path(path.parent)


@contextlib.contextmanager
def opened_folder(path: Path) -> Iterator[int]:
    """The folder ``path`` as an open descriptor, for looks and removals that a path changed underneath cannot lead elsewhere. A link in
    its place is refused: the Odoo user can write beside the filestores, and root would follow it. A link above it is an operator's."""
    if path.is_symlink():
        raise OSError(errno.ENOTDIR, 'its folder is a symbolic link', str(path))
    folder = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield folder
    finally:
        os.close(folder)


def remove_tree(path: Path, folder: int | None = None) -> None:
    """Remove a folder that something else may be removing too: an entry that is already gone counts as removed, the rest of
    the folder still goes, and any other error is raised. A link in its place, dangling or not, is an error. With ``folder``, a
    descriptor of ``opened_folder``, ``path`` is a name inside it."""
    try:
        linked = stat.S_ISLNK(os.stat(path, dir_fd=folder, follow_symlinks=False).st_mode)
    except FileNotFoundError:
        return
    if linked:
        raise OSError(errno.ENOTDIR, 'it is a symbolic link, which is never followed', str(path))

    def accept_gone(_function, _path, error: OSError) -> None:
        if not isinstance(error, FileNotFoundError):
            raise error

    shutil.rmtree(path, onexc=accept_gone, dir_fd=folder)


def write_token_sql(token: str, keep: set[str]) -> str:
    """Make a cluster show ``token``, and take away every token that ``keep`` does not hold. The identifier of the cluster stands beside it:
    a dump without the copies carries the table into another cluster. Only the admin role can read the table."""
    kept = ', '.join(literal(value) for value in sorted(keep | {token}))
    return (f'CREATE TABLE IF NOT EXISTS {COPIES_TOKEN_TABLE} (token text PRIMARY KEY, cluster bigint NOT NULL);\n'
            f'INSERT INTO {COPIES_TOKEN_TABLE} SELECT {literal(token)}, system_identifier FROM pg_control_system() '
            'ON CONFLICT (token) DO UPDATE SET cluster = EXCLUDED.cluster;\n'
            f'DELETE FROM {COPIES_TOKEN_TABLE} WHERE token NOT IN ({kept});\n')


def look_up_sql(database: str, oid: int, token: str | None, others: frozenset[str] = frozenset()) -> str:
    """Two rows from one session: whether the cluster shows ``token``; then the oid of the snapshot of ``database``, and which name the
    recorded ``oid`` has: the copy's, one that a pattern of ``others`` matches or any other. No name of the cluster is printed. A
    cluster no run has written to has no table."""
    copy = literal(snapshot_name(database))
    known = f" WHEN datname ~ {literal('^(?:' + '|'.join(sorted(others)) + ')$')} THEN 'other'" if others else ''
    return (f"SELECT to_regclass({literal(COPIES_TOKEN_TABLE)}) IS NOT NULL AS written \\gset\n"
            '\\if :written\n'
            f'SELECT count(*) FROM {COPIES_TOKEN_TABLE} WHERE token = {literal(token or "")} '
            'AND cluster = (SELECT system_identifier FROM pg_control_system());\n'
            '\\else\n'
            'SELECT 0;\n'
            '\\endif\n'
            f'SELECT (SELECT oid FROM pg_database WHERE datname = {copy}), '
            f"(SELECT CASE WHEN datname = {copy} THEN 'copy'{known} ELSE 'renamed' END "
            f'FROM pg_database WHERE oid = {oid});\n')


def looked_up(answer: str) -> tuple[bool, int | None, bool]:
    """The answer to ``look_up_sql``: the token is shown, the oid at the name of the copy, and whether the recorded database has a name
    that is none of those ``look_up_sql`` was told. Anything else is no answer, never a database that does not exist."""
    rows = LOOKED_UP.fullmatch(answer)
    if rows is None:
        raise ReleaseError('copy_not_checked', detail='the database service gave no usable answer')
    return rows.group(1) == '1', int(rows.group(2)) if rows.group(2) else None, rows.group(3) == 'renamed'


def drop_snapshot_sql(name: str) -> str:
    """Without ``IF EXISTS``: an exit code of 0 proves that the copy was there."""
    return f'DROP DATABASE {identifier(name)} WITH (FORCE);\n'


def renamed_by_deletion(folder: int, name: str) -> list[str]:
    """The names workspace deletions gave the copy ``name`` of the open ``folder``. The Odoo user can write beside it, so any other name
    is not one of them: a caller removes these as root and prints them in a command."""
    prefix = name + FILESTORE_DELETING
    # OverlayFS can cache a listing on the open description during a concurrent rename. Opening "." relative to the held
    # descriptor gives a fresh description of the same directory; dup would share the cache, and reopening its path could follow a replacement.
    scan = os.open('.', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
    try:
        entries = os.listdir(scan)
    finally:
        os.close(scan)
    return sorted(entry for entry in entries if entry.startswith(prefix) and DELETION_REQUEST_ID.fullmatch(entry.removeprefix(prefix)))


def restore_filestore(live: Path, inode: int) -> None:
    """Only the recorded copy can become live; its identity also proves an interrupted rename completed."""
    pre = live.with_name(live.name + FILESTORE_SNAPSHOT_SUFFIX)
    failed = live.with_name(live.name + FILESTORE_FAILED_SUFFIX)
    if filestore_inode(live) != inode:
        if filestore_inode(pre) != inode:
            raise ReleaseError('rollback_filestore_missing')
        if live.exists():
            if failed.exists():
                shutil.rmtree(failed)
            os.replace(live, failed)
            sync_path(live.parent)
        os.replace(pre, live)
    sync_path(live.parent)
    if filestore_inode(live) != inode:
        raise ReleaseError('rollback_filestore_missing')
    if failed.exists():
        shutil.rmtree(failed)
        sync_path(live.parent)


def tree_bytes(root: Path) -> int:
    """Apparent size of every file under ``root`` (hard links counted in full: the safe side for a disk check)."""
    return sum(path.stat().st_size for path in root.rglob('*') if path.is_file()) if root.exists() else 0
