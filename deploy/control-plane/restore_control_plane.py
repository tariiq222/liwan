# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Restore the control plane database from its newest backup and prove the copy.

One fact lives here: whether the newest ``control-plane`` artifact of the backup
pipeline restores into a NEW database and carries the billing truth it should. The
artifact is authenticated, decrypted and extracted by
:func:`deploy.backup.recover.fetch_artifact`, restored with ``pg_restore`` into a
database this run creates (an existing database is refused, never overwritten), then
read back (``--replace-empty`` is the one exception: a target that exists and is proven empty, such as the
empty ``liwan_control`` Compose creates with the volume of a new host, is set aside, checked and dropped first).
The decrypted artifact is removed when the run ends, on every exit path; only the record stays in the scratch root:

* row counts of the key tables (customers, subscriptions, orders, invoices, payment
  attempts and events, credit and debit notes, the outbox, the audit log, the tenant
  registry bindings, vendor accounts);
* the ``invoice_number_seq`` position, which must be ahead of the highest issued
  invoice number, or the next invoice would reuse a number a customer already holds;
* the highest ``schema_migrations`` version (``--expect-migration`` refuses a copy older
  than the control plane build that will run on it);
* the ``service_health_states`` execute ACL, the control roles, and the canonical
  grants on database and public-schema objects for the captured schema version;
* ``control_plane_state.restored_at`` is stamped with the restore time (``restore`` only), so a
  restored control plane commits no workspace deletion until the hold has passed again: the
  backup may predate a customer's withdrawal, and replaying that deletion would destroy a
  workspace the customer kept. A backup older than the table has no deletion to replay and
  is left unstamped (the record says so);
* with ``--compare-with``, equal table counts, invoice-sequence state and migration
  version against a source database. ACLs are checked against the canonical policy,
  not against the source.

The result is written atomically to ``control-plane-restore.json``. Exit codes follow
the other drills: 0 verified, 3 not verified, 2 refused. Nothing here starts the
control plane, re-points a worker, or contacts the payment provider: those steps, and
the reconciliation after a restore older than the loss, are in
``docs/operations/control-plane-backup-restore.md``. Credentials come from the libpq
environment (``PGPASSFILE``), never from an argument.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from deploy import s3_client
from deploy.backup import recover
from deploy.backup.artifact import (
    CONTENTS_MEMBER,
    DATABASE_MEMBER,
    MANIFEST_NAME,
    OBJECTS_DIRECTORY,
)
from deploy.backup.capture import (
    CONTROL_PLANE_SOURCE,
    RetentionPolicy,
    recovery_objectives,
)
from deploy.backup.control_drill_report import ControlExercise, control_exercise
from deploy.backup.dump import valid_database_oid, validate_db_name
from deploy.backup.errors import BackupError
from deploy.backup.keyring import keyring_from_environment
from deploy.backup.manifest import as_utc
from deploy.backup.store import build_store

if TYPE_CHECKING:
    from datetime import datetime
    from collections.abc import Callable, Mapping, Sequence

RECORD_NAME = 'control-plane-restore.json'
FETCHED_DIRECTORY = 'fetched'  # the decrypted artifact; removed when the run ends
OWNER_ROLE = 'liwan_control_owner'
APP_ROLE = 'liwan_control_app'
HEALTH_ROLE = 'liwan_control_health'
HEALTH_SIGNATURE = 'public.service_health_states(pg_catalog.timestamptz)'
SERVICE_HEALTH_MIGRATION = 77
RUNTIME_GRANTS_MIGRATION = 87
EXIT_OK = 0
EXIT_REFUSED = 2
EXIT_NOT_VERIFIED = 3
# The tables whose rows are billing truth or the means to reach it. A missing one fails
# the verification, so a dump of the wrong database cannot pass.
KEY_TABLES = (
    'tenants', 'customers', 'subscriptions', 'orders', 'invoices', 'invoice_lines',
    'invoice_adjustments', 'payment_attempts', 'payment_events', 'commercial_outbox',
    'audit_events', 'shared_registry_bindings', 'vendor_accounts',
)
_COUNTS_SQL = ', '.join(f"'{table}', (SELECT count(*) FROM {table})" for table in KEY_TABLES)
ROLES_VALID_SQL = f"""SELECT count(*) = 3 AND bool_and(
  NOT (r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolinherit OR r.rolreplication OR r.rolbypassrls)
  AND (r.rolcanlogin OR r.rolname = '{HEALTH_ROLE}')
  AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members WHERE member = r.oid))
  FROM pg_catalog.pg_roles r WHERE r.rolname IN ('{OWNER_ROLE}', '{APP_ROLE}', '{HEALTH_ROLE}')"""
