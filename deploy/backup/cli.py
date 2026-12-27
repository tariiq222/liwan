# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The one command line of the backup package.

``capture``, ``prune``, ``purge``, ``age``, ``status``, ``fetch``, ``verify``, ``drill``, ``restore-original`` and ``keys``.
Exit codes follow the evidence: 0 the command did what it says, 2 refused (nothing was
written or deleted), 3 not verified (the run finished but did not prove what it reports),
5 refused because the workspace uses an object store the operator has not configured as a trusted source,
75 held by a release or busy with another capture of the same database, and 76 a transient provider failure during capture.
``restore-original`` follows the same codes: 3 means the restore ran (or was terminated by a signal), failed and removed what
it had created. It adds 4: the tenant is restored and verified but its record could not be written; the record is the JSON
on stdout, and ``record_written`` is false in it.
A refusal with a stable word (``errors.NamedRefusalError``) also prints it as ``reason`` in JSON on stdout: of the two
that exit 75, the busy one has a word (``backup_in_progress``) and the held one prints nothing.
A refusal is one line on stderr with the ``backup_pipeline:`` prefix the release and the
alerts already match on, never a traceback.

The command is `python3 -B -m deploy.backup <command>`; ``runner`` is the process seam the
offline tests replace with a fake that never starts a database.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from deploy import s3_client
from deploy.backup import watch
from deploy.backup.bucket import DirectoryBucket
from deploy.backup.capture import (
    CONTROL_PLANE_SOURCE,
    DEFAULT_PURGE_SETTLE_SECONDS,
    capture as capture_artifact,
    newest_age,
    prune,
    purge_tenant,
    status as drill_status,
)
from deploy.backup.drill import run_drill
from deploy.backup.dump import validate_db_name
from deploy.backup.errors import (
    BackupBusyError, BackupError, BackupHeldError, NamedRefusalError, ObjectStorageUnsupportedError, PurgeIncompleteError,
    TenantRetiredError, TenantUnboundError, require,
)
from deploy.backup.keyring import keyring_from_environment
from deploy.backup.manifest import BACKUP_KINDS, CAPTURE_KINDS, KIND_CANDIDATE, require_tenant
from deploy.backup.recover import PinnedArtifact, fetch_artifact, key_census, latest_artifact, newest_of_kind, select_pinned
from deploy.backup.reports import REPORT_DIR_ENV
from deploy.backup.runs import read_runs
from deploy.backup.snapshot import CaptureSource, validate_filestore
from deploy.backup.store import build_store
from deploy.backup.tenant_storage import CONFIG_ENV as TENANT_STORAGE_CONFIG_ENV, tenant_storage
from deploy.backup.tenant_restore import RestoreRequest, restore_original
from deploy.backup.verify import PostgresConnection, RestoreTools, restore_verified
from deploy.release import tenant_postgres
from deploy.restore.stack import RestoreTerminated, load_runtime_config

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from typing import TextIO

    from deploy.backup.store import ObjectStore

EXIT_OK = 0
EXIT_REFUSED = 2
EXIT_NOT_VERIFIED = 3
EXIT_RECORD_UNWRITTEN = 4  # restore-original only: restored and verified, record not on disk
EXIT_TRANSIENT = 76  # capture only: provider throttling or a confirmed timeout
EXIT_OBJECT_STORAGE = 5  # capture only: unsupported or unconfigured attachment storage
EXIT_HELD = 75  # EX_TEMPFAIL, held by a release or busy with another capture: try again later
NAMED_REFUSAL_EXITS = {BackupBusyError: EXIT_HELD, ObjectStorageUnsupportedError: EXIT_OBJECT_STORAGE}  # any other: EXIT_REFUSED
REGISTRY_ENVIRONMENT_VARIABLE = 'LIWAN_TENANT_REGISTRY_PATH'
REGISTRY_RESOLVER = Path(__file__).resolve().parents[1] / 'shared' / 'backup-binding.mjs'
REGISTRY_TIMEOUT_SECONDS = 10
REGISTRY_UNBOUND = 40  # the resolver read the registry, and it does not bind the tenant

