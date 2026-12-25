"""Infrastructure SQL guards never operate on Odoo business tables."""
import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from deploy.shared.test_dbselect import load_module  # noqa: E402 - the module of the Odoo listing, loaded by path, as its own test does
from tools.shared_saas_lifecycle.test_tenant_drop_effect import POSTGRES, POSTGRES_AVAILABLE, PostgresCluster  # noqa: E402 - path set above

from deploy.release.common import ReleaseError
from deploy.release.databases import COPIES_TOKEN_TABLE, drop_snapshot_sql, look_up_sql, looked_up, snapshot_name, snapshot_sql, write_token_sql
from deploy.release.release import RESERVED_DATABASES
from deploy.release.tenant_postgres import (AI_DATABASE, tenant_create_database_sql, tenant_isolation_sql, tenant_isolation_statements,
                                            POSTGRES_ADMIN_ROLE, ODOO_RUNTIME_ROLE, RUNTIME_ROLE_RULES,
                                            runtime_role_assertion_sql, tenant_bootstrap_sql, session_role, cluster_connect_grant_sql,
                                            ALL_RULES, BINDING_RULE, RULES_AT_ANY_TIME)


class TenantIsolationTests(unittest.TestCase):
    def test_public_connect_is_revoked_before_the_application_role_is_granted(self):
        sql = tenant_isolation_statements('tenant_a', 'odoo')
        self.assertEqual('REVOKE CONNECT ON DATABASE "tenant_a" FROM PUBLIC', sql[0])
        self.assertEqual('GRANT CONNECT ON DATABASE "tenant_a" TO "odoo"', sql[1])
        self.assertIn("a.grantee = 0 AND a.privilege_type = 'CONNECT'", sql[2])
        self.assertEqual(3, len(sql))

    def test_unsafe_identifiers_are_rejected_before_any_sql_is_built(self):
        for database, role in (('tenant"; DROP', 'odoo'), ('tenant_a', 'odoo; x'), ('Tenant', 'odoo')):
            with self.assertRaises(ValueError):
                tenant_isolation_sql(database, role)

    def test_shell_script_carries_the_same_statements_in_order(self):
        script = tenant_isolation_sql('tenant_a', 'odoo')
        self.assertLess(script.index('REVOKE CONNECT'), script.index('GRANT CONNECT'))
        self.assertLess(script.index('GRANT CONNECT'), script.index('public_connect_not_revoked'))
        self.assertTrue(script.endswith(';\n'))


class TenantCreationTests(unittest.TestCase):
    def test_create_statement_is_odoos_empty_database_recipe(self):
        self.assertEqual("CREATE DATABASE \"tenant_a\" ENCODING 'unicode' LC_COLLATE 'C' TEMPLATE template0",
                         tenant_create_database_sql('tenant_a'))

    def test_unsafe_database_names_are_rejected(self):
        for database in ('tenant"; DROP', 'Tenant', '1db', 'bad-name'):
            with self.assertRaises(ValueError):
                tenant_create_database_sql(database)


