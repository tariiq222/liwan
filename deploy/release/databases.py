"""SQL and filestore helpers of the pre-upgrade snapshot and its rollback (pure functions, no command is run)."""
from __future__ import annotations

import errno
import hashlib
import os
import shutil
import stat
from pathlib import Path

from deploy.release.common import ReleaseError, sync_path
from deploy.release.tenant_postgres import identifier

FILESTORE_SNAPSHOT_SUFFIX = '.pre'  # <filestore>.pre: the hard-linked copy taken with the snapshot database
FILESTORE_FAILED_SUFFIX = '.failed'  # <filestore>.failed: the live files a rollback set aside, until the copy is live


def literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def snapshot_name(database: str) -> str:
    return 'liwan_pre_' + hashlib.sha256(database.encode()).hexdigest()[:16]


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
    the folder still goes, and any other error is raised. A link in its place, dangling or not, is an error."""
    if path.is_symlink():
        raise OSError(errno.ENOTDIR, 'it is a symbolic link, which is never followed', str(path))

    def accept_gone(_function, _path, error: OSError) -> None:
        if not isinstance(error, FileNotFoundError):
            raise error

    shutil.rmtree(path, onexc=accept_gone)


def remove_filestore_copy(filestore: Path) -> None:
    """Remove ``<filestore>.pre`` where the snapshot made it. One that is not there is removed already, but only while the folder
    that holds the filestores is there and can be read: a disk that is not mounted, a volume the process may not see and a disk
    error all hide a copy that still exists. Neither a capture nor a restore accepts a link in place of that folder, so what is
    behind one is not the release's. A link above it is: an operator who moves the volume to another disk leaves one."""
    folder, copy = filestore.parent, filestore.with_name(filestore.name + FILESTORE_SNAPSHOT_SUFFIX)
    if stat.S_ISLNK(folder.lstat().st_mode):
        raise OSError(errno.ENOTDIR, 'its folder is a symbolic link', str(folder))
    try:
        copy.lstat()
    except FileNotFoundError:
        os.listdir(folder)  # raises unless the folder is there and readable
        return
    remove_tree(copy)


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