_JSON_OUTPUT: ContextVar[TextIO | None] = ContextVar('backup_cli_json_output', default=None)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='python3 -B -m deploy.backup',
        description=(
            'Encrypted backup pipeline: capture into an S3-compatible bucket, enforce the '
            'retention policy, fetch one artifact back, restore it into scratch and report '
            'the recovery status. RPO 1 h, RTO 4 h, hourly kept 7 days, daily kept 30 days.'
        ),
    )
    commands = parser.add_subparsers(dest='command', required=True)

    take = commands.add_parser('capture', help='capture, encrypt and upload one artifact')
    _add_source_arguments(take)
    take.add_argument('--kind', required=True, choices=CAPTURE_KINDS)
    take.add_argument('--work-root', required=True, type=Path)
    take.add_argument('--data-dir', type=Path, help='trusted Odoo data directory containing filestore/ (tenant)')
    take.add_argument('--db-name', help='the database to dump: --control-plane, or a candidate copy')
    take.add_argument('--filestore', type=Path,
                      help='an explicit <data_dir>/filestore/<db_name> for a candidate copy')
    take.add_argument('--pg-dump', required=True, type=Path)
    take.add_argument('--pg-host')
    take.add_argument('--pg-port')
    take.add_argument('--pg-user')
    take.add_argument('--now', help='override the capture time, ISO 8601 (tests only)')

    retention = commands.add_parser('prune', help='delete artifacts beyond the retention windows')
    _add_source_arguments(retention)
    retention.add_argument('--work-root', required=True, type=Path, help='where the survivor proof stages its download')
    retention.add_argument('--now', help='override the current time, ISO 8601 (tests only)')

    purge = commands.add_parser(
        'purge',
        help='delete every backup of a retired tenant (not the retention prune: nothing is kept)',
    )
    purge.add_argument('--tenant', required=True, help='the registry tenant id; the control plane source is refused')
    purge.add_argument('--settle-seconds', type=float, default=DEFAULT_PURGE_SETTLE_SECONDS,
                       help='the wait between the two passes, for a capture still uploading')

    freshness = commands.add_parser('age', help='report the age of the newest artifact against the RPO')
    _add_source_arguments(freshness)
    freshness.add_argument('--now', help='override the current time, ISO 8601 (tests only)')

    report = commands.add_parser('status', help='report RPO, RTO and the verified restore')
    report.add_argument('--record', required=True, type=Path,
                        help='the drill record (restore-drill.json) to read')
    report.add_argument('--work-root', type=Path,
                        help='also report each tenant\'s latest scheduled run (duration and bytes) from this work root')
    report.add_argument('--now', help='override the current time, ISO 8601 (tests only)')

    fetch = commands.add_parser('fetch', help='fetch, authenticate and extract one artifact')
    _add_source_arguments(fetch)
    fetch.add_argument('--destination', required=True, type=Path, help='a new absolute directory for the artifact')
    fetch.add_argument('--kind', choices=CAPTURE_KINDS,
                       help='fetch the newest artifact of this kind; default: the newest retention artifact')

    pin = commands.add_parser('pin', help='authenticate and print a retention artifact reference for restore')
    _add_source_arguments(pin)
    pin.add_argument('--kind', choices=BACKUP_KINDS)
    pin.add_argument('--captured-at', help='choose an exact capture stamp; default: the newest retention copy')
    pin.add_argument('--source-db', help='expected captured database; for tenant recovery before a registry is available')

    restore = commands.add_parser('verify', help='restore one extracted artifact into a scratch database')
    restore.add_argument('--backup-dir', required=True, type=Path,
                         help='the artifact directory: database.dump, objects.index, objects/ and manifest.json')
    restore.add_argument('--target-db', required=True)
    restore.add_argument('--tenant', help='registry tenant whose isolated attachment bucket may be used for this target')
    restore.add_argument('--target-filestore', required=True, type=Path)
    restore.add_argument('--pg-restore', required=True)
    restore.add_argument('--psql', required=True)
    restore.add_argument('--pg-user', required=True)
    restore.add_argument('--pg-host')
    restore.add_argument('--pg-port')

    restore_drill = commands.add_parser('drill', help='fetch the newest artifact and drill a restore of it')
    restore_drill.add_argument('--tenant', required=True)
    restore_drill.add_argument('--scratch-root', required=True, type=Path)
    restore_drill.add_argument('--target-db', required=True)
    restore_drill.add_argument('--pg-user', required=True)
    restore_drill.add_argument('--pg-host')
    restore_drill.add_argument('--pg-port')
    restore_drill.add_argument('--record', type=Path,
                               help='where to write the record; default: <scratch-root>/restore-drill.json')
    restore_drill.add_argument('--now', help='override the drill start time, ISO 8601 (tests only)')
    restore_drill.add_argument('--store-root', type=Path, help='a filesystem store instead of a bucket')

    original = commands.add_parser(
        'restore-original',
        help='restore the tenant\'s newest retention artifact under its registered database name on a host that lost it',
    )
    original.add_argument('--tenant', required=True, help='the registry tenant id; the database is the one its binding names')
    original.add_argument('--runtime-config', required=True, type=Path,
                          help='the shared-runtime.json of the stack the tenant runs in')
    original.add_argument('--record', required=True, type=Path, help='a new absolute path for the audit record')
    original.add_argument('--reason', required=True, help='why the tenant is restored, one line, kept in the record')
    original.add_argument('--keep-bucket', action='store_true',
                          help='only for a move to another host with the old copy locked: prove that the original bucket '
                               'already holds every external object, and never write to it; needs --artifact-ref, the pin of the '
                               'capture taken after the lock; default: the bucket must be empty')
    selection = original.add_mutually_exclusive_group()
    selection.add_argument('--captured-at', help='restore the retention artifact captured at this stamp (YYYY-MM-DDTHHMMSSZ)')
    selection.add_argument('--artifact-ref', help='restore only the authenticated reference JSON from pin; required with --keep-bucket')

    key_report = commands.add_parser(
        'keys', help='count the stored artifacts per key id, to see which key files can be retired',
    )

    for subparser in (take, retention, purge, freshness, fetch, pin, original, key_report):
        subparser.add_argument('--store-root', type=Path, help='a filesystem store instead of a bucket')
    return parser


