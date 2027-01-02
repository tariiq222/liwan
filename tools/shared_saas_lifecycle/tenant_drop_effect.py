# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Final deletion of one tenant's workspace: separate, idempotent, individually callable stages.

JSON on stdin and stdout like the other effects; a mutating stage asks the control plane for a permit
(`odoo_effect.permit`) before its first change. The control plane never lets this process derive a target:
every name comes from `plan`, and the plan is refused unless `planDigest` equals the SHA-256 of its canonical
JSON (sorted keys, no whitespace, non-ASCII kept as UTF-8; the plan holds strings, integers, booleans and
lists only).

Each stage observes first, treats "already absent" as done, acts, observes again and returns evidence made of
states and counts. Nothing returned or logged holds a secret, a file name below a removed root or file content.
`dryRun: true` runs every check of a stage, reports what it would do and changes nothing.

The reservation files under `<stateDir>/reservations/` are never touched: they are the tombstone that keeps the
name from being reused. See docs/operations/tenant-deletion-effects.md for the stage contracts.

A release keeps a copy of every workspace beside it (`deploy/release/databases.py`). The copies of this tenant go with what they
were made from, by the names derived from `plan.database` and never from a record of the release: a copy that no record names
goes too. `verify` lists which of the kinds it knows are left once the live database is gone.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import stat
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

from deploy.backup.errors import BackupError, RestoreBusyError
from deploy.backup.tenant_restore import WORK_DIRECTORY_PREFIX as RESTORE_WORK_PREFIX
from deploy.release import databases as release_copies
from deploy.release.tenant_postgres import AI_DATABASE, session_role
from deploy.restore.record import replacement_path
from deploy.restore.stack import RuntimeConfig, Stack
from deploy.restore.workspace_copy import (
    STATUS_CONTAINER_MARK,
    CopyNames,
    WorkspaceCopy,
    workspace_lifecycle_lock,
)
from tools.shared_saas_lifecycle import tenant_drop_files as files
from tools.shared_saas_lifecycle.odoo_effect import (
    MAX_OUTPUT,
    TENANT_DB_ROLE,
    TENANT_MARKER_PARAMETER,
    EffectError,
    no_symlink,
    permit,
    validate_host,
)

STAGES = ('verify', 'stamp_marker', 'drop_database', 'remove_filestore', 'remove_restore_copies', 'purge_local_backups', 'remove_side_files')
MUTATING_STAGES = frozenset(STAGES) - {'verify'}

DATABASE_IDENTIFIER = re.compile(r'^[a-z][a-z0-9_]{0,62}$')
TENANT_ID = re.compile(r'^[a-z][a-z0-9_-]{0,62}$')
UUID = re.compile(r'^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$')
SHA256 = re.compile(r'^[a-f0-9]{64}$')
LIVE_SEGMENT = re.compile(r'(?:^|_)(odoo19|production|prod|postgres|template0|template1)(?:_|$)')
BLOCKED_DATABASES = frozenset({'postgres', 'template0', 'template1', 'odoo19', 'production', 'liwan_dev', AI_DATABASE})

PLAN_KEYS = frozenset({'schemaVersion', 'requestId', 'controlTenantId', 'tenantId', 'database', 'filestore', 'host',
                       'customerName', 'controlPlaneDatabase', 'restoreCopies', 'backupIds'})
CONFIG_KEYS = frozenset({'schemaVersion', 'projectName', 'composeFile', 'envFile', 'stateDir', 'domainSuffix'})
OPTIONAL_CONFIG_KEYS = frozenset({'aiEgressDir'})
SERVICES = {'tenant': ('db', 'odoo'), 'restore': ('restore-db', 'restore-odoo')}
FENCE_WAIT_SECONDS = 30
# The copies of a workspace beside the live one, by the word `verify` reports each with, and how each name follows from the
# database's. The removal and the proof both walk these tables: a new kind of copy is one row. Not so the `liwan_copy_*` of
# `deploy.restore prepare`: it is a template database, which the plain DROP of `Backend.drop_database` cannot remove
# (`drop_template_script` of `deploy/backup/tenant_restore.py` can). It is proof-only below: `discard --copy` owns its identity checks and removal.
DATABASE_COPIES = {'release_snapshot': release_copies.snapshot_name}
FILESTORE_COPIES = {
    'filestore_pre': lambda database: database + release_copies.FILESTORE_SNAPSHOT_SUFFIX,
    'filestore_failed': lambda database: database + release_copies.FILESTORE_FAILED_SUFFIX,
}
RELEASE_OWNER = 0  # the release command runs as root; tests name their own account
MAX_COPIES_MARKER = 65536

