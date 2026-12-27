# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Restore one artifact into a NEW scratch database and prove it is usable.

The dump and the object tree are first compared with the SHA-256 digests, the object count
and the object bytes the snapshot manifest pinned, and against the artifact's own
``objects.index``, so a file that changed after the copy is a failed restore, not a
verified one. The database is then created with the provisioning recipe, closed to
``PUBLIC`` before any data is restored, restored in one transaction, and read back: every
release module installed, no module stuck mid-transition, every referenced attachment
present.

The result is written to ``restore-verification.json`` beside the artifact. The manifest
itself is never edited: the capture-time consistency claim stays ``SNAPSHOT``, and this
file records that the copy was actually restored and what was checked.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from deploy.backup import bucket
from deploy.backup.artifact import (
    CONTENTS_MEMBER,
    DATABASE_MEMBER,
    MANIFEST_NAME,
    OBJECTS_DIRECTORY,
    sha256_file,
)
from deploy.backup.dump import COPY_FIELD_CHARACTERS, validate_db_name, validate_existing_file
from deploy.backup.errors import BackupError, require
from deploy.backup.tenant_storage import STORAGE_CODE, TenantStorage, drill_shell, verify_odoo_bucket
from deploy.backup.manifest import CONSISTENCY_SNAPSHOT, is_non_negative_int, is_real_sha256, is_valid_contents_totals
from deploy.release.tenant_postgres import (
    ODOO_RUNTIME_ROLE, identifier, tenant_bootstrap_sql, tenant_create_database_sql, tenant_isolation_sql,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

VERIFICATION_NAME = 'restore-verification.json'
RESTORE_TOOLS = ('pg_restore', 'psql')
SQL_INSTALLED_NAMES = "SELECT name FROM ir_module_module WHERE name LIKE 'liwan\\_%' AND state = 'installed' ORDER BY name"
SQL_STUCK = "SELECT count(*) FROM ir_module_module WHERE state IN ('to upgrade', 'to install', 'to remove')"
SQL_ATTACHMENTS = 'SELECT DISTINCT store_fname FROM ir_attachment WHERE store_fname IS NOT NULL ORDER BY 1'
# Limit both rows and field sizes before psql captures a page. One extra character distinguishes an invalid value.
ATTACHMENT_PAGE_SIZE = 1024
SQL_ATTACHMENT_PAGE = (
    "SELECT coalesce(json_agg(json_build_array(id, left(store_fname, {name_limit}), left(checksum, 41), file_size) "
    "ORDER BY id), '[]'::json) FROM (SELECT id, store_fname, checksum, file_size FROM ir_attachment "
    "{where}ORDER BY id LIMIT {limit}) AS page"
)
# The role a restore connects as runs what the tenant planted in its own tables (functions, triggers, index expressions), so
# it may hold no power over the server, itself or through a role it can become (deploy/OPERATIONS.md, "Database roles").
SQL_POWERFUL_ROLES = (
    'SELECT count(*) FROM pg_catalog.pg_roles AS r '
    "WHERE pg_catalog.pg_has_role(current_user, r.oid, 'MEMBER') AND (r.rolsuper OR r.rolcreaterole OR r.rolreplication "
    "OR r.rolbypassrls OR r.rolname IN ('pg_execute_server_program', 'pg_read_server_files', 'pg_write_server_files'))"
)
NOT_COVERED = (
    'schema liwan_ai',
    'capture-time quiescence',
    'encryption of the artifact at rest',
    'offsite copy',
    'retention',
    'RPO',
    'RTO',
)


@dataclass(frozen=True)
class RestoreTools:
    """The PostgreSQL client binaries a restore needs, and the process seam it runs them through."""

    pg_restore: Path
    psql: Path
    runner: Callable[..., object] = subprocess.run

    @classmethod
    def from_environment(cls, *, runner: Callable[..., object] = subprocess.run) -> RestoreTools:
        """Resolve the binaries from ``PATH``; a missing one is a refusal."""
        resolved = {}
        for name in RESTORE_TOOLS:
            found = shutil.which(name)
            require(found is not None, f'{name} is not on PATH; the restore cannot run')
            resolved[name] = Path(found)
        return cls(runner=runner, **resolved)

    def as_argv(self) -> list[str]:
        """The two flags this tool set maps to on a command line."""
        return ['--pg-restore', str(self.pg_restore), '--psql', str(self.psql)]


@dataclass(frozen=True)
class PostgresConnection:
    """Where the restore connects, and the role the restored database stays open to."""

    user: str
    host: str | None = None
    port: str | None = None

    def argv(self) -> list[str]:
        arguments = []
        for flag, value in (('-h', self.host), ('-p', self.port), ('-U', self.user)):
            if value:
                arguments += [flag, str(value)]
        return arguments


def expected_modules() -> list[str]:
    """The release modules a complete restore must show installed.

    ``tools/catalog_check.py --release-modules`` is the one list the release, the upgrade and
    the restore share; reading it here is what turns "one liwan module is installed" into
    "every module this release installs is installed". An unreadable catalog is a failed
    check, never a skipped one.
    """
    catalog = Path(__file__).resolve().parents[2] / 'tools' / 'catalog_check.py'
    require(catalog.is_file(), 'the release module list is unavailable: tools/catalog_check.py is missing')
    done = subprocess.run(
        [sys.executable, '-B', str(catalog), '--release-modules'],
        capture_output=True, text=True, check=False, shell=False,
    )
    require(done.returncode == 0,
            f'the release module list could not be read: {done.stderr.strip()[-300:]}')
    modules = sorted(name.strip() for name in done.stdout.split(',') if name.strip())
    require(bool(modules), 'the release module list is empty: a restore cannot be verified against it')
    return modules


def load_manifest_integrity(manifest_path: Path) -> dict[str, object]:
    """The snapshot manifest, if it names its database and pins the bytes as this package writes them.

    A manifest without the digests and the file count is not one this package wrote: there is
    nothing to verify the copy against, so it is refused before any database is touched. A
    manifest that states any other consistency than the one a capture writes is refused for
    the same reason: it is not a claim this package makes.
    """
    try:
        payload = json.loads(manifest_path.read_text(encoding='utf-8'))
    except ValueError as error:
        raise BackupError(f'{MANIFEST_NAME} is not valid JSON: {error}') from None
    if not isinstance(payload, dict):
        raise BackupError(f'{MANIFEST_NAME} is not a JSON object')
    require(
        isinstance(payload.get('db_name'), str) and bool(payload['db_name']),
        f'{MANIFEST_NAME} does not name the database it copied',
    )
    consistency = payload.get('consistency')
    require(
        consistency == CONSISTENCY_SNAPSHOT,
        f'{MANIFEST_NAME} claims consistency {consistency!r}: this package writes '
        f'{CONSISTENCY_SNAPSHOT} and nothing else',
    )
    pinned = all(is_real_sha256(payload.get(name)) for name in ('database_sha256', 'contents_sha256'))
    sized = is_valid_contents_totals(
        payload.get('contents_object_count'), payload.get('contents_object_bytes'),
    )
    require(
        pinned and sized,
        f'{MANIFEST_NAME} does not pin the backup: it needs database_sha256, '
        f'contents_sha256, contents_object_count and contents_object_bytes as this package writes them',
    )
    return payload


def check_backup_integrity(manifest: dict[str, object], dump: Path, artifact: Path) -> dict[str, object]:
    """Compare the dump and the object tree with what the manifest pinned.

    The artifact's own ``objects.index`` is the second opinion: every object it names must
    be there with the same bytes, and an object it does not name is a mismatch too. A
    symlink in the tree is refused; a digest, count or byte total that differs is listed so
    the restore record shows it and cannot verify.
    """
    require(not dump.is_symlink(), 'database.dump is a symlink: a restore reads a regular file only')
    index_path = artifact / CONTENTS_MEMBER
    objects = artifact / OBJECTS_DIRECTORY
    require(index_path.is_file(), f'the artifact holds no {CONTENTS_MEMBER}')
    index = index_path.read_bytes()
    try:
        actual = bucket.tree_manifest(objects)
        missing = bucket.compare(index, objects)
    except BackupError as error:
        raise BackupError(f'the backup objects cannot be restored: {error}') from None
    found = {
        'database_sha256': sha256_file(dump),
        'contents_sha256': actual.index_sha256,
        'contents_object_count': actual.object_count,
        'contents_object_bytes': actual.object_bytes,
    }
    return {
        'mismatches': [name for name, value in found.items() if manifest[name] != value],
        'objects_expected': manifest['contents_object_count'],
        'objects_actual': actual.object_count,
        'missing_objects': missing,
    }


def validate_target_db(name: str) -> str:
    """A new scratch database name that does not resemble a live one.

    The live-looking rule is :func:`deploy.backup.dump.validate_db_name`, the one every capture
    also applies; a restore target only adds that it must be a scratch name.
    """
    try:
        validate_db_name(name)
    except BackupError as error:
        raise BackupError('target database must be a new scratch name and must not resemble a live database') from error
    require('scratch' in name.lower(),
            'target database must be a new scratch name and must not resemble a live database')
    return name


def read_back(
    query: Callable[[str], str],
    check_attachments: Callable[[], tuple[int, list[str]]],
    integrity: dict[str, object],
    expected: list[str] | None = None,
) -> dict[str, object]:
    """What a restored database must show, read back through ``query`` (SQL in, the client's stdout out).

    Every ``expected`` module installed (this release's by default; a copy that is upgraded later expects the ones its
    artifact holds), no module stuck mid-transition, every referenced attachment present
    as reported by the attachment check, and the integrity comparison of the artifact clean.
    The scratch restore, the restore under the original name and the restore beside the live database read
    back through this one function, so they cannot disagree on what verified means.
    """
    installed_names = [line for line in query(SQL_INSTALLED_NAMES).splitlines() if line]
    expected = expected_modules() if expected is None else expected
    missing_modules = sorted(set(expected) - set(installed_names))
    stuck = int(query(SQL_STUCK).strip() or 0)
    referenced, missing = check_attachments()
    return {
        'verified': (
            bool(expected) and not missing_modules and stuck == 0 and not missing
            and not integrity['mismatches'] and not integrity['missing_objects']
        ),
        'checks': {
            'backup_integrity_mismatches': integrity['mismatches'],
            'objects_expected': integrity['objects_expected'],
            'objects_actual': integrity['objects_actual'],
            'missing_objects': integrity['missing_objects'],
            'liwan_modules_installed': len(installed_names),
            'liwan_modules_expected': len(expected),
            'missing_modules': missing_modules,
            'modules_stuck_mid_transition': stuck,
            'attachment_files_referenced': referenced,
            'missing_attachment_files': missing,
        },
    }


def attachment_rows(query: Callable[[str], str], count: object) -> Iterator[tuple[str, bucket.ObjectReference]]:
    """Read stored references in bounded ID order and prove the authenticated count of all attachment rows."""
    require(is_non_negative_int(count), 'the snapshot manifest does not pin the attachment count')
    after = None
    remaining = count
    while True:
        expected = min(ATTACHMENT_PAGE_SIZE, remaining)
        where = '' if after is None else f'WHERE id > {after} '
        sql = SQL_ATTACHMENT_PAGE.format(name_limit=COPY_FIELD_CHARACTERS + 1, where=where, limit=expected or 1)
        try:
            rows = json.loads(query(sql))
        except (ValueError, RecursionError) as error:
            raise BackupError('restored attachment rows are malformed') from error
        require(isinstance(rows, list) and len(rows) == expected,
                'restored attachment count differs from the snapshot manifest')
        if not expected:
            return
        for row in rows:
            require(isinstance(row, list) and len(row) == 4, 'restored attachment row is malformed')
            row_id, name, checksum, size = row
            require(type(row_id) is int and (after is None or row_id > after),
                    'restored attachment IDs are out of order')
            after = row_id
            if name is not None:
                require(isinstance(name, str) and 0 < len(name) <= COPY_FIELD_CHARACTERS,
                        'restored attachment name is malformed')
                yield name, bucket.ObjectReference(checksum, size)
        remaining -= expected


def attachment_references(
    index: dict[str, str], rows: Iterable[tuple[str, bucket.ObjectReference]], reference_key: Callable[[str], str],
) -> dict[str, bucket.ObjectReference]:
    """Deduplicate rows only for known object keys, so the retained map cannot exceed the authenticated index."""
    references = {}
    for name, reference in rows:
        key = reference_key(name)
        require(key in index, 'restored database and artifact name different attachment objects')
        require(references.setdefault(key, reference) == reference,
                'restored database has conflicting attachment references')
    require(index.keys() == references.keys(), 'restored database and artifact name different attachment objects')
    return references


def require_attachment_bytes(artifact: Path, references: dict[str, bucket.ObjectReference]) -> None:
    """Check the extracted object's size and SHA-1 against the restored database once per distinct object."""
    for key, reference in references.items():
        path = artifact / OBJECTS_DIRECTORY / key
        require(path.stat().st_size == reference.size and bucket.sha1_file(path) == reference.sha1,
                'restored database attachment checksum or size disagrees with the artifact')


def restore_verified(
    *,
    artifact: Path,
    target_db: str,
    target_filestore: Path | str | None = None,
    target_bucket: bucket.BucketSource | None = None,
    tools: RestoreTools,
    pg: PostgresConnection,
    source_db: str | None = None,
    tenant_storage: TenantStorage | None = None,
) -> dict[str, object]:
    """Restore the artifact into a new scratch database and return the verification record.

    Exactly one of ``target_filestore`` (a new local directory ending in ``target_db``) or
    ``target_bucket`` (a :class:`deploy.backup.bucket.BucketSource`, e.g. an OCI tenant bucket)
    must be given. The digest check runs before any command, the database name before anything
    is created, and each step stops the run before the next: a failed create leaves no isolation
    or ``pg_restore`` behind, and a ``pg_restore`` cut short leaves no half-written database.
    """
    db = validate_target_db(target_db)
    require(tenant_storage is None or source_db == tenant_storage.database,
            'tenant storage must be bound to the source database by the registry')
    require(
        (target_filestore is None) != (target_bucket is None),
        'restore requires exactly one of target_filestore or target_bucket',
    )
    backup_path = Path(artifact)
    dump = backup_path / DATABASE_MEMBER
    objects = backup_path / OBJECTS_DIRECTORY
    manifest_path = backup_path / MANIFEST_NAME
    require(
        backup_path.is_absolute() and dump.is_file() and objects.is_dir() and manifest_path.is_file(),
        f'the artifact must be an absolute directory holding {DATABASE_MEMBER}, '
        f'{CONTENTS_MEMBER}, {OBJECTS_DIRECTORY}/ and {MANIFEST_NAME}',
    )
    destination: Path | None = None
    if target_filestore is not None:
        destination = Path(target_filestore)
        require(
            destination.is_absolute() and destination.resolve() == destination
            and not destination.exists() and destination.name == db,
            'target filestore must be a new absolute path ending in the target database name',
        )
    pg_restore = validate_existing_file(tools.pg_restore, what='pg_restore')
    psql = validate_existing_file(tools.psql, what='psql')
    # The restored database stays open to the role the restore connects as once PUBLIC is closed.
    require(bool(pg.user), 'a postgres user is required: it is the role the restored database stays open to')
    source_manifest = load_manifest_integrity(manifest_path)
    require(source_db is None or source_manifest['db_name'] == source_db,
            'the artifact was captured from another database than the tenant registry binds')
    require(tenant_storage is None or (db != source_db and pg.user != ODOO_RUNTIME_ROLE),
            'a tenant attachment drill requires a distinct scratch database and a non-runtime database role')
    integrity = check_backup_integrity(source_manifest, dump, backup_path)
    index = bucket.parse_index((backup_path / CONTENTS_MEMBER).read_bytes())
    external = [key for key in index if bucket.is_external_key(key)]
    mixed_target = None
    shell = None
    drill_credentials = None
    if external:
        require(tenant_storage is not None and destination is not None,
                'the artifact has external objects but no trusted tenant drill binding')
        require(not integrity['mismatches'] and not integrity['missing_objects'],
                'the backup objects cannot be restored because integrity checks failed')
        shell = drill_shell(os.environ)
        drill_credentials = tenant_storage.drills.get(db)
        require(drill_credentials is not None, 'no isolated attachment bucket is configured for this scratch database')
        remote = bucket.S3BucketSource.from_credentials(drill_credentials)
        mixed_target = bucket.TenantBucket(None, remote, STORAGE_CODE)
        for key in external:
            mixed_target.remote_key(key)
        remote.require_empty()
    try:
        create, isolation = (
            tenant_create_database_sql(db) + (' ALLOW_CONNECTIONS false' if tenant_storage else '') + ';\n',
            tenant_isolation_sql(db, pg.user),
        )
    except ValueError as error:
        raise BackupError(f'database or role cannot be quoted for provisioning: {error}') from None
    conn = pg.argv()

    def run(argv: list[str], input: str | None = None) -> str:
        done = tools.runner(argv, input=input, capture_output=True, text=True, shell=False, check=False)
        if done.returncode != 0:
            raise BackupError(f'{Path(argv[0]).name} failed with exit code {done.returncode}')
        return done.stdout

    # Created by the provisioning recipe, so a restored tenant sorts like a provisioned one,
    # then closed to PUBLIC before any data is restored into it. psql stops on the first
    # error and a failure raises, so neither the isolation nor pg_restore runs after a
    # failed step.
    admin = [str(psql), *conn, '-X', '-q', '-v', 'ON_ERROR_STOP=1', '-d', 'postgres']
    powerful = run([*admin, '-At', '-c', SQL_POWERFUL_ROLES]).strip()
    require(powerful == '0',
            'the restore role must be a plain login role with CREATEDB: a tenant dump runs code as the role that restores it')
    verified_bucket_keys: set[str] | None = None
    remote_count = 0
    created_filestore = False
    attempted_objects = False
    binding = uuid4().hex if mixed_target is not None else None
    odoo_bucket_verified = False

    def query(sql: str) -> str:
        return run([str(psql), *conn, '-d', db, '-At', '-v', 'ON_ERROR_STOP=1', '-c', sql])

    def check_attachments() -> tuple[int, list[str]]:
        if mixed_target is not None:
            return len(index), []  # The complete distinct reference set was checked against this index below.
        referenced = [line for line in query(SQL_ATTACHMENTS).splitlines() if line]
        if verified_bucket_keys is not None:
            return len(referenced), [name for name in referenced if target_bucket.reference_key(name) not in verified_bucket_keys]
        assert destination is not None
        missing = []
        for name in referenced:
            if bucket.BUCKET_REFERENCE_SEPARATOR in name:
                missing.append(name)
            elif not (destination / bucket.filestore_reference_key(name)).is_file():
                missing.append(name)
        return len(referenced), missing

    run(admin, input=create)
    try:
        run(admin, input=isolation)
        if binding is not None:
            run(admin, input=f"COMMENT ON DATABASE {identifier(db)} IS '{binding}';\n")
        if tenant_storage is not None:
            run(admin, input=f'ALTER DATABASE {identifier(db)} ALLOW_CONNECTIONS true;\n')
        run([*admin[:-1], db], input=tenant_bootstrap_sql(pg.user))
        # Source grants can name production roles absent from the scratch host. Schema liwan_ai is outside this drill.
        run([str(pg_restore), *conn, '--no-owner', '--no-acl', '-n', 'public', '--exit-on-error',
             '--single-transaction', '-d', db, str(dump)])
        if mixed_target is not None:
            rows = attachment_rows(query, source_manifest.get('attachment_count'))
            references = attachment_references(index, rows, mixed_target.reference_key)
            require_attachment_bytes(backup_path, references)
            assert destination is not None
            destination.mkdir(mode=0o700, parents=True)
            created_filestore = True
            for key in index.keys() - set(external):
                target = destination / key
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                shutil.copyfile(objects / key, target)
                require(sha256_file(target) == index[key], 'local attachment read-back differs from the artifact')
        elif target_bucket is not None:
            bucket.populate(backup_path, target_bucket, str(source_manifest['contents_sha256']))
            verified_bucket_keys = set(index)
        else:
            assert destination is not None
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(objects, destination)
            created_filestore = True

        readback = read_back(query, check_attachments, integrity)
        if readback['verified'] and mixed_target is not None:
            attempted_objects = True
            remote_count = bucket.populate(backup_path, mixed_target, str(source_manifest['contents_sha256']),
                                           external_only=True)
            verify_odoo_bucket(shell, db, binding, drill_credentials, remote_count, tools.runner)
            odoo_bucket_verified = True
        if tenant_storage is not None:
            run(admin, input=f'ALTER DATABASE {identifier(db)} ALLOW_CONNECTIONS false;\n')
    except BaseException as error:
        if tenant_storage is None:
            raise
        unconfirmed = []
        try:
            run(admin, input=f'ALTER DATABASE {identifier(db)} ALLOW_CONNECTIONS false;\n')
            run(admin, input=f'DROP DATABASE {identifier(db)};\n')
        except (BackupError, OSError):
            unconfirmed.append('scratch database')
        if created_filestore:
            try:
                shutil.rmtree(destination)
            except OSError:
                unconfirmed.append('scratch filestore')
        if attempted_objects:
            unconfirmed.append('destination attachment bucket')
        if unconfirmed:
            raise BackupError('scratch restore failed; operator inspection required for ' +
                              ', '.join(unconfirmed)) from error
        raise

    result = {
        'restore_verified': readback['verified'],
        'verified_at': datetime.now(timezone.utc).isoformat(),
        'restored_into': db,
        'source_manifest': source_manifest,
        'checks': {
            **readback['checks'],
            **({'bucket_objects_verified': remote_count, 'scratch_database_closed': True}
               if tenant_storage is not None else {}),
            **({'odoo_bucket_verified': True} if odoo_bucket_verified else {}),
        },
        'not_covered': list(NOT_COVERED),
    }
    (backup_path / VERIFICATION_NAME).write_text(
        json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8',
    )
    return result