def main(
    argv: Sequence[str] | None = None,
    runner=watch.run,
    tools: RestoreTools | None = None,
    *,
    stdout: TextIO | None = None,
) -> int:
    """Run one subcommand; an in-process caller can supply its own stream for the JSON result."""
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    handlers = {
        'capture': _run_capture,
        'prune': _run_prune,
        'purge': _run_purge,
        'age': _run_age,
        'status': _run_status,
        'fetch': _run_fetch,
        'pin': _run_pin,
        'verify': _run_verify,
        'drill': _run_drill,
        'restore-original': _run_restore_original,
        'keys': _run_keys,
    }
    output_token = _JSON_OUTPUT.set(stdout)
    try:
        return handlers[args.command](args, runner, tools)
    except PurgeIncompleteError as error:
        _write_json({**error.report.as_dict(), 'status': 'incomplete'})
        return EXIT_NOT_VERIFIED
    except RestoreTerminated as error:
        sys.stderr.write(f'backup_pipeline: restore-original was terminated by {error.signal_name}\n')
        return EXIT_NOT_VERIFIED
    except BackupHeldError as error:
        sys.stderr.write(f'backup_pipeline: {error}\n')
        return EXIT_HELD
    except s3_client.TransientStorageError as error:
        sys.stderr.write(f'backup_pipeline: {error}\n')
        return EXIT_TRANSIENT if args.command == 'capture' else EXIT_REFUSED
    except NamedRefusalError as error:
        # The word is for a caller that reports it (the scheduled run, the release); the line is for a reader.
        _write_json({'status': 'refused', 'reason': error.CODE})
        sys.stderr.write(f'backup_pipeline: {error}\n')
        return NAMED_REFUSAL_EXITS.get(type(error), EXIT_REFUSED)
    except (BackupError, s3_client.StorageError) as error:
        # s3_client's message carries no credential; this line never adds one.
        sys.stderr.write(f'backup_pipeline: {error}\n')
        return EXIT_REFUSED
    finally:
        _JSON_OUTPUT.reset(output_token)


def _add_source_arguments(parser: argparse.ArgumentParser) -> None:
    """Exactly one source: a tenant, or the control plane's own database."""
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--tenant')
    group.add_argument('--control-plane', action='store_true',
                       help=f'the control plane database, stored under {CONTROL_PLANE_SOURCE}/')


def _source_name(args: argparse.Namespace) -> str:
    return CONTROL_PLANE_SOURCE if args.control_plane else require_tenant(args.tenant)