class RuntimeRoleTests(unittest.TestCase):
    def test_role_names_are_distinct_valid_identifiers(self):
        self.assertEqual(('postgres', 'odoo'), (POSTGRES_ADMIN_ROLE, ODOO_RUNTIME_ROLE))

    def test_grants_quote_the_role_and_reject_unsafe_names(self):
        self.assertEqual('GRANT CONNECT ON DATABASE "postgres" TO "odoo"', cluster_connect_grant_sql('odoo'))
        for build in (tenant_bootstrap_sql, cluster_connect_grant_sql, session_role):
            for role in ('odoo"; DROP', 'Odoo', 'odoo; x', ''):
                with self.assertRaises(ValueError):
                    build(role)

    def test_bootstrap_pins_the_path_then_creates_the_extension_then_grants(self):
        self.assertEqual('SET search_path = pg_catalog;\n'
                         'CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;\n'
                         'GRANT CREATE ON SCHEMA public TO "odoo";\n', tenant_bootstrap_sql('odoo'))

    def test_session_role_is_admin_only_in_the_postgres_database(self):
        self.assertEqual('postgres', session_role('postgres'))
        self.assertEqual('odoo', session_role('tenant_a'))
        for database in ('tenant"; DROP', 'Tenant', '', None):
            with self.assertRaises(ValueError):
                session_role(database)

    def test_rules_keep_their_order(self):
        self.assertEqual(['privileged_or_missing_role', 'role_membership_rejected', 'database_owner_rejected',
                          'database_create_granted', 'unbound_database_granted'],
                         [reason for reason, _ in RUNTIME_ROLE_RULES])

    def test_assertion_raises_the_reason_of_every_rule(self):
        sql = runtime_role_assertion_sql('odoo', ['tenant_a', 'tenant_b'])
        self.assertTrue(sql.startswith('DO $$ DECLARE offenders text; BEGIN ') and sql.endswith(' END $$'))
        for reason, _ in RUNTIME_ROLE_RULES:
            self.assertIn(f"RAISE EXCEPTION '{reason}: %', offenders", sql)
        self.assertEqual(len(RUNTIME_ROLE_RULES), sql.count('RAISE EXCEPTION'))
        for attribute in ('rolsuper', 'rolcreatedb', 'rolcreaterole', 'rolreplication', 'rolbypassrls', 'rolcanlogin'):
            self.assertIn(attribute, sql)
        self.assertIn('pg_auth_members', sql)
        self.assertIn("a.privilege_type = 'CREATE' AND a.grantee <> d.datdba", sql)
        self.assertIn("d.datname = ANY(ARRAY['tenant_a', 'tenant_b']::text[])", sql)
        self.assertIn("d.datname <> ALL(ARRAY['tenant_a', 'tenant_b']::text[])", sql)
        self.assertIn("rolname = 'odoo'", sql)
        self.assertNotIn('%(', sql)

    def test_the_rules_asked_for_are_the_rules_raised_in_their_own_order(self):
        self.assertEqual(ALL_RULES, tuple(reason for reason, _ in RUNTIME_ROLE_RULES))
        self.assertEqual(RULES_AT_ANY_TIME, tuple(reason for reason in ALL_RULES if reason != BINDING_RULE))
        sql = runtime_role_assertion_sql('odoo', ['tenant_a'], RULES_AT_ANY_TIME)
        self.assertEqual(sql.count('RAISE EXCEPTION'), len(ALL_RULES) - 1)
        self.assertNotIn(BINDING_RULE, sql)
        self.assertEqual(runtime_role_assertion_sql('odoo', ['tenant_a']), runtime_role_assertion_sql('odoo', ['tenant_a'], ALL_RULES))
        only = runtime_role_assertion_sql('odoo', ['tenant_a'], (BINDING_RULE,))
        self.assertEqual(only.count('RAISE EXCEPTION'), 1)
        for reasons in ((), ('no_such_rule',), (BINDING_RULE, 'no_such_rule')):
            with self.assertRaisesRegex(ValueError, 'runtime_rules_rejected'):
                runtime_role_assertion_sql('odoo', ['tenant_a'], reasons)

    def test_assertion_accepts_no_databases_and_rejects_unsafe_input(self):
        self.assertIn('ARRAY[]::text[]', runtime_role_assertion_sql('odoo', []))
        for role, databases in (('odoo"; x', []), ("od'oo", []), ('odoo', ['tenant"; DROP']), ('odoo', ["a'b"]),
                                ('odoo', ['Tenant']), ('Odoo', [])):
            with self.assertRaises(ValueError):
                runtime_role_assertion_sql(role, databases)
        with self.assertRaises(ValueError):
            runtime_role_assertion_sql('odoo', 'tenant_a')


BOUND = ['bound_a', 'bound_b']
RETIRED = ['retired_one']  # bound by the registry like the others: a retired tenant keeps its database until the drop
STRAY = ['stray_one', 'stray_two']
# Granted to the runtime role but never a stray: the cluster database, a closed one, a template, one it holds no explicit entry on.
IGNORED = ['postgres', 'closed_stray', 'template_stray', 'public_only']


def refusal(cluster, sql):
    """(reason, names) of the first rule the assertion raised, or None when it passed."""
    try:
        cluster.sql('postgres', sql)
    except subprocess.CalledProcessError as error:
        return re.search(r'ERROR:  (\w+): (.*)', error.stderr.decode()).groups()
    return None


