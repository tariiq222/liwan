"""SQL and filestore helpers of the pre-upgrade snapshot and its rollback (pure functions, no command is run)."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
from pathlib import Path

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


def remove_tree(path: Path) -> None:
    """Remove a folder that something else may be removing too: an entry that is already gone counts as removed, the rest of
    the folder still goes, and any other error is raised."""
    def accept_gone(_function, _path, error: OSError) -> None:
        if not isinstance(error, FileNotFoundError):
            raise error

    shutil.rmtree(path, onexc=accept_gone)


def renamed_by_deletion(copy: Path) -> list[Path]:
    """What workspace deletions renamed ``copy`` to. The Odoo user can write beside it, so any other name is not one of them: a
    caller removes these as root and prints their paths in a command."""
    prefix = copy.name + FILESTORE_DELETING
    return sorted(path for path in copy.parent.glob(prefix + '*') if DELETION_REQUEST_ID.fullmatch(path.name.removeprefix(prefix)))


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
