"""SQL and filestore helpers of the pre-upgrade snapshot and its rollback (pure functions, no command is run)."""
from __future__ import annotations

import errno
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
    the folder still goes, and any other error is raised. A link in its place, dangling or not, is an error."""
    if path.is_symlink():
        raise OSError(errno.ENOTDIR, 'it is a symbolic link, which is never followed', str(path))

    def accept_gone(_function, _path, error: OSError) -> None:
        if not isinstance(error, FileNotFoundError):
            raise error

    shutil.rmtree(path, onexc=accept_gone)


def require_same_store(seen: int | str, recorded: int | str | None, store: Path | str) -> None:
    """The rule for a kept copy that is not found: it is gone only when ``seen``, the identity of the store that was looked into, is
    the one ``recorded`` while the copies were in it. Another store, or none recorded, says nothing about the copy."""
    if seen != recorded:
        raise ReleaseError('copy_not_proven_gone', detail=(
            f'it was not found, but {store} is not known to be where the release put it (identity {seen}, recorded {recorded}); '
            'deploy/release/README.md, "A copy that is not found"'))


def require_same_cluster(seen: dict, recorded: dict | None) -> None:
    """``require_same_store`` for a database cluster. A copy of its volume has the same identifier; one whose write-ahead log ends
    before the recorded position is older than the copies, so it cannot say that they are gone."""
    if recorded and seen['cluster'] == recorded['cluster'] and seen['wal'] < recorded['wal']:
        raise ReleaseError('copy_not_proven_gone', detail=(
            f'it was not found, but the database cluster is older than the recorded one (log position {seen["wal"]}, recorded '
            f'{recorded["wal"]}); deploy/release/README.md, "A copy that is not found"'))
    require_same_store(seen['cluster'], recorded and recorded['cluster'], 'the database cluster')


def proven_absent(path: Path, store: Path, recorded: int | None) -> bool:
    """Whether nothing is at ``path``, below the folder ``store`` whose inode number was ``recorded``. False: something is there, a
    link included. True needs proof: the store is the recorded one, it can be read, and no folder on the way is a dangling link or a
    link out of the store. Everything else is unknown and raises."""
    outside = None
    for part in (*reversed(path.relative_to(store).parents[:-1]), path.relative_to(store)):
        entry = store / part
        try:
            linked = stat.S_ISLNK(entry.lstat().st_mode)
        except FileNotFoundError:
            os.listdir(entry.parent)
            if outside is not None:
                raise ReleaseError('copy_not_proven_gone', detail=(
                    f'it was not found, but {outside} is a link out of {store}, and a disk that is not mounted there looks the same: '
                    f"mount it, or when it is mounted make an empty folder in its place, mkdir -p -- '{path}'")) from None
            require_same_store(store.stat().st_ino, recorded, store)
            return True
        if linked and entry != path:
            entry.stat()
            if not entry.resolve().is_relative_to(store.resolve()):
                outside = entry
    return False


def folder_with(copy: Path, inode: int | None = None) -> int | None:
    """The inode number of the folder that holds ``copy``; None when it is not seen in it, is not the one with the number ``inode``, or
    the folder is a link, whose own number says nothing."""
    try:
        seen, folder = copy.lstat().st_ino, copy.parent.lstat()
    except FileNotFoundError:
        return None
    return folder.st_ino if inode in (None, seen) and not stat.S_ISLNK(folder.st_mode) else None


def look_up_sql(database: str) -> str:
    """Three rows whether ``database`` exists or not: the identifier of the cluster that answers and the position up to which its
    write-ahead log is stored (it only grows); how many other sessions run, or ran last, a statement that names the database; and
    whether it exists, with its oid. In this order, each with its own view: a ``CREATE DATABASE`` that is no longer among the sessions
    has ended, so the last row shows what it made."""
    name = literal(database)
    return ("SELECT system_identifier, pg_wal_lsn_diff(pg_current_wal_flush_lsn(), '0/0') FROM pg_control_system();\n"
            f'SELECT count(*) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND position({name} IN query) > 0;\n'
            f'SELECT count(*), max(oid) FROM pg_database WHERE datname = {name};\n')


def looked_up(answer: str) -> tuple[dict, int | None]:
    """The answer to ``look_up_sql``: the identity of the cluster and the oid. A missing row is no answer, never a database that does not
    exist, and neither is one that another session names: a ``CREATE DATABASE`` outlives a killed release and shows nothing until it ends."""
    rows = re.fullmatch(r'(-?[0-9]+)\|([0-9]+)\n([0-9]+)\n(?:0\||1\|([0-9]+))', answer)
    if rows is None:
        raise ReleaseError('copy_not_proven_gone', detail=f'the database service gave no usable answer: {answer[:200]!r}')
    cluster, wal, sessions, oid = rows.groups()
    if oid is None and int(sessions):
        raise ReleaseError('copy_not_proven_gone', detail=(
            'it was not found, but another session of the database service names it and may still be making it (pg_stat_activity shows it): '
            'wait until that statement or session has ended'))
    return {'cluster': cluster, 'wal': int(wal)}, int(oid) if oid else None


def remove_filestore_copy(filestore: Path, store: int | None) -> None:
    """Remove ``<filestore>.pre`` where the snapshot made it; ``store`` is the recorded inode number of the folder that holds the
    filestores. A copy that is not found is removed already only in that folder: in the mount point of a disk that is not mounted,
    a volume the process may not see or a volume that was made anew it is unknown. The inode number is the whole proof, and a disk
    mounted at the folder itself is not a supported layout. Neither a capture nor a restore accepts a link in place of the folder,
    so what is behind one is not the release's. A link above it is: an operator who moves the volume to another disk leaves one."""
    folder, copy = filestore.parent, filestore.with_name(filestore.name + FILESTORE_SNAPSHOT_SUFFIX)
    before = folder.lstat()
    if stat.S_ISLNK(before.st_mode):
        raise OSError(errno.ENOTDIR, 'its folder is a symbolic link', str(folder))
    if proven_absent(copy, folder, store):
        return
    remove_tree(copy)
    require_same_store(folder.lstat().st_ino, before.st_ino, folder)  # it accepts an entry that vanishes, and so may a disk


def renamed_by_deletion(copy: Path) -> list[Path]:
    """What workspace deletions renamed ``copy`` to. The Odoo user can write beside it, so any other name is not one of them: a
    caller removes these as root and prints their paths in a command."""
    prefix = copy.name + FILESTORE_DELETING
    return sorted(copy.with_name(name) for name in os.listdir(copy.parent)
                  if name.startswith(prefix) and DELETION_REQUEST_ID.fullmatch(name.removeprefix(prefix)))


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
