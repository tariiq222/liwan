"""PostgreSQL infrastructure isolation; never queries Odoo business tables."""
import re

IDENTIFIER = re.compile(r'^[a-z][a-z0-9_]{0,62}$')


def identifier(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError('database_identifier_rejected')
    return '"' + value + '"'


# The two roles of the shared stack: the admin role is used by tooling only (create, drop, snapshot, ACLs,
# extensions, dump, restore); the runtime role is what Odoo, its release run and pgbouncer connect as.
POSTGRES_ADMIN_ROLE = 'postgres'
ODOO_RUNTIME_ROLE = 'odoo'
# The service database of LiwanOS AI on the same cluster, which deploy/ai/init-db.sh creates; a test ties the two.
AI_DATABASE = 'liwan_ai'

# What a runtime role must never be. Each rule is (reason, SQL scalar that names what violates it and is NULL when the rule
# holds); %(role)s and %(databases)s are the only parameters. runtime_role_assertion_sql renders them into a raising script
# whose message is the reason followed by the names.
RUNTIME_ROLE_RULES = (
    ('privileged_or_missing_role',
     '(SELECT %(role)s::text WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %(role)s AND rolcanlogin AND NOT rolsuper '
     'AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication AND NOT rolbypassrls))'),
    ('role_membership_rejected',
     "(SELECT string_agg(g.rolname, ', ' ORDER BY g.rolname) FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member "
     'JOIN pg_roles g ON g.oid = m.roleid WHERE r.rolname = %(role)s)'),
    ('database_owner_rejected',
     "(SELECT string_agg(d.datname, ', ' ORDER BY d.datname) FROM pg_database d JOIN pg_roles r ON r.oid = d.datdba "
     'WHERE r.rolname = %(role)s)'),
    ('database_create_granted',
     "(SELECT string_agg(DISTINCT d.datname, ', ' ORDER BY d.datname) "
     "FROM pg_database d, LATERAL aclexplode(COALESCE(d.datacl, acldefault('d', d.datdba))) a "
     "WHERE d.datname = ANY(%(databases)s::text[]) AND a.privilege_type = 'CREATE' AND a.grantee <> d.datdba)"),
    # The listing of odoo-addons/liwan_shared_dbselect (an explicit CONNECT entry, not a template, allows connections, not
    # `postgres`) is what Odoo serves and runs cron on; a database in it that the registry does not bind is stray. The
    # databases the runtime role owns are the owner rule's and are not repeated here.
    ('unbound_database_granted',
     "(SELECT string_agg(d.datname, ', ' ORDER BY d.datname) "
     "FROM pg_database d, LATERAL aclexplode(d.datacl) a, pg_roles r "
     "WHERE r.rolname = %(role)s AND a.privilege_type = 'CONNECT' AND a.grantee = r.oid "
     "AND NOT d.datistemplate AND d.datallowconn AND d.datname <> 'postgres' AND d.datname <> ALL(%(databases)s::text[]))"),
)


# The rule that compares the role's grants with the registry's bound list. A tenant being provisioned is granted CONNECT before
# the registry binds it, so it is asserted only while the worker is stopped; every other rule holds at any time.
BINDING_RULE = 'unbound_database_granted'
ALL_RULES = tuple(reason for reason, _ in RUNTIME_ROLE_RULES)
RULES_AT_ANY_TIME = tuple(reason for reason in ALL_RULES if reason != BINDING_RULE)


def runtime_role_offenders_sql(reason, role, databases):
    """The SQL scalar of the rule of RUNTIME_ROLE_RULES named ``reason`` for ``role`` and the bound ``databases``: the names
    that violate it, NULL when it holds. Every name is checked as an identifier first."""
    identifier(role)
    for database in databases: identifier(database)
    literals = {'role': f"'{role}'", 'databases': 'ARRAY[' + ', '.join(f"'{d}'" for d in databases) + ']'}
    return dict(RUNTIME_ROLE_RULES)[reason] % literals


def runtime_role_assertion_sql(role, databases, reasons=ALL_RULES):
    """One statement that raises in PostgreSQL unless ``role`` is a plain login role that owns no database at all.

    ``databases`` is every database the tenant registry binds, retired tenants included. Run it as the admin role; it
    raises the reason of the first violated rule of ``reasons`` (all of RUNTIME_ROLE_RULES by default, in their order),
    followed by the names that violate it (a missing role, a privileged attribute, any membership, a database the role
    owns, any grantee other than the owner holding CREATE on a bound database, or an explicit CONNECT on a database the
    registry does not bind).
    """
    if not isinstance(databases, (list, tuple)):
        raise ValueError('runtime_databases_rejected')
    if not reasons or not set(reasons) <= set(ALL_RULES):
        raise ValueError('runtime_rules_rejected')
    checks = ' '.join(f"offenders := {runtime_role_offenders_sql(reason, role, databases)}; "
                      f"IF offenders IS NOT NULL THEN RAISE EXCEPTION '{reason}: %', offenders; END IF;"
                      for reason in ALL_RULES if reason in reasons)
    return f'DO $$ DECLARE offenders text; BEGIN {checks} END $$'


def session_role(database):
    """The role a session on ``database`` logs in as: the admin role in ``postgres`` only, the owning role in a tenant database.

    No tenant-controlled code may run in a superuser session, so everything that reads or writes tenant
    tables connects as the application role; the admin role stays in the ``postgres`` database.
    """
    identifier(database)
    return POSTGRES_ADMIN_ROLE if database == 'postgres' else ODOO_RUNTIME_ROLE


# Odoo's own recipe for an empty database (odoo/service/db.py _create_empty_database): unicode, C
# collation and template0, then pg_trgm in the new database. Without the C collation and the extension
# Odoo silently drops its trigram indexes, so every tenant database is created through these two.


def tenant_create_database_sql(database):
    """The statement that creates an empty tenant database the way Odoo would; run it against ``postgres``."""
    return f"CREATE DATABASE {identifier(database)} ENCODING 'unicode' LC_COLLATE 'C' TEMPLATE template0"


def tenant_isolation_statements(database, application_role):
    """SQL that closes a tenant database to every role but the shared application role.

    Run right after the database is created, as a role that may alter it. Each statement is
    idempotent. The last one fails the whole script when PUBLIC still holds CONNECT, so a run
    that did not close the database never reports success. Grants the AI role holds (see
    deploy/ai/tenant_schema.sql) are separate ACL entries and stay untouched.
    """
    quoted_db, quoted_role = identifier(database), identifier(application_role)
    return (
        f'REVOKE CONNECT ON DATABASE {quoted_db} FROM PUBLIC',
        f'GRANT CONNECT ON DATABASE {quoted_db} TO {quoted_role}',
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_database d, LATERAL aclexplode(COALESCE(d.datacl, acldefault('d', d.datdba))) a "
        f"WHERE d.datname = '{database}' AND a.grantee = 0 AND a.privilege_type = 'CONNECT') "
        "THEN RAISE EXCEPTION 'public_connect_not_revoked'; END IF; END $$",
    )


def tenant_bootstrap_sql(application_role):
    """The one admin script that runs inside a tenant database before the application role works there.

    It pins ``search_path`` to ``pg_catalog`` so no tenant-planted function can shadow a call, writes every
    schema out, creates ``pg_trgm`` before it grants ``CREATE`` on schema public (the extension script never
    runs in a schema the tenant role can write), then lets the application role create its tables
    (PostgreSQL 15 and later give CREATE on schema public to the database owner only). Safe to rerun.
    """
    return ('SET search_path = pg_catalog;\n'
            'CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;\n'
            f'GRANT CREATE ON SCHEMA public TO {identifier(application_role)};\n')


def cluster_connect_grant_sql(application_role):
    """Lets the application role reach the ``postgres`` database (Odoo cron and health probes); once per cluster."""
    return f'GRANT CONNECT ON DATABASE "postgres" TO {identifier(application_role)}'


def tenant_isolation_sql(database, application_role):
    """The statements of tenant_isolation_statements as one psql script (used by shell harnesses)."""
    return ''.join(statement + ';\n' for statement in tenant_isolation_statements(database, application_role))