def _capture_source(args: argparse.Namespace) -> CaptureSource:
    """The source the flags name: the control plane, an explicit candidate pair, or the registry."""
    if args.control_plane:
        require(args.data_dir is None, '--data-dir belongs to a tenant capture, not --control-plane')
        require(args.filestore is None, '--filestore belongs to a candidate copy, not --control-plane')
        require(args.db_name is not None, '--control-plane needs --db-name')
        return CaptureSource(args.db_name, None, args.pg_dump, args.pg_host, args.pg_port, args.pg_user)
    require_tenant(args.tenant)
    if args.filestore is not None:
        require(args.kind == KIND_CANDIDATE,
                '--filestore and --db-name are allowed only with --kind candidate')
        require(args.db_name is not None, '--filestore needs --db-name: the two name one copy')
        require(args.data_dir is None, '--data-dir and --filestore name two different sources')
        # The copy would land under the prefix the tenant's deletion purges; a name the registry does not bind is allowed.
        retired = _bucket_copy_is_retired(args.tenant) if args.store_root is None else _tenant_is_retired(args)
        if retired:
            raise TenantRetiredError(args.tenant)
        filestore = validate_filestore(args.filestore, args.db_name)
        return CaptureSource(args.db_name, DirectoryBucket(filestore), args.pg_dump,
                             args.pg_host, args.pg_port, args.pg_user)
    require(args.db_name is None, 'a tenant capture takes its database from the registry, not --db-name')
    require(args.data_dir is not None, 'a tenant capture needs --data-dir')
    return _registry_source(args)


def _bucket_copy_is_retired(tenant: str) -> bool:
    """Whether the registry marks the tenant of a copy into the bucket retired; a name it does not bind is not.

    One read decides, and any doubt refuses the copy (``_tenant_is_retired`` answers no): the deletion purged that prefix.
    """
    try:
        code, output = resolve_registry(['node', str(REGISTRY_RESOLVER), str(registry_path()), tenant])
        if code == REGISTRY_UNBOUND:
            return False
        require(code == 0, 'tenant registry is unavailable')
        retired = json.loads(output)['retired']
        require(isinstance(retired, bool), 'the tenant registry binding is malformed')
        return retired
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, BackupError) as error:
        raise BackupError(
            f'a copy into the backup bucket needs {REGISTRY_ENVIRONMENT_VARIABLE} to name a readable tenant registry') from error


def _registry_source(args: argparse.Namespace) -> CaptureSource:
    """The database and filestore the published tenant registry binds, or a refusal."""
    tenant = require_tenant(args.tenant)
    data_dir = args.data_dir
    require(data_dir.is_absolute() and data_dir.is_dir(),
            '--data-dir must be the absolute path to the existing Odoo data directory')
    binding = registry_binding(tenant)
    # A suspended tenant is still backed up (the binding ignores `enabled`); a retired one is not.
    if binding['retired']:
        raise TenantRetiredError(tenant)
    filestore = data_dir.resolve() / 'filestore' / str(binding['filestore'])
    database = str(binding['database'])
    storage = tenant_storage(tenant, database, os.environ)
    require(filestore.resolve() == filestore and (filestore.is_dir() or
            (storage is not None and not os.path.lexists(filestore))),
            'the registered filestore must be a directory under the Odoo data directory without links')
    return CaptureSource(
        database, storage.capture_bucket(filestore) if storage else DirectoryBucket(filestore), args.pg_dump,
        args.pg_host, args.pg_port, args.pg_user, attachment_storage=storage.source if storage else None,
    )


def registry_path() -> Path:
    registry = Path(os.environ.get(REGISTRY_ENVIRONMENT_VARIABLE, ''))
    require(registry.is_absolute(), f'{REGISTRY_ENVIRONMENT_VARIABLE} must be an absolute tenant registry path')
    return registry


def registry_tenants() -> list[str]:
    """The ids of every tenant the published registry still binds (retired ones are left out).

    A host whose registry file does not exist yet has no tenant, the same answer the release gives.
    """
    registry = registry_path()
    if not registry.exists():
        return []
    try:
        result = subprocess.run(
            ['node', str(REGISTRY_RESOLVER), '--list', str(registry)],
            check=False, capture_output=True, text=True, timeout=REGISTRY_TIMEOUT_SECONDS,
        )
        require(result.returncode == 0, 'tenant registry is unavailable')
        return [require_tenant(str(item['tenantId'])) for item in json.loads(result.stdout)]
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, BackupError) as error:
        raise BackupError('could not read the list of tenants from the registry') from error