# Non-secret refusal codes that may cross the boundary; anything else is reported as `tenant_drop_failed`.
ERROR_CODES = frozenset({
    'input_invalid', 'runtime_invalid', 'plan_invalid', 'plan_digest_mismatch', 'operation_unavailable',
    'database_name_invalid', 'database_filestore_mismatch', 'database_blocklisted', 'database_is_restore_copy',
    'database_is_control_plane', 'host_invalid',
    'identity_query_failed', 'identity_base_url_mismatch', 'identity_base_url_not_frozen', 'identity_profile_count',
    'identity_profile_mode', 'identity_company_mismatch', 'identity_marker_missing', 'identity_marker_mismatch',
    'restore_target_invalid', 'backup_id_invalid', 'database_missing', 'database_fence_unproven',
    'restore_copy_unreadable', 'restore_copy_marker_missing', 'restore_copy_marker_mismatch', 'restore_copy_unbound',
    'workspace_restore_copy_requires_discard', 'workspace_restore_probe_failed',
    'workspace_restore_busy',
    'backup_tenant_mismatch',
    'database_command_failed', 'database_fence_failed', 'database_drop_failed', 'database_still_present',
    'files_command_failed', 'files_still_present',
    'path_invalid', 'path_symlink', 'name_invalid', 'filestore_ambiguous', 'remove_failed',
    'authority_lost',
})