RESTORE_PREFLIGHT_SQL = f"""SELECT ({ROLES_VALID_SQL}) AND EXISTS (
  SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = current_user AND rolsuper)"""
# Check direct ACLs against PostgreSQL defaults and the policy from schema_077.sql,
# schema_087.sql and control-database.sql, not against the source. The control roles
# cannot belong to other roles. An isolated database cannot have grants to outside
# roles; normal verification permits operator-managed database grants such as a
# dedicated backup login's CONNECT. Where there is no native ACL, use NULL rather
# than an empty array literal: aclexplode is strict and rejects zero-dimensional arrays.
PRIVILEGE_PARITY_SQL = f"""
  WITH public_ns AS (SELECT * FROM pg_catalog.pg_namespace WHERE nspname = 'public'),
  owner_role AS (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = '{OWNER_ROLE}'),
  owner_defaults AS (
    SELECT d.* FROM pg_catalog.pg_default_acl d JOIN owner_role r ON d.defaclrole = r.oid
     WHERE d.defaclnamespace = 0 OR d.defaclnamespace IN (SELECT oid FROM public_ns)
  ),
  default_scopes(kind, object_name, namespace, objtype) AS (
    SELECT 'default_global_function', 'global functions', 0::oid, 'f'::"char"
    UNION ALL
    SELECT kind, object_name, n.oid, objtype::"char" FROM public_ns n CROSS JOIN (VALUES
      ('default_table', 'public tables', 'r'),
      ('default_sequence', 'public sequences', 'S'),
      ('default_function', 'public functions', 'f')) AS public_defaults(kind, object_name, objtype)
  ),
  objects(kind, object_name, owner, acl, native_acl) AS (
    SELECT 'database', datname::text, datdba, datacl, pg_catalog.acldefault('d', datdba)
      FROM pg_catalog.pg_database WHERE datname = current_database()
    UNION ALL
    SELECT 'schema', nspname::text, nspowner, nspacl, pg_catalog.acldefault('n', nspowner) FROM public_ns
    UNION ALL
    SELECT CASE WHEN c.relkind = 'S' THEN 'sequence' WHEN c.relname = 'schema_migrations' THEN 'migrations' ELSE 'table' END,
           c.relname::text, c.relowner, c.relacl,
           pg_catalog.acldefault(CASE WHEN c.relkind = 'S' THEN 's' ELSE 'r' END::"char", c.relowner)
      FROM pg_catalog.pg_class c JOIN public_ns n ON c.relnamespace = n.oid
     WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
    UNION ALL
    SELECT 'column', pg_catalog.format('%I.%I', c.relname, a.attname), c.relowner, a.attacl, NULL::aclitem[]
      FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
      JOIN public_ns n ON c.relnamespace = n.oid WHERE a.attacl IS NOT NULL AND NOT a.attisdropped
    UNION ALL
    SELECT CASE WHEN p.oid = pg_catalog.to_regprocedure('{HEALTH_SIGNATURE}') THEN 'health_function' ELSE 'function' END,
           p.oid::regprocedure::text, p.proowner, p.proacl, pg_catalog.acldefault('f', p.proowner)
      FROM pg_catalog.pg_proc p JOIN public_ns n ON p.pronamespace = n.oid
    UNION ALL
    SELECT s.kind, s.object_name, r.oid, d.defaclacl,
           CASE WHEN s.namespace = 0 THEN pg_catalog.acldefault('f', r.oid) ELSE NULL::aclitem[] END
      FROM default_scopes s CROSS JOIN owner_role r
      LEFT JOIN owner_defaults d ON d.defaclnamespace = s.namespace AND d.defaclobjtype = s.objtype
    UNION ALL
    SELECT 'default_other', pg_catalog.format('default %s in namespace %s', d.defaclobjtype, d.defaclnamespace),
           d.defaclrole, d.defaclacl, NULL::aclitem[]
      FROM owner_defaults d WHERE NOT EXISTS (
        SELECT 1 FROM default_scopes s WHERE s.namespace = d.defaclnamespace AND s.objtype = d.defaclobjtype)
  ),
  runtime_rules(kind, grantee, privileges) AS (VALUES
    ('database', '{APP_ROLE}', ARRAY['CONNECT']),
    ('database', '{HEALTH_ROLE}', ARRAY['CONNECT']),
    ('schema', '{APP_ROLE}', ARRAY['USAGE']),
    ('schema', '{HEALTH_ROLE}', ARRAY['USAGE']),
    ('table', '{APP_ROLE}', ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE']),
    ('migrations', '{APP_ROLE}', ARRAY['SELECT']),
    ('sequence', '{APP_ROLE}', ARRAY['USAGE']),
    ('function', '{APP_ROLE}', ARRAY['EXECUTE']),
    ('health_function', '{APP_ROLE}', ARRAY['EXECUTE']),
    ('health_function', '{HEALTH_ROLE}', ARRAY['EXECUTE']),
    ('default_table', '{APP_ROLE}', ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE']),
    ('default_sequence', '{APP_ROLE}', ARRAY['USAGE']),
    ('default_function', '{APP_ROLE}', ARRAY['EXECUTE'])
  ),
  required_acl AS (
    SELECT o.kind, o.object_name, '{OWNER_ROLE}' AS grantee, a.privilege_type AS privilege, false AS grantable
      FROM objects o CROSS JOIN LATERAL pg_catalog.aclexplode(o.native_acl) a
     WHERE a.grantee = o.owner
       AND NOT (o.kind = 'database' AND mode.isolated AND a.privilege_type = 'CONNECT')
    UNION ALL
    SELECT o.kind, o.object_name, r.grantee, unnest(r.privileges), false
      FROM objects o JOIN runtime_rules r USING (kind)
     WHERE m.version >= {RUNTIME_GRANTS_MIGRATION} AND (o.kind <> 'database' OR NOT mode.isolated)
  ),
  -- PostgreSQL's legacy PUBLIC defaults and the documented pre-87 health grant are
  -- permitted but not required. The health function itself never permits PUBLIC execute.
  allowed_acl AS (
    TABLE required_acl
    UNION ALL
    SELECT o.kind, o.object_name, r.grantee, r.privilege, false
      FROM objects o JOIN (VALUES
        ('schema', 'PUBLIC', 'USAGE', NULL::integer, NULL::integer),
        ('function', 'PUBLIC', 'EXECUTE', NULL, {RUNTIME_GRANTS_MIGRATION}),
        ('default_global_function', 'PUBLIC', 'EXECUTE', NULL, {RUNTIME_GRANTS_MIGRATION}),
        ('health_function', '{HEALTH_ROLE}', 'EXECUTE', {SERVICE_HEALTH_MIGRATION}, {RUNTIME_GRANTS_MIGRATION})
      ) AS r(kind, grantee, privilege, since_version, before_version) USING (kind)
     WHERE (r.since_version IS NULL OR m.version >= r.since_version)
       AND (r.before_version IS NULL OR m.version < r.before_version)
  ),
  actual_acl AS (
    SELECT o.kind, o.object_name,
           CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_catalog.quote_ident(pg_catalog.pg_get_userbyid(a.grantee)) END AS grantee,
           a.privilege_type AS privilege, a.is_grantable AND a.grantee <> o.owner AS grantable
      FROM objects o CROSS JOIN LATERAL pg_catalog.aclexplode(COALESCE(o.acl, o.native_acl)) a
     WHERE o.kind <> 'database' OR mode.isolated OR a.grantee IN (0, o.owner)
       OR pg_catalog.pg_get_userbyid(a.grantee) IN ('{APP_ROLE}', '{HEALTH_ROLE}')
  )
  SELECT json_build_object(
    'owners_ok', NOT EXISTS (SELECT 1 FROM objects WHERE owner IS DISTINCT FROM (SELECT oid FROM owner_role))
      AND NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_shdepend s JOIN pg_catalog.pg_roles r ON r.oid = s.refobjid
         WHERE s.refclassid = 'pg_catalog.pg_authid'::regclass AND s.deptype = 'o'
           AND r.rolname IN ('{APP_ROLE}', '{HEALTH_ROLE}')),
    'unexpected', COALESCE((SELECT json_agg(d) FROM (TABLE actual_acl EXCEPT TABLE allowed_acl) d), '[]'::json),
    'missing', COALESCE((SELECT json_agg(d) FROM (TABLE required_acl EXCEPT TABLE actual_acl) d), '[]'::json))
"""
# The target counts as empty when it holds none of: a relation outside the system schemas (tables, views, sequences,
# materialized views, foreign tables, indexes and composite types are all pg_class rows), a user schema besides `public`,
# a function, a user-defined type (the row and array types of relations are not counted twice), an extension besides
# `plpgsql`, a large object, or a session besides the one asking. `pg_` is a reserved schema prefix (pg_catalog,
# pg_toast*, pg_temp_*), so no user schema can hide behind it. Roles and grants are not objects of the database and do not count.
_USER_NAMESPACE = "n.nspname <> 'information_schema' AND n.nspname NOT LIKE 'pg\\_%'"
EMPTINESS_COUNTS = ('relations', 'schemas', 'functions', 'types', 'extensions', 'large_objects', 'sessions')
EMPTINESS_SQL = f"""SELECT json_build_object(
  'relations', (SELECT count(*) FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                 WHERE {_USER_NAMESPACE}),
  'schemas', (SELECT count(*) FROM pg_catalog.pg_namespace n
               WHERE n.nspname <> 'public' AND {_USER_NAMESPACE}),
  'functions', (SELECT count(*) FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
                 WHERE {_USER_NAMESPACE}),
  'types', (SELECT count(*) FROM pg_catalog.pg_type t JOIN pg_catalog.pg_namespace n ON n.oid = t.typnamespace
             WHERE {_USER_NAMESPACE} AND t.typrelid = 0
               AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_type e
                                WHERE e.oid = t.typelem AND t.typcategory = 'A' AND e.typrelid <> 0)),
  'extensions', (SELECT count(*) FROM pg_catalog.pg_extension WHERE extname <> 'plpgsql'),
  'large_objects', (SELECT count(*) FROM pg_catalog.pg_largeobject_metadata),
  'sessions', (SELECT count(*) FROM pg_catalog.pg_stat_activity
                WHERE datname = pg_catalog.current_database() AND backend_type = 'client backend'
                  AND pid <> pg_catalog.pg_backend_pid()))"""