def resolve_registry(argv: list[str]) -> tuple[int, str]:
    """Runs the registry resolver; the answer is its exit code and standard output."""
    result = subprocess.run(argv, check=False, capture_output=True, text=True, timeout=REGISTRY_TIMEOUT_SECONDS)
    return result.returncode, result.stdout


def registry_databases(registry: Path, resolver: Path = REGISTRY_RESOLVER,
                       run: Callable[[list[str]], tuple[int, str]] = resolve_registry) -> list[str]:
    """Every database ``resolver`` (``backup-binding.mjs``; a release passes its candidate checkout's) lists for the registry
    file ``registry``, retired tenants included: a retired tenant keeps its database until the drop step.

    A registry file that does not exist yet binds nothing. An unreadable registry or a name that is not a database identifier
    raises ``BackupError``; ``run`` is how the caller executes the resolver (its own failures pass through untouched).
    """
    if not registry.exists():
        return []
    try:
        code, output = run(['node', str(resolver), '--databases', str(registry)])
    except (OSError, subprocess.TimeoutExpired) as error:
        raise BackupError('could not read the bound databases from the registry') from error
    names = output.split()
    require(code == 0, 'tenant registry is unavailable')
    require(all(tenant_postgres.IDENTIFIER.fullmatch(name) for name in names), 'tenant registry names an invalid database')
    return names


def registry_binding(tenant: str) -> dict[str, object]:
    """The published binding of one tenant: database, filestore and whether it is retired.

    A tenant that a readable registry does not bind is :class:`TenantUnboundError`; every other doubt is a plain refusal.
    """
    registry = registry_path()
    try:
        result = subprocess.run(
            ['node', str(REGISTRY_RESOLVER), str(registry), tenant],
            check=False, capture_output=True, text=True, timeout=REGISTRY_TIMEOUT_SECONDS,
        )
        _require_bound(result.returncode)
        require(result.returncode == 0, 'tenant registry is unavailable')
        binding = json.loads(result.stdout)
        database = _registry_db_name(binding['database'])
        store_name = _registry_db_name(binding['filestore'])
        retired = binding.get('retired', False)
        require(isinstance(retired, bool), 'the tenant registry binding is malformed')
    except TenantUnboundError:
        raise
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, BackupError) as error:
        raise BackupError('could not read a valid tenant registry binding') from error
    require(database == store_name, 'tenant registry database and filestore do not match')
    return {'database': database, 'filestore': store_name, 'retired': retired}


def _require_bound(resolver_code: int) -> None:
    if resolver_code == REGISTRY_UNBOUND:
        message = 'could not read a valid tenant registry binding: the registry does not bind the tenant'
        raise TenantUnboundError(message)


def _registry_db_name(value: object) -> str:
    require(isinstance(value, str), 'the tenant registry binding is malformed')
    return validate_db_name(value)


def _tenant_is_retired(args: argparse.Namespace) -> bool:
    """Whether the registry marks the tenant retired.

    Any doubt answers no, so a missing registry never hides a stale backup.
    """
    if args.control_plane or not os.environ.get(REGISTRY_ENVIRONMENT_VARIABLE):
        return False
    try:
        return bool(registry_binding(args.tenant)['retired'])
    except BackupError:
        return False


def _parse_now(raw: str | None) -> datetime | None:
    """The optional clock override; a bad value is a refusal, not a silent default."""
    if raw is None:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError as error:
        raise BackupError(f'--now must be ISO 8601: {raw!r}') from error


def _write_json(payload: Mapping[str, object]) -> None:
    stdout = _JSON_OUTPUT.get()
    (sys.stdout if stdout is None else stdout).write(json.dumps(payload, indent=2, sort_keys=True) + '\n')


def _store(args: argparse.Namespace, *, deleting: bool = False) -> ObjectStore:
    return build_store(args.store_root, os.environ, deleting=deleting)


def _run_capture(args: argparse.Namespace, runner, _tools) -> int:
    with watch.ceiling():
        return _capture(args, runner)


