#!/usr/bin/env python3
"""Provision only the columns read by deploy.alerts for registered workspaces.

Operator-only: run as the PostgreSQL bootstrap administrator during a DDL /
registry freeze. No passwords, login attributes, other roles or PUBLIC ACLs change.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess

ROLE = 'liwan_host_monitor'
COLUMNS = {
    'public.ir_cron': ('active', 'nextcall', 'first_failure_date'),
    'public.liwan_tenant_export': ('state', 'write_date'),
    'liwan_ai.ai_knowledge_queue': ('created_at',),
    'public.payment_transaction': ('provider_id', 'operation', 'source_transaction_id',
                                   'provider_reference', 'state', 'create_date'),
    'public.payment_provider': ('id', 'code'),
    'public.liwan_login_code_alert': ('day', 'purpose', 'level'),
}
REQUIRED = ('public.ir_cron', 'public.liwan_tenant_export')
# When an optional grant applies, where that is not simply that its table exists.
PRESENCE = {
    # payment_transaction is the probe's module-presence check: a partial
    # payment module must fail, never become an apparently empty count.
    'public.payment_provider': "pg_catalog.to_regclass('public.payment_transaction') IS NOT NULL",
    # A workspace the release has not upgraded yet holds this table without its budget columns. It gets no grant and its
    # budget probe reports a failed check until it is upgraded and this helper runs again.
    'public.liwan_login_code_alert': (
        "EXISTS (SELECT 1 FROM pg_catalog.pg_attribute WHERE attrelid=pg_catalog.to_regclass('public.liwan_login_code_alert')"
        " AND attname='purpose' AND NOT attisdropped)"),
}


def active_databases(registry: Path) -> list[str]:
    """Use the existing trusted resolver, granting only enabled live workspaces."""
    resolver = Path(__file__).resolve().parents[1] / 'shared' / 'backup-binding.mjs'
    result = subprocess.run(['node', str(resolver), '--list', str(registry)],
                            capture_output=True, text=True, check=False, timeout=30)
    if result.returncode:
        raise ValueError('published tenant registry is unavailable')
    rows = json.loads(result.stdout)
    if not isinstance(rows, list) or any(not isinstance(row, dict) or
                                       not isinstance(row.get('enabled'), bool) for row in rows):
        raise ValueError('invalid published tenant registry')
    return sorted({row['database'] for row in rows if row['enabled'] is True})


def connect(database: str) -> list[str]:
    """Open a session that ignores the search_path and role its database sets.

    pg_temp is listed last because PostgreSQL otherwise searches it first for relations.
    RESET ROLE would return to the database's role, under which GRANT only warns.
    """
    return [f'\\connect {database}', 'SET search_path = pg_catalog, pg_temp;', 'SET ROLE NONE;']


def build_sql(databases: list[str], *, apply: bool) -> str:
    """A preflight of every DB precedes all changes; each grant batch is atomic.

    This deliberately refuses unexpected grants rather than removing them. Only
    the three obsolete memberships of the dedicated monitoring role are revoked, and
    none is given: the owner of a probed table can run its code in the probe session.
    """
    if not databases or any(not re.fullmatch(r'[a-z_][a-z0-9_]{0,62}', name) or
                            name in ('postgres', 'template0', 'template1') for name in databases):
        raise ValueError('expected nonempty registered workspace database identifiers')
    databases = sorted(set(databases))
    allowed = ','.join("'" + name + "'" for name in ['postgres', *databases])
    preflight = f"""
DO $monitor$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='{ROLE}' AND rolcanlogin AND rolinherit AND NOT
    (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)) THEN
    RAISE EXCEPTION 'monitor must already be an ordinary dedicated login';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members m JOIN pg_catalog.pg_roles r ON r.oid=m.roleid
    WHERE m.member=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='{ROLE}') AND
    (r.rolname NOT IN ('pg_monitor','pg_read_all_data','pg_read_all_stats') OR m.admin_option)) THEN
    RAISE EXCEPTION 'unexpected monitor membership';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_database WHERE datallowconn AND datname NOT IN ('template0','template1',{allowed})
    AND pg_catalog.has_database_privilege('{ROLE}',oid,'CONNECT')) THEN
    RAISE EXCEPTION 'monitor can connect to an unregistered database; inspect its existing ACL';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_database WHERE datdba=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='{ROLE}')) THEN
    RAISE EXCEPTION 'monitor owns a database';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_tablespace WHERE spcowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='{ROLE}')
    OR pg_catalog.has_tablespace_privilege('{ROLE}',oid,'CREATE')) THEN
    RAISE EXCEPTION 'monitor owns or can create in a tablespace';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_database d CROSS JOIN LATERAL pg_catalog.aclexplode(d.datacl) x
    WHERE x.grantee=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='{ROLE}') AND x.privilege_type='TEMPORARY') THEN
    RAISE EXCEPTION 'monitor has an explicit TEMP database grant';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_database WHERE pg_catalog.has_database_privilege('{ROLE}',oid,'CREATE')) THEN
    RAISE EXCEPTION 'monitor can create in a database';
  END IF;
END
$monitor$;
"""
    # REVOKE only warns about a membership that another role granted, and leaves it in place.
    no_membership = f"""