def database_exists_sql(name: str) -> str:
    return f"SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_database WHERE datname = '{name}')"


def _verification_sql(*, isolated: bool) -> str:
    # PostgreSQL reports PUBLIC as grantee OID 0. A NULL proacl uses the built-in function ACL.
    return f"""SELECT json_build_object(
  'tables', json_build_object({_COUNTS_SQL}),
  'invoice_sequence', (SELECT json_build_object('last_value', last_value, 'is_called', is_called) FROM invoice_number_seq),
  'latest_invoice_number', (SELECT max(number) FROM invoices),
  'highest_invoice_serial', (SELECT max(split_part(number, '-', 3)::bigint) FROM invoices),
  'migration', m.version,
  'control_roles_valid', ({ROLES_VALID_SQL}),
  'privilege_parity', ({PRIVILEGE_PARITY_SQL}),
  'service_health_states_acl', (
    SELECT json_build_object(
      'public_execute', EXISTS (
        SELECT 1 FROM pg_catalog.aclexplode(COALESCE(p.proacl, pg_catalog.acldefault('f', p.proowner)))
         WHERE grantee = 0 AND privilege_type = 'EXECUTE'),
      'app_execute', (SELECT pg_catalog.has_function_privilege(r.oid, p.oid, 'EXECUTE')
                        FROM pg_catalog.pg_roles r WHERE r.rolname = '{APP_ROLE}'))
      FROM pg_catalog.pg_proc p
     WHERE p.oid = pg_catalog.to_regprocedure('{HEALTH_SIGNATURE}')))
 FROM (SELECT max(version) AS version FROM schema_migrations) m
 CROSS JOIN (VALUES ({'true' if isolated else 'false'})) mode(isolated)"""


