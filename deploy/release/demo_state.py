"""What the disposable 24-hour demos leave on a host: their database names, their registry file and their other files.

The release command protects ordinary staging delivery and otherwise drops it (``Releaser.drop_ephemeral_demos``); host checks read the registry
(``deploy/host_checks.py``). One 12-hex id binds a demo: host ``demo-<hex>.<domain>``, tenant id ``demo_<hex>``, and
``liwan_demo_<hex>`` for both the database and the filestore. No command is run and no database is opened here.

The control plane worker publishes the registry in a directory its group may write, and both readers here run as root, so
no symbolic link is followed there: the directory is opened once with ``O_NOFOLLOW`` and the registry's files are reached
through that descriptor. ``remove_files`` lists and unlinks the same way, and removes a directory by its path, because
``shutil.rmtree`` takes a descriptor only since Python 3.11; ``rmtree`` itself refuses a path that is a link.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import shutil
import stat
from pathlib import Path

from deploy.release import demo_template, tenant_template

DEMO_DATABASE = re.compile(r'liwan_demo_([a-f0-9]{12})')
DEMO_HOST = re.compile(r'demo-([a-f0-9]{12})\.[a-z0-9-]+(?:\.[a-z0-9-]+)+')
# Every name the family can have; ``is_ephemeral`` decides which of the rows a release may drop.
DEMO_DATABASES_SQL = "SELECT datname FROM pg_database WHERE datname LIKE 'liwan\\_demo\\_%' ORDER BY 1;\n"
STAGING_TRIAL_INVENTORY_SQL = """-- STAGING_TRIAL_INVENTORY: aggregate counts only, no visitor or receipt content
BEGIN READ ONLY;
SELECT (SELECT count(*) FROM demo_sessions WHERE dropped_at IS NULL OR state IN ('provisioning','active')),
       (SELECT count(*) FROM demo_requests WHERE intake_state='pending'),
       (SELECT count(*) FROM commercial_outbox WHERE kind='demo.intake' AND status='pending'),
       (SELECT count(*) FROM commercial_outbox WHERE kind='demo.quote' AND status='pending');
