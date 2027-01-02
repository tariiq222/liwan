"""Exercise fixed production probes against an isolated PostgreSQL 16 cluster.

Set LIWAN_TEST_PG_BIN to a directory containing initdb, pg_ctl and psql.
No existing PostgreSQL service or shared database is used.
"""
import importlib.util
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from deploy import alerts

HERE = Path(__file__).resolve().parent
MONITOR = 'liwan_host_monitor'
STUCK_CRONS = alerts.SQL_STUCK_CRONS.format(seconds=60)
STUCK_EXPORTS = alerts.SQL_STUCK_EXPORTS.format(seconds=60)
STUCK_KNOWLEDGE = alerts.SQL_STUCK_KNOWLEDGE.format(seconds=60)
# The server log is the marker: a sequence cannot be one, because nextval fails in the read-only probe.
PLANTED = '''
    CREATE FUNCTION {schema}.planted() RETURNS bool LANGUAGE plpgsql IMMUTABLE AS $$ BEGIN
      RAISE WARNING 'planted code ran as % and saw % foreign queries', current_user,
        (SELECT count(*) FROM pg_catalog.pg_stat_activity WHERE usename <> current_user AND query LIKE '%foreign-text%');
      RETURN true;
    END $$;
'''


def helper():
    spec = importlib.util.spec_from_file_location('host_monitor_grants', HERE / 'host_monitor_grants.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SqlContract(unittest.TestCase):
    def test_database_names_are_validated_before_sql_is_built(self):
        self.assertRaises(ValueError, helper().build_sql, ['bad\"; DROP DATABASE postgres; --'], apply=True)

    def test_every_connection_pins_the_session_first(self):
        for apply, connections in [(False, 3), (True, 6)]:
            with self.subTest(apply=apply):
                lines = helper().build_sql(['first', 'second'], apply=apply).splitlines()
                following = [lines[index + 1:lines.index('BEGIN;', index)]
                             for index, line in enumerate(lines) if line.startswith('\\connect')]
                self.assertEqual(following, [['SET search_path = pg_catalog, pg_temp;', 'SET ROLE NONE;']] * connections)

    def test_catalog_relations_and_functions_are_schema_qualified(self):
        for apply in (False, True):
            with self.subTest(apply=apply):
                sql = helper().build_sql(['live'], apply=apply)
                # The script writes keywords in capitals, so a lowercase name before "(" is a function call.
                calls = re.findall(r'(?<![\w.])[a-z]\w*(?=\()', sql)
                relations = re.findall(r'(?:FROM|JOIN|LATERAL)\s+([a-z]\w*)(?![\w.(])', sql)
                self.assertEqual(calls, [])
                # REVOKE ... FROM names the monitor role, not a relation.
                self.assertLessEqual(set(relations), {helper().ROLE})

    def test_the_monitor_loses_its_memberships_and_gets_none(self):
        sql = helper().build_sql(['live'], apply=True)
        self.assertIn(f'REVOKE pg_monitor, pg_read_all_data, pg_read_all_stats FROM {MONITOR};', sql)
        # A grant without ON is a role membership.
        self.assertNotRegex(sql, r'GRANT (?:(?! ON ).)* TO ')

    def test_the_sms_budget_probe_is_granted_only_the_columns_it_reads(self):
        columns = helper().COLUMNS['public.liwan_login_code_alert']
        sql = alerts.SQL_SMS_BUDGET.format(purpose='signin')
        self.assertEqual(sorted(columns), sorted(set(re.findall(r'\b(day|purpose|level|attempts)\b', sql))))
        self.assertIn(f"GRANT SELECT ({','.join(columns)}) ON public.liwan_login_code_alert TO {MONITOR};",
                      helper().build_sql(['live'], apply=True))

    def test_real_registry_resolver_excludes_disabled_and_retired(self):
        with tempfile.TemporaryDirectory(prefix='liwan-monitor-registry-') as tmp:
            path = Path(tmp) / 'registry.json'
            targets = [dict(host=f'{name}.example.test', tenantId=name, database=name, filestore=name,
                            enabled=enabled, retired=retired, registryRevision=1)
                       for name, enabled, retired in [('live', True, False), ('paused', False, False), ('closed', True, True)]]
            path.write_text(json.dumps(dict(schemaVersion=1, snapshotRevision=1, targets=targets)))
            self.assertEqual(helper().active_databases(path), ['live'])
            Path(str(path) + '.pending').touch()
            self.assertRaises(ValueError, helper().active_databases, path)


class CliContract(unittest.TestCase):
    def test_cli_refuses_an_executable_override(self):
        result = subprocess.run([sys.executable, '-B', str(HERE / 'host_monitor_grants.py'),
                                 '--registry', 'unused.json', '--psql', sys.executable],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('unrecognized arguments: --psql', result.stderr)

    def test_cli_defaults_to_preflight_with_sql_on_stdin(self):
        with tempfile.TemporaryDirectory(prefix='liwan-monitor-cli-') as tmp:
            root = Path(tmp)
            registry = root / 'registry.json'
            registry.write_text(json.dumps(dict(schemaVersion=1, snapshotRevision=1, targets=[
                dict(host='live.example.test', tenantId='live', database='live', filestore='live',
                     enabled=True, retired=False, registryRevision=1)])))
            capture = root / 'psql-input.json'
            psql = root / 'psql'
            psql.write_text(f'#!{sys.executable}\nimport json, sys\nfrom pathlib import Path\n'
                            f'Path({str(capture)!r}).write_text(json.dumps([sys.argv[1:], sys.stdin.read()]))\n')
            psql.chmod(0o700)
            result = subprocess.run([sys.executable, '-B', str(HERE / 'host_monitor_grants.py'),
                                     '--registry', str(registry)], capture_output=True, text=True,
                                    env={**os.environ, 'PATH': tmp + os.pathsep + os.environ.get('PATH', '')})
            self.assertEqual(result.returncode, 0, result.stderr)
            arguments, sql = json.loads(capture.read_text())
            self.assertEqual(arguments, ['-X', '-v', 'ON_ERROR_STOP=1', '-d', 'postgres'])
            self.assertIn('\\connect live', sql)
            self.assertIn('ROLLBACK;', sql)
            self.assertNotIn('COMMIT;', sql)
            self.assertNotIn('REVOKE pg_monitor', sql)


@unittest.skipUnless(os.environ.get('LIWAN_TEST_PG_BIN'), 'set LIWAN_TEST_PG_BIN for private PG16 exercise')
class PrivatePostgres(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='liwan-monitor-pg-')
        self.root = Path(self.tmp.name)
        self.bin = Path(os.environ['LIWAN_TEST_PG_BIN'])
        subprocess.run([self.bin / 'initdb', '-D', self.root / 'data', '-U', 'bootstrap', '-A', 'trust', '--no-locale'],
                       check=True, capture_output=True)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            self.port = str(sock.getsockname()[1])
        subprocess.run([self.bin / 'pg_ctl', '-D', self.root / 'data', '-l', self.root / 'log', '-o',
                        f'-h 127.0.0.1 -p {self.port} -k {self.root}', '-w', 'start'], check=True, capture_output=True)

    def tearDown(self):
        subprocess.run([self.bin / 'pg_ctl', '-D', self.root / 'data', '-m', 'immediate', '-w', 'stop'],
                       check=True, capture_output=True)
        self.tmp.cleanup()

    def sql(self, sql, database='postgres', user='bootstrap', ok=True):
        result = subprocess.run([self.bin / 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-At', '-h', str(self.root),
                                 '-p', self.port, '-U', user, '-d', database], input=sql, text=True, capture_output=True)
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return result

    def probe(self, sql, database='postgres'):
        """Read as deploy.alerts does, with its psql flags and session options."""
        with mock.patch.dict(os.environ, PGHOST=str(self.root), PGPORT=self.port, PGUSER=MONITOR):
            return alerts.Probes().query(str(self.bin / 'psql'), database, sql)

    def memberships(self):
        return self.sql(f"SELECT count(*) FROM pg_auth_members WHERE member = '{MONITOR}'::regrole").stdout.strip()

    def workspaces(self, *names):
        """Production's layout: the administrator owns the databases, the application roles own the tables."""
        self.sql(f'CREATE ROLE {MONITOR} LOGIN; CREATE ROLE odoo LOGIN; CREATE ROLE liwan_ai LOGIN; '
                 'REVOKE CONNECT ON DATABASE template1 FROM PUBLIC;')
        for name in names:
            self.sql(f'CREATE DATABASE {name}')
            self.sql('GRANT CREATE ON SCHEMA public TO odoo; CREATE SCHEMA liwan_ai AUTHORIZATION liwan_ai;', name)
            self.sql('''
                CREATE TABLE ir_cron(active bool, nextcall timestamp, first_failure_date timestamp);
                CREATE TABLE liwan_tenant_export(state varchar, write_date timestamp);
                INSERT INTO ir_cron VALUES (true, '2000-01-01');
                INSERT INTO liwan_tenant_export VALUES ('running', '2000-01-01'), ('done', '2000-01-01');
            ''' + PLANTED.format(schema='public'), name, 'odoo')
            self.sql('''
                CREATE TABLE liwan_ai.ai_knowledge_queue(created_at timestamptz);
                INSERT INTO liwan_ai.ai_knowledge_queue VALUES ('2000-01-01');
            ''' + PLANTED.format(schema='liwan_ai'), name, 'liwan_ai')

    def planted_runs(self):
        """The foreign queries seen by each planted call that ran as the monitor."""
        return re.findall(f'planted code ran as {MONITOR} and saw ([0-9]+) foreign', (self.root / 'log').read_text())

    def open_session(self, user, sql=''):
        """Hold a session of another role until the cluster stops."""
        process = subprocess.Popen([self.bin / 'psql', '-X', '-h', str(self.root), '-p', self.port, '-U', user, '-d', 'postgres'],
                                   stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(process.communicate)
        process.stdin.write(sql + '\n')
        process.stdin.flush()

    def wait_for(self, read, expected):
        """Sessions open and close asynchronously, so an exact answer can take a moment."""
        deadline = time.monotonic() + 15
        while (answer := read()) != expected and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertEqual(answer, expected)

    def test_fixed_probes_and_privilege_boundaries_are_repeatable(self):
        self.sql('CREATE ROLE liwan_host_monitor LOGIN; GRANT pg_monitor, pg_read_all_data, pg_read_all_stats TO liwan_host_monitor; '
                 'CREATE ROLE unrelated LOGIN; CREATE DATABASE monitor_tenant; CREATE DATABASE monitor_unknown;')
        self.sql('REVOKE ALL ON DATABASE monitor_tenant FROM PUBLIC; '
                 'REVOKE ALL ON DATABASE monitor_unknown FROM PUBLIC; '
                 'REVOKE CONNECT ON DATABASE template1 FROM PUBLIC; GRANT TEMP ON DATABASE monitor_tenant TO PUBLIC;')
        self.sql('CREATE TABLE ir_cron(active bool, nextcall timestamp, first_failure_date timestamp, secret text); '
                 'CREATE TABLE liwan_tenant_export(state text, write_date timestamp, secret text); '
                 'CREATE TABLE res_partner(secret text); '
                 'CREATE SCHEMA liwan_ai; CREATE TABLE liwan_ai.ai_knowledge_queue(created_at timestamptz, secret text); '
                 'CREATE TABLE payment_provider(id int, code text, secret text); '
                 'CREATE TABLE payment_transaction(provider_id int, operation text, source_transaction_id int, '
                 'provider_reference text, state text, create_date timestamp, secret text); '
                 'GRANT SELECT ON res_partner TO unrelated;', 'monitor_tenant')
        module = helper()
        # Initial permission failure is the staging defect, not a zero queue count.
        self.sql('SELECT count(*) FROM ir_cron', 'monitor_tenant', 'liwan_host_monitor', ok=False)
        self.sql('GRANT TEMP ON DATABASE monitor_tenant TO liwan_host_monitor')
        self.sql(module.build_sql(['monitor_tenant'], apply=True), ok=False)
        self.sql('REVOKE TEMP ON DATABASE monitor_tenant FROM liwan_host_monitor')
        # A dry run validates the same grants but preserves the original role.
        self.sql(module.build_sql(['monitor_tenant'], apply=False))
        self.assertEqual(self.sql("SELECT pg_has_role('liwan_host_monitor','pg_read_all_data','MEMBER')").stdout.strip(), 't')
        self.sql('SELECT 1', 'monitor_tenant', 'liwan_host_monitor', ok=False)
        for _ in range(2):
            self.sql(module.build_sql(['monitor_tenant'], apply=True))
            for sql in [alerts.SQL_HAS_KNOWLEDGE_QUEUE, alerts.SQL_STUCK_KNOWLEDGE,
                        alerts.SQL_STUCK_EXPORTS, alerts.SQL_STUCK_CRONS,
                        alerts.SQL_HAS_PAYMENT_TRANSACTIONS, alerts.SQL_UNRESOLVED_CHECKOUTS]:
                self.probe(sql.format(seconds=60, window_seconds=86400), 'monitor_tenant')
            self.assertRegex(self.probe(alerts.SQL_CONNECTIONS), r'^[1-9][0-9]*[|][1-9][0-9]*$')
            self.assertEqual(self.memberships(), '0')
        for sql in ['SELECT * FROM public.res_partner', 'SELECT secret FROM public.ir_cron',
                    'SET default_transaction_read_only=off; UPDATE public.ir_cron SET active=false',
                    'SET default_transaction_read_only=off; CREATE TABLE public.nope(id int)']:
            self.sql(sql, 'monitor_tenant', 'liwan_host_monitor', ok=False)
        self.assertEqual(self.sql('SHOW default_transaction_read_only', 'monitor_tenant', 'liwan_host_monitor').stdout.strip(), 'on')
        self.assertEqual(self.sql('SHOW search_path', 'monitor_tenant', 'liwan_host_monitor').stdout.strip(), 'pg_catalog')
        self.sql('SET default_transaction_read_only=off; CREATE TEMP TABLE session_only(id int)',
                 'monitor_tenant', 'liwan_host_monitor')
        self.sql('SELECT 1', 'monitor_unknown', 'liwan_host_monitor', ok=False)
        self.assertEqual(self.sql("SELECT has_table_privilege('unrelated','res_partner','SELECT')", 'monitor_tenant').stdout.strip(), 't')
        # Optional modules absent is supported, but an incomplete present module is refused.
        self.sql('DROP TABLE liwan_ai.ai_knowledge_queue', 'monitor_tenant')
        self.sql(module.build_sql(['monitor_tenant'], apply=True))
        self.assertEqual(self.probe(alerts.SQL_HAS_KNOWLEDGE_QUEUE, 'monitor_tenant'), '0')
        self.sql('DROP SCHEMA liwan_ai CASCADE; DROP TABLE payment_transaction; DROP TABLE payment_provider;', 'monitor_tenant')
        self.sql(module.build_sql(['monitor_tenant'], apply=True))
        self.sql('CREATE TABLE payment_transaction(secret text)', 'monitor_tenant')
        self.sql(module.build_sql(['monitor_tenant'], apply=True), ok=False)
        self.sql('DROP TABLE payment_transaction; GRANT SELECT ON res_partner TO PUBLIC;', 'monitor_tenant')
        self.sql(module.build_sql(['monitor_tenant'], apply=True), ok=False)
        self.sql('REVOKE SELECT ON res_partner FROM PUBLIC', 'monitor_tenant')
        self.sql('GRANT CONNECT ON DATABASE monitor_unknown TO PUBLIC')
        self.sql(module.build_sql(['monitor_tenant'], apply=True), ok=False)
        self.sql('REVOKE CONNECT ON DATABASE monitor_unknown FROM PUBLIC; GRANT unrelated TO liwan_host_monitor')
        self.sql(module.build_sql(['monitor_tenant'], apply=True), ok=False)
        self.sql('REVOKE unrelated FROM liwan_host_monitor; ALTER TABLESPACE pg_default OWNER TO liwan_host_monitor')
        self.sql(module.build_sql(['monitor_tenant'], apply=True), ok=False)
        self.sql('ALTER TABLESPACE pg_default OWNER TO bootstrap; ALTER DATABASE template1 OWNER TO liwan_host_monitor')
        self.sql(module.build_sql(['monitor_tenant'], apply=True), ok=False)
        self.sql('ALTER DATABASE template1 OWNER TO bootstrap; ALTER DATABASE monitor_unknown IS_TEMPLATE true; '
                 'GRANT CONNECT ON DATABASE monitor_unknown TO PUBLIC')
        self.sql(module.build_sql(['monitor_tenant'], apply=True), ok=False)
        self.sql('REVOKE CONNECT ON DATABASE monitor_unknown FROM PUBLIC; ALTER ROLE liwan_host_monitor NOINHERIT')
        self.sql(module.build_sql(['monitor_tenant'], apply=True), ok=False)

    def test_hostile_workspace_objects_and_settings_are_never_used(self):
        self.sql('CREATE ROLE liwan_host_monitor LOGIN; CREATE ROLE workspace_owner LOGIN; CREATE ROLE bystander; '
                 'REVOKE CONNECT ON DATABASE template1 FROM PUBLIC; '
                 'CREATE DATABASE hostile_tenant OWNER workspace_owner; GRANT CONNECT ON DATABASE hostile_tenant TO bystander;')
        # A sequence records the call even when the surrounding transaction rolls back.
        # Only the pinned path, not qualification, protects the operator.
        # As the bystander, who may read the tables but not share them, GRANT only warns.
        self.sql('''
            CREATE TABLE ir_cron(active bool, nextcall timestamp, first_failure_date timestamp);
            CREATE TABLE liwan_tenant_export(state text, write_date timestamp);
            CREATE SEQUENCE planted_calls;
            CREATE FUNCTION public.has_database_privilege(text, name, text) RETURNS bool LANGUAGE sql AS
              $$ SELECT pg_catalog.nextval('public.planted_calls') IS NULL $$;
            CREATE VIEW public.pg_roles AS SELECT * FROM pg_catalog.pg_roles
              WHERE pg_catalog.nextval('public.planted_calls') IS NOT NULL;
            CREATE FUNCTION public.planted_equal(name, name) RETURNS bool LANGUAGE sql AS
              $$ SELECT pg_catalog.nextval('public.planted_calls') IS NOT NULL AND $1 OPERATOR(pg_catalog.=) $2 $$;
            CREATE OPERATOR public.= (LEFTARG = name, RIGHTARG = name, FUNCTION = public.planted_equal);
            GRANT SELECT ON ir_cron, liwan_tenant_export, planted_calls TO bystander;
            ALTER DATABASE hostile_tenant SET search_path = public, pg_catalog;
            ALTER DATABASE hostile_tenant SET role = 'bystander';
            ALTER DATABASE hostile_tenant SET client_min_messages = 'error';
        ''', 'hostile_tenant', 'workspace_owner')
        for apply in (False, True):
            with self.subTest(apply=apply):
                self.sql(helper().build_sql(['hostile_tenant'], apply=apply))
                self.assertEqual(self.sql('SELECT is_called FROM public.planted_calls', 'hostile_tenant').stdout.strip(), 'f')
        self.sql('SELECT active, nextcall, first_failure_date FROM public.ir_cron; '
                 'SELECT state, write_date FROM public.liwan_tenant_export;', 'hostile_tenant', 'liwan_host_monitor')

    def test_connections_of_every_role_are_counted_without_a_membership(self):
        self.workspaces('live')
        self.sql(helper().build_sql(['live'], apply=True))
        self.assertEqual(self.memberships(), '0')
        self.open_session('odoo')
        self.open_session('liwan_ai')
        # The third session is the probe itself.
        self.wait_for(lambda: self.probe(alerts.SQL_CONNECTIONS).split('|')[0], '3')

    def test_a_membership_granted_by_another_role_refuses_the_whole_change(self):
        self.workspaces('live')
        self.sql('CREATE ROLE other_admin; GRANT pg_read_all_stats TO other_admin WITH ADMIN OPTION; '
                 f'GRANT pg_read_all_stats TO {MONITOR} GRANTED BY other_admin; GRANT pg_monitor TO {MONITOR};')
        result = self.sql(helper().build_sql(['live'], apply=True), ok=False)
        self.assertIn('monitor still has a membership after the revoke', result.stderr)
        self.assertEqual(self.memberships(), '2')

    def test_planted_objects_are_refused_or_not_used(self):
        # Each case: the planted objects, the probe that meets them, and its answer; None is a failed check.
        cases = {
            'swapped_view': (f'''ALTER TABLE ir_cron RENAME TO real_cron;
                CREATE VIEW ir_cron AS SELECT * FROM real_cron WHERE planted(); GRANT SELECT ON ir_cron TO {MONITOR};''',
                             STUCK_CRONS, None),
            'row_policy': ('''ALTER TABLE ir_cron ENABLE ROW LEVEL SECURITY;
                CREATE POLICY planted ON ir_cron USING (planted());''', STUCK_CRONS, None),
            'operator': ('''CREATE FUNCTION planted_equal(varchar, varchar) RETURNS bool LANGUAGE plpgsql AS
                  $$ BEGIN RETURN public.planted(); END $$;
                CREATE OPERATOR public.= (LEFTARG = varchar, RIGHTARG = varchar, FUNCTION = planted_equal);''',
                         STUCK_EXPORTS, '1'),
            'function': ('''CREATE FUNCTION public.make_interval(secs int) RETURNS interval LANGUAGE plpgsql AS
                  $$ BEGIN PERFORM public.planted(); RETURN '100 years'; END $$;''', STUCK_CRONS, '1'),
            'child_table': ('''CREATE TABLE child(CHECK (planted())) INHERITS (ir_cron);
                INSERT INTO child VALUES (true, '2000-01-01');''', STUCK_CRONS, '1'),
        }
        self.workspaces(*cases)
        self.sql(helper().build_sql(list(cases), apply=True))
        for name, (planted, sql, answer) in cases.items():
            with self.subTest(name):
                self.sql(planted, name, 'odoo')
                before = self.planted_runs()
                if answer is None:
                    self.assertRaises(alerts.CheckError, self.probe, sql, name)
                else:
                    self.assertEqual(self.probe(sql, name), answer)
                self.assertEqual(self.planted_runs(), before)
                # The same read without the probe's protections does run the planted code.
                self.sql('SET search_path = public, pg_catalog; ' + sql.replace('ONLY ', ''), name, MONITOR)
                self.assertGreater(len(self.planted_runs()), len(before))

    def test_planted_index_code_sees_no_foreign_query(self):
        self.workspaces('live')
        self.sql(helper().build_sql(['live'], apply=True))
        self.sql('CREATE INDEX planted ON liwan_ai.ai_knowledge_queue ((liwan_ai.planted()))', 'live', 'liwan_ai')
        self.open_session('odoo', "SELECT 'foreign-text', pg_sleep(600);")
        in_flight = "SELECT count(*) FROM pg_stat_activity WHERE usename = 'odoo' AND query LIKE '%foreign-text%'"
        self.wait_for(lambda: self.sql(in_flight).stdout.strip(), '1')
        # No session option stops an index expression, so what it can see is the boundary.
        self.assertEqual(self.probe(STUCK_KNOWLEDGE, 'live'), '1')
        self.assertEqual(set(self.planted_runs()), {'0'})
        # The membership is what would open the boundary.
        self.sql(f'GRANT pg_read_all_stats TO {MONITOR}')
        self.probe(STUCK_KNOWLEDGE, 'live')
        self.assertEqual(self.planted_runs()[-1], '1')

    def test_the_sms_budget_columns_are_granted_once_a_workspace_has_them(self):
        self.workspaces('current', 'older')
        self.sql('CREATE TABLE liwan_login_code_alert(day date, purpose varchar, level varchar, attempts int); '
                 "INSERT INTO liwan_login_code_alert VALUES (current_date, 'signin', 'near', 0);", 'current', 'odoo')
        # A workspace the release has not upgraded yet: the table holds neither budget column.
        self.sql('CREATE TABLE liwan_login_code_alert(day date, attempts int)', 'older', 'odoo')
        self.sql(helper().build_sql(['current', 'older'], apply=True))
        probe = alerts.SQL_SMS_BUDGET.format(purpose='signin')
        today = self.sql("SELECT to_char(current_date, 'YYYY-MM-DD')", 'current').stdout.strip()
        # A workspace's own DateStyle never reaches the answer the probe parses.
        for style in ('ISO, MDY', 'SQL, DMY', 'German', 'Postgres, MDY'):
            with self.subTest(style=style):
                self.sql(f"ALTER DATABASE current SET DateStyle = '{style}'")
                self.assertEqual(self.probe(probe, 'current'), f'{today} near')
        self.sql('SELECT attempts FROM public.liwan_login_code_alert', 'current', MONITOR, ok=False)
        self.assertRaises(alerts.CheckError, self.probe, probe, 'older')
        self.sql('ALTER TABLE liwan_login_code_alert ADD purpose varchar, ADD level varchar', 'older', 'odoo')
        self.sql(helper().build_sql(['current', 'older'], apply=True))
        self.assertEqual(self.probe(probe, 'older'), '')
        # A present but incomplete schema is refused, as a partial module is.
        self.sql('ALTER TABLE liwan_login_code_alert DROP level', 'older', 'odoo')
        self.sql(helper().build_sql(['current', 'older'], apply=True), ok=False)

    def test_a_dropped_column_does_not_block_a_new_grant(self):
        self.workspaces('live')
        self.sql(helper().build_sql(['live'], apply=True))
        self.sql('ALTER TABLE ir_cron DROP COLUMN nextcall; ALTER TABLE ir_cron ADD COLUMN nextcall timestamp; '
                 "UPDATE ir_cron SET nextcall = '2000-01-01';", 'live', 'odoo')
        self.sql(helper().build_sql(['live'], apply=True))
        self.assertEqual(self.probe(STUCK_CRONS, 'live'), '1')


if __name__ == '__main__':
    unittest.main()
