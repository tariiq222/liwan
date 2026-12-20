# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Trusted host-side bindings for a registry tenant's OCI attachment storage."""
from __future__ import annotations

import hmac
import json
import os
import re
import stat
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from deploy.backup import bucket
from deploy.backup.dump import copy_rows, validate_db_name
from deploy.backup.errors import BackupError, require
from deploy.backup.manifest import require_tenant
from deploy.s3_client import Credentials

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

CONFIG_ENV = 'LIWAN_TENANT_BACKUP_STORAGE_CONFIG'
DRILL_SHELL_ENV = 'LIWAN_BACKUP_DRILL_ODOO_SHELL'
ODOO_READBACK_MARKER = 'LIWAN_DRILL_BUCKET_VERIFIED'
DRILL_READBACK_SCRIPT = Path(__file__).resolve().parents[1] / 'odoo' / 'rebind_drill_storage.py'
DRILL_SHELL_TIMEOUT_SECONDS = 4 * 60 * 60
STORAGE_CODE = 'tenant_files'
SIGNING_REGION = 'us-east-1'  # Matches the tenant storage provisioner's S3 client.
OCI_ENDPOINT = re.compile(r'https://[a-z0-9]+\.compat\.objectstorage\.[a-z0-9-]+\.oraclecloud\.com')
OCI_BUCKET = re.compile(r'[a-z0-9][a-z0-9-]{1,61}[a-z0-9]')
LOCATION_FIELDS = {'endpoint', 'bucket', 'access_key', 'secret_key'}
PROVISIONED_OPTIONS = {
    'client_kwargs': {'region_name': SIGNING_REGION},
    'config_kwargs': {'s3': {'addressing_style': 'path'}, 'request_checksum_calculation': 'when_required',
                      'response_checksum_validation': 'when_required'},
    's3_additional_kwargs': {'ChecksumAlgorithm': 'SHA256'},
}
STORAGE_COLUMNS = ('code', 'protocol', 'directory_path', 'options', 'eval_options_from_env')


def _location(raw: object) -> Credentials:
    require(isinstance(raw, dict) and set(raw) == LOCATION_FIELDS, 'tenant storage location is malformed')
    require(all(isinstance(value, str) and value and value.isascii() and value.isprintable()
                and not any(character.isspace() for character in value) for value in raw.values()),
            'tenant storage location has a missing or invalid value')
    require(bool(OCI_ENDPOINT.fullmatch(raw['endpoint'])) and bool(OCI_BUCKET.fullmatch(raw['bucket'])),
            'tenant storage location must name an OCI compatibility endpoint and a dedicated bucket')
    return Credentials(**raw, region=SIGNING_REGION)


@dataclass(frozen=True)
class TenantStorage:
    database: str
    source: Credentials = field(repr=False)
    original: Credentials | None = field(repr=False)
    drills: dict[str, Credentials] = field(repr=False)

    def capture_bucket(self, filestore: Path) -> bucket.TenantBucket:
        return bucket.TenantBucket(bucket.DirectoryBucket(filestore), bucket.S3BucketSource.from_credentials(self.source),
                                   STORAGE_CODE)

    def original_bucket(self) -> bucket.S3BucketSource:
        require(self.original is not None, 'no original attachment bucket is configured for this tenant')
        return bucket.S3BucketSource.from_credentials(self.original)


def _location_id(credentials: Credentials) -> tuple[str, str]:
    return credentials.endpoint, credentials.bucket


def _one(raw: object) -> TenantStorage:
    require(isinstance(raw, dict) and {'database', 'source'} <= raw.keys()
            and raw.keys() <= {'database', 'source', 'original', 'drills'}, 'tenant storage binding is malformed')
    require(isinstance(raw['database'], str), 'tenant storage database must be text')
    database = validate_db_name(raw['database'])
    drills = raw.get('drills', {})
    require(isinstance(drills, dict), 'tenant storage drill binding is malformed')
    for name in drills:
        validate_db_name(name)
        require('scratch' in name.lower() and name != database,
                'tenant storage drill binding must name an isolated scratch database')
    return TenantStorage(database, _location(raw['source']),
                         _location(raw['original']) if 'original' in raw else None,
                         {name: _location(value) for name, value in drills.items()})


def _unique_json(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value = dict(pairs)
    require(len(value) == len(pairs), 'tenant storage configuration has a repeated JSON key')
    return value


def _load_config(path: Path) -> dict[str, TenantStorage]:
    try:
        require(path.is_absolute() and path.resolve() == path,
                'tenant storage configuration must be an absolute path without links')
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, encoding='utf-8') as handle:
            info = os.fstat(handle.fileno())
            require(stat.S_ISREG(info.st_mode) and not info.st_mode & 0o077 and info.st_uid in {0, os.geteuid()},
                    'tenant storage configuration must be a private operator-owned file')
            raw = json.load(handle, object_pairs_hook=_unique_json)
    except (ValueError, OSError, RuntimeError):
        raise BackupError('tenant storage configuration is unreadable or malformed') from None
    require(isinstance(raw, dict) and set(raw) == {'schema_version', 'tenants'}
            and type(raw['schema_version']) is int and raw['schema_version'] == 1
            and isinstance(raw['tenants'], dict), 'tenant storage configuration is malformed')
    tenants = {require_tenant(name): _one(value) for name, value in raw['tenants'].items()}
    live = set()
    drills = set()
    databases = set()
    for binding in tenants.values():
        require(binding.database not in databases, 'tenant storage registry databases must be unique')
        databases.add(binding.database)
        current_live = {_location_id(value) for value in (binding.source, binding.original) if value is not None}
        require(live.isdisjoint(current_live), 'tenant storage buckets must be dedicated to a single tenant')
        live.update(current_live)
        for credentials in binding.drills.values():
            location = _location_id(credentials)
            require(location not in drills, 'each drill requires an isolated attachment bucket')
            drills.add(location)
    require({endpoint for endpoint, _ in drills}.isdisjoint(endpoint for endpoint, _ in live),
            'each drill requires an isolated attachment bucket on a distinct OCI endpoint')
    return tenants