@unittest.skipUnless(POSTGRES_AVAILABLE, 'initdb, pg_ctl and psql are required for the real PostgreSQL tests')
class RuntimeRoleOnAClusterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cluster = PostgresCluster()
        for name in (*BOUND, *RETIRED, *STRAY, 'closed_stray', 'template_stray'):
            cls.cluster.sql('postgres', f'CREATE DATABASE {name}')
            cls.cluster.sql('postgres', f'REVOKE CONNECT ON DATABASE {name} FROM PUBLIC')
            cls.cluster.sql('postgres', f'GRANT CONNECT ON DATABASE {name} TO odoo')
        cls.cluster.sql('postgres', 'ALTER DATABASE closed_stray WITH ALLOW_CONNECTIONS false')
        cls.cluster.sql('postgres', 'ALTER DATABASE template_stray WITH IS_TEMPLATE true')
        cls.cluster.sql('postgres', 'CREATE DATABASE public_only')  # the default ACL: PUBLIC holds CONNECT, odoo no explicit entry
        cls.cluster.sql('postgres', 'GRANT CONNECT ON DATABASE postgres TO odoo')  # deploy/db/init-runtime-role.sh
        cls.listing = load_module().CONNECTABLE_DATABASES_SQL.replace('%s', "('postgres', 'template0')")

    @classmethod
    def tearDownClass(cls):
        cls.cluster.stop()

    def assertion(self, bound):
        return runtime_role_assertion_sql('odoo', bound)

    def test_every_bound_database_is_accepted_and_a_stray_one_is_refused_by_name(self):
        self.assertEqual(('unbound_database_granted', ', '.join(STRAY)),
                         refusal(self.cluster, self.assertion([*BOUND, *RETIRED])))
        self.assertIsNone(refusal(self.cluster, self.assertion([*BOUND, *RETIRED, *STRAY])))

    def test_a_retired_tenants_database_counts_as_bound_and_dropping_it_from_the_list_makes_it_stray(self):
        self.assertEqual(('unbound_database_granted', ', '.join(RETIRED + STRAY)),
                         refusal(self.cluster, self.assertion(BOUND)))

    def test_postgres_templates_closed_and_ungranted_databases_are_ignored(self):
        entries = {name: self.cluster.sql('postgres', f"SELECT coalesce(datacl::text, '') ~ 'odoo=' FROM pg_database WHERE datname = '{name}'")
                   for name in IGNORED}
        self.assertEqual({'postgres': 't', 'closed_stray': 't', 'template_stray': 't', 'public_only': 'f'}, entries)
        self.assertIsNone(refusal(self.cluster, self.assertion([*BOUND, *RETIRED, *STRAY])))  # none of IGNORED is in the list given

    def test_a_restored_database_passes_the_check_of_a_list_without_it_only_while_it_accepts_no_connection(self):
        """The start-over of a rebuild (deploy/release/README.md): its first call binds no tenant, its second binds the restored ones."""
        others = [*BOUND, *RETIRED, *STRAY]
        self.cluster.sql('postgres', tenant_create_database_sql('restored_one'))
        try:
            self.cluster.sql('postgres', tenant_isolation_sql('restored_one', ODOO_RUNTIME_ROLE))  # what a restore grants
            self.assertEqual(('unbound_database_granted', 'restored_one'), refusal(self.cluster, self.assertion(others)))
            self.cluster.sql('postgres', 'ALTER DATABASE "restored_one" ALLOW_CONNECTIONS false')
            self.assertIsNone(refusal(self.cluster, self.assertion(others)))
            self.cluster.sql('postgres', 'ALTER DATABASE "restored_one" ALLOW_CONNECTIONS true')
            self.assertIsNone(refusal(self.cluster, self.assertion([*others, 'restored_one'])))
            self.assertIn('restored_one', self.cluster.sql('postgres', self.listing, role='odoo').splitlines())  # Odoo serves it again
        finally:
            self.cluster.sql('postgres', 'DROP DATABASE restored_one')

    def test_the_readme_finds_and_drops_the_snapshots_of_a_lost_record_and_nothing_else(self):
        section = (REPO / 'deploy/release/README.md').read_text(encoding='utf-8').split('### A damaged grace record')[1].split('\n## ')[0]
        listing = re.search(r'-Atc "(SELECT datname [^"]+)"', section).group(1)
        drop = re.search(r'-c "(DROP DATABASE .*? WITH \(FORCE\))"', section).group(1).replace('\\"', '"')
        before = self.cluster.sql('postgres', 'SELECT datname FROM pg_database ORDER BY 1')
        for name in ('bound_a', 'public_only'):
            self.cluster.sql('postgres', snapshot_sql(name))
        copies = sorted(map(snapshot_name, ('bound_a', 'public_only')))
        self.assertEqual(copies, sorted(self.cluster.sql('postgres', listing).splitlines()))
        for name in copies:
            self.cluster.sql('postgres', drop.replace('<name>', name))
        self.assertEqual(before, self.cluster.sql('postgres', 'SELECT datname FROM pg_database ORDER BY 1'))

    def look(self, database, oid, token):
        return looked_up(self.cluster.sql('postgres', look_up_sql(database, oid, token)))

    def test_the_look_up_of_a_copy_tells_its_token_its_number_and_the_name_the_recorded_database_has(self):
        table, mine, older = f'DROP TABLE IF EXISTS {COPIES_TOKEN_TABLE}', 'a' * 32, 'b' * 32
        unused = 4000000000
        self.cluster.sql('postgres', table)
        self.assertEqual(self.look('bound_a', unused, mine), (False, None, False))  # a cluster no run has written to
        self.cluster.sql('postgres', write_token_sql(older, set()))
        self.cluster.sql('postgres', write_token_sql(mine, {older}))  # the table is made once
        self.assertEqual([self.look('bound_a', unused, token)[0] for token in (mine, older, 'c' * 32, None)], [True, True, False, False])
        self.cluster.sql('postgres', write_token_sql(mine, set()))
        self.assertEqual([self.look('bound_a', unused, token)[0] for token in (mine, older)], [True, False])
        self.cluster.sql('postgres', snapshot_sql('bound_a'))
        copy = snapshot_name('bound_a')
        try:
            oid = int(self.cluster.sql('postgres', f"SELECT oid FROM pg_database WHERE datname = '{copy}'"))
            self.assertEqual(self.look('bound_a', oid, mine), (True, oid, False))
            self.assertEqual(self.look('bound_a', unused, mine), (True, oid, False))
            self.cluster.sql('postgres', f'ALTER DATABASE {copy} RENAME TO kept_aside')
            self.assertEqual(self.look('bound_a', oid, mine), (True, None, True))
            named = look_up_sql('bound_a', oid, mine, frozenset({'bound_b', 'kept_aside'}))
            self.assertEqual(looked_up(self.cluster.sql('postgres', named)), (True, None, False))  # known to be something else
            unrelated = look_up_sql('bound_a', oid, mine, frozenset({'bound_b', 'kept', 'aside'}))
            self.assertEqual(looked_up(self.cluster.sql('postgres', unrelated)), (True, None, True))  # a whole name, never a part of one
            with self.assertRaises(subprocess.CalledProcessError):
                self.cluster.sql('postgres', drop_snapshot_sql(copy))  # so an exit code of 0 says that the copy was there
            self.cluster.sql('postgres', f'ALTER DATABASE kept_aside RENAME TO {copy}')
            self.cluster.sql('postgres', drop_snapshot_sql(copy))
            self.assertEqual(self.look('bound_a', oid, mine), (True, None, False))
        finally:
            for name in (copy, 'kept_aside'):
                self.cluster.sql('postgres', f'DROP DATABASE IF EXISTS {name}')
            self.cluster.sql('postgres', table)
        for answer in ('', '1', '1\n5', '2\n5|copy', 'NOTICE: x\n1\n5|copy'):
            with self.subTest(answer), self.assertRaises(ReleaseError):
                looked_up(answer)

    def test_the_token_of_a_cluster_is_not_shown_by_another_one_that_was_filled_from_its_dump(self):
        """The copies were left out of the dump, so "gone" would be wrong: they are still in the old cluster."""
        token, other = 'a' * 32, PostgresCluster()
        try:
            self.cluster.sql('postgres', write_token_sql(token, set()))
            dump = subprocess.run([POSTGRES['pg_dumpall'], '-h', str(self.cluster.socket), '-p', self.cluster.port, '-U', 'postgres',
                                   '--exclude-database=liwan_pre_*'], capture_output=True, check=True).stdout
            subprocess.run([*other.argv, '-X', '-q', '-d', 'postgres'], input=dump, capture_output=True, check=True)
            self.assertEqual(other.sql('postgres', f'SELECT token FROM {COPIES_TOKEN_TABLE}'), token)  # the dump carried the row
            sql = look_up_sql('bound_a', 4000000000, token)
            self.assertEqual([looked_up(cluster.sql('postgres', sql))[0] for cluster in (self.cluster, other)], [True, False])
            other.sql('postgres', write_token_sql(token, set()))  # a run that writes there itself is shown there
            self.assertTrue(looked_up(other.sql('postgres', sql))[0])
        finally:
            other.stop()
            self.cluster.sql('postgres', f'DROP TABLE IF EXISTS {COPIES_TOKEN_TABLE}')

    def test_a_database_the_product_names_is_told_from_a_stray_one(self):
        reserved = frozenset(RESERVED_DATABASES[False])
        names = {AI_DATABASE: False, f'liwan_template_{"a" * 16}_{"b" * 16}': False, f'liwan_template_{"a" * 16}_{"b" * 16}_build': False,
                 f'liwan_demo_{"c" * 12}': False, f'liwan_copy_{"d" * 16}': False,
                 'liwan_ai_old': True, 'liwan_template_kept': True, 'x_liwan_ai': True, f'liwan_copy_{"d" * 15}': True}
        for name, stray in names.items():
            with self.subTest(name):
                self.cluster.sql('postgres', f'CREATE DATABASE {name}')
                try:
                    oid = int(self.cluster.sql('postgres', f"SELECT oid FROM pg_database WHERE datname = '{name}'"))
                    self.assertEqual(looked_up(self.cluster.sql('postgres', look_up_sql('bound_a', oid, None, reserved)))[2], stray)
                finally:
                    self.cluster.sql('postgres', f'DROP DATABASE {name}')

    def test_the_ai_database_is_the_one_its_init_script_creates(self):
        self.assertIn(f'CREATE DATABASE {AI_DATABASE} OWNER', (REPO / 'deploy/ai/init-db.sh').read_text(encoding='utf-8'))

    def test_the_runtime_role_can_neither_read_nor_write_a_token(self):
        token = 'a' * 32
        self.cluster.sql('postgres', write_token_sql(token, set()))
        try:
            for statement in (f'SELECT token FROM {COPIES_TOKEN_TABLE}', f"INSERT INTO {COPIES_TOKEN_TABLE} VALUES ('x', 1)",
                              f'DELETE FROM {COPIES_TOKEN_TABLE}', f'DROP TABLE {COPIES_TOKEN_TABLE}'):
                with self.subTest(statement), self.assertRaises(subprocess.CalledProcessError) as refused:
                    self.cluster.sql('postgres', statement, role='odoo')
                self.assertRegex(refused.exception.stderr.decode(), 'permission denied|must be owner')
        finally:
            self.cluster.sql('postgres', f'DROP TABLE {COPIES_TOKEN_TABLE}')

    def test_the_rule_flags_what_the_odoo_listing_shows_the_role_minus_the_bound_list(self):
        listed = self.cluster.sql('postgres', self.listing, role='odoo').splitlines()
        self.assertEqual(sorted([*BOUND, *RETIRED, *STRAY]), listed)
        for bound in ([], BOUND, [*BOUND, *RETIRED], [*BOUND, 'stray_two'], listed, [*listed, 'not_a_database']):
            with self.subTest(bound=bound):
                expected = [name for name in listed if name not in bound]
                self.assertEqual(('unbound_database_granted', ', '.join(expected)) if expected else None,
                                 refusal(self.cluster, self.assertion(bound)))

    def test_a_database_the_role_owns_is_refused_by_name_whatever_the_list_and_its_acl(self):
        for name, options in (('owned_null', ''), ('owned_template', 'IS_TEMPLATE true ALLOW_CONNECTIONS false')):
            with self.subTest(database=name):
                self.cluster.sql('postgres', f'CREATE DATABASE {name} OWNER odoo {options}')
                try:
                    for bound in ([], [*BOUND, *RETIRED, *STRAY, name]):  # bound or not, the role owns none
                        self.assertEqual(('database_owner_rejected', name), refusal(self.cluster, self.assertion(bound)))
                finally:
                    self.cluster.sql('postgres', f'ALTER DATABASE {name} WITH IS_TEMPLATE false')
                    self.cluster.sql('postgres', f'DROP DATABASE {name}')