def _capture(args: argparse.Namespace, runner) -> int:
    keyring = keyring_from_environment(os.environ)
    try:
        source = _capture_source(args)
    except TenantRetiredError:
        _write_json({'status': 'skipped', 'reason': 'retired', 'source': _source_name(args)})
        return EXIT_OK
    manifest = capture_artifact(
        store=_store(args),
        tenant=_source_name(args),
        source=source,
        kind=args.kind,
        work_root=args.work_root,
        keyring=keyring,
        now=_parse_now(args.now),
        runner=runner,
    )
    payload = {**manifest.payload(), 'status': 'captured'}
    if manifest.kind in BACKUP_KINDS:
        payload['artifact_ref'] = PinnedArtifact.from_capture(manifest, keyring, source.db_name).payload()
    _write_json(payload)
    return EXIT_OK


def _run_prune(args: argparse.Namespace, _runner, _tools) -> int:
    report = prune(_store(args, deleting=True), _source_name(args), now=_parse_now(args.now),
                   keyring=keyring_from_environment(os.environ), work_root=args.work_root)
    _write_json(report.as_dict())
    return EXIT_OK


def _run_purge(args: argparse.Namespace, _runner, _tools) -> int:
    report = purge_tenant(_store(args, deleting=True), args.tenant, args.settle_seconds)
    _write_json({**report.as_dict(), 'status': 'purged'})
    return EXIT_OK


def _run_age(args: argparse.Namespace, _runner, _tools) -> int:
    if _tenant_is_retired(args):
        # Its artifacts are purged with the workspace; "no backup" is the expected state, not a stale one.
        _write_json({'source': _source_name(args), 'status': 'skipped', 'reason': 'retired', 'stale': False})
        return EXIT_OK
    report = newest_age(_store(args), _source_name(args), _parse_now(args.now))
    _write_json(report)
    return EXIT_NOT_VERIFIED if report['stale'] else EXIT_OK


def _run_status(args: argparse.Namespace, _runner, _tools) -> int:
    report = drill_status(record=args.record, now=_parse_now(args.now))
    if args.work_root:
        report['tenant_runs'] = read_runs(args.work_root)
    _write_json(report)
    return EXIT_OK if report['restore_verified'] else EXIT_NOT_VERIFIED


def _run_fetch(args: argparse.Namespace, runner, _tools) -> int:
    store = _store(args)
    source = _source_name(args)
    ref = (
        newest_of_kind(store, source, args.kind) if args.kind
        else latest_artifact(store, source)
    )
    require(ref is not None, f'source {source!r} has no complete artifact to fetch')
    fetched = fetch_artifact(
        store, ref, args.destination,
        keyring=keyring_from_environment(os.environ), runner=runner,
    )
    _write_json({
        **fetched.manifest.payload(),
        'status': 'fetched',
        'fetched_to': str(fetched.artifact_dir),
        'source_manifest_sha256': fetched.manifest_sha256,
    })
    return EXIT_OK


def _run_pin(args: argparse.Namespace, _runner, _tools) -> int:
    source = _source_name(args)
    if args.control_plane:
        scope = validate_db_name(args.source_db or os.environ.get('LIWAN_CONTROL_BACKUP_DB_NAME') or 'liwan_control')
    else:
        require(source != CONTROL_PLANE_SOURCE, 'the control-plane source requires --control-plane')
        if args.source_db is None or os.environ.get(REGISTRY_ENVIRONMENT_VARIABLE):
            binding = registry_binding(source)
            require(not binding['retired'], 'a retired tenant cannot be pinned for restore')
            require(args.source_db is None or args.source_db == binding['database'],
                    '--source-db disagrees with the tenant registry')
            scope = binding['database']
        else:
            scope = validate_db_name(args.source_db)
    pin = select_pinned(_store(args), keyring_from_environment(os.environ), source=source, scope=scope,
                        kind=args.kind, captured_at=args.captured_at)
    _write_json(pin.payload())
    return EXIT_OK


def _run_keys(args: argparse.Namespace, _runner, _tools) -> int:
    """Per key id: the artifacts that name it and whether its file is in the ring."""
    keyring = keyring_from_environment(os.environ)
    census = key_census(_store(args))
    ring = keyring.key_ids()
    _write_json({
        'current': keyring.current_id,
        'keys': {
            key_id: {'artifacts': census.get(key_id, 0), 'in_ring': key_id in ring}
            for key_id in sorted({*ring, *(label for label in census if label is not None)})
        },
        'unlabelled_artifacts': census.get(None, 0),
    })
    return EXIT_OK