def canonical_plan_digest(plan):
    text = json.dumps(plan, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _is_plain_list(value):
    return isinstance(value, list) and len(set(value)) == len(value) and all(isinstance(item, str) for item in value)


def validate_plan(plan, digest, config):
    """The plan as the control plane sealed it, or an `EffectError`; checks shape, digest and every name."""
    if not isinstance(digest, str) or not SHA256.fullmatch(digest):
        raise EffectError('plan_invalid')
    if not isinstance(plan, dict) or set(plan) != PLAN_KEYS or plan['schemaVersion'] != 1:
        raise EffectError('plan_invalid')
    try:
        actual = canonical_plan_digest(plan)
    except (TypeError, ValueError):
        raise EffectError('plan_invalid') from None
    if actual != digest:
        raise EffectError('plan_digest_mismatch')
    strings = ('requestId', 'controlTenantId', 'tenantId', 'database', 'filestore', 'host', 'customerName', 'controlPlaneDatabase')
    if not all(isinstance(plan[key], str) for key in strings):
        raise EffectError('plan_invalid')
    if not UUID.fullmatch(plan['requestId']) or not UUID.fullmatch(plan['controlTenantId']) or not TENANT_ID.fullmatch(plan['tenantId']):
        raise EffectError('plan_invalid')
    if not plan['customerName'].strip() or len(plan['customerName']) > 200:
        raise EffectError('plan_invalid')
    if not DATABASE_IDENTIFIER.fullmatch(plan['controlPlaneDatabase']):
        raise EffectError('plan_invalid')
    try:
        validate_host(plan['host'], config['domainSuffix'])
    except EffectError:
        raise EffectError('host_invalid') from None
    if not _is_plain_list(plan['restoreCopies']) or not _is_plain_list(plan['backupIds']):
        raise EffectError('plan_invalid')
    for name in plan['restoreCopies']:
        try:
            validate_database_name(name, plan['controlPlaneDatabase'])
        except EffectError:
            raise EffectError('restore_target_invalid') from None
    if plan['database'] in plan['restoreCopies']:
        raise EffectError('database_is_restore_copy')
    if not all(UUID.fullmatch(name) for name in plan['backupIds']):
        raise EffectError('backup_id_invalid')
    return plan


def validate_database_name(database, control):
    """The one name guard, for the tenant database and for every restore copy: a plain identifier that is neither
    a protected database nor the control-plane database. The name never says whether a database is live or a copy."""
    if not isinstance(database, str) or not DATABASE_IDENTIFIER.fullmatch(database):
        raise EffectError('database_name_invalid')
    if database == control or database.startswith(control + '_') or database.endswith('_' + control) or ('_' + control + '_') in database:
        raise EffectError('database_is_control_plane')
    if database in BLOCKED_DATABASES or LIVE_SEGMENT.search(database):
        raise EffectError('database_blocklisted')
    return database


def validate_tenant_database(plan):
    """The name guards of a TENANT drop. Nothing about the database content is read here."""
    database = plan['database']
    if not DATABASE_IDENTIFIER.fullmatch(plan['filestore']):
        raise EffectError('database_name_invalid')
    validate_database_name(database, plan['controlPlaneDatabase'])
    if database != plan['filestore']:
        raise EffectError('database_filestore_mismatch')
    return database


def nfc(value):
    return unicodedata.normalize('NFC', value)


IDENTITY_SQL = (
    "SELECT json_build_object("
    "'params', COALESCE((SELECT json_object_agg(key, value) FROM ir_config_parameter WHERE key IN "
    "('web.base.url', 'web.base.url.freeze', '" + TENANT_MARKER_PARAMETER + "')), '{}'::json), "
    "'profileCount', (SELECT count(*) FROM liwan_tenant_profile), "
    "'profiles', COALESCE((SELECT json_agg(json_build_object('mode', p.commercial_mode, 'source', p.entitlement_source, 'company', c.name)) "
    "FROM liwan_tenant_profile p LEFT JOIN res_company c ON c.id = p.root_company_id), '[]'::json))::text"
)


def evaluate_identity(snapshot, plan):
    """Facts read back from the tenant database, and the first refusal code they imply (or None).

    The marker is the strong identity. The company name is a reported fact: it only decides when the marker is
    absent and a marker is being stamped (`require_company`, see `stamp_marker`); a company renamed inside the
    tenant, or a commercial name that differs from the provisioning name, never blocks a deletion whose marker matches.
    """
    params = snapshot['params']
    profiles = snapshot['profiles']
    single = snapshot['profileCount'] == 1 and len(profiles) == 1
    profile = profiles[0] if single else None
    marker = params.get(TENANT_MARKER_PARAMETER)
    checks = {
        'baseUrl': params.get('web.base.url') == 'https://' + plan['host'],
        'baseUrlFrozen': params.get('web.base.url.freeze') == 'True',
        'profileCount': snapshot['profileCount'],
        'profile': bool(profile and profile['mode'] == 'saas' and profile['source'] == 'control_plane'),
        'company': bool(profile and isinstance(profile['company'], str) and nfc(profile['company']) == nfc(plan['customerName'])),
        'marker': 'missing' if marker is None else 'match' if marker == plan['controlTenantId'] else 'mismatch',
    }
    if not checks['baseUrl']:
        code = 'identity_base_url_mismatch'
    elif not checks['baseUrlFrozen']:
        code = 'identity_base_url_not_frozen'
    elif not single:
        code = 'identity_profile_count'
    elif not checks['profile']:
        code = 'identity_profile_mode'
    elif checks['marker'] == 'missing':
        code = 'identity_marker_missing'
    elif checks['marker'] == 'mismatch':
        code = 'identity_marker_mismatch'
    else:
        code = None
    return code, checks


MARKER_SQL = 'SELECT value FROM ir_config_parameter WHERE key = ' + "'" + TENANT_MARKER_PARAMETER + "'"


class Backend:
    """What the stages need from the runtime: SQL by service and the container-side file operation.

    `psql(service, database, sql)` returns stdout of a single-line-per-row, unaligned, tuples-only run and
    raises `database_command_failed`; `filestore(service, payload)` runs `tenant_drop_files.run` where the
    files live and returns its evidence. The database observations and the drop below are built on `psql`; the provision
    cleanup (`provision_cleanup_effect.py`) uses the same ones.
    """

    def psql(self, service, database, sql):
        raise NotImplementedError

    def data_dir(self, service):
        """The Odoo data directory the file operation of this service runs in."""
        raise NotImplementedError

    def filestore(self, service, payload):
        raise NotImplementedError

    def workspace_restore_helpers(self, names):
        """Whether any helper of this copy remains; an unsupported probe never proves absence."""
        message = 'workspace_restore_probe_failed'
        raise EffectError(message)

    def database_state(self, service, database):
        """None when absent, else `{allow, stamp}` read from the maintenance database (works while fenced)."""
        sql = ("SELECT datallowconn::text || '|' || COALESCE(shobj_description(oid, 'pg_database'), '') "
               'FROM pg_database WHERE datname = ' + quote_literal(database))
        value = self.psql(service, 'postgres', sql).strip('\n')
        if not value:
            return None
        allow, _, stamp = value.partition('|')
        if allow not in ('true', 'false'):
            raise EffectError('database_command_failed')
        return {'allow': allow == 'true', 'stamp': stamp}

    def exists(self, service, database):
        return self.database_state(service, database) is not None

    def sessions(self, service, database):
        sql = 'SELECT count(*) FROM pg_stat_activity WHERE datname = ' + quote_literal(database) + ' AND pid <> pg_backend_pid()'
        value = self.psql(service, 'postgres', sql).strip()
        if not value.isdigit():
            raise EffectError('database_command_failed')
        return int(value)

    def drop_database(self, service, database, dry_run):
        """Observe, drop with FORCE, observe again. Returns the evidence of one database."""
        if not self.exists(service, database):
            return {'state': 'absent', 'sessionsTerminated': 0}
        sessions = self.sessions(service, database)
        if dry_run:
            return {'state': 'would_drop', 'sessionsTerminated': sessions}
        try:
            self.psql(service, 'postgres', f'DROP DATABASE {quote_identifier(database)} WITH (FORCE)')
        except EffectError:
            raise EffectError('database_drop_failed') from None
        if self.exists(service, database):
            raise EffectError('database_still_present')
        return {'state': 'dropped', 'sessionsTerminated': sessions}


PSQL_FLAGS = ['-X', '-q', '-At', '-v', 'ON_ERROR_STOP=1']


def _run(args, stdin, timeout, error_code):
    try:
        done = subprocess.run(args, input=stdin.encode('utf-8'), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise EffectError(error_code) from None
    if done.returncode != 0 or len(done.stdout) > MAX_OUTPUT:
        raise EffectError(error_code)
    return done.stdout.decode('utf-8')


def _parse_files_output(output):
    try:
        value = json.loads(output)
    except ValueError:
        raise EffectError('files_command_failed') from None
    if not isinstance(value, dict):
        raise EffectError('files_command_failed')
    if set(value) == {'refused'}:
        code = value['refused']
        raise EffectError(code if code in ERROR_CODES else 'files_command_failed')
    return value


class ComposeBackend(Backend):
    """The shared Compose project: `docker compose exec` into db/restore-db and odoo/restore-odoo."""

    def __init__(self, config, data_dir=files.CONTAINER_DATA_DIR):
        self._data_dir = data_dir
        self.runtime = RuntimeConfig(config['projectName'], Path(config['composeFile']), Path(config['envFile']), Path(config['stateDir']))
        self.base = ['docker', 'compose', '--project-name', config['projectName'], '--env-file', config['envFile'],
                     '--file', config['composeFile'], '--profile', 'restore']

    def psql(self, service, database, sql):
        # The role follows the database: the admin role in `postgres` only, the owning role in a tenant database,
        # over the container's local socket like the admin session (no password on any command line).
        args = self.base + ['exec', '-T', '-e', 'PGCLIENTENCODING=UTF8', service, 'psql', '-U', session_role(database), '-d', database] + PSQL_FLAGS
        return _run(args, sql, 180, 'database_command_failed')

    def data_dir(self, service):
        return self._data_dir

    def filestore(self, service, payload):
        source = Path(files.__file__).read_text(encoding='utf-8')
        args = self.base + ['exec', '-T', service, '/opt/venv/bin/python', '-c', source]
        return _parse_files_output(_run(args, json.dumps(payload), 300, 'files_command_failed'))

    def workspace_restore_helpers(self, names):
        # The owning survey only lists containers, including stopped ones. It refuses an incomplete project list.
        stack = Stack(self.runtime, subprocess.run, container_mark=STATUS_CONTAINER_MARK)
        try:
            return bool(WorkspaceCopy(names, stack, tenant=None).containers())
        except (BackupError, OSError):
            message = 'workspace_restore_probe_failed'
            raise EffectError(message) from None


class LocalBackend(Backend):
    """A server and data directories reachable from this process (tests, and an operator running on the host)."""

    def __init__(self, psql_argv, data_dirs, restore_helpers=None):
        self.psql_argv, self.data_dirs = psql_argv, data_dirs
        self.restore_helpers = restore_helpers

    def psql(self, service, database, sql):
        argv = list(self.psql_argv[service])
        argv[argv.index('-U') + 1] = session_role(database)
        return _run(argv + ['-d', database] + PSQL_FLAGS, "SET client_encoding TO 'UTF8';\n" + sql, 180, 'database_command_failed')

    def data_dir(self, service):
        return str(self.data_dirs[service])

    def filestore(self, service, payload):
        return _parse_files_output(json.dumps(files.run(payload)))

    def workspace_restore_helpers(self, names):
        if self.restore_helpers is None:
            message = 'workspace_restore_probe_failed'
            raise EffectError(message)
        return self.restore_helpers(names)


def quote_literal(value):
    if not isinstance(value, str) or '\x00' in value:
        raise EffectError('input_invalid')
    return "'" + value.replace("'", "''") + "'"


def quote_identifier(value):
    if not isinstance(value, str) or not DATABASE_IDENTIFIER.fullmatch(value):
        raise EffectError('database_name_invalid')
    return '"' + value + '"'


def directory_present(path):
    path = Path(path)
    if path.is_symlink():
        raise EffectError('path_symlink')
    return path.exists()


def run_local(operation, *args):
    try:
        return operation(*args)
    except files.FileRefused as refusal:
        code = str(refusal)
        raise EffectError(code if code in ERROR_CODES else 'path_invalid') from None
    except OSError:
        raise EffectError('remove_failed') from None


class TenantDrop:
    """The six stages over one validated plan. `permit_fn` and `clock` are seams for tests."""

    def __init__(self, request, backend, permit_fn=permit, sleep=time.sleep):
        self.request = request
        config = request['config']
        self.config = config
        self.plan = validate_plan(request.get('plan'), request.get('planDigest'), config)
        self.dry_run = request.get('dryRun', False)
        if type(self.dry_run) is not bool:
            raise EffectError('input_invalid')
        self.backend, self.permit, self.sleep = backend, permit_fn, sleep
        self._permitted = set()
        self.state_dir = Path(config['stateDir'])
        self.ai_egress_dir = Path(config['aiEgressDir']) if config.get('aiEgressDir') else None

    # ---- shared helpers -------------------------------------------------------------------------------

    def _permit(self, stage):
        """One permit per mutating stage, asked before its first change and never for a dry run."""
        if not self.dry_run and stage not in self._permitted:
            database = validate_tenant_database(self.plan)
            self._require_no_workspace_restore_copy(database)
            self.permit(stage)
            self._require_no_workspace_restore_copy(database)
            self._permitted.add(stage)

    @property
    def stamp(self):
        """Readable from outside the database: this request and this exact plan."""
        return f"liwan-drop {self.plan['requestId']} {self.request['planDigest']}"

    def _read_identity(self, database):
        try:
            snapshot = json.loads(self.backend.psql('db', database, IDENTITY_SQL))
            if not isinstance(snapshot, dict) or set(snapshot) != {'params', 'profileCount', 'profiles'}:
                raise ValueError()
            if not isinstance(snapshot['params'], dict) or type(snapshot['profileCount']) is not int:
                raise ValueError()
            if not isinstance(snapshot['profiles'], list) or not all(isinstance(row, dict) and set(row) == {'mode', 'source', 'company'} for row in snapshot['profiles']):
                raise ValueError()
        except EffectError:
            raise EffectError('identity_query_failed') from None
        except (ValueError, TypeError):
            raise EffectError('identity_query_failed') from None
        return snapshot

    def _fence(self, service, database, quoted):
        """Close the database to new sessions the way tenant provisioning closes it, then end the open ones."""
        # ALLOW_CONNECTIONS false comes first: it is the state `_prove_identity` resumes from (with the stamp). A run killed
        # after any later statement therefore never leaves a database whose identity can no longer be read as `odoo`.
        statements = (
            f'ALTER DATABASE {quoted} WITH ALLOW_CONNECTIONS false',
            f'REVOKE CONNECT ON DATABASE {quoted} FROM PUBLIC',
            f'REVOKE CONNECT ON DATABASE {quoted} FROM {quote_identifier(TENANT_DB_ROLE)}',
            'SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE datname = ' + quote_literal(database) + ' AND pid <> pg_backend_pid()',
        )
        try:
            self.backend.psql(service, 'postgres', ';\n'.join(statements))
        except EffectError:
            raise EffectError('database_fence_failed') from None
        deadline = time.monotonic() + FENCE_WAIT_SECONDS
        while self.backend.sessions(service, database):
            if time.monotonic() >= deadline:
                raise EffectError('database_fence_failed')
            self.sleep(0.2)

    def _files(self, service, name, dry_run):
        # The stack that serves tenants always has a filestore root; the restore stack has none until its first restore.
        payload = files.filestore_payload(self.backend.data_dir(service), name, self.plan['requestId'], dry_run, root_required=service == 'odoo')
        return self.backend.filestore(service, payload)

    def _remove_filestores(self, service, names, stage):
        """Observe every name (dry), permit, rename and remove each, observe all again; the evidence by name. A name that is refused
        (a link, an ambiguous twin) refuses before the first removal. The same call serves a dry run."""
        evidence = {name: self._files(service, name, dry_run=True) for name in names}
        present = [name for name in names if evidence[name]['state'] != 'absent']
        if not present or self.dry_run:
            return evidence
        self._permit(stage)
        for name in present:
            evidence[name] = self._files(service, name, dry_run=False)
        if any(self._files(service, name, dry_run=True)['state'] != 'absent' for name in names):
            raise EffectError('files_still_present')
        return evidence

    def _remove_tree(self, parent, name, pattern, stage):
        if not directory_present(parent):
            return {'state': 'absent', 'files': 0, 'directories': 0, 'bytes': 0, 'exportFiles': 0}
        args = (parent, name, pattern, self.plan['requestId'])
        seen = run_local(files.remove_tree, *args, True)
        if seen['state'] == 'absent' or self.dry_run:
            return seen
        self._permit(stage)
        done = run_local(files.remove_tree, *args, False)
        if run_local(files.remove_tree, *args, True)['state'] != 'absent':
            raise EffectError('files_still_present')
        return done

    def _remove_file(self, parent, name, stage):
        if not directory_present(parent):
            return {'state': 'absent'}
        seen = run_local(files.remove_file, parent, name, True)
        if seen['state'] == 'absent' or self.dry_run:
            return seen
        self._permit(stage)
        done = run_local(files.remove_file, parent, name, False)
        if run_local(files.remove_file, parent, name, True)['state'] != 'absent':
            raise EffectError('files_still_present')
        return done

    # ---- stages ---------------------------------------------------------------------------------------

    def _identity(self, database):
        """The first refusal code and the facts of a database that accepts connections."""
        return evaluate_identity(self._read_identity(database), self.plan)

    def _prove_identity(self, database):
        """What is known about the tenant database, or a refusal. Used by `verify` and twice by the drop.

        Returns None when absent, `{'fenced': True}` when a previous run of THIS request and plan fenced it (the
        stamp is readable from the maintenance database, so identity was proven before the fence), else the facts.
        A stamp on a database that still accepts connections never bypasses the identity read.
        """
        state = self.backend.database_state('db', database)
        if state is None:
            return None
        if not state['allow']:
            if state['stamp'] != self.stamp:
                raise EffectError('database_fence_unproven')
            return {'fenced': True}
        code, checks = self._identity(database)
        if code:
            raise EffectError(code)
        return {'fenced': False, 'checks': checks}

    def verify(self):
        """Cheap and read-only: one verdict (`ok`, `refused` or `absent`) with the facts that decided it.

        `ok` means a drop would pass its identity gate now. A refusal is returned, not raised, so a caller can log
        every fact; name and plan errors still raise because nothing can be said about a database then. `absent` comes
        with `remaining`, the copies of the kinds `_remaining` looks for that this host still holds; only an empty list says
        that none of those kinds is left.
        """
        database = validate_tenant_database(self.plan)
        state = self.backend.database_state('db', database)
        if state is None:
            return {'database': database, 'verdict': 'absent', 'remaining': self._remaining(database)}
        if not state['allow']:
            if state['stamp'] == self.stamp:
                return {'database': database, 'verdict': 'ok', 'fenced': True}
            return {'database': database, 'verdict': 'refused', 'code': 'database_fence_unproven', 'fenced': True}
        code, checks = self._identity(database)
        if code:
            return {'database': database, 'verdict': 'refused', 'code': code, 'fenced': False, 'checks': checks}
        return {'database': database, 'verdict': 'ok', 'fenced': False, 'checks': checks}

    def _remaining(self, database):
        """One word for each kind of copy below that an absent workspace still has on this host, looked up by its exact name. What cannot
        be read raises, or for the release's work is reported as held: it never reads as nothing left."""
        try:
            entries = os.listdir(self.state_dir)
        except OSError:
            raise EffectError('path_invalid') from None
        filestores = {'filestore': database, **self._names(FILESTORE_COPIES, database)}
        held = {
            **{word: self.backend.exists('db', name) for word, name in self._names(DATABASE_COPIES, database).items()},
            **{word: self._files('odoo', name, dry_run=True)['state'] != 'absent' for word, name in filestores.items()},
            'restore_work': any(entry.startswith(f'{RESTORE_WORK_PREFIX}{database}-') for entry in entries),
            'release_work': release_copies.COPIES_DIRECTORY in entries and self._release_may_hold(database),
            **self._workspace_restore_parts(database, entries),
        }
        return [word for word, present in held.items() if present]

    def _workspace_restore_parts(self, database, entries=None):
        """Proof only; never feed a template copy to the plain database or filestore removal tables.

        The owning helper derives every name. A malformed state, dangling link or unfinished replacement is still
        retained evidence; no content is trusted to declare absence or to authorize deleting it. Only the documented
        `deploy.restore discard --copy` identity checks may authorize the operator's removal.
        """
        names = CopyNames(database)
        if entries is None:
            try:
                entries = os.listdir(self.state_dir)
            except OSError:
                message = 'path_invalid'
                raise EffectError(message) from None
        state_path = names.state_path(self.state_dir)
        helpers = self.backend.workspace_restore_helpers(names)
        if type(helpers) is not bool:
            message = 'workspace_restore_probe_failed'
            raise EffectError(message)
        return {
            'workspace_restore_database': self.backend.exists('db', names.database),
            'workspace_restore_filestore': self._files('odoo', names.database, dry_run=True)['state'] != 'absent',
            'workspace_restore_state': state_path.name in entries,
            'workspace_restore_state_pending': replacement_path(state_path).name in entries,
            'workspace_restore_work': any(entry.startswith(names.work_prefix) for entry in entries),
            'workspace_restore_helpers': helpers,
        }

    def _require_no_workspace_restore_copy(self, database):
        if any(self._workspace_restore_parts(database).values()):
            message = 'workspace_restore_copy_requires_discard'
            raise EffectError(message)

    @staticmethod
    def _names(copies, database):
        return {word: name_of(database) for word, name_of in copies.items()}

    def _release_may_hold(self, database):
        """Whether a marker of the release names this database, or the markers cannot be trusted or read."""
        try:
            directory = os.open(self.state_dir / release_copies.COPIES_DIRECTORY, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                if not release_copies.only_owner_writes(os.fstat(directory), RELEASE_OWNER):
                    return True
                # Another name is what a killed atomic write left: its run had copied nothing yet.
                markers = [name for name in os.listdir(directory) if name.endswith(release_copies.COPIES_MARKER_SUFFIX)]
                named = [release_copies.marked_databases(self._read_copies_marker(directory, name)) for name in markers]
            finally:
                os.close(directory)
        except (OSError, ValueError, RecursionError):  # the last one: JSON nested too deeply to parse
            return True
        return any(database in names for names in named)

    @staticmethod
    def _read_copies_marker(directory, name):
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        try:
            info = os.fstat(descriptor)
            if (not stat.S_ISREG(info.st_mode) or info.st_size > MAX_COPIES_MARKER
                    or not release_copies.only_owner_writes(info, RELEASE_OWNER)):
                raise ValueError('copies_marker_rejected')
            return json.loads(os.read(descriptor, MAX_COPIES_MARKER))
        finally:
            os.close(descriptor)

    def stamp_marker(self):
        """Backfill the control-tenant marker of an existing tenant that has none. Never overwrites a value.

        The other identity checks must pass first, and here the company name must match too: with no marker it is
        the only link between the database and the customer.
        """
        database = validate_tenant_database(self.plan)
        state = self.backend.database_state('db', database)
        if state is None:
            raise EffectError('database_missing')
        if not state['allow']:
            raise EffectError('database_fence_unproven')
        code, checks = self._identity(database)
        if code not in (None, 'identity_marker_missing'):
            raise EffectError(code)
        if checks['marker'] == 'match':
            return {'database': database, 'state': 'present', 'checks': checks}
        if not checks['company']:
            raise EffectError('identity_company_mismatch')
        if self.dry_run:
            return {'database': database, 'state': 'would_stamp', 'checks': checks}
        self._permit('stamp-marker')
        insert = ('INSERT INTO ir_config_parameter (key, value) VALUES (' + quote_literal(TENANT_MARKER_PARAMETER) + ', '
                  + quote_literal(self.plan['controlTenantId']) + ') ON CONFLICT (key) DO NOTHING')
        self.backend.psql('db', database, insert)
        again_code, again = self._identity(database)
        if again_code or again['marker'] != 'match':
            raise EffectError('identity_marker_mismatch' if again['marker'] == 'mismatch' else again_code or 'identity_query_failed')
        return {'database': database, 'state': 'stamped', 'checks': again}

    def drop_database(self):
        """The copies of the database go first, so a run killed in between resumes with the live database still there to prove
        the identity from. With no live database left, the copies go by their names."""
        database = validate_tenant_database(self.plan)
        self._require_no_workspace_restore_copy(database)
        copies = self._names(DATABASE_COPIES, database)
        absent = {'state': 'absent', 'sessionsTerminated': 0}
        proven = self._prove_identity(database)
        if self.dry_run:
            return {'database': database, **self.backend.drop_database('db', database, self.dry_run), 'copies': self._drop_copies(copies)}
        if proven is None and not any(self.backend.exists('db', name) for name in copies.values()):
            return {'database': database, **absent, 'copies': dict.fromkeys(copies, absent)}
        self._permit('drop-database')
        # Authority and database content are both current: prove again after the permit.
        proven = self._prove_identity(database)
        if proven is None:
            return {'database': database, **absent, 'copies': self._drop_copies(copies)}
        sessions = self.backend.sessions('db', database)
        if not proven['fenced']:
            self._stamp_database(database)
            self._fence('db', database, quote_identifier(database))
        dropped = self._drop_copies(copies)
        result = self.backend.drop_database('db', database, self.dry_run)
        if result['state'] == 'dropped':
            result['sessionsTerminated'] = max(result['sessionsTerminated'], sessions)
        return {'database': database, **result, 'copies': dropped}

    def _drop_copies(self, copies):
        return {word: self.backend.drop_database('db', name, self.dry_run) for word, name in copies.items()}

    def _stamp_database(self, database):
        """Written only after a full successful identity check: a fenced database can be resumed without a connection."""
        try:
            self.backend.psql('db', 'postgres', f'COMMENT ON DATABASE {quote_identifier(database)} IS {quote_literal(self.stamp)}')
        except EffectError:
            raise EffectError('database_fence_failed') from None

    def remove_filestore(self):
        """The live files and their copies, under one permit."""
        database = validate_tenant_database(self.plan)
        blocked = self.backend.exists('db', database)
        if blocked and not self.dry_run:
            raise EffectError('database_still_present')
        copies = self._names(FILESTORE_COPIES, database)
        evidence = self._remove_filestores('odoo', (database, *copies.values()), 'remove-filestore')
        return {'name': database, **({'blockedBy': 'database_still_present'} if blocked else {}),
                **evidence[database], 'copies': {word: evidence[name] for word, name in copies.items()}}

    def _prove_restore_copy(self, name):
        """A copy is dropped only when the marker inside it names THIS tenant (a restore carries the source's marker)."""
        state = self.backend.database_state('restore-db', name)
        if state is None:
            return False
        if not state['allow']:
            raise EffectError('restore_copy_unreadable')
        try:
            marker = self.backend.psql('restore-db', name, MARKER_SQL).strip('\n')
        except EffectError:
            raise EffectError('restore_copy_unreadable') from None
        if not marker:
            raise EffectError('restore_copy_marker_missing')
        if marker != self.plan['controlTenantId']:
            raise EffectError('restore_copy_marker_mismatch')
        return True

    def _backup_tenants(self, backup_id):
        """The tenant directories in the local backup's store, or None when that backup is not there."""
        backups = self.state_dir / 'backups'
        if not directory_present(backups):
            return None
        return run_local(files.backup_store_tenants, backups, backup_id)

    def _prove_restore_leftovers(self, name):
        """What is left of a restore copy whose database is gone is removed only when the gate's own record of that restore names a backup of
        THIS tenant (`restore-effects/<name>.json` holds the backup id the restore was made from; it is the one fact recorded there, and the
        record is removed last so a resumed run still has it). With no record, only a copy with nothing left is finished."""
        directory = self.state_dir / 'restore-effects'
        record = run_local(files.read_record, directory, name + '.json') if directory_present(directory) else None
        if record is None:
            leftovers = (self._files('restore-odoo', name, dry_run=True)['state'] != 'absent'
                         or (directory_present(self.state_dir / 'classifications')
                             and run_local(files.read_record, self.state_dir / 'classifications', name + '.json') is not None))
            if leftovers:
                raise EffectError('restore_copy_unbound')
            return
        backup_id = record.get('backupId')
        if (not isinstance(backup_id, str) or not files.UUID_NAME.fullmatch(backup_id)
                or self._backup_tenants(backup_id) != [self.plan['tenantId']]):
            raise EffectError('restore_copy_unbound')

    def remove_restore_copies(self):
        """Only the copies the plan lists, each matching the name rule AND bound to this tenant, all proven before anything is removed.

        A copy whose database exists must carry this tenant's marker. A copy whose database is already gone is finished by name (its
        files and side files) only when `_prove_restore_leftovers` binds it to this tenant, since there is nothing left to read the marker from.
        """
        present = {name: self._prove_restore_copy(name) for name in self.plan['restoreCopies']}
        for name, database_present in present.items():
            if not database_present:
                self._prove_restore_leftovers(name)
        copies = []
        for name, database_present in present.items():
            if database_present and not self.dry_run:
                self._permit('remove-restore-copies')
            copies.append({
                'name': name,
                'database': self.backend.drop_database('restore-db', name, self.dry_run),
                'filestore': self._remove_filestores('restore-odoo', (name,), 'remove-restore-copies')[name],
                'classification': self._remove_file(self.state_dir / 'classifications', name + '.json', 'remove-restore-copies'),
                'restoreEffect': self._remove_file(self.state_dir / 'restore-effects', name + '.json', 'remove-restore-copies'),
            })
        return {'copies': copies, 'count': len(copies)}

    def purge_local_backups(self):
        """Only backups whose store holds this tenant's directory and nothing else: all proven before the first one is removed."""
        for backup_id in self.plan['backupIds']:
            tenants = self._backup_tenants(backup_id)
            if tenants is not None and tenants != [self.plan['tenantId']]:
                raise EffectError('backup_tenant_mismatch')
        backups = [{'id': backup_id, **self._remove_tree(self.state_dir / 'backups', backup_id, files.UUID_NAME, 'purge-local-backups')}
                   for backup_id in self.plan['backupIds']]
        return {'backups': backups, 'count': len(backups)}

    def remove_side_files(self):
        """Credentials, classification and AI egress hosts. The reservation files stay: they are the tombstone."""
        database = validate_tenant_database(self.plan)
        result = {
            'credentials': self._remove_file(self.state_dir / 'credentials', database + '.json', 'remove-side-files'),
            'classification': self._remove_file(self.state_dir / 'classifications', database + '.json', 'remove-side-files'),
        }
        if self.ai_egress_dir is None:
            result['aiEgress'] = {'state': 'not_configured'}
        else:
            result['aiEgress'] = self._remove_file(self.ai_egress_dir, database + '.hosts', 'remove-side-files')
        return result

    def run(self, stage):
        if stage not in STAGES:
            raise EffectError('operation_unavailable')
        database = validate_tenant_database(self.plan)
        try:
            with workspace_lifecycle_lock(self.state_dir, CopyNames(database)):
                return {'stage': stage, 'dryRun': self.dry_run, **getattr(self, stage)()}
        except RestoreBusyError:
            code = 'workspace_restore_busy'
            raise EffectError(code) from None
        except (BackupError, OSError):
            code = 'workspace_restore_probe_failed'
            raise EffectError(code) from None


def validate_config(config):
    keys = set(config) if isinstance(config, dict) else set()
    if (not CONFIG_KEYS <= keys or keys - CONFIG_KEYS - OPTIONAL_CONFIG_KEYS or config['schemaVersion'] != 1
            or not re.fullmatch(r'liwan-(?:saas|shared)-[a-z0-9-]{3,48}', str(config['projectName']))
            or not isinstance(config['domainSuffix'], str)):
        raise EffectError('runtime_invalid')
    for key in ('composeFile', 'envFile', 'stateDir', 'aiEgressDir'):
        if key in config:
            if not isinstance(config[key], str):
                raise EffectError('runtime_invalid')
            try:
                no_symlink(config[key])
            except EffectError:
                raise EffectError('runtime_invalid') from None
    return config


def execute(request, backend=None, permit_fn=permit):
    """Validate the request and run its stage. `backend` defaults to the Compose project of the config."""
    if not isinstance(request, dict) or request.get('action') not in STAGES:
        raise EffectError('operation_unavailable')
    validate_config(request.get('config'))
    return TenantDrop(request, backend or ComposeBackend(request['config']), permit_fn).run(request['action'])


def classify_error(error):
    code = str(error) if isinstance(error, EffectError) else ''
    return code if code in ERROR_CODES else 'tenant_drop_failed'


def main(stdin=None, stdout=None):
    out = stdout or sys.stdout
    previous = {}
    try:
        raw = (stdin or sys.stdin).readline(MAX_OUTPUT + 1)
        if len(raw) > MAX_OUTPUT:
            raise EffectError('input_invalid')

        def terminate(_signum, _frame):
            raise EffectError('authority_lost')

        for signum in (signal.SIGTERM, signal.SIGINT):
            previous[signum] = signal.signal(signum, terminate)
        request = json.loads(raw)
        emit_result = {'result': execute(request)}
        status = 0
    except Exception as error:
        # Never disclose input, command output, paths or exception text: only an allowlisted code.
        emit_result, status = {'error_code': classify_error(error)}, 1
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
    print(json.dumps(emit_result, separators=(',', ':')), file=out, flush=True)
    return status


if __name__ == '__main__':
    sys.exit(main())