VERIFY_SQL = _verification_sql(isolated=False)
VERIFY_ISOLATED_SQL = _verification_sql(isolated=True)


class RestoreError(Exception):
    """The restore was refused or failed; no record claims a verified copy."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RestoreError(message)


def _connection(args: argparse.Namespace) -> list[str]:
    argv: list[str] = []
    for flag, value in (('-h', args.pg_host), ('-p', args.pg_port), ('-U', args.pg_user)):
        if value:
            argv += [flag, str(value)]
    return argv


def _run(runner: Callable[..., object], argv: list[str], what: str) -> str:
    completed = runner(argv, shell=False, check=False, capture_output=True, text=True)
    if getattr(completed, 'returncode', None) != 0:
        lines = (getattr(completed, 'stderr', '') or '').strip().splitlines()
        raise RestoreError(f'{what} failed: {lines[-1] if lines else "no error output"}')
    return getattr(completed, 'stdout', '') or ''


def _target(name: str) -> str:
    try:
        return validate_db_name(name)
    except BackupError as error:
        raise RestoreError(str(error)) from error


def require_database_only(artifact_dir: Path) -> None:
    """The control plane's artifact holds its database and no tenant objects.

    A control-plane capture is database-only (its ``CaptureSource.bucket`` is ``None``), so its
    contents half is the empty index: an artifact that carries object bytes is a tenant artifact
    under the wrong source, and a restore must read neither it nor its manifest.
    """
    contents = sorted(path.name for path in artifact_dir.iterdir())
    unexpected = [name for name in contents
                  if name not in (DATABASE_MEMBER, CONTENTS_MEMBER, MANIFEST_NAME, OBJECTS_DIRECTORY)]
    _require(
        not unexpected,
        f'the control plane artifact must hold only {DATABASE_MEMBER}, {CONTENTS_MEMBER} and '
        f'{MANIFEST_NAME}, not {unexpected}',
    )
    index = artifact_dir / CONTENTS_MEMBER
    _require(
        index.is_file() and not index.is_symlink() and index.read_bytes() == b'',
        f'the control plane artifact must carry an empty {CONTENTS_MEMBER}',
    )
    objects = artifact_dir / OBJECTS_DIRECTORY
    held = sorted(path.relative_to(objects).as_posix()
                  for path in objects.rglob('*') if path.is_file()) if objects.is_dir() else []
    _require(not held, f'the control plane artifact carries no tenant objects, not {held}')


def observe(args: argparse.Namespace, database: str, runner: Callable[..., object], *,
            isolated: bool = False) -> dict[str, object]:
    """Read the verification facts of one database."""
    sql = VERIFY_ISOLATED_SQL if isolated else VERIFY_SQL
    output = _run(runner, [args.psql, '-X', '-At', '-v', 'ON_ERROR_STOP=1', *_connection(args),
                           '-d', _target(database), '-c', sql], f'reading {database}')
    try:
        return json.loads(output)
    except ValueError as error:
        raise RestoreError(f'{database} answered with something that is not the verification JSON') from error


STAMP_PRESENT_SQL = "SELECT to_regclass('public.control_plane_state') IS NOT NULL"
STAMP_SQL = 'UPDATE control_plane_state SET restored_at = now() WHERE singleton = true'


def stamp_restored(args: argparse.Namespace, database: str, runner: Callable[..., object]) -> bool:
    """Record the restore time in the restored database; False when the backup predates the table."""
    connection = [args.psql, '-X', '-At', '-v', 'ON_ERROR_STOP=1', *_connection(args), '-d', _target(database)]
    if _run(runner, [*connection, '-c', STAMP_PRESENT_SQL], f'checking {database}').strip() != 't':
        return False
    _run(runner, [*connection, '-c', STAMP_SQL], f'stamping the restore time in {database}')
    return True


def checks_for(observed: Mapping[str, object], compare: Mapping[str, object] | None,
               expect_migration: int | None) -> dict[str, bool]:
    """Every verdict as a named boolean, so a failure says what failed."""
    sequence = observed['invoice_sequence']
    next_serial = int(sequence['last_value']) + (1 if sequence['is_called'] else 0)
    highest = observed['highest_invoice_serial']
    migration = observed['migration']
    health_acl = observed['service_health_states_acl']
    # Rehearsal restores the source before running forward migrations. Check each ACL
    # invariant once its migration exists, and never accept observed PUBLIC execute.
    if health_acl is None:
        health_acl_ok = migration is not None and migration < SERVICE_HEALTH_MIGRATION
    else:
        health_acl_ok = health_acl['public_execute'] is False and (
            health_acl['app_execute'] is True or (migration is not None and migration < RUNTIME_GRANTS_MIGRATION)
        )
    parity = observed['privilege_parity']
    checks = {
        'sequence_ahead_of_invoices': highest is None or next_serial > int(highest),
        'migrations_present': migration is not None,
        'migration_at_least_expected': expect_migration is None or (migration is not None and migration >= expect_migration),
        'control_roles_valid': observed['control_roles_valid'] is True,
        'canonical_ownership': parity['owners_ok'] is True,
        'canonical_grants': parity['unexpected'] == parity['missing'] == [],
        'service_health_states_acl': health_acl_ok,
    }
    if compare is not None:
        for field in ('tables', 'invoice_sequence', 'migration'):
            checks[f'{field}_equal_to_source'] = observed[field] == compare[field]
    return checks


def leftover_databases_sql(target: str) -> str:
    """The databases a --replace-empty run set aside under ``<target>_replace_<hex>`` and never put back."""
    pattern = target.replace('_', '\\_') + '\\_replace\\_%'
    return f"SELECT datname FROM pg_catalog.pg_database WHERE datname LIKE '{pattern}' ORDER BY datname"


def drop_if_empty(args: argparse.Namespace, target: str, runner: Callable[..., object]) -> bool:
    """Drop an existing target that is proven empty; False when there was none. Anything else is a refusal.

    The target is first renamed to a temporary name. PostgreSQL refuses the rename while any other session is
    connected, and once it is renamed nothing can connect to the old name, so no session can write between the proof
    and the drop. The proof is read from the renamed database, which is then dropped with a plain ``DROP DATABASE``
    (never ``FORCE``). If the proof or the drop fails, the database is renamed back and left as it was; if that
    rename also fails, the error names the temporary name so the operator can find the database. Any exit before
    the drop, a signal included, renames it back and then re-raises. When the target is absent but such a temporary
    database is left over, the run refuses naming it: the operator decides, the tool never creates a fresh target
    beside hidden data.
    """
    connection = [args.psql, '-X', '-At', '-v', 'ON_ERROR_STOP=1', *_connection(args)]
    admin = [*connection, '-d', 'postgres', '-c']
    exists = _run(runner, [*admin, database_exists_sql(target)], f'looking for {target}').strip()
    _require(exists in ('t', 'f'), f'looking for {target} answered with neither true nor false')
    if exists == 'f':
        _require(args.expect_existing_oid is None, 'the approved empty control database is absent')
        left = _run(runner, [*admin, leftover_databases_sql(target)], f'looking for leftovers of {target}').split()
        _require(not left, f'--replace-empty refuses: {target} is absent but {", ".join(left)} is left over from an '
                 f'interrupted run and may hold the original data; inspect it and rename it back to {target} or drop it')
        return False
    parked = f'{target}_replace_{uuid.uuid4().hex[:12]}'
    _run(runner, [*admin, f'ALTER DATABASE "{target}" RENAME TO "{parked}"'], f'setting {target} aside')
    try:
        if args.expect_existing_oid is not None:
            sql = f"SELECT oid FROM pg_database WHERE datname = '{parked}'"
            oid = _run(runner, [*admin, sql], 'checking the identity of the parked database').strip()
            _require(oid == str(args.expect_existing_oid), 'the approved empty control database was replaced')
        try:
            held = json.loads(_run(runner, [*connection, '-d', parked, '-c', EMPTINESS_SQL],
                                   f'checking that {target} is empty'))
            counts = {name: int(held[name]) for name in EMPTINESS_COUNTS}
        except (ValueError, KeyError, TypeError) as error:
            raise RestoreError(f'{target} answered the emptiness check with something unreadable') from error
        _require(not any(counts.values()),
                 f'--replace-empty refuses {target}: it is not empty ({counts["relations"]} relations, '
                 f'{counts["schemas"]} user schemas besides public, {counts["functions"]} functions, '
                 f'{counts["types"]} types, {counts["extensions"]} extensions besides plpgsql, '
                 f'{counts["large_objects"]} large objects, {counts["sessions"]} other sessions); nothing was dropped')
        _run(runner, [*admin, f'DROP DATABASE "{parked}"'], f'dropping empty {target}')
    except BaseException as failure:
        # Reached for a refusal and for SystemExit or KeyboardInterrupt alike; nothing was dropped on this path.
        try:
            _run(runner, [*admin, f'ALTER DATABASE "{parked}" RENAME TO "{target}"'], f'renaming {parked} back')
        except RestoreError as stuck:
            cause = failure if isinstance(failure, RestoreError) else type(failure).__name__
            raise RestoreError(f'{cause}; {stuck}: the database is still named {parked}, rename it back to '
                               f'{target} before anything else') from failure
        raise
    return True


def restore(args: argparse.Namespace, runner: Callable[..., object]) -> int:
    started_at = as_utc(None)
    began = time.monotonic()
    target = _target(args.target_db)
    scope = _target(args.source_db or os.environ.get('LIWAN_CONTROL_BACKUP_DB_NAME') or 'liwan_control')
    with control_exercise(os.environ, enabled=args.store_root is None and target not in (scope, 'liwan_control')) as attempt:
        return _isolated_restore(args, runner, started_at, began, target, scope, attempt)


def _isolated_restore(args: argparse.Namespace, runner: Callable[..., object], started_at: datetime, began: float,
                      target: str, scope: str, attempt: ControlExercise) -> int:
    scratch = args.scratch_root
    _require(scratch.is_absolute() and not scratch.exists(), '--scratch-root must be a new absolute directory')
    scratch.mkdir(mode=0o700, parents=True)
    previous_handler = _terminate_as_exit()
    try:
        result = _restore(args, runner, started_at, began, target, scope, attempt)
        attempt.verified = result == EXIT_OK
        return result
    finally:
        # The decrypted artifact never outlives the run, whatever stopped it. Only the record stays.
        fetched = scratch / FETCHED_DIRECTORY
        try:
            if fetched.exists():
                shutil.rmtree(fetched)
        except OSError as error:
            raise RestoreError(f'could not remove the decrypted artifact in {fetched}: {error}') from error
        finally:
            if previous_handler is not None:
                signal.signal(signal.SIGTERM, previous_handler)


def _terminate_as_exit() -> object | None:
    """Make SIGTERM unwind like an exit so the cleanup above runs; SIGKILL cannot be caught. None off the main thread."""
    if threading.current_thread() is not threading.main_thread():
        return None

    def _exit(signum: int, _frame: object) -> None:
        raise SystemExit(128 + signum)
    return signal.signal(signal.SIGTERM, _exit)


def _restore(args: argparse.Namespace, runner: Callable[..., object], started_at: datetime, began: float,
             target: str, scope: str, attempt: ControlExercise) -> int:
    scratch = args.scratch_root
    store = build_store(args.store_root, os.environ)
    keyring = keyring_from_environment(os.environ)
    pin = (recover.PinnedArtifact.from_json(args.artifact_ref) if args.artifact_ref is not None else
           recover.select_pinned(store, keyring, source=CONTROL_PLANE_SOURCE, scope=scope))
    pin.require_binding(CONTROL_PLANE_SOURCE, scope)
    fetched = recover.fetch_artifact(
        store, pin.ref, scratch / FETCHED_DIRECTORY, keyring=keyring, runner=runner,
        expected_manifest_sha256=pin.manifest_sha256,
    )
    require_database_only(fetched.artifact_dir)
    snapshot = json.loads((fetched.artifact_dir / MANIFEST_NAME).read_text(encoding='utf-8'))
    _require(snapshot.get('db_name') == scope, 'the control artifact was captured from another database')
    manifest = fetched.manifest
    attempt.captured_at = manifest.captured_at
    dump = fetched.artifact_dir / DATABASE_MEMBER
    connection = _connection(args)
    # The database belongs to the restoring role, as a served one does: the restore session creates every object in `public`,
    # and the migration that follows runs as that role (control-roles.sql).
    owner = args.owner_role
    psql = [args.psql, '-X', '-v', 'ON_ERROR_STOP=1', *connection]
    admin = [*psql, '-d', 'postgres']
    preflight = _run(runner, [*admin, '-At', '-c', RESTORE_PREFLIGHT_SQL], 'checking control database roles')
    _require(preflight.strip() == 't', 'missing or unsafe control database roles; provision them with ensure-roles.sh '
             'and connect as the bootstrap superuser')
    replaced_empty = drop_if_empty(args, target, runner) if args.replace_empty else False
    oid_sql = f"SELECT oid FROM pg_catalog.pg_database WHERE datname = '{target}'"
    created = _run(runner, [*admin, '-qAt', '-c',
                            f'CREATE DATABASE "{target}" OWNER "{owner}" TEMPLATE template0 ALLOW_CONNECTIONS false',
                            '-c', oid_sql], f'creating and identifying {target}').strip()
    _require(created.isascii() and created.isdecimal() and len(created) <= 10
             and valid_database_oid(int(created)), 'could not identify the newly created control database')
    target_oid = int(created)
    # pg_restore does not replay the database ACL on a renamed target. Lock out every
    # non-superuser, including the owner, before anyone can connect to the new database.
    isolate = (f'REVOKE ALL ON DATABASE "{target}" FROM PUBLIC; '
               f'REVOKE CONNECT ON DATABASE "{target}" FROM "{owner}"; '
               f'ALTER DATABASE "{target}" ALLOW_CONNECTIONS true')
    _run(runner, [*admin, '-c', isolate], f'isolating {target}')
    _run(runner, [*psql, '-d', target, '-c', f'ALTER SCHEMA public OWNER TO "{owner}"'], f'preparing {target}')
    # Replay object ACLs from the archive. Commit them and the objects they protect together.
    _run(runner, [args.pg_restore, '--no-owner', '--single-transaction', '--role', owner,
                  *connection, '-d', target, str(dump)], 'pg_restore')
    stamped = stamp_restored(args, target, runner)
    observed = observe(args, target, runner, isolated=True)
    compare = observe(args, args.compare_with, runner) if args.compare_with else None
    checks = checks_for(observed, compare, args.expect_migration)
    verified = all(checks.values())
    _require(_run(runner, [*admin, '-At', '-c', oid_sql], f'checking the identity of {target}').strip() == created,
             'the restored control database identity changed')
    connect_grantees = []
    if verified:
        connect_grantees.append(owner)
        if observed['migration'] >= RUNTIME_GRANTS_MIGRATION:
            connect_grantees.extend((APP_ROLE, HEALTH_ROLE))
        grantees_sql = ', '.join(f'"{grantee}"' for grantee in connect_grantees)
        _run(runner, [*admin, '-c', f'GRANT CONNECT ON DATABASE "{target}" TO {grantees_sql}'],
             f'opening verified database {target}')
    elapsed = time.monotonic() - began
    finished_at = started_at + timedelta(seconds=elapsed)
    rpo_ok, rto_ok = recovery_objectives(
        manifest.captured_at, started_at, elapsed, RetentionPolicy())
    record = {
        'restore_verified': verified,
        'control_role_connect_granted': bool(connect_grantees),
        'control_role_connect_grantees': connect_grantees,
        'source': pin.source,
        'artifact_kind': pin.kind,
        'artifact_key': pin.ref.artifact_key,
        'source_manifest_sha256': fetched.manifest_sha256,
        'artifact_captured_at': manifest.captured_at.isoformat(),
        'started_at': started_at.isoformat(),
        'finished_at': finished_at.isoformat(),
        'backup_age_seconds_at_start': (started_at - manifest.captured_at).total_seconds(),
        'elapsed_seconds': round(elapsed, 3),
        'rpo_ok': rpo_ok,
        'rto_ok': rto_ok,
        'target_db': target,
        'target_db_oid': target_oid,
        'replaced_empty_database': replaced_empty,
        'restored_at_stamped': stamped,
        'checks': checks,
        'observed': observed,
    }
    if not all(checks[check] for check in ('control_roles_valid', 'canonical_ownership',
                                          'canonical_grants', 'service_health_states_acl')):
        record['acl_failure_action'] = ('The restored database is left in place without runtime CONNECT. As bootstrap '
                                        'superuser, resolve role and ownership issues and normalize with the canonical grants '
                                        'while keeping the database isolated. Run verify --isolated before granting CONNECT.')
    _write_record(scratch / RECORD_NAME, record)
    sys.stdout.write(json.dumps(record, indent=2, sort_keys=True) + '\n')
    return EXIT_OK if verified else EXIT_NOT_VERIFIED


def verify(args: argparse.Namespace, runner: Callable[..., object]) -> int:
    """Read an already restored database; nothing is created or changed."""
    observed = observe(args, args.target_db, runner, isolated=args.isolated)
    compare = observe(args, args.compare_with, runner) if args.compare_with else None
    checks = checks_for(observed, compare, args.expect_migration)
    verified = all(checks.values())
    sys.stdout.write(json.dumps({'restore_verified': verified, 'target_db': args.target_db,
                                 'isolated_verification': args.isolated, 'checks': checks, 'observed': observed},
                                indent=2, sort_keys=True) + '\n')
    return EXIT_OK if verified else EXIT_NOT_VERIFIED


def _write_record(path: Path, payload: Mapping[str, object]) -> None:
    """Atomic: a reader never sees half a record, and a crash keeps the previous one."""
    descriptor, temporary = tempfile.mkstemp(prefix='.record-', dir=path.parent)
    with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
        handle.write(json.dumps(payload, indent=2, sort_keys=True) + '\n')
    os.replace(temporary, path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='restore_control_plane.py',
        description='Restore the control plane database from its newest backup into a new database and verify it.',
    )
    commands = parser.add_subparsers(dest='command', required=True)
    for name, help_text in (('restore', 'fetch, restore into a new database and verify'),
                            ('verify', 'verify an already restored database')):
        command = commands.add_parser(name, help=help_text)
        command.add_argument('--target-db', required=True)
        command.add_argument('--compare-with', help='a live database whose counts and sequence must be equal')
        command.add_argument('--expect-migration', type=int, help='the lowest schema_migrations version accepted')
        command.add_argument('--psql', default=shutil.which('psql'))
        command.add_argument('--pg-host')
        command.add_argument('--pg-port')
        command.add_argument('--pg-user')
        if name == 'restore':
            command.add_argument('--scratch-root', required=True, type=Path, help='a new private directory')
            command.add_argument('--store-root', type=Path, help='a filesystem store instead of the bucket')
            command.add_argument('--artifact-ref', help='restore only the authenticated reference JSON from deploy.backup pin')
            command.add_argument('--source-db', help='trusted captured database, defaults to LIWAN_CONTROL_BACKUP_DB_NAME or liwan_control')
            command.add_argument('--expect-existing-oid', type=int, help='with --replace-empty: require this identity before dropping')
            command.add_argument('--pg-restore', default=shutil.which('pg_restore'))
            command.add_argument('--replace-empty', action='store_true',
                                 help='drop the target first when it exists and is proven empty (no relation, no user '
                                      'schema besides public, no other session); a target that holds anything is refused')
            command.add_argument('--owner-role', choices=(OWNER_ROLE,), default=OWNER_ROLE,
                                 help='the role that will own the restored database and objects (default: %(default)s)')
        else:
            command.add_argument('--isolated', action='store_true', help='verify before granting CONNECT to control roles')
    return parser


def main(argv: Sequence[str] | None = None, runner: Callable[..., object] = subprocess.run) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    try:
        if args.command == 'restore' and args.expect_existing_oid is not None:
            _require(args.replace_empty and args.expect_existing_oid > 0,
                     '--expect-existing-oid must be positive and requires --replace-empty')
        for tool in ('psql', 'pg_restore'):
            if hasattr(args, tool):
                _require(bool(getattr(args, tool)), f'{tool} is not on PATH; pass --{tool.replace("_", "-")}')
        return {'restore': restore, 'verify': verify}[args.command](args, runner)
    except (RestoreError, BackupError, s3_client.StorageError) as error:
        sys.stderr.write(f'restore_control_plane: {error}\n')
        return EXIT_REFUSED


if __name__ == '__main__':
    raise SystemExit(main())