def _run_restore_original(args: argparse.Namespace, runner, _tools) -> int:
    tenant = require_tenant(args.tenant)
    require(tenant != CONTROL_PLANE_SOURCE, 'the control-plane source is not a tenant')
    binding = registry_binding(tenant)
    record = restore_original(
        RestoreRequest(
            tenant=tenant,
            binding=binding,
            runtime=load_runtime_config(args.runtime_config),
            record_path=args.record,
            reason=args.reason,
            captured_at=args.captured_at,
            attachment_storage=tenant_storage(tenant, str(binding['database']), os.environ),
            artifact_ref=PinnedArtifact.from_json(args.artifact_ref) if args.artifact_ref is not None else None,
            keep_bucket=args.keep_bucket,
        ),
        store=_store(args),
        keyring=keyring_from_environment(os.environ),
        read_binding=lambda: registry_binding(tenant),
        runner=runner,
    )
    _write_json(record)
    if record['rollback_incomplete']:
        sys.stderr.write('backup_pipeline: not everything this run created could be removed or confirmed: '
                         f'{", ".join(record["rollback_incomplete"])}; see rollback_incomplete in the record\n')
    if not record['record_written']:
        sys.stderr.write('backup_pipeline: the record could not be written; the JSON on stdout is the record\n')
    if not record['restore_verified']:
        return EXIT_NOT_VERIFIED
    return EXIT_OK if record['record_written'] else EXIT_RECORD_UNWRITTEN


def _run_verify(args: argparse.Namespace, runner, _tools) -> int:
    binding = None
    storage = None
    if args.tenant:
        tenant = require_tenant(args.tenant)
        binding = registry_binding(tenant)
        require(not binding['retired'], 'a retired tenant cannot be restored to scratch')
        storage = tenant_storage(tenant, str(binding['database']), os.environ)
    result = restore_verified(
        artifact=args.backup_dir,
        target_db=args.target_db,
        target_filestore=args.target_filestore,
        source_db=str(binding['database']) if binding is not None else None,
        tenant_storage=storage,
        tools=RestoreTools(
            pg_restore=Path(args.pg_restore), psql=Path(args.psql), runner=runner,
        ),
        pg=PostgresConnection(user=args.pg_user, host=args.pg_host, port=args.pg_port),
    )
    _write_json({**result['checks'], 'restore_verified': result['restore_verified']})
    return EXIT_OK if result['restore_verified'] else EXIT_NOT_VERIFIED


def _execute_drill(args: argparse.Namespace, runner, tools, binding=None) -> dict:
    storage = None
    if TENANT_STORAGE_CONFIG_ENV in os.environ:
        tenant = require_tenant(args.tenant)
        binding = registry_binding(tenant) if binding is None else binding
        storage = tenant_storage(tenant, str(binding['database']), os.environ)
    if binding is not None:
        require(not binding['retired'], 'a retired tenant cannot be restored to scratch')
    return run_drill(
        _store(args),
        args.tenant,
        scratch_root=args.scratch_root,
        target_db=args.target_db,
        keyring=keyring_from_environment(os.environ),
        runner=runner,
        now=_parse_now(args.now),
        tools=tools or RestoreTools.from_environment(runner=runner),
        record_path=args.record,
        source_db=str(binding['database']) if binding is not None else None,
        tenant_storage=storage,
        pg=PostgresConnection(user=args.pg_user, host=args.pg_host, port=args.pg_port),
    )


def _run_drill(args: argparse.Namespace, runner, tools) -> int:
    if os.environ.get(REPORT_DIR_ENV) and args.store_root is None and args.now is None:
        from deploy.backup.drill_report import report_drill

        record = report_drill(args.tenant, lambda binding: _execute_drill(args, runner, tools, binding),
                              registry_binding, environ=os.environ)
    else:
        record = _execute_drill(args, runner, tools)
    _write_json(record)
    return EXIT_OK if record['restore_verified'] else EXIT_NOT_VERIFIED


if __name__ == '__main__':
    raise SystemExit(main())