ROLLBACK;
"""

REGISTRY_DIRECTORY = 'demo-registry'  # under the control state directory (deploy/control-plane/init-host.sh)
REGISTRY_FILE = 'registry.json'
PENDING_SUFFIX = '.pending'  # the publisher's barrier: while it is there the registry names no demo
EMPTY_SNAPSHOT = '{"schemaVersion":1,"snapshotRevision":0,"targets":[]}\n'
SNAPSHOT_KEYS = {'schemaVersion', 'snapshotRevision', 'targets'}
TARGET_KEYS = {'host', 'tenantId', 'database', 'filestore', 'enabled', 'registryRevision'}
MAX_REGISTRY_BYTES = 1 << 20


class DemoRegistryError(Exception):
    """The demo registry is there and cannot be trusted; the text never carries its content."""


def is_template_build(name: str) -> bool:
    """A golden demo template that is still being seeded; a sealed one has no ``_build`` ending."""
    return bool(demo_template.DEMO_TEMPLATE_DATABASE.fullmatch(name)) and name.endswith(tenant_template.BUILD_SUFFIX)


def is_ephemeral(name: str) -> bool:
    """A database a release drops: a live demo or a half-built demo template, never a sealed template or any other name."""
    return bool(DEMO_DATABASE.fullmatch(name)) or is_template_build(name)


@contextlib.contextmanager
def _opened_directory(path: Path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        yield descriptor
    finally:
        os.close(descriptor)


def _entry_exists(directory: int, name: str) -> bool:
    try:
        os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


def _read_registry(directory: int, name: str) -> bytes | None:
    """The bytes of the registry file, None when there is none; ``O_NONBLOCK`` keeps a planted FIFO from hanging the caller."""
    try:
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=directory)
    except FileNotFoundError:
        return None
    with os.fdopen(descriptor, 'rb') as handle:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise DemoRegistryError('the demo registry is not a regular file')
        raw = handle.read(MAX_REGISTRY_BYTES + 1)
    if len(raw) > MAX_REGISTRY_BYTES:
        raise DemoRegistryError('the demo registry is too large')
    return raw


def _target_database(target: object) -> str:
    """The database of one target whose four names carry the same 12 hex."""
    if not isinstance(target, dict) or set(target) != TARGET_KEYS:
        raise DemoRegistryError('a demo target has another shape')
    host = DEMO_HOST.fullmatch(target['host']) if isinstance(target['host'], str) else None
    if (host is None or target['enabled'] is not True or type(target['registryRevision']) is not int
            or target['registryRevision'] != 1 or target['tenantId'] != f'demo_{host.group(1)}'
            or target['database'] != f'liwan_demo_{host.group(1)}' or target['filestore'] != target['database']):
        raise DemoRegistryError('a demo target does not bind one demo')
    return target['database']


def _snapshot_databases(raw: bytes) -> list[str]:
    try:
        snapshot = json.loads(raw)
    except (ValueError, RecursionError):
        raise DemoRegistryError('the demo registry is not JSON') from None
    if (not isinstance(snapshot, dict) or set(snapshot) != SNAPSHOT_KEYS or type(snapshot['schemaVersion']) is not int
            or snapshot['schemaVersion'] != 1 or type(snapshot['snapshotRevision']) is not int
            or snapshot['snapshotRevision'] < 0 or not isinstance(snapshot['targets'], list)):
        raise DemoRegistryError('the demo registry has another shape')
    names = [_target_database(target) for target in snapshot['targets']]
    if len(set(names)) != len(names) or (names and snapshot['snapshotRevision'] == 0):
        raise DemoRegistryError('the demo registry is inconsistent')
    return sorted(names)


def published_databases(registry: Path) -> list[str]:
    """The databases the demo registry file ``registry`` binds; none while a publication is pending or before the first one."""
    try:
        with _opened_directory(registry.parent) as directory:
            if _entry_exists(directory, registry.name + PENDING_SUFFIX):
                return []
            raw = _read_registry(directory, registry.name)
    except FileNotFoundError:
        return []
    except OSError as error:
        raise DemoRegistryError(f'the demo registry cannot be read ({type(error).__name__})') from None
    return [] if raw is None else _snapshot_databases(raw)


def registry_in_use(directory_path: Path) -> bool:
    """Whether the registry of this directory may name a demo: a target, a pending publication, or content nobody can read."""
    try:
        with _opened_directory(directory_path) as directory:
            if _entry_exists(directory, REGISTRY_FILE + PENDING_SUFFIX):
                return True
            raw = _read_registry(directory, REGISTRY_FILE)
        return raw is not None and bool(_snapshot_databases(raw))
    except FileNotFoundError:
        return False
    except (OSError, DemoRegistryError):
        return True


def staging_databases(directory_path: Path) -> list[str]:
    """Strict release inventory: an absent file or pending publication cannot prove staging has no trials."""
    try:
        with _opened_directory(directory_path) as directory:
            if _entry_exists(directory, REGISTRY_FILE + PENDING_SUFFIX):
                raise DemoRegistryError('a demo registry publication is pending')
            raw = _read_registry(directory, REGISTRY_FILE)
        if raw is None:
            raise DemoRegistryError('the demo registry is missing')
        return _snapshot_databases(raw)
    except OSError as error:
        raise DemoRegistryError(f'the demo registry cannot be read ({type(error).__name__})') from None


def reset_registry(directory_path: Path) -> None:
    """Publish the empty snapshot, then clear a leftover barrier, in that order: a crash in between still refuses every demo host.

    Run while the worker, the only publisher, is stopped. The file is made under an unpredictable name with ``O_EXCL`` and
    renamed over the old one, so an entry the worker's group planted is replaced and never written through.
    """
    temporary = f'.{REGISTRY_FILE}.{secrets.token_hex(8)}'
    with _opened_directory(directory_path) as directory:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600,
                             dir_fd=directory)
        try:
            with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
                handle.write(EMPTY_SNAPSHOT)
                handle.flush()
                os.fchmod(descriptor, 0o644)  # the guard, web and ai containers read it as other users
                os.fsync(descriptor)
            os.rename(temporary, REGISTRY_FILE, src_dir_fd=directory, dst_dir_fd=directory)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temporary, dir_fd=directory)
            raise
        os.fsync(directory)
        with contextlib.suppress(FileNotFoundError):  # no publication was interrupted
            os.unlink(REGISTRY_FILE + PENDING_SUFFIX, dir_fd=directory)
        os.fsync(directory)


def remove_files(directory_path: Path) -> tuple[list[str], list[str]]:
    """Remove the entries of a filestore or classification directory that belong to an ephemeral database.

    A database name holds no dot, so the part before the first one names the owner: ``<name>`` and its half-removed
    ``<name>.deleting-<id>`` in the filestore, ``<name>.json`` and its temporary files among the classifications. Returns
    the entries removed and the ones that could not be; an entry that is a link is unlinked, never followed.
    """
    removed, kept = [], []
    try:
        with _opened_directory(directory_path) as directory:
            for entry in sorted(os.listdir(directory)):
                if not is_ephemeral(entry.split('.', 1)[0]):
                    continue
                try:
                    if stat.S_ISDIR(os.stat(entry, dir_fd=directory, follow_symlinks=False).st_mode):
                        shutil.rmtree(directory_path / entry)
                    else:
                        os.unlink(entry, dir_fd=directory)
                except OSError:
                    kept.append(entry)
                else:
                    removed.append(entry)
    except FileNotFoundError:
        pass  # no tenant was ever created here, so there is no such directory yet
    return removed, kept
