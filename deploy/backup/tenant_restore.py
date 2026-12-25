# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The production-shape restore recipe of one tenant: the scripts, the file checks and the archive rules.

One recipe, two callers. The console restore (``tools/shared_saas_lifecycle/odoo_backup.py``) runs it against the
isolated ``restore-db`` service; the same scripts are parameterised by the PostgreSQL service so a restore into the
live ``db`` service can use them unchanged. Nothing here starts a process: every function returns the text of a
script or checks a file, and the caller decides where it runs.

The database is created by the admin role and closed to ``PUBLIC``; no tenant-controlled code runs in a superuser
session. The archive is then restored while logged in as the runtime role, so every object belongs to the role Odoo
connects as and no grant to a role missing from the host is needed.
"""
from __future__ import annotations

import http.client
import inspect
import json
import os
import shlex
import socket
import subprocess
import tarfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from deploy import s3_client
from deploy.backup import bucket
from deploy.backup.artifact import (
    CONTENTS_MEMBER, DATABASE_MEMBER, MANIFEST_NAME, OBJECTS_DIRECTORY, footprints, tar_members,
)
from deploy.backup.bucket import BUCKET_REFERENCE_SEPARATOR
from deploy.backup.disk_space import STORAGE_RESERVE_BYTES, Disk, require_restore_storage, space_for
from deploy.backup.dump import build_pg_restore_table_argv
from deploy.backup.errors import BackupError, BackupHeldError, NamedRefusalError, StorageInsufficientError, require
from deploy.backup.lock import ReleaseHold, lock_directory
from deploy.backup.manifest import CAPTURE_KINDS, KIND_CANDIDATE, BackupManifest, as_utc, parse_stamp, require_tenant
from deploy.backup.recover import FetchedArtifact, PinnedArtifact, fetch_artifact, pin_artifact, require_pinned, select_pinned
from deploy.backup.tenant_storage import (
    STORAGE_CODE, TenantStorage, require_storage_record, storage_rows_from_dump,
)
from deploy.backup.verify import (
    ATTACHMENT_PAGE_SIZE,
    attachment_references,
    attachment_rows,
    check_backup_integrity,
    load_manifest_integrity,
    read_back,
    require_attachment_bytes,
)
from deploy.release.tenant_postgres import (
    ODOO_RUNTIME_ROLE,
    POSTGRES_ADMIN_ROLE,
    identifier,
    tenant_bootstrap_sql,
    tenant_create_database_sql,
    tenant_isolation_sql,
)
from deploy.release.tenant_template import classification
from deploy.restore.record import (
    audit_facts,
    capture_facts,
    failure_of,
    private_work_directory,
    remove_work_directories,
    replace_record,
    require_new_record,
    require_reason,
    reserve_record,
    write_new_file,
)
from deploy.restore.stack import (
    AI_ROLE,
    CREATE_REFUSED,
    DB_SERVICE,
    DB_SERVICES,
    SERVING_SERVICES,
    CodedRefusalError,
    RestoreStageError,
    RestoreTerminated,
    Stack,
    ignore_termination,
    remove_filestore_script,
    terminating_on_signal,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping
    from datetime import datetime

    from deploy.backup.keyring import Keyring
    from deploy.backup.store import ObjectStore
    from deploy.restore.stack import RuntimeConfig

# The word of a refusal for a tenant whose deletion has begun, as the control plane says it.
TENANT_RETIRING = 'tenant_retiring'
# The AI role's grants and schema in a tenant database: the file the operator also runs.
AI_TENANT_SCHEMA = Path(__file__).resolve().parents[1] / 'ai' / 'tenant_schema.sql'
STORAGE_TABLE = 'fs_storage'
# How long a drop waits for the server process of a killed run to end before it goes on.
ORPHAN_STOP_MILLISECONDS = 30_000


class ArchiveRefusedError(BackupError):
    """The filestore tar holds a member, a size or a count the restore will not write; the message is a stable code."""


def _host(service: str) -> str:
    """The ``-h`` argument that points a client at ``service``; only the two stack databases are targets."""
    require(service in DB_SERVICES, 'restore_service_invalid')
    return '-h ' + service


def create_database_script(database: str, service: str, *, template: bool = False) -> str:
    """Stage ``restore-create``: the admin creates the empty target, in database postgres only.

    A separate stage so that a restore drops the name only after THIS operation created it: a failed CREATE
    (the name already exists, made by someone else) must never lead to a drop of that other database.

    ``template`` is for the copy of a live tenant on a host that serves it. Odoo lists every database its role may connect
    to for its web hosts and its cron, except templates (``odoo-addons/liwan_shared_dbselect``), so the copy is one from its
    first moment: a mark set by a later statement would leave it in both lists until then. Its script also says
    ``create_refused`` when the server answered the CREATE with an error, which makes no database. An exit code cannot tell
    that from a failure of the compose client behind which the CREATE worked.
    """
    if template:
        create = shlex.quote(tenant_create_database_sql(database) + ' IS_TEMPLATE true')
        return ('set -eu\nexport PGPASSWORD="$POSTGRES_PASSWORD"\ncode=0\n'
                'said=$(psql ' + _host(service) + ' -U ' + POSTGRES_ADMIN_ROLE + ' -v ON_ERROR_STOP=1 -q -d postgres -c ' + create + ' 2>&1) || code=$?\n'
                'if [ -n "$said" ]; then printf \'%s\\n\' "$said" >&2; fi\n'
                'if [ "$code" -eq 1 ] && printf \'%s\\n\' "$said" | grep -q \'^ERROR: \'; then echo ' + CREATE_REFUSED + ' >&2; fi\n'
                'exit "$code"')
    create = shlex.quote(tenant_create_database_sql(database))
    return ('set -eu\nexport PGPASSWORD="$POSTGRES_PASSWORD"\n'
            'exec psql ' + _host(service) + ' -U ' + POSTGRES_ADMIN_ROLE + ' -v ON_ERROR_STOP=1 -q -d postgres -c ' + create)


def restore_database_script(database: str, service: str) -> str:
    """Stage ``restore-db``: the admin prepares the created target, then the runtime role restores schema ``public``.

    No tenant-controlled code runs in a superuser session. The admin only closes the database to
    PUBLIC, runs the fixed bootstrap (extension, CREATE on public) and the fixed AI schema skeleton, all catalog
    statements pinned to pg_catalog. The archive is then restored while logged in as the runtime role, which
    cannot get back to a superuser. ``-n public`` leaves out entries without a schema (extensions and their comments,
    schema entries and their ACLs) because the skeleton owns them; ``--no-owner`` gives every object to the login role.
    ``--verbose`` names each item on stderr as it is done, so a caller can tell a long restore from a stuck one.
    Nothing is atomic across the stages: the caller drops the fresh target when one fails after its creation.
    """
    host = _host(service)
    isolation = shlex.quote(tenant_isolation_sql(database, ODOO_RUNTIME_ROLE))
    bootstrap = shlex.quote(tenant_bootstrap_sql(ODOO_RUNTIME_ROLE))
    admin = 'psql ' + host + ' -U ' + POSTGRES_ADMIN_ROLE + ' -v ON_ERROR_STOP=1 -q '
    schema = AI_TENANT_SCHEMA.read_text()
    delimiter = 'LIWAN_TENANT_SCHEMA'
    require(delimiter not in schema, 'restore_script_invalid')
    return ('set -eu\nexport PGPASSWORD="$POSTGRES_PASSWORD"\n'
            + admin + '-d postgres -c ' + isolation + '\n'
            + admin + '-d "$1" -c ' + bootstrap + '\n'
            + admin + '-d postgres -v tenant_db="$1" -f - <<\'' + delimiter + "'\n" + schema.rstrip('\n') + '\n' + delimiter + '\n'
            + 'export PGPASSWORD="$ODOO_DB_PASSWORD"\n'
            + 'exec pg_restore ' + host + ' -U ' + ODOO_RUNTIME_ROLE + ' --no-owner -n public --verbose --exit-on-error --single-transaction -d "$1"')


def restore_ai_script(service: str) -> str:
    """Stage ``restore-ai``: schema liwan_ai restored while logged in as its owner.

    Without an AI password the stage only skips a cluster that has no ``liwan_ai`` role at all and an archive that holds
    no ``liwan_ai`` object beyond the empty schema; a cluster that has the role but no password to log in with, or an
    archive that carries AI data the cluster cannot restore, fails with an explicit code instead of silently losing it.
    """
    host = _host(service)
    role = shlex.quote("SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = '" + AI_ROLE + "'")
    return ('set -eu\nif [ -z "${AI_DB_PASSWORD:-}" ]; then\n'
            '  export PGPASSWORD="$POSTGRES_PASSWORD"\n'
            '  present=$(psql ' + host + ' -U ' + POSTGRES_ADMIN_ROLE + ' -v ON_ERROR_STOP=1 -q -At -d postgres -c ' + role + ')\n'
            '  if [ -n "$present" ]; then echo ai_password_missing >&2; exit 1; fi\n'
            '  listing=$(pg_restore -l -n ' + AI_ROLE + ') || { echo ai_archive_unreadable >&2; exit 1; }\n'
            '  if printf \'%s\\n\' "$listing" | grep -Ev \'^;|^[0-9]+; [0-9]+ [0-9]+ (SCHEMA|ACL|COMMENT) \' | grep -q .; then echo ai_data_without_role >&2; exit 1; fi\n'
            '  exit 0\nfi\n'
            'export PGPASSWORD="$AI_DB_PASSWORD"\n'
            'exec pg_restore ' + host + ' -U ' + AI_ROLE + ' --no-owner -n liwan_ai --verbose --exit-on-error --single-transaction -d "$1"')


def drop_target_script(database: str, service: str) -> str:
    """Stage ``restore-drop``: removes the fresh target after a failed restore; the admin runs it in database postgres only."""
    drop = shlex.quote('DROP DATABASE IF EXISTS ' + identifier(database) + ' WITH (FORCE)')
    return ('set -eu\nexport PGPASSWORD="$POSTGRES_PASSWORD"\n'
            'exec psql ' + _host(service) + ' -U ' + POSTGRES_ADMIN_ROLE + ' -v ON_ERROR_STOP=1 -q -d postgres -c ' + drop)


def drop_template_script(database: str, service: str) -> str:
    """Stage ``restore-drop`` of a copy created with ``template``; the admin runs it in database postgres only.

    PostgreSQL refuses to drop a template, and a copy that is no template but still open to ``odoo`` is in Odoo's lists. So
    the copy is closed first, then it stops being a template, then it is dropped. psql reads the statements from a file, so
    each is its own transaction (DROP DATABASE runs in no other), and each does nothing when its work is already done or the
    database is gone: a run killed anywhere is finished by the next one. An interrupted drop leaves a database that
    PostgreSQL marks invalid (``datconnlimit`` -2) and lets nobody alter any more, only drop.

    A server process goes on with its CREATE DATABASE after the client that asked for it was killed, and the copy would
    appear once this drop is over. So such a process is ended first, and an interrupted DROP with it.

    A database that is open and no template is in no state a copy is ever in, but in the state of every live tenant: it is
    refused as ``database_not_a_copy`` before anything changes.
    """
    name, literal = identifier(database), f"'{database}'"
    present = f'FROM pg_database WHERE datname = {literal}'
    statements = (
        (f'SELECT pg_terminate_backend(pid, {ORPHAN_STOP_MILLISECONDS}) FROM pg_stat_activity WHERE pid <> pg_backend_pid() '
         f"AND state = 'active' AND query ~ '^(CREATE|DROP) DATABASE ' AND position('{name}' IN query) > 0;"),
        (f'DO $$ BEGIN IF EXISTS (SELECT 1 {present} AND datallowconn AND NOT datistemplate) '
         "THEN RAISE EXCEPTION 'database_not_a_copy'; END IF; END $$;"),
        f"SELECT 'REVOKE CONNECT ON DATABASE {name} FROM PUBLIC' {present} \\gexec",
        f"SELECT 'REVOKE CONNECT ON DATABASE {name} FROM {identifier(ODOO_RUNTIME_ROLE)}' {present} \\gexec",
        (f"SELECT 'REVOKE CONNECT ON DATABASE {name} FROM {identifier(AI_ROLE)}' {present} "
         f"AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{AI_ROLE}') \\gexec"),
        f"SELECT 'ALTER DATABASE {name} ALLOW_CONNECTIONS false' {present} AND datconnlimit <> -2 \\gexec",
        f"SELECT 'ALTER DATABASE {name} IS_TEMPLATE false' {present} AND datconnlimit <> -2 \\gexec",
        f'DROP DATABASE IF EXISTS {name} WITH (FORCE);',
    )
    delimiter = 'LIWAN_DROP_COPY'
    return ('set -eu\nexport PGPASSWORD="$POSTGRES_PASSWORD"\n'
            'exec psql ' + _host(service) + ' -U ' + POSTGRES_ADMIN_ROLE + ' -v ON_ERROR_STOP=1 -q -d postgres -f - <<\'' + delimiter + "'\n"
            + '\n'.join(statements) + '\n' + delimiter + '\n')


def safe_members(archive, count, size):
    """The members of a filestore tar, each a plain file under a relative name; exactly ``count`` files of ``size`` bytes.

    The two figures come from the authenticated manifest: the first member or byte beyond them is ``archive_limit``, and
    a tar that ends short of them is ``archive_invalid``. The text of this function and of ``tar_members`` is also run
    INSIDE the ``odoo`` container (see :func:`unpack_filestore_script`), so they use nothing but the standard library and
    the names that script defines.
    """
    files, directories, total = set(), set(), 0
    for member in tar_members(archive):
        name = member.name
        path = PurePosixPath(name)
        if (not name or len(name) > 1024 or '\\' in name or '..' in path.parts or str(path) != name
                or path.is_absolute() or not member.isfile() or member.issparse() or member.size < 0):
            raise ArchiveRefusedError('archive_invalid')
        parents = {str(parent) for parent in path.parents if str(parent) != '.'}
        if name in files or name in directories or parents & files:
            raise ArchiveRefusedError('archive_invalid')
        files.add(name)
        directories |= parents
        total += member.size
        if len(files) > count or total > size:
            raise ArchiveRefusedError('archive_limit')
        yield member
    if len(files) != count or total != size:
        raise ArchiveRefusedError('archive_invalid')


def validate_archive(path, count: int, size: int) -> None:
    """Refuse the filestore tar at ``path`` unless it holds exactly ``count`` files of ``size`` bytes; nothing is extracted."""
    path = Path(path)
    require(path.is_absolute() and path.resolve() == path, 'runtime_path_invalid')
    try:
        with tarfile.open(path, 'r:') as archive:
            for _member in safe_members(archive, count, size):
                pass
    except (tarfile.TarError, OSError):
        raise ArchiveRefusedError('archive_invalid') from None


def pack_objects(objects, keys, archive) -> None:
    """The restored objects as the plain tar the restore container unpacks into the target filestore."""
    with tarfile.open(archive, 'x:') as bundle:
        for key in sorted(keys):
            bundle.add(Path(objects).joinpath(*key.split('/')), arcname=key, recursive=False)
            bundle.members.clear()  # the headers of written members, kept by tarfile for a reader


def unpack_filestore_script(database: str, count: int, size: int) -> str:
    """The script the ``odoo`` container runs to write the tar on its stdin as ``<filestore root>/<database>``.

    Every member is validated again INSIDE the destination before it is written, against the same ``count`` and ``size``;
    the tar is read as a stream, so the container needs no second copy of it. The script refuses a target that already
    exists, so an existing filestore is never merged into or overwritten, refuses a disk that cannot hold the files, and
    removes the target it created when a member is refused or a write fails.
    """
    prefix = ('import shutil,sys,tarfile\nfrom pathlib import Path,PurePosixPath\n'
              'class ArchiveRefusedError(Exception): pass\n'
              + inspect.getsource(tar_members) + inspect.getsource(safe_members))
    needed = space_for(size, count) + STORAGE_RESERVE_BYTES
    return f'database={database!r};count={count};size={size};needed={needed}\n' + prefix + '''
root=Path('/var/lib/odoo/filestore') / database
if root.exists() or root.is_symlink() or root.parent.is_symlink(): raise Exception('target_exists')
if shutil.disk_usage(root.parent.parent).free<needed: raise Exception('storage_insufficient')
with tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as archive:
 root.mkdir(parents=True)
 try:
  for member in safe_members(archive,count,size):
   dest=root/member.name
   if dest.resolve()!=dest: raise Exception('path_invalid')
   dest.parent.mkdir(parents=True,exist_ok=True)
   with dest.open('xb') as output, archive.extractfile(member) as content: shutil.copyfileobj(content,output)
 except BaseException:
  shutil.rmtree(root);raise
'''


# The ``odoo`` container's answer about the Docker disk: the figures of ``disk_space.Disk``. The database and the filestore are
# two volumes of one Docker data directory, so one answer stands for both.
DOCKER_DISK_SCRIPT = """import json,os,shutil
usage=shutil.disk_usage('/var/lib/odoo')
print(json.dumps([os.stat('/var/lib/odoo').st_dev,usage.total,usage.free]))
"""


def check_files_script(database: str) -> str:
    """The script the ``odoo`` container runs to check every attachment file of ``database`` against its row.

    Every referenced file gets SHA1, size and containment checks. Rows carry an ID, name, checksum and size.
    They arrive on stdin as JSON because one argv string is capped at 128 KiB. A row that
    names a path of another shape, such as a bucket object (``<storage code>://<key>``), is a refusal, never a skip.
    A dot on stderr for every 64 MiB or 1000 files read tells the caller the check still moves.
    """
    return 'database=' + repr(database) + '''
import hashlib,json,re,sys
from pathlib import Path
root=Path('/var/lib/odoo/filestore/') / database
attachments=json.load(sys.stdin);files=read=0
for _,name,checksum,size in attachments:
 if name is None: continue
 if not re.fullmatch(r'[a-f0-9]{2}/[a-f0-9]{40}',name): raise Exception('attachment_path')
 p=root / name
 if p.is_symlink() or p.parent.is_symlink() or p.resolve()!=p or not p.is_file(): raise Exception('attachment_missing')
 value=hashlib.sha1();total=0
 with p.open('rb') as f:
  while chunk:=f.read(1048576):
   value.update(chunk);total+=len(chunk);read+=len(chunk)
   if read>=67108864: print('.',end='',file=sys.stderr,flush=True);read=0
 files+=1
 if files%1000==0: print('.',end='',file=sys.stderr,flush=True)
 if total!=size or value.hexdigest()!=checksum: raise Exception('attachment_bytes')
'''


# ---------------------------------------------------------------------------------------------------------------------
# The steps ``restore-original`` below and the restore beside a live database (``deploy/restore/prepare.py``) share.
# ---------------------------------------------------------------------------------------------------------------------


def bound_database(tenant: str, binding: Mapping[str, object]) -> str:
    """The one database a restore of ``tenant`` may work for: the one the registry binds, valid as a PostgreSQL identifier."""
    if binding['retired']:
        raise CodedRefusalError(TENANT_RETIRING, f'tenant {tenant} is retired: its workspace is being or has been deleted, nothing is restored')
    database = binding['database']
    require(isinstance(database, str) and database == binding['filestore'], 'the registry binding is malformed')
    try:
        identifier(database)
    except ValueError:
        message = 'the registered database is not a name this restore can create'
        raise BackupError(message) from None
    return database


def restore_pin(
    store: ObjectStore, keyring: Keyring, *, tenant: str, database: str,
    artifact_ref: PinnedArtifact | None, captured_at: str | None,
) -> PinnedArtifact:
    """The one artifact to restore: the reference given, the retention artifact of a stamp, or the newest one."""
    if artifact_ref is not None:
        artifact_ref.require_binding(tenant, database)
        return artifact_ref
    if captured_at is not None:  # keep the exact-stamp guard for the manual operator command
        moment = parse_stamp(captured_at)
        refs = [ref for group in footprints(store, tenant, kinds=CAPTURE_KINDS).values()
                for ref in group if ref.captured_at == moment]
        require(bool(refs), f'tenant {tenant!r} has no complete artifact captured at {captured_at}')
        require(all(ref.kind != KIND_CANDIDATE for ref in refs), 'a candidate artifact is an operator copy; use a retention artifact reference')
        require(len(refs) == 1, 'more than one artifact at the requested time; use --artifact-ref')
        return pin_artifact(store, keyring, refs[0], database)
    return select_pinned(store, keyring, source=tenant, scope=database)


def require_disk_room(stack: Stack, manifest: BackupManifest, *, fetched: bool, kept: bool = False) -> None:
    """Both disks hold the restore at its largest; asked before the fetch, and again before anything is created.

    ``kept`` is for a copy that stays beside the live databases (``disk_space.require_restore_storage``).
    """
    answer = stack.odoo_script('storage', DOCKER_DISK_SCRIPT)
    try:
        docker = Disk.from_figures(json.loads(answer))
    except ValueError:
        raise RestoreStageError('storage', 'unreadable_answer_ValueError') from None
    require_restore_storage(Disk.of(stack.runtime.state_dir), docker, manifest, fetched=fetched, kept=kept)


def fetch_and_check(
    store: ObjectStore, keyring: Keyring, pin: PinnedArtifact, destination: Path, *, database: str, runner: Callable[..., object],
) -> tuple[FetchedArtifact, dict[str, object]]:
    """The artifact opened at ``destination``, checked against the registry and against its own digests."""
    try:
        fetched = fetch_artifact(store, pin.ref, destination, keyring=keyring, runner=runner,
                                 expected_manifest_sha256=pin.manifest_sha256)
    except OSError as error:
        raise BackupError(f'the artifact could not be fetched into the state directory: {error.strerror}') from error
    source_manifest = load_manifest_integrity(fetched.artifact_dir / MANIFEST_NAME)
    require(source_manifest['db_name'] == database,
            'the artifact was captured from another database than the one the registry binds')
    integrity = check_backup_integrity(source_manifest, fetched.artifact_dir / DATABASE_MEMBER, fetched.artifact_dir)
    require(not integrity['mismatches'] and not integrity['missing_objects'],
            'the artifact does not match what its manifest pinned')
    return fetched, integrity


@contextmanager
def dump_table(stack: Stack, artifact_dir: Path, work: Path, table: str, *, stage: str) -> Iterator[Path]:
    """One table of the artifact's dump as the script ``pg_restore`` prints for it, read without a database.

    It holds tenant rows, so it lives in the private work directory and is gone when the block ends.
    """
    restore_argv = build_pg_restore_table_argv(table=table, container=True)
    with (artifact_dir / DATABASE_MEMBER).open('rb') as dump:
        data = stack.db_script(stage, f'exec {shlex.join(restore_argv)}', table, stdin=dump)
    script = work / f'{table}.sql'
    write_new_file(script, data.encode('utf-8'), 0o600)
    try:
        yield script
    finally:
        script.unlink()


def dump_storage_rows(stack: Stack, artifact_dir: Path, work: Path) -> list[tuple]:
    """The storage record of the artifact's dump: no row for a workspace that keeps its files on the host."""
    with dump_table(stack, artifact_dir, work, STORAGE_TABLE, stage='inspect-storage') as script:
        return storage_rows_from_dump(script)


def bound_bucket(
    rows: list[tuple], storage: TenantStorage, external_keys: Iterable[str], *, require_runtime_keys: bool,
) -> bucket.TenantBucket:
    """The tenant's own bucket, once the dump's storage ``rows`` and every external key match the trusted binding."""
    require(len(rows) == 1 and rows[0][0] == STORAGE_CODE, 'the artifact has an unexpected storage binding')
    remote = storage.original_bucket()
    require_storage_record(rows, storage.original, require_runtime_keys=require_runtime_keys)
    target = bucket.TenantBucket(None, remote, STORAGE_CODE)
    for key in external_keys:
        target.remote_key(key)
    return target


@dataclass(frozen=True)
class ExternalObjects:
    """What the bucket holds of an artifact's external objects: the keys it lacks, and how many it does not prove.

    ``unconfirmed`` is an object the bucket holds with another size, or one this run could not read: the storage client reports
    both as one failure. The second may be a passing fault of the provider (HTTP 500, a dropped connection, a truncated
    body), because only what the client calls transient (HTTP 429, 502, 503 and 504, a timeout) ends the comparison as
    :class:`deploy.s3_client.TransientStorageError`.
    """

    missing: list[str]
    altered: int
    unconfirmed: int


def compare_external_objects(target: bucket.TenantBucket, objects: Path, digests: Mapping[str, str]) -> ExternalObjects:
    """Read every external object back from the bucket and compare it with the artifact; nothing is written."""
    missing, altered, unconfirmed = [], 0, 0
    for key, digest in digests.items():
        try:
            if target.readback_sha256(key, (objects / key).stat().st_size) != digest:
                altered += 1
        except s3_client.TransientStorageError:
            raise  # says nothing about the object: the operator runs the command again
        except s3_client.ObjectNotFound:
            missing.append(key)
        except (s3_client.StorageError, http.client.HTTPException):
            # A storage message can name the key, so only the count goes on; the transport lets a broken HTTP answer through.
            unconfirmed += 1
    return ExternalObjects(missing, altered, unconfirmed)


@dataclass(frozen=True)
class PackedFiles:
    """The tar of the artifact's local files, and what it must hold."""

    archive: Path
    count: int
    size: int


def pack_files(fetched: FetchedArtifact, work: Path, index: Mapping[str, str]) -> PackedFiles:
    objects = fetched.artifact_dir / OBJECTS_DIRECTORY
    keys = [key for key in index if not bucket.is_external_key(key)]
    count, size = fetched.manifest.contents_object_count, fetched.manifest.contents_object_bytes
    if len(keys) != count:
        # The already verified aggregate includes the remote objects. Only pack and budget the local subset.
        count = len(keys)
        size = sum((objects / key).stat().st_size for key in keys)
    packed = PackedFiles(work / 'filestore.tar', count, size)
    pack_objects(objects, keys, packed.archive)
    validate_archive(packed.archive, count, size)
    return packed


def unpack_files(stack: Stack, database: str, packed: PackedFiles) -> None:
    """Write the packed files as the filestore of ``database``; ``target_exists`` means it was there and is untouched."""
    with packed.archive.open('rb') as source:
        stack.odoo_script('unpack', unpack_filestore_script(database, packed.count, packed.size), stdin=source)


def check_restored_attachments(
    stack: Stack, database: str, query: Callable[[str], str], fetched: FetchedArtifact, index: dict[str, str],
    target: bucket.TenantBucket | None,
) -> tuple[int, list[str], int]:
    """Check the pinned inventory and the local runtime bytes in bounded batches.

    Answers the objects the rows name, the first one that names a bucket the run has no binding for, and the external ones.
    """
    rows = attachment_rows(query, fetched.manifest.attachment_count)
    missing = []

    def local_rows():
        for name, reference in rows:
            if BUCKET_REFERENCE_SEPARATOR in name:
                if not missing:
                    missing.append(name)  # One unexpected reference suffices to fail the restore.
            else:
                yield name, reference

    if target is not None:
        references = attachment_references(index, rows, target.reference_key)
        require_attachment_bytes(fetched.artifact_dir, references)
        external = sum(bucket.is_external_key(key) for key in references)
    else:
        references = attachment_references(index, local_rows(), bucket.filestore_reference_key)
        external = len(missing)

    local = ((key, ref.sha1, ref.size) for key, ref in references.items() if not bucket.is_external_key(key))
    numbered = ((number, *row) for number, row in enumerate(local, 1))
    while batch := list(islice(numbered, ATTACHMENT_PAGE_SIZE)):
        stack.odoo_script('check-files', check_files_script(database), input=json.dumps(batch, separators=(',', ':')))
    return len(references) + len(missing), missing, external


@contextmanager
def readable_answers() -> Iterator[None]:
    """An answer that is not what the query promised (a count that is no number, rows that are no JSON) fails the read-back."""
    try:
        yield
    except (ValueError, TypeError, KeyError, IndexError) as error:
        raise RestoreStageError('verify', f'unreadable_answer_{type(error).__name__}') from error


# ---------------------------------------------------------------------------------------------------------------------
# Restore under the original name (``python3 -B -m deploy.backup restore-original``).
#
# One tenant's newest retention artifact is restored under the database name and filestore its published registry
# binding names, on a host whose database and filestore are gone. Everything it creates this run is removed again when a
# stage or the read-back fails, and nothing that existed before the run is ever dropped or overwritten. The attachment
# bucket is either empty and filled from the artifact, or, for a workspace that moves to another host, kept: only read.
# ---------------------------------------------------------------------------------------------------------------------

EFFECT_CONTAINER_MARK = '-effect-'
WORK_DIRECTORY_PREFIX = '.restore-original-'
# What a record says was done with the attachment bucket: it had to be empty, or it was kept and only read.
BUCKET_MODE_EMPTY = 'empty'
BUCKET_MODE_KEEP = 'keep'


class KeptBucketUnprovenError(NamedRefusalError):
    """The bucket to keep does not hold every external object of the artifact, byte for byte.

    The message carries counts only: an attachment key is tenant data. See :class:`ExternalObjects` for the three.
    """

    CODE = 'kept_bucket_unproven'

    def __init__(self, missing: int, altered: int, unconfirmed: int) -> None:
        super().__init__(f'the bucket to keep does not prove the external objects of the artifact: {missing} missing, '
                         f'{altered} altered, {unconfirmed} of another size or unreadable')


@dataclass(frozen=True)
class RestoreRequest:
    """What the operator asked for: one tenant, the binding the registry publishes for it, and where the record goes."""

    tenant: str
    binding: Mapping[str, object]
    runtime: RuntimeConfig
    record_path: Path
    reason: str
    captured_at: str | None = None
    attachment_storage: TenantStorage | None = field(default=None, repr=False)
    artifact_ref: PinnedArtifact | None = None
    keep_bucket: bool = False  # the workspace moves to another host: its bucket is proven and never written

    def __post_init__(self) -> None:
        require_tenant(self.tenant)
        require(not self.keep_bucket or (self.attachment_storage is not None and self.attachment_storage.original is not None),
                '--keep-bucket needs a configured original attachment bucket for this tenant')
        # The newest artifact may predate the lock of the old copy: its later rows would be lost without a sign.
        require(not self.keep_bucket or self.artifact_ref is not None,
                '--keep-bucket needs --artifact-ref: the pin of the capture taken after the old copy was locked')
        require(self.captured_at is None or self.artifact_ref is None,
                '--captured-at and --artifact-ref are mutually exclusive')
        require_reason(self.reason)
        require_new_record(self.record_path)

    @property
    def database(self) -> str:
        return bound_database(self.tenant, self.binding)


def classification_bytes(database: str) -> bytes:
    """The classification file every tenant of the shared stack carries, byte for byte as provisioning writes it."""
    return json.dumps(classification(database)).encode()


@dataclass
class _Created:
    """What this run has made so far: the only things a rollback may remove."""

    database: bool = False
    database_unconfirmed: bool = False  # the create stage ended without an answer: left alone, never dropped on a guess
    files: bool = False
    classification: bool = False
    problems: list[str] = field(default_factory=list)


def restore_original(
    request: RestoreRequest,
    *,
    store: ObjectStore,
    keyring: Keyring,
    read_binding: Callable[[], Mapping[str, object]],
    runner: Callable[..., object] = subprocess.run,
    now: datetime | None = None,
    clock: Callable[[], float] = time.monotonic,
    environ: Mapping[str, str] | None = None,
    hostname: str | None = None,
) -> dict[str, object]:
    """Restore the tenant's newest retention artifact under its registered database name, or refuse.

    ``read_binding`` reads the tenant's published binding again, just before the database is created.
    Raises :class:`BackupError` for a refusal (nothing was created, written or removed) and
    :class:`BackupHeldError` when a release or a capture holds the database. Otherwise returns the audit record, whose
    ``restore_verified`` is false when a stage or the read-back failed and the run removed what it had created.
    """
    database = request.database
    require(request.attachment_storage is None or request.attachment_storage.database == database,
            'original attachment storage disagrees with the registry')
    pin = restore_pin(store, keyring, tenant=request.tenant, database=database, artifact_ref=request.artifact_ref,
                      captured_at=request.captured_at)
    manifest = require_pinned(store, keyring, pin)
    hold = ReleaseHold(lock_directory())
    if hold.acquire([database], wait_seconds=0):
        raise BackupHeldError(database)
    try:
        with terminating_on_signal():
            return _OriginalRestore(request, database, Stack(request.runtime, runner, container_mark=EFFECT_CONTAINER_MARK), store, keyring,
                                    read_binding, runner, as_utc(now),
                                    clock, os.environ if environ is None else environ,
                                    hostname or socket.gethostname()).run(pin, manifest)
    finally:
        hold.release()


class _OriginalRestore:
    """One run, after the tenant, its binding and the artifact were accepted and the database is held."""

    def __init__(self, request, database, stack, store, keyring, read_binding, runner, started_at, clock, environ, hostname) -> None:
        self.request, self.database, self.stack = request, database, stack
        self.store, self.keyring, self.read_binding, self.runner = store, keyring, read_binding, runner
        self.started_at, self.clock, self.environ, self.hostname = started_at, clock, environ, hostname
        self.created = _Created()
        self.began = clock()
        self.bucket_references = 0
        self.bucket_objects_verified = 0
        self.bucket_binding_verified = False
        self.bucket_writes_attempted = False
        self.classification_path = request.runtime.state_dir / 'classifications' / f'{database}.json'

    # -- refusals: nothing is created, written or removed before they have all passed ---------------------------------

    def require_not_served(self) -> None:
        """Nothing that can run may be around: a registry that disables the tenant does not stop the shared Odoo's cron."""
        live = self.stack.containers_that_can_run()
        require(not [name for name, _service in live if EFFECT_CONTAINER_MARK in name],
                'an effect container of the project is not stopped')
        require(not [name for name, service in live if service in SERVING_SERVICES],
                'a container of the odoo or proxy service is not stopped (running, restarting, paused or created): '
                'stop it first, whatever the registry says about the tenant')

    def require_still_not_served(self) -> None:
        """The same check again, once the database can be reached: a started Odoo would act on a half-restored database."""
        if self.stack.serving_containers():
            raise RestoreStageError('container-check', 'odoo_appeared')

    def recheck_before_create(self, manifest: BackupManifest) -> None:
        """Every check of the start again, now that the artifact is fetched: the hours since may have changed the host.

        The hold excludes releases and captures only; a provisioning effect for the same name, a started Odoo or a deletion
        of the tenant is not kept out by it. The registry is asked last, right before the create. A refusal here creates
        nothing, and the run ends through the rollback with exit 3.
        """
        try:
            self.require_not_served()
            self.require_empty()
            self.require_room(manifest, fetched=True)
            self.require_still_bound()
        except RestoreStageError:
            raise
        except BackupError as error:
            raise RestoreStageError('pre-create-check', str(error)) from error

    def require_still_bound(self) -> None:
        """The registry still binds the tenant to this database: it may have been retired, unbound or rebound since the start."""
        require(bound_database(self.request.tenant, self.read_binding()) == self.database,
                f'the registry no longer binds tenant {self.request.tenant} to database {self.database}')

    def require_room(self, manifest: BackupManifest, *, fetched: bool) -> None:
        try:
            require_disk_room(self.stack, manifest, fetched=fetched)
        except StorageInsufficientError as refusal:
            raise RestoreStageError('storage', refusal.CODE) from None

    def require_empty(self) -> None:
        require(not self.stack.database_exists(self.database), f'database {self.database} already exists')
        require(not self.stack.filestore_exists(self.database), f'the filestore of {self.database} already exists')

    def require_classification_free(self) -> None:
        path = self.classification_path
        if not os.path.lexists(path):
            return
        try:
            same = path.is_file() and not path.is_symlink() and path.read_bytes() == classification_bytes(self.database)
        except OSError as error:
            raise BackupError(f'{path} cannot be read: {error.strerror}') from error
        require(same, f'{path} exists and is not the classification of {self.database}')

    # -- the run ---------------------------------------------------------------------------------------------------------

    def run(self, pin: PinnedArtifact, manifest: BackupManifest) -> dict[str, object]:
        self.require_not_served()
        self.require_empty()
        self.require_classification_free()
        state_dir, prefix = self.request.runtime.state_dir, f'{WORK_DIRECTORY_PREFIX}{self.database}-'
        remove_work_directories(state_dir, prefix)
        self.require_room(manifest, fetched=False)
        with private_work_directory(state_dir, prefix) as work_path:
            fetched, integrity = fetch_and_check(self.store, self.keyring, pin, work_path / 'artifact', database=self.database,
                                                 runner=self.runner)
            index = bucket.parse_index((fetched.artifact_dir / CONTENTS_MEMBER).read_bytes())
            target = self.prepare_bucket(fetched.artifact_dir, work_path, index)
            reserve_record(self.request.record_path, self._record('started', None, False, fetched, None))
            return self.mutate(fetched, integrity, work_path, index, target)

    def prepare_bucket(self, artifact_dir: Path, work: Path, index: dict[str, str]) -> bucket.TenantBucket | None:
        """The tenant's own bucket once the dump's record matches the trusted binding, or None without external objects.

        The bucket must be empty, or with ``keep_bucket`` hold every external object of the artifact already.
        """
        external = {key: digest for key, digest in index.items() if bucket.is_external_key(key)}
        storage = self.request.attachment_storage
        rows = dump_storage_rows(self.stack, artifact_dir, work)
        if not rows:
            require(not external and storage is None, 'the artifact lacks the expected original storage binding')
            return None
        require(storage is not None, 'the artifact has no trusted original attachment bucket binding')
        target = bound_bucket(rows, storage, external, require_runtime_keys=True)
        if not self.request.keep_bucket:
            target.remote.require_empty()
        self.bucket_binding_verified = True
        if not external:
            return None
        if self.request.keep_bucket:
            self.prove_kept_objects(target, artifact_dir / OBJECTS_DIRECTORY, external)
        return target

    def prove_kept_objects(self, target: bucket.TenantBucket, objects: Path, digests: dict[str, str]) -> None:
        found = compare_external_objects(target, objects, digests)
        if found.missing or found.altered or found.unconfirmed:
            raise KeptBucketUnprovenError(len(found.missing), found.altered, found.unconfirmed)
        self.bucket_objects_verified = len(digests)

    def mutate(self, fetched, integrity, work: Path, index: dict[str, str], target: bucket.TenantBucket | None) -> dict[str, object]:
        verified, failure, checks = False, None, None
        try:
            checks = self.restore_and_verify(fetched, integrity, work, index, target)
            verified = bool(checks['verified'])
            if verified:
                self.require_still_not_served()
                self.write_classification()
        except (BackupError, OSError) as error:
            verified, failure = False, failure_of(error)
        except RestoreTerminated as stop:
            verified, failure = False, {'stage': 'terminated', 'reason': stop.signal_name}
        except BaseException:
            ignore_termination()
            self.rollback()
            raise
        # The outcome is decided: nothing may cut the rollback and the record short from here on.
        ignore_termination()
        if not verified:
            self.rollback()
        return self.finish(fetched, verified, failure, checks)

    def restore_and_verify(
        self, fetched, integrity, work: Path, index: dict[str, str], target: bucket.TenantBucket | None,
    ) -> dict[str, object]:
        artifact_dir, database, stack = fetched.artifact_dir, self.database, self.stack
        self.recheck_before_create(fetched.manifest)
        try:
            stack.db_script('create', create_database_script(database, DB_SERVICE), database)
        except RestoreStageError as error:
            # A create that timed out may have run its CREATE; nothing proves the database is this run's (the hold does not
            # exclude a provisioning effect), so it is reported and left to the operator. `command_unavailable` means docker
            # never started: no CREATE ran and nothing is to be said about the database.
            self.created.database_unconfirmed = error.reason == 'timeout'
            raise
        except RestoreTerminated:
            self.created.database_unconfirmed = True  # the signal may have come after the CREATE and before compose answered
            raise
        self.created.database = True
        with (artifact_dir / DATABASE_MEMBER).open('rb') as dump:
            stack.db_script('restore-db', restore_database_script(database, DB_SERVICE), database, stdin=dump)
        with (artifact_dir / DATABASE_MEMBER).open('rb') as dump:
            stack.db_script('restore-ai', restore_ai_script(DB_SERVICE), database, stdin=dump)
        packed = pack_files(fetched, work, index)
        self.created.files = True
        try:
            unpack_files(stack, database, packed)
        except RestoreStageError as error:
            # The script refuses a target that exists before it writes anything: that filestore is not this run's.
            self.created.files = error.reason != 'target_exists'
            raise
        with readable_answers():
            checks = read_back(self.query, lambda: self.check_attachments(fetched, index, target), integrity)
            if checks['verified'] and target is not None and not self.request.keep_bucket:
                self.require_still_not_served()
                target.remote.require_empty()
                self.bucket_writes_attempted = True
                contents_sha256 = load_manifest_integrity(artifact_dir / MANIFEST_NAME)['contents_sha256']
                self.bucket_objects_verified = bucket.populate(artifact_dir, target, str(contents_sha256),
                                                               external_only=True)
            return checks

    def query(self, sql: str) -> str:
        return self.stack.psql('verify-query', ODOO_RUNTIME_ROLE, self.database, sql)

    def check_attachments(
        self, fetched: FetchedArtifact, index: dict[str, str], target: bucket.TenantBucket | None,
    ) -> tuple[int, list[str]]:
        referenced, missing, self.bucket_references = check_restored_attachments(
            self.stack, self.database, self.query, fetched, index, target)
        return referenced, missing

    def write_classification(self) -> None:
        """The last write of the restore: the file that lets Odoo start the tenant."""
        path = self.classification_path
        if os.path.lexists(path):
            return  # byte-equal to the classification, checked before the run; not this run's to remove
        if not path.parent.exists():
            path.parent.mkdir(mode=0o755)
            path.parent.chmod(0o755)
        write_new_file(path, classification_bytes(self.database), 0o644)
        self.created.classification = True

    def rollback(self) -> None:
        """Remove exactly what this run created; a step that cannot be undone is named in the record."""
        if self.bucket_writes_attempted:
            self.created.problems.append('bucket_objects')
        if self.created.database_unconfirmed and not self.created.database:
            self.created.problems.append('database_unconfirmed')
        steps = ((self.created.classification, 'classification', lambda: self.classification_path.unlink(missing_ok=True)),
                 (self.created.files, 'filestore',
                  lambda: self.stack.odoo_script('remove-files', remove_filestore_script(self.database))),
                 (self.created.database, 'database',
                  lambda: self.stack.db_script('drop', drop_target_script(self.database, DB_SERVICE), self.database)))
        for created, name, undo in steps:
            if created:
                try:
                    undo()
                except (BackupError, OSError):
                    self.created.problems.append(name)

    def finish(self, fetched, verified: bool, failure, checks) -> dict[str, object]:
        """The final record, replacing the reserved one. A verified restore stays even when the record cannot be written."""
        record = self._record('restored' if verified else 'not_verified', failure, verified, fetched, checks)
        try:
            replace_record(self.request.record_path, record)
        except OSError:
            record['record_written'] = False
        return record

    def _record(self, status: str, failure, verified: bool, fetched, checks) -> dict[str, object]:
        """The audit record: who, why, what, when and what was proven. It holds no key, password or command output."""
        return {
            **audit_facts(operator=self.environ.get('SUDO_USER') or self.environ.get('LOGNAME') or 'unknown',
                          reason=self.request.reason, hostname=self.hostname, started_at=self.started_at,
                          elapsed=self.clock() - self.began),
            **capture_facts(self.started_at, fetched.manifest.captured_at),
            'status': status,
            'tenant': self.request.tenant,
            'database': self.database,
            'artifact_key': fetched.ref.artifact_key,
            'artifact_kind': fetched.ref.kind,
            'source_manifest_sha256': fetched.manifest_sha256,
            'checks': (checks or {}).get('checks', {}),
            'bucket_mode': BUCKET_MODE_KEEP if self.request.keep_bucket else BUCKET_MODE_EMPTY,
            'bucket_references': self.bucket_references,
            'bucket_objects_verified': self.bucket_objects_verified,
            'bucket_binding_verified': self.bucket_binding_verified,
            'classification_written': self.created.classification,
            'failure': failure,
            'rollback_incomplete': self.created.problems,
            'restore_verified': verified,
            'record_written': True,
        }