def tenant_storage(tenant: str, database: str, environ: Mapping[str, str]) -> TenantStorage | None:
    path = environ.get(CONFIG_ENV)
    if path is None:
        return None
    require(bool(path.strip()), 'tenant storage configuration path must not be blank')
    binding = _load_config(Path(path)).get(tenant)
    if binding is not None:
        require(binding.database == database, 'tenant storage binding disagrees with the tenant registry')
    return binding


def drill_shell(env: Mapping[str, str]) -> Path:
    path = Path(env.get(DRILL_SHELL_ENV, ''))
    try:
        require(path.is_absolute() and path.resolve() == path, 'an absolute isolated Odoo drill shell is required')
        info = path.stat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid in {0, os.geteuid()} and not info.st_mode & 0o022
                and os.access(path, os.X_OK), 'the isolated Odoo drill shell must be an operator-owned executable')
    except (OSError, RuntimeError):
        raise BackupError('the isolated Odoo drill shell is unavailable') from None
    return path


def verify_odoo_bucket(
    shell: Path, database: str, binding: str, target: Credentials, expected: int, runner: Callable,
) -> None:
    settings = {
        'database': database, 'binding': binding, 'code': STORAGE_CODE, 'bucket': target.bucket, 'expected': expected,
        'options': dict(PROVISIONED_OPTIONS, endpoint_url=target.endpoint, key=target.access_key, secret=target.secret_key),
    }
    # The operator shell is configured with the matching Odoo release and scratch PostgreSQL connection.
    # Its sandbox permits the scratch PostgreSQL connection and the supplied isolated OCI host only.
    env = {name: os.environ[name] for name in ('PATH', 'LANG', 'LC_ALL', 'TZ') if name in os.environ}
    try:
        script = f'drill_storage_settings = {settings!r}\n' + DRILL_READBACK_SCRIPT.read_text(encoding='utf-8')
        with tempfile.TemporaryDirectory(prefix='liwan-odoo-drill-') as work:
            done = runner([str(shell), database, work, urlsplit(target.endpoint).hostname], input=script,
                          capture_output=True, text=True, shell=False, check=False,
                          timeout=DRILL_SHELL_TIMEOUT_SECONDS, env=env)
    except (OSError, subprocess.TimeoutExpired):
        raise BackupError('the isolated Odoo drill shell did not finish') from None
    require(done.returncode == 0 and done.stdout.splitlines().count(f'{ODOO_READBACK_MARKER} {expected}') == 1,
            'Odoo did not verify bound attachment bytes in the isolated drill bucket')


def storage_rows_from_dump(script: Path) -> list[tuple]:
    """Read the storage table, allowing an archive from before the OCA table existed."""
    content = script.read_text(encoding='utf-8')
    if any(line.startswith('COPY public.fs_storage (') for line in content.splitlines()):
        return list(copy_rows(script, 'fs_storage', STORAGE_COLUMNS))
    require('-- PostgreSQL database dump complete' in content.splitlines()
            and not any(line and not line.startswith(('--', 'SET ', 'SELECT ', '\\'))
                        for line in content.splitlines()),
            'the artifact storage listing is incomplete or malformed')
    return []


def require_storage_record(rows, expected: Credentials, *, require_runtime_keys: bool = False) -> None:
    """Check the database's provisioned record, using only operator credentials for I/O."""
    matching = [row for row in rows if row[0] == STORAGE_CODE]
    bad = 'the database storage binding disagrees with trusted tenant storage configuration'
    require(len(matching) == 1, bad)
    _, protocol, directory, raw_options, expand_environment = matching[0]
    try:
        options = json.loads(raw_options, object_pairs_hook=_unique_json)
    except (ValueError, TypeError, RecursionError):
        raise BackupError(bad) from None
    require(isinstance(options, dict) and protocol == 's3' and directory == expected.bucket
            and options.get('endpoint_url') == expected.endpoint and expand_environment in (False, None, 'f'), bad)
    require(options.keys() == {*PROVISIONED_OPTIONS, 'endpoint_url', 'key', 'secret'}
            and all(options[name] == value for name, value in PROVISIONED_OPTIONS.items()), bad)
    if require_runtime_keys:
        require(all(isinstance(options[field], str) and options[field].isascii()
                    and hmac.compare_digest(options[field], credential)
                    for field, credential in (('key', expected.access_key), ('secret', expected.secret_key))), bad)