DO $monitor$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members WHERE member=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='{ROLE}')) THEN
    RAISE EXCEPTION 'monitor still has a membership after the revoke; inspect its grantor';
  END IF;
END
$monitor$;
"""
    # Allowed column ACLs also describe idempotent prior runs. Table-wide grants
    # and grants through PUBLIC are never an acceptable replacement.
    allowed_columns = ' OR '.join(
        "(n.nspname='" + table.split('.')[0] + "' AND c.relname='" + table.split('.')[1] +
        "' AND a.attname IN (" + ','.join("'" + col + "'" for col in columns) + '))'
        for table, columns in COLUMNS.items())
    tenant_check = f"""
DO $monitor$
BEGIN
  IF pg_catalog.has_database_privilege('{ROLE}',pg_catalog.current_database(),'CREATE') OR EXISTS
    (SELECT 1 FROM pg_catalog.pg_database d CROSS JOIN LATERAL pg_catalog.aclexplode(d.datacl) x
     WHERE d.datname=pg_catalog.current_database() AND x.grantee=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='{ROLE}')
       AND x.privilege_type='TEMPORARY') THEN
    RAISE EXCEPTION 'workspace grants monitor CREATE or explicit TEMP';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_namespace n WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
    AND (n.nspowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='{ROLE}') OR
      pg_catalog.has_schema_privilege('{ROLE}',n.oid,'CREATE'))) THEN
    RAISE EXCEPTION 'monitor owns or can write a workspace schema';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
    WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema' AND
      (c.relowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='{ROLE}') OR EXISTS
        (SELECT 1 FROM pg_catalog.aclexplode(c.relacl) x WHERE x.grantee IN (0,(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='{ROLE}'))))) THEN
    RAISE EXCEPTION 'unexpected monitor/PUBLIC table or sequence ACL, or monitor ownership';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class c ON c.oid=a.attrelid
    JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace CROSS JOIN LATERAL pg_catalog.aclexplode(a.attacl) x
    WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema' AND NOT a.attisdropped
    AND x.grantee IN (0,(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='{ROLE}'))
    AND (x.grantee=0 OR x.privilege_type <> 'SELECT' OR x.is_grantable OR NOT ({allowed_columns}))) THEN
    RAISE EXCEPTION 'unexpected monitor/PUBLIC column ACL';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
    WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema' AND
      (p.proowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='{ROLE}') OR
       (p.prosecdef AND pg_catalog.has_function_privilege('{ROLE}',p.oid,'EXECUTE')))) THEN
    RAISE EXCEPTION 'monitor owns a function or can execute a security-definer function';
  END IF;
END
$monitor$;
"""
    grants = []
    for table, columns in COLUMNS.items():
        mandatory = table in REQUIRED
        presence = PRESENCE.get(table, f"pg_catalog.to_regclass('{table}') IS NOT NULL")
        grants.append(f"""
DO $monitor$
BEGIN
  IF {'true' if mandatory else presence} THEN
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_class WHERE oid=pg_catalog.to_regclass('{table}') AND relkind='r' AND NOT relrowsecurity) THEN
      RAISE EXCEPTION 'missing or unsafe operational table: {table}';
    END IF;
    GRANT SELECT ({','.join(columns)}) ON {table} TO {ROLE};
  END IF;
END
$monitor$;
""")
    # Validate all optional table shapes/columns before changes, rolling back
    # trial grants. This also catches absent required columns with native SQL.
    trial = ''.join(grants)
    script = ['\\set ON_ERROR_STOP on', *connect('postgres'), 'BEGIN;', preflight, 'ROLLBACK;']
    for database in databases:
        script += [*connect(database), 'BEGIN;', tenant_check, trial, 'ROLLBACK;']
    if apply:
        script += [*connect('postgres'), 'BEGIN;', preflight,
                   f'REVOKE pg_monitor, pg_read_all_data, pg_read_all_stats FROM {ROLE};', no_membership,
                   f'ALTER ROLE {ROLE} SET default_transaction_read_only=on;',
                   f'ALTER ROLE {ROLE} SET search_path=pg_catalog;', f'GRANT CONNECT ON DATABASE postgres TO {ROLE};', 'COMMIT;']
        for database in databases:
            script += [*connect(database), 'BEGIN;', tenant_check,
                       f'GRANT CONNECT ON DATABASE {database} TO {ROLE};',
                       f'GRANT USAGE ON SCHEMA public TO {ROLE};',
                       f"SELECT 'GRANT USAGE ON SCHEMA liwan_ai TO {ROLE}' WHERE EXISTS "
                       "(SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname='liwan_ai') \\gexec", trial, 'COMMIT;']
    return '\n'.join(script) + '\n'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--registry', type=Path, required=True)
    parser.add_argument('--apply', action='store_true', help='apply after preflight; default only checks and rolls back')
    args = parser.parse_args()
    try:
        if not args.registry.is_file():
            raise ValueError('published registry file is required')
        sql = build_sql(active_databases(args.registry), apply=args.apply)
        result = subprocess.run(['psql', '-X', '-v', 'ON_ERROR_STOP=1', '-d', 'postgres'], input=sql,
                                text=True, check=False, timeout=120)
        return result.returncode
    except (ValueError, KeyError, TypeError, OSError, subprocess.TimeoutExpired) as error:
        parser.exit(2, f'host monitor grants refused: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
