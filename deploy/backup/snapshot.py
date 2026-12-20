# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The plaintext snapshot one capture copies, and the manifest frozen inside the artifact.

The snapshot is ``database.dump`` from ``pg_dump -Fc`` beside the bucket half: every object
the dump references under its own key, and ``objects.index`` pinning each one by SHA-256.
Its manifest pins the bytes the copy holds — the dump digest, the index digest, the object
count and the object bytes — so a restore can tell a dump or an object that changed after
the copy.

The source keeps running while it is copied, so the two halves are tied together by the
dump and nothing else. The dump is one serializable snapshot; the attachment rows are read
back out of that same dump, never from the live database; and exactly the objects those
rows name are fetched and compared with the size and SHA-1 the rows hold. A referenced
object disappears only when its row was deleted after the snapshot and the store's garbage
collection then ran, so a shortfall discards the attempt and starts again from a new dump,
which no longer references it. A shortfall that survives :data:`CAPTURE_ATTEMPTS` attempts
is a lost attachment, and the capture is refused with no manifest.

The database is read through a :class:`DatabaseTransport` and the bucket through an
injected :class:`deploy.backup.bucket.BucketSource`, so the rule about what a complete copy
is never depends on a live endpoint. ``bucket=None`` is the database-only source of the
control plane: its contents half is the empty index, written the same way, so one format
describes both.
"""
from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from deploy.backup import tenant_storage
from deploy.backup.artifact import DATABASE_MEMBER, MANIFEST_NAME, sha256_file
from deploy.backup.bucket import (
    BucketManifest,
    BucketSource,
    ObjectReference,
    ReferencedObjectsError,
    copy_out,
    is_external_key,
)
from deploy.backup.dump import (
    build_pg_dump_argv,
    build_pg_restore_table_argv,
    copy_rows,
    pg_restore_beside,
    run_checked,
    validate_db_name,
)
from deploy.backup.errors import BackupError, require
from deploy.backup.lock import database_lock
from deploy.backup.manifest import CONSISTENCY_SNAPSHOT

if TYPE_CHECKING:
    from collections.abc import Callable

    from deploy.s3_client import Credentials

# The snapshot has no recovery claim of its own: only a restore proves a copy restores.
RECOVERY_READY = False
# One dump and its referenced objects per attempt; a new dump after a shortfall.
CAPTURE_ATTEMPTS = 3
ATTACHMENT_TABLE = 'ir_attachment'
ATTACHMENT_COLUMNS = ('store_fname', 'checksum', 'file_size')
MODULE_TABLE = 'ir_module_module'
MODULE_COLUMNS = ('state',)
# A module in one of these states is half-way through an install, upgrade or removal: the
# schema and the module table of such a dump disagree, and a restore of it does not start.
MODULE_TRANSITION_STATES = frozenset({'to install', 'to upgrade', 'to remove'})


class DatabaseTransport(Protocol):
    """How a capture reaches the database: one dump, and one table read back out of it."""

    def dump(self, db_name: str, target: Path) -> None:
        """Write the ``pg_dump -Fc --serializable-deferrable`` archive of ``db_name`` to ``target``."""

    def table_data(self, dump: Path, table: str, target: Path) -> None:
        """Write the ``pg_restore --data-only`` script of one table of ``dump`` to ``target``."""


@dataclass(frozen=True)
class HostPostgres:
    """The transport of a host that runs the PostgreSQL clients itself.

    ``pg_restore`` is the one beside the configured ``pg_dump``, so the archive is read by
    the version that wrote it and there is no second path to configure.
    """

    pg_dump: Path
    runner: Callable[..., object]
    pg_host: str | None = None
    pg_port: str | None = None
    pg_user: str | None = None

    def dump(self, db_name: str, target: Path) -> None:
        argv = build_pg_dump_argv(
            pg_dump=str(self.pg_dump),
            db_name=db_name,
            output_file=str(target),
            pg_host=self.pg_host,
            pg_port=self.pg_port,
            pg_user=self.pg_user,
        )
        run_checked(self.runner, argv, 'pg_dump')

    def table_data(self, dump: Path, table: str, target: Path) -> None:
        argv = build_pg_restore_table_argv(
            pg_restore=str(pg_restore_beside(self.pg_dump)),
            table=table,
            dump_file=str(dump),
            output_file=str(target),
        )
        run_checked(self.runner, argv, 'pg_restore')


@dataclass(frozen=True)
class CaptureSource:
    """The database and bucket one capture copies.

    ``bucket=None`` is the database-only source of the control plane, which has no bucket;
    no other source may be database-only. The database is reached either through the host's
    own ``pg_dump`` (with the optional connection flags) or through an injected
    ``transport``, never both.
    """

    db_name: str
    bucket: BucketSource | None
    pg_dump: Path | None = None
    pg_host: str | None = None
    pg_port: str | None = None
    pg_user: str | None = None
    transport: DatabaseTransport | None = None
    attachment_storage: Credentials | None = field(default=None, repr=False)


def validate_filestore(path_str: str | Path, db_name: str) -> Path:
    """``<data_dir>/filestore/<db_name>`` as a real directory, or a refusal.

    The CLI's local bucket source names a directory the operator owns; it must be the
    tenant's own directory before it is read as a bucket. Nothing under it is walked: Odoo
    may be writing there, and every object is later opened by key without following a link.
    """
    require(not Path(path_str).is_symlink(), 'filestore path must not be a symlink')
    require(bool(str(path_str)), 'filestore is required')
    path = Path(path_str)
    require(path.is_absolute(), 'filestore must be an absolute path')
    filestore = path.resolve()
    require(filestore.is_dir(), 'filestore is not an existing directory')
    require(filestore.name == db_name, 'filestore directory basename must match the database name')
    require(filestore.parent.name == 'filestore', 'filestore path must be <data_dir>/filestore/<db_name>')
    return filestore


def snapshot(
    source: CaptureSource,
    destination: Path,
    *,
    runner: Callable[..., object],
) -> dict[str, object]:
    """Copy the running source into the new ``destination`` and write the snapshot manifest.

    One backup per database at a time: the per-database lock is held around every attempt,
    so a second run for the same database is refused instead of racing the first. A
    ``pg_dump`` that wrote no file, or wrote a symlink, is a failure and writes no
    manifest; the bucket half is read only after the dump exists, so a refused dump copies
    no objects. A dump that holds a module mid-transition is refused at once. A referenced
    object that is missing or altered discards the attempt, and after
    :data:`CAPTURE_ATTEMPTS` attempts the capture is refused with no manifest.
    """
    database = validate_db_name(source.db_name)
    require(destination.is_absolute(), 'the snapshot directory must be an absolute path')
    require(not destination.exists(), 'the snapshot directory already exists; refusing to overwrite')
    transport = _transport(source, runner)
    with database_lock(database):
        contents = _copy_with_retry(source, database, transport, destination)
    payload = {
        'db_name': database,
        'database_sha256': sha256_file(destination / DATABASE_MEMBER),
        **contents.payload(),
        'consistency': CONSISTENCY_SNAPSHOT,
        'recovery_ready': RECOVERY_READY,
    }
    write_manifest(destination / MANIFEST_NAME, payload)
    return payload


def write_manifest(path: Path, payload: dict[str, object]) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def _transport(source: CaptureSource, runner: Callable[..., object]) -> DatabaseTransport:
    require((source.pg_dump is None) != (source.transport is None),
            'a capture source names exactly one of pg_dump and a database transport')
    if source.transport is not None:
        return source.transport
    return HostPostgres(source.pg_dump, runner, source.pg_host, source.pg_port, source.pg_user)


def _copy_with_retry(
    source: CaptureSource,
    database: str,
    transport: DatabaseTransport,
    destination: Path,
) -> BucketManifest:
    """One dump with every object it references, from as many fresh dumps as it takes."""
    shortfall: ReferencedObjectsError | None = None
    for _attempt in range(CAPTURE_ATTEMPTS):
        destination.mkdir(mode=0o700, parents=False)
        try:
            return _copy_once(source, database, transport, destination)
        except ReferencedObjectsError as error:
            # The dump and its objects go together: the next attempt reads a new snapshot.
            shutil.rmtree(destination)
            shortfall = error
    raise BackupError(f'the capture was refused after {CAPTURE_ATTEMPTS} attempts: {shortfall}')


def _copy_once(
    source: CaptureSource,
    database: str,
    transport: DatabaseTransport,
    destination: Path,
) -> BucketManifest:
    dump_path = destination / DATABASE_MEMBER
    transport.dump(database, dump_path)
    require(dump_path.is_file() and not dump_path.is_symlink(),
            'pg_dump failed; no success manifest written')
    if source.bucket is None:
        return copy_out(None, {}, destination)
    # The table scripts hold tenant rows in plaintext: they live beside the staging, in
    # the caller's private directory, and are gone before the objects are fetched.
    with tempfile.TemporaryDirectory(prefix='references-', dir=destination.parent) as scratch:
        modules = Path(scratch) / f'{MODULE_TABLE}.sql'
        transport.table_data(dump_path, MODULE_TABLE, modules)
        _require_settled_modules(modules)
        attachments = Path(scratch) / f'{ATTACHMENT_TABLE}.sql'
        transport.table_data(dump_path, ATTACHMENT_TABLE, attachments)
        references = _read_references(attachments, source.bucket)
        storage = Path(scratch) / 'fs_storage.sql'
        transport.table_data(dump_path, 'fs_storage', storage)
        storage_rows = tenant_storage.storage_rows_from_dump(storage)
        expected = source.attachment_storage
        if storage_rows or expected is not None or any(is_external_key(key) for key in references):
            require(expected is not None, 'attachment storage binding is unavailable')
            tenant_storage.require_storage_record(storage_rows, expected)
    return copy_out(source.bucket, references, destination)


def _require_settled_modules(script: Path) -> None:
    """Refuse a dump taken while a module was being installed, upgraded or removed."""
    require(script.is_file() and not script.is_symlink(), 'pg_restore wrote no module listing')
    stuck = sum(1 for (state,) in copy_rows(script, MODULE_TABLE, MODULE_COLUMNS)
                if state in MODULE_TRANSITION_STATES)
    require(stuck == 0, f'the dump holds {stuck} module(s) mid-transition: capture again once the change is done')


def _read_references(script: Path, bucket: BucketSource) -> dict[str, ObjectReference]:
    """Every object the dump's attachment rows name, with the SHA-1 and size the rows hold.

    A row stored in the database itself has no ``store_fname`` and names no object. Two
    rows may share one object, since Odoo stores identical bytes once, but never with two
    different checksums.
    """
    require(script.is_file() and not script.is_symlink(), 'pg_restore wrote no attachment listing')
    references: dict[str, ObjectReference] = {}
    for store_fname, checksum, file_size in copy_rows(script, ATTACHMENT_TABLE, ATTACHMENT_COLUMNS):
        if store_fname is None:
            continue
        require(checksum is not None and file_size is not None and file_size.isascii() and file_size.isdigit(),
                'the dump holds a stored attachment without a checksum or a size')
        reference = ObjectReference(sha1=checksum, size=int(file_size))
        key = bucket.reference_key(store_fname)
        require(references.setdefault(key, reference) == reference,
                'the dump holds two attachments that name one object with different bytes')
    return references
