# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The upgrade of a restored copy: what refuses it, what it may reach, and what every way of ending leaves behind.

The copy is a real one, prepared from a real capture on a throwaway PostgreSQL server, and every question the command asks it
is answered by that server. Compose is faked, so nothing here starts a container; the one exception is ``compose config``, which
only renders: the override is laid over the real stack with it.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from deploy import test_workspace_restore_prepare as prepared
from deploy.backup.lock import (
    RELEASE_DATABASE,
    ReleaseHold,
    database_lock,
    lock_directory,
)
from deploy.backup.tenant_restore import AI_TENANT_SCHEMA
from deploy.backup.verify import expected_modules
from deploy.release import tenant_upgrade
from deploy.release.tenant_postgres import (
    ODOO_RUNTIME_ROLE,
    tenant_isolation_statements,
)
from deploy.restore import record as record_files
from deploy.restore import release_difference, release_state, upgrade, workspace_copy
from deploy.restore.release_difference import AI_TABLES, AiVersions
from deploy.restore.stack import RestoreStageError, RuntimeConfig, Stack
from deploy.restore.workspace_copy import (
    CopyNames,
    CopyState,
    CopyUnprovenError,
    WorkspaceCopy,
)
from deploy.stack import render as stack_render

DEPLOY = Path(__file__).resolve().parent
REPO = DEPLOY.parent
LIVE, OTHER, OTHER_TENANT, PROJECT, TENANT = prepared.LIVE, prepared.OTHER, prepared.OTHER_TENANT, prepared.PROJECT, prepared.TENANT
COMMIT, ODOO_COMMIT = prepared.COMMIT, prepared.ODOO_COMMIT
# What the host runs: one module newer than in the backup, one the backup does not have, the others as they were.
RUNNING = {**prepared.RUNNING, 'liwan_core': '19.0.2.0.0', 'liwan_hr': '19.0.1.0.0'}
REQUIRED = [*prepared.RELEASE_MODULES, 'liwan_hr']
# What the copy of every test needs.
PLAN = {**prepared.RELOAD, 'older': ['liwan_core'], 'missing': ['liwan_hr']}
CUSTOMER_VALUE = 'the salary of Huda'
# The stages that work on the copy itself once its state says `upgrading`.
CHANGING_STAGES = ('upgrade-ai', 'upgrade-odoo', 'upgrade-log', 'upgrade-smoke')
STORAGE_STAGES = ('suspend-storage', 'resume-storage')
FINGERPRINT_SQL = "SELECT json_build_array((SELECT json_agg(m ORDER BY id) FROM ir_module_module m), (SELECT json_agg(a ORDER BY id) FROM ir_attachment a))"
# The tables an AI state has, the versions of its marker, and what the service's `--initialize-tenant` does to one.
AI_VERSION_SQL = "SELECT json_build_array(state_version, checkpoint_version, to_jsonb(m) -> 'schema_version') FROM liwan_ai.ai_tenant_schema m"


def ai_state_sql(state: str, checkpoint: int, schema: int) -> str:
    """A finished AI state: every table, with columns only where a version is read."""
    plain = [table for table in AI_TABLES if table not in ('checkpoint_migrations', 'ai_tenant_schema')]
    return (''.join(f'CREATE TABLE liwan_ai.{table} (id integer);' for table in plain)
            + 'CREATE TABLE liwan_ai.checkpoint_migrations (v integer PRIMARY KEY);'
            f'INSERT INTO liwan_ai.checkpoint_migrations SELECT generate_series(0, {checkpoint});'
            'CREATE TABLE liwan_ai.ai_tenant_schema (singleton boolean PRIMARY KEY DEFAULT true, state_version text NOT NULL, '
            'checkpoint_version integer NOT NULL, schema_version integer NOT NULL);'
            f"INSERT INTO liwan_ai.ai_tenant_schema VALUES (true, '{state}', {checkpoint}, {schema});")


class UpgradeHost(prepared.Host):
    """The shared host with a compose that can render, and an Odoo that raises the modules of the database it is given."""

    def __init__(self, *arguments) -> None:
        super().__init__(*arguments)
        self.odoo_runs: list[tuple[list[str], bytes]] = []  # each with the override it ran under
        self.ai_runs: list[tuple[list[str], bytes]] = []
        self.renders: list[str] = []  # the overrides compose was asked to show
        self.upgraded_sql = ''  # what the release's migrations do beside raising the versions
        self.odoo_log = f'INFO {CUSTOMER_VALUE}\n'
        self.ai_sql = ''  # what `--initialize-tenant` does in place of bringing the state to the running versions
        self.smoke_answer = 'UPGRADE_SMOKE_SEALED inspected=0\nUPGRADE_SMOKE_OK installed=3\n'
        self.calls = 0
        self.lie: tuple[int, str] | None = None  # the number of a command, and how its answer is a lie
        self.interrupt = lambda: None  # called before and after every command

    def __call__(self, argv, **kwargs):
        argv = [str(argument) for argument in argv]
        self.interrupt()
        self.calls += 1
        lie = self.lie[1] if self.lie and self.lie[0] == self.calls else None
        if lie in ('empty', 'garbage'):
            return subprocess.CompletedProcess(argv, 0, '' if lie == 'empty' else 'so it is said\n', '')
        done = self.answer(argv, kwargs)
        self.interrupt()
        if lie == 'truncated':
            return subprocess.CompletedProcess(argv, 0, done.stdout[:len(done.stdout) // 2], '')
        return done

    def answer(self, argv: list[str], kwargs) -> subprocess.CompletedProcess:
        if argv[0] == 'python3':
            return self.on_the_host(argv, 'upgrade-log', lambda: subprocess.run([sys.executable, *argv[1:]], check=kwargs.pop('check'), **kwargs))
        return super().__call__(argv, **kwargs)

    def render(self, argv: list[str], stage: str, override: str) -> subprocess.CompletedProcess:
        if override:
            self.renders.append(override)
        return super().render(argv, stage, override)

    def initialize_ai(self, database: str) -> None:
        """What the AI service does, as its role: every table of a new state with the marker last, or the schema version of an older one."""
        state, checkpoint, schema = self.ai
        if self.cluster.sql(database, "SELECT to_regclass('liwan_ai.ai_tenant_schema')", role='liwan_ai'):
            sql = ('ALTER TABLE liwan_ai.ai_tenant_schema ADD COLUMN IF NOT EXISTS schema_version integer NOT NULL DEFAULT 1;'
                   f'UPDATE liwan_ai.ai_tenant_schema SET schema_version = {schema};')
        else:
            sql = ai_state_sql(state, checkpoint, schema)
        self.cluster.sql(database, self.ai_sql or sql, role='liwan_ai')

    def execute(self, argv: list[str], stage: str, kwargs) -> subprocess.CompletedProcess:
        if stage not in ('upgrade-ai', 'upgrade-odoo', 'upgrade-smoke'):
            return super().execute(argv, stage, kwargs)
        assert kwargs['stderr'] == subprocess.STDOUT, 'both services write their log to stderr'
        if stage == 'upgrade-ai':
            self.ai_runs.append((argv, Path(argv[argv.index('run') - 1]).read_bytes()))
            self.initialize_ai(argv[-1])
            return subprocess.CompletedProcess(argv, 0, '', None)
        self.odoo_runs.append((argv, Path(argv[argv.index('run') - 1]).read_bytes()))
        if stage == 'upgrade-smoke':
            assert kwargs['input'] == (DEPLOY / 'odoo' / 'upgrade_smoke.py').read_text(encoding='utf-8')
            return subprocess.CompletedProcess(argv, 0, self.smoke_answer, None)
        running = json.loads((self.root / 'code' / 'odoo' / 'odoo' / 'modules' / 'running.json').read_text(encoding='utf-8'))
        named = argv[argv.index('-i') + 1].split(',')
        values = ', '.join(f"('{name}', '{version}')" for name, version in running.items())
        self.cluster.sql(argv[argv.index('-d') + 1], (
            f'CREATE TEMP TABLE running AS SELECT * FROM (VALUES {values}) v(name, version);'
            "UPDATE ir_module_module m SET latest_version = version FROM running r WHERE r.name = m.name AND state = 'installed';"
            "INSERT INTO ir_module_module (name, state, latest_version) SELECT name, 'installed', version FROM running r "
            f"WHERE name IN ({', '.join(repr(name) for name in named)}) AND NOT EXISTS (SELECT FROM ir_module_module m WHERE m.name = r.name);"
            f'{self.upgraded_sql}'), role=ODOO_RUNTIME_ROLE)
        return subprocess.CompletedProcess(argv, 0, self.odoo_log, None)


class UpgradeCase(prepared.CommandCase):
    """A host that serves one release, and a tenant whose finished copy is behind it."""

    host_class = UpgradeHost

    def setUp(self) -> None:
        super().setUp()
        for name in ('tools/upgrade_log_guard.py', 'deploy/odoo/upgrade_smoke.py'):
            (self.checkout / name).parent.mkdir(parents=True)
            shutil.copy(REPO / name, self.checkout / name)
        self.make_copy()
        self.ready = self.names.state_path(self.state).read_bytes()
        self.before = self.fingerprint()
        self.host.running_versions(RUNNING)
        self.required = list(REQUIRED)
        self.start = len(self.host.commands())
        self.host.calls = 0

    def assert_the_host_was_left_alone(self) -> None:
        """Every command of the upgrade is a render, a check of a log, or a one-off Odoo or AI service on the copy; none names another tenant or the live one."""
        compose = ['docker', 'compose', '--project-name', PROJECT, '--env-file', str(self.root / 'env'), '--file', str(self.root / 'compose.yml')]
        rest = []
        for entry in self.host.commands():
            argv = entry['argv']
            if entry['stage'] == 'isolation':
                self.assertEqual(argv, [*compose, '--file', '-', 'config', '--format', 'json', 'odoo', *(('ai',) if self.host.ai else ())])
            elif argv[0] == 'python3':
                self.assertEqual(argv[:3], ['python3', '-B', str(self.checkout / 'tools' / 'upgrade_log_guard.py')])
            elif '--pull' in argv:
                self.assertEqual((argv[:len(compose)], argv[len(compose)]), (compose, '--file'))
                self.assertEqual(argv[len(compose) + 2:len(compose) + 9], ['run', '--rm', '--no-deps', '--pull', 'never', '-T', '--name'])
                self.assertTrue(argv[len(compose) + 9].startswith(f'{PROJECT}{self.names.container_mark}'))
            else:
                rest.append(entry)
                continue
            self.assertEqual(entry['listed'], [LIVE], entry['stage'])
        with mock.patch.object(self.host, 'commands', lambda: rest):
            super().assert_the_host_was_left_alone()

    # -- the copy ------------------------------------------------------------------------------------------------------------

    def fingerprint(self) -> str:
        """Everything an upgrade changes in the copy."""
        return self.cluster.sql(self.names.database, FINGERPRINT_SQL)

    def upgrade(self, *extra: str, tenant: str = TENANT):
        return self.command('upgrade', '--tenant', tenant, *self.audit(*extra))

    def upgrade_commands(self) -> list[dict]:
        return self.host.commands()[self.start:]

    def modules(self) -> dict[str, str]:
        rows = self.cluster.sql(self.names.database, "SELECT name || ' ' || latest_version FROM ir_module_module WHERE state = 'installed'")
        return dict(row.split(' ') for row in rows.splitlines())

    def assert_untouched(self) -> None:
        self.assertEqual((self.names.state_path(self.state).read_bytes(), self.fingerprint()), (self.ready, self.before))
        self.assertEqual(list(self.state.glob(f'{self.names.work_prefix}*')), [])

    def assert_upgraded(self) -> None:
        state = self.copy().read_state()
        self.assertEqual((state.status, state.upgrade, state.upgrade_required, state.upgraded.commit, state.upgraded.odoo_commit),
                         ('ready', None, None, COMMIT, ODOO_COMMIT))
        self.assertEqual(self.modules(), RUNNING)
        self.assertEqual(list(self.state.glob(f'{self.names.work_prefix}*')), [])
        self.assertEqual(self.cluster.sql('postgres', f"SELECT datistemplate FROM pg_database WHERE datname = '{self.names.database}'"), 't')

    def assert_half_upgraded(self) -> CopyState:
        state = self.copy().read_state()
        self.assertEqual((state.status, state.upgrade.target_commit), ('upgrading', COMMIT))
        return state

    def assert_refused(self, reason: str, code: int = 2, *, dry_run: bool = True) -> None:
        """Refused by a run and by a dry run alike, before any write."""
        for extra in ((), ('--dry-run',)) if dry_run else ((),):
            started = len(self.host.commands())
            self.assert_changes_nothing(lambda extra=extra: self.upgrade(*extra), code, reason)
            self.assertFalse({*CHANGING_STAGES, *STORAGE_STAGES} & {entry['stage'] for entry in self.host.commands()[started:]})
        self.assert_untouched()

    @contextmanager
    def stashed_copy(self):
        """A way to put the copy back as it was, without another prepare."""
        stash, files = f'{self.names.database}_stash', self.root / 'stash'
        self.cluster.sql('postgres', f'CREATE DATABASE {stash} TEMPLATE {self.names.database} IS_TEMPLATE true')
        self.addCleanup(self.drop_copy, stash)
        shutil.copytree(self.host.filestore / self.names.database, files)
        comment = CopyState.from_payload(json.loads(self.ready)).comment

        def put_back() -> None:
            self.record_path.unlink(missing_ok=True)
            for left in self.state.glob(f'*{self.names.digest}*'):
                shutil.rmtree(left) if left.is_dir() else left.unlink()
            self.drop_copy(self.names.database)
            self.cluster.sql('postgres', f'CREATE DATABASE {self.names.database} TEMPLATE {stash} IS_TEMPLATE true')
            for statement in tenant_isolation_statements(self.names.database, ODOO_RUNTIME_ROLE):
                self.cluster.sql('postgres', statement)
            if self.host.ai:
                self.cluster.sql('postgres', f'GRANT CONNECT ON DATABASE {self.names.database} TO liwan_ai')
            self.cluster.sql('postgres', f"COMMENT ON DATABASE {self.names.database} IS '{comment}'")
            shutil.rmtree(self.host.filestore / self.names.database, ignore_errors=True)
            shutil.copytree(files, self.host.filestore / self.names.database)
            self.names.state_path(self.state).write_bytes(self.ready)
            self.host.save_containers([row for row in self.host.containers() if row[1]])
            self.host.calls = 0

        yield put_back

    def assert_the_next_commands_settle_it(self) -> None:
        """However the copy was left, the four commands tell the same story of it, and `discard` ends it."""
        self.record_path.unlink(missing_ok=True)
        state = self.copy().read_state()
        shown = self.run_status()
        self.assertEqual(shown['state'], state.status)
        if state.status == 'upgrading':
            self.assertEqual((shown['upgrade']['target_commit'], shown['upgraded']), (COMMIT, None))
            self.assert_changes_nothing(self.upgrade, 2, 'copy_half_upgraded')
        code, record, _stderr = self.run_discard()
        self.assertEqual((code, record['copy_status'], record['status']), (0, state.status, 'discarded'))
        self.assert_no_copy()

    def assert_another_tenant_is_kept_out(self, kept_out: bool) -> None:
        """An `upgrade` for another tenant is refused for what the first one left, or gets as far as to look for its own copy."""
        second = ('--record', str(self.root / 'records' / 'second.json'))
        code, reason, message = (75, 'restore_in_progress', self.names.database) if kept_out else (2, 'no_copy', '')
        self.assert_changes_nothing(lambda: self.upgrade(*second, tenant=OTHER_TENANT), code, reason, message=message)

    def assert_no_lie_is_believed(self, *stages: str) -> None:
        """Every command of a run, or those of ``stages``, in turn says nothing, nonsense or half of the truth, and that it ended well."""
        with self.stashed_copy() as put_back:
            self.assertEqual(self.upgrade()[0], 0)
            calls = [entry['stage'] for entry in self.upgrade_commands()]
            self.assertEqual(len(calls), self.host.calls)
            self.assertLessEqual(set(stages), set(calls))
            self.assertGreater(len(calls), 15)
            for number in [number for number, stage in enumerate(calls, 1) if not stages or stage in stages]:
                for lie in ('empty', 'garbage', 'truncated'):
                    with self.subTest(command=number, lie=lie):
                        put_back()
                        self.host.lie = (number, lie)
                        code, answer, _stderr = self.upgrade()
                        self.host.lie = None
                        if code == 0:
                            self.assertEqual(answer['status'], 'upgraded')
                            self.assert_upgraded()
                        elif self.copy().read_state().status == 'ready':
                            self.assertEqual(code, 2)
                            self.assert_untouched()
                        else:
                            self.assertEqual((code, answer['status'], answer['copy_status']), (3, 'failed', 'upgrading'))
                            self.assert_half_upgraded()

    def steps(self, act):
        """``act`` before and after every command, and every write of a file, of a run."""
        def around(function):
            def step(*arguments, **options):
                act()
                answer = function(*arguments, **options)
                act()
                return answer
            return step

        files = [(workspace_copy, 'replace_record'), (upgrade, 'write_new_file'), (upgrade, 'reserve_record'), (upgrade, 'complete_record'),
                 (upgrade, 'remove_work_directories'), (record_files.os, 'replace')]
        patchers = [mock.patch.object(module, name, around(getattr(module, name))) for module, name in files]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.host.interrupt = act

    def assert_every_kill_is_settled(self, seen: set[str], *, window=lambda: True, code: int = 0) -> None:
        """A run that ends with ``code`` is killed before and after every command and every write of a file, where ``window`` says so, and
        the next commands go on from what it left; ``seen`` is all it leaves.
        """
        reached, target, steps, counting = 0, None, [], True

        def act() -> None:
            nonlocal reached
            reached += 1
            if counting and window():
                steps.append(reached)
            if reached == target:
                os.kill(os.getpid(), signal.SIGKILL)

        self.steps(act)
        with self.stashed_copy() as put_back:
            self.assertEqual(self.upgrade()[0], code)
            counting, left_behind = False, set()
            for number in steps:
                with self.subTest(step=number):
                    target = None
                    put_back()
                    reached, target = 0, number
                    child = os.fork()
                    if child == 0:
                        try:
                            self.upgrade()
                        finally:
                            os._exit(1)
                    self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]), -signal.SIGKILL)
                    target = None
                    state = self.copy().read_state()
                    left = 'upgraded' if state.upgraded else state.status
                    left_behind.add(left)
                    if left == 'ready':
                        self.assert_untouched()
                        self.record_path.unlink(missing_ok=True)
                        self.assertEqual(self.upgrade()[0], code)
                        self.assert_untouched() if code else self.assert_upgraded()
                    elif left == 'upgraded':
                        self.assert_upgraded()
                    else:
                        self.assert_half_upgraded()
                        self.assert_the_next_commands_settle_it()
        self.assertEqual(left_behind, seen)


class TestUpgrade(UpgradeCase):
    def test_an_older_copy_ends_at_the_running_versions(self):
        seen = []
        self.host.before['upgrade-odoo'] = lambda: seen.append((json.loads(self.record_path.read_text(encoding='utf-8'))['status'], self.assert_half_upgraded().upgrade))
        code, record, stderr = self.upgrade()
        self.assertEqual((code, stderr), (0, f'workspace_restore: {upgrade.CHAIN_NOTICE}\n'))
        self.assert_upgraded()
        ((recorded, run),) = seen
        self.assertEqual((recorded, run.id, run.odoo_commit, run.storage_suspended), ('started', record['upgrade_id'], ODOO_COMMIT, []))
        self.assertEqual(json.loads(self.record_path.read_text(encoding='utf-8')), record)
        self.assertEqual({key: record[key] for key in ('status', 'tenant', 'database', 'copy', 'copy_status', 'operator', 'reason', 'target_commit', 'plan', 'notice', 'failure')}, {
            'status': 'upgraded', 'tenant': TENANT, 'database': LIVE, 'copy': self.names.database, 'copy_status': 'ready', 'operator': 'operator-one',
            'reason': 'the customer lost records', 'target_commit': COMMIT, 'plan': PLAN, 'notice': upgrade.CHAIN_NOTICE, 'failure': None})
        self.assertEqual(set(record['checks'].values()), {True})
        self.assertNotIn(CUSTOMER_VALUE, self.record_path.read_text(encoding='utf-8'))
        shown = self.run_status()
        self.assertEqual((shown['state'], shown['upgrade_required'], shown['upgrade'], shown['upgraded']), ('ready', None, None, record['upgraded']))
        self.record_path.unlink()
        self.assertEqual(self.run_prepare()[1], {'status': 'refused', 'reason': 'copy_exists'})
        self.assert_the_next_commands_settle_it()

    def test_a_copy_at_the_running_versions_is_loaded_once_by_the_served_release_and_then_left_alone(self):
        self.host.running_versions(prepared.RUNNING)
        self.required.remove('liwan_hr')
        self.assertEqual(self.assert_changes_nothing(lambda: self.upgrade('--dry-run'), 0)['plan'], prepared.RELOAD)
        code, record, stderr = self.upgrade()
        self.assertEqual((code, stderr, record['status'], record['plan'], record['notice']), (0, '', 'upgraded', prepared.RELOAD, None))
        self.record_path.unlink()
        state, runs = self.names.state_path(self.state).read_bytes(), len(self.host.odoo_runs)
        for extra in ((), ('--dry-run',)):
            answer = self.assert_changes_nothing(lambda extra=extra: self.upgrade(*extra), 0, message='has upgraded the copy of acme already')
            self.assertEqual((answer['status'], answer['record_written'], answer['copy_status'], answer['plan']['reload']), ('current', False, 'ready', False))
        self.assertEqual((self.names.state_path(self.state).read_bytes(), len(self.host.odoo_runs)), (state, runs))

    def test_an_upgraded_copy_is_current_until_the_host_serves_another_release(self):
        self.assertEqual(self.upgrade()[0], 0)
        self.record_path.unlink()
        self.assertEqual(self.assert_changes_nothing(self.upgrade, 0)['status'], 'current')
        self.host.running_versions({**RUNNING, 'liwan_hr': '19.0.1.1.0'})
        self.assertEqual(self.upgrade()[1]['plan'], {**PLAN, 'older': ['liwan_hr'], 'missing': [], 'reload': False})
        self.record_path.unlink()
        path = self.names.state_path(self.state)
        path.write_text(path.read_text(encoding='utf-8').replace(COMMIT, 'e' * 40), encoding='utf-8')
        self.assertEqual(self.assert_changes_nothing(lambda: self.upgrade('--dry-run'), 0)['plan'], prepared.RELOAD)

    def test_a_copy_the_decision_refuses_is_refused_before_any_write(self):
        unknown_to_the_code = {name: version for name, version in RUNNING.items() if name != 'website'}
        installed = "UPDATE ir_module_module SET state = 'installed', latest_version = '19.0.1.0' WHERE name = 'website'"
        for sql, running, code, said in (
            ('', {**RUNNING, 'liwan_core': '19.0.1.23.0'}, 'copy_newer', 'liwan_core 19.0.1.24.0 (running 19.0.1.23.0)'),
            ("UPDATE ir_module_module SET latest_version = NULL WHERE name = 'base'", RUNNING, 'copy_version_unreadable', 'base none (running 19.0.1.3)'),
            (f"UPDATE ir_module_module SET latest_version = '19.0.1.3' WHERE name = 'base'; {installed}", unknown_to_the_code, 'copy_module_unknown', 'website 19.0.1.0 (running none)'),
            ("UPDATE ir_module_module SET name = 'liwan_gone' WHERE name = 'website'", RUNNING, 'copy_removed_not_forgettable', 'liwan_gone'),
            ("UPDATE ir_module_module SET name = 'website', state = 'to upgrade' WHERE name = 'liwan_gone'", RUNNING, 'copy_unsettled', 'website'),
            ("UPDATE ir_module_module SET state = 'a state nobody knows' WHERE name = 'website'", RUNNING, 'copy_state_unknown', 'website'),
            ("UPDATE ir_module_module SET state = 'uninstalled' WHERE name IN ('website', 'liwan_platform')", RUNNING, 'copy_not_a_workspace', 'liwan_platform'),
            ("UPDATE ir_module_module SET state = 'installed' WHERE name = 'liwan_platform'; DELETE FROM liwan_tenant_profile", RUNNING, 'copy_no_tenant_profile', 'profile'),
            ('DROP TABLE liwan_tenant_profile', RUNNING, 'copy_no_tenant_profile', 'profile'),
        ):
            with self.subTest(code=code):
                self.cluster.sql(self.names.database, sql, role=ODOO_RUNTIME_ROLE)
                self.before = self.fingerprint()
                self.host.running_versions(running)
                self.assert_refused(code)
                self.assertIn(said, self.upgrade()[2])

    def test_a_copy_whose_module_rows_cannot_be_read_is_refused_like_a_backup(self):
        with self.stashed_copy() as put_back:
            for column in ('name', 'state'):
                with self.subTest(column=column):
                    put_back()
                    self.cluster.sql(self.names.database, f"UPDATE ir_module_module SET {column} = NULL WHERE name = 'website'", role=ODOO_RUNTIME_ROLE)
                    self.assert_changes_nothing(self.upgrade, 2, message='copy-modules failed: unreadable_answer')

    def test_an_addon_the_release_removed_is_forgotten_by_its_migration_or_the_copy_stays_half_upgraded(self):
        self.removed_addons({'liwan_gone': '19.0.1.6.0'})
        self.host.running_versions({**RUNNING, 'liwan_api': '19.0.1.6.0'})
        self.cluster.sql(self.names.database, "INSERT INTO ir_module_module (name, state, latest_version) VALUES ('liwan_gone', 'installed', '19.0.1.0.0')", role=ODOO_RUNTIME_ROLE)
        plan = {**PLAN, 'older': ['liwan_api', 'liwan_core'], 'forgotten': ['liwan_gone']}
        with self.stashed_copy() as put_back:
            for sql, code, failure in (('', 3, {'stage': 'proof', 'reason': 'copy_removed_not_forgettable'}), ("DELETE FROM ir_module_module WHERE name = 'liwan_gone';", 0, None)):
                put_back()
                self.host.upgraded_sql = sql
                got, record, _stderr = self.upgrade()
                self.assertEqual((got, record['plan'], record['failure']), (code, plan, failure))
                self.assertEqual(record['copy_status'], 'ready' if failure is None else 'upgrading')

    def test_a_release_that_contradicts_itself_is_refused(self):
        path = self.checkout / release_state.REMOVED_ADDONS_FILE
        for text in ("REMOVED_ADDONS = ('liwan_gone',)", "REMOVED_ADDONS = {'liwan_gone': 1}", 'REMOVED_ADDONS = {', 'REMOVED_ADDONS = dict(a=1)', "REMOVED_ADDONS = {[1]: '1'}", '',
                     'REMOVED_ADDONS = {}\nREMOVED_ADDONS = {}', "REMOVED_ADDONS = {'liwan_hr': '19.0.1.5.0'}"):
            with self.subTest(text=text):
                path.write_text(text, encoding='utf-8')
                self.assert_refused('release_modules_inconsistent')
        path.unlink()
        self.assert_refused('release_modules_inconsistent')
        self.removed_addons({})
        self.host.running_versions({**RUNNING, 'liwan_hr': ['19.0.1.0.0', False]})
        self.assert_refused('release_modules_inconsistent')

    def test_the_copy_is_never_given_a_test_only_addon(self):
        self.host.running_versions({**RUNNING, 'liwan_registry_probe': '19.0.1.0.0'})
        self.assertEqual(self.upgrade()[0], 0)
        self.assertNotIn('liwan_registry_probe', self.modules())
        self.assertEqual([argv[argv.index('-i') + 1] for argv, _override in self.host.odoo_runs if '-i' in argv], [','.join(sorted(REQUIRED))])
        self.record_path.unlink()
        self.assertEqual(self.assert_changes_nothing(self.upgrade, 0)['status'], 'current')
        self.assertFalse({'liwan_registry_probe', 'liwan_shared_dbselect'} & set(expected_modules()))

    def test_a_dry_run_that_would_pass_creates_nothing(self):
        answer = self.assert_changes_nothing(lambda: self.upgrade('--dry-run'), 0)
        self.assertEqual((answer['status'], answer['copy_status'], answer['record_written'], answer['plan']), ('dry_run', 'ready', False, PLAN))
        self.assert_untouched()
        self.assertEqual(self.host.odoo_runs, [])

    # -- what the upgrade can reach --------------------------------------------------------------------------------------------

    def test_the_containers_run_the_releases_own_command_under_the_proven_override(self):
        self.assertEqual(self.upgrade()[0], 0)
        (render,), ((odoo, first), (smoke, second)) = self.host.renders, self.host.odoo_runs
        self.assertEqual((first, second), (render.encode(), render.encode()))
        self.assertEqual(render, (
            'services:\n  odoo:\n    networks: !override [database]\n    environment:\n      HTTP_PROXY: ""\n      HTTPS_PROXY: ""\n      http_proxy: ""\n'
            '      https_proxy: ""\n      NO_PROXY: "*"\n      no_proxy: "*"\n      ODOO_SMTP_SERVER: "smtp.invalid"\n      LIWAN_SENTRY_DSN: ""\n'
            '      LIWAN_TIKTOK_RELAY_URL: ""\n      LIWAN_AUTHENTICA_API_KEY: ""\n'
            '      LIWAN_TWILIO_VERIFY_SERVICE_SID: ""\n      LIWAN_TWILIO_VERIFY_API_KEY_SID: ""\n      LIWAN_TWILIO_VERIFY_API_KEY_SECRET: ""\n'))
        copy = self.names.database
        compose = ['docker', 'compose', '--project-name', PROJECT, '--env-file', str(self.root / 'env'), '--file', str(self.root / 'compose.yml'), '--file']
        for argv, stage, arguments in (
            (odoo, 'upgrade-odoo', ['-c', '/etc/odoo/odoo.conf', '-d', copy, '-u', 'base', '-i', ','.join(sorted(REQUIRED)), '--stop-after-init', '--no-http']),
            (smoke, 'upgrade-smoke', ['shell', '-c', '/etc/odoo/odoo.conf', '-d', copy, '--no-http']),
        ):
            name = argv[argv.index('--name') + 1]
            self.assertRegex(name, rf'^{PROJECT}-restore-{self.names.digest}-[0-9a-f]{{8}}-{stage}$')
            run = argv[len(compose) + 1:]
            self.assertEqual(argv[:len(compose)], compose)
            self.assertEqual(run, ['run', '--rm', '--no-deps', '--pull', 'never', '-T', '--name', name,
                                   '-e', f'LIWAN_COMMERCIAL_CONFIG=/run/liwan-runtime/classifications/{copy}.json',
                                   '--entrypoint', '/usr/local/bin/liwan-odoo', 'odoo', *arguments])
            self.assertEqual(run, tenant_upgrade.odoo_run_argv(copy, arguments, options=('--name', name)))

    def test_no_command_touches_a_service_or_names_another_database(self):
        self.another_tenants_copy()
        self.assertEqual(self.upgrade()[0], 0)
        self.assertGreater(len(self.upgrade_commands()), 10)
        for entry in self.upgrade_commands():
            words = entry['argv']
            self.assertFalse({'stop', 'restart', 'up', 'down', 'start', 'kill', 'rm', 'create', '--force-recreate'} & set(words), words)
            said = ' '.join(words)
            for name in (LIVE, OTHER, CopyNames(OTHER).digest):
                self.assertNotIn(name, said)
        self.assert_the_other_tenant_was_left_alone()

    def test_an_isolation_compose_does_not_show_refuses_the_run(self):
        def service(**changes):
            return lambda document: {**document, 'services': {'odoo': {**document['services']['odoo'], **changes}}}

        stack_networks = dict.fromkeys(prepared.STACK_NETWORKS['odoo'])

        def network(**changes):
            return lambda document: {**document, 'networks': {'database': {**document['networks']['database'], **changes}}}

        def environment(**changes):
            return lambda document: service(environment={**document['services']['odoo']['environment'], **changes})(document)

        cases = (service(networks=stack_networks), service(networks={}), service(networks=None), service(network_mode='host'),
                 service(networks={'database': {'gw_priority': 1}}), network(internal=False), network(external=True), lambda document: {**document, 'networks': {}},
                 environment(HTTPS_PROXY='http://odoo-egress:3128'), environment(ODOO_SMTP_SERVER='odoo-mail'), environment(NO_PROXY='db'),
                 service(environment=None), service(image=None, networks=None), lambda document: {}, lambda document: [], lambda document: None)
        for number, case in enumerate(cases):
            with self.subTest(case=number):
                self.host.rendered = {'isolation': case}
                self.assert_refused('isolation_unproven')
        self.host.rendered = {}
        for code, stderr in ((1, "services.odoo.networks: unknown tag !override PASSWORD=hunter2"), (125, '')):
            self.host.fail = {'isolation': ('before', code, stderr)}
            self.assert_refused('isolation_unproven')
            self.assertNotIn('hunter2', self.upgrade()[2])

    def test_a_stack_that_does_not_run_the_served_release_is_refused(self):
        for image in (f'liwan-odoo:{"e" * 40}', 'liwan-odoo:latest', None):
            with self.subTest(image=image):
                self.host.rendered = {'isolation': lambda document, image=image: {**document, 'services': {'odoo': {**document['services']['odoo'], 'image': image}}}}
                self.assert_refused('stack_not_served_release')

    # -- the served release ----------------------------------------------------------------------------------------------------

    def test_a_host_whose_records_do_not_prove_the_served_release_is_refused(self):
        state, config = self.pool / 'state', self.release_paths.config_root / 'staging.env'
        served = state / 'served.json'

        def rewrite(path: Path, old: str, new: str):
            return lambda: path.write_text(path.read_text(encoding='utf-8').replace(old, new), encoding='utf-8')

        def second_environment() -> None:
            shutil.copy2(config, config.with_name('production.env'))
            self.addCleanup(config.with_name('production.env').unlink)

        def another_checkout() -> None:
            elsewhere = self.release_paths.releases / ('e' * 40)
            elsewhere.mkdir(exist_ok=True)
            (self.pool / 'current').unlink()
            (self.pool / 'current').symlink_to(elsewhere)

        def a_folder() -> None:
            (self.pool / 'current').unlink()
            (self.pool / 'current').mkdir()

        def a_link_to_nothing(path: Path):
            def replace() -> None:
                path.unlink(missing_ok=True)
                path.symlink_to(self.root / 'nowhere')
            return replace

        cases = (
            (rewrite(config, f'={PROJECT}', '=liwan-shared-another'), 'served_release_unknown'), (served.unlink, 'no_served_release'),
            (rewrite(served, COMMIT, 'main'), 'no_served_release'), (rewrite(served, COMMIT, 'e' * 40), 'served_release_unreadable'),
            (another_checkout, 'served_release_inconsistent'), (a_folder, 'served_release_inconsistent'),
            (rewrite(state / 'release.env', COMMIT, 'e' * 40), 'served_release_inconsistent'), (rewrite(state / 'release.env', ODOO_COMMIT, 'e' * 40), 'served_release_inconsistent'),
            ((state / 'release.env').unlink, 'served_release_unreadable'), (rewrite(served, '"odooCommit"', '"odoo"'), 'served_release_unreadable'),
            (lambda: served.write_text('[]', encoding='utf-8'), 'served_release_unreadable'),
            (a_link_to_nothing(self.pool / 'current'), 'served_release_unreadable'), (second_environment, 'served_release_unknown'))
        for number, (change, reason) in enumerate(cases):
            with self.subTest(case=number, reason=reason):
                self.serve()
                change()
                self.assert_refused(reason)
        self.assertEqual(self.host.odoo_runs, [])

    def test_a_config_directory_that_is_not_there_is_no_served_release(self):
        shutil.rmtree(self.release_paths.config_root)
        self.assert_refused('served_release_unknown')

    def test_two_pools_are_refused(self):
        config = self.release_paths.config_root / 'staging.env'
        config.write_text(config.read_text(encoding='utf-8') + 'LIWAN_RELEASE_POOLS=one,two\n', encoding='utf-8')
        self.assert_changes_nothing(self.upgrade, 2, message='pools_per_host_unsupported')
        self.assert_untouched()

    def test_a_command_run_from_another_checkout_is_refused(self):
        with mock.patch.object(release_state, 'ROOT', REPO):
            self.assert_refused('not_served_checkout')

    def test_an_unfinished_release_is_never_read_as_none(self):
        run = json.dumps({'commit': COMMIT, 'ref': 'main', 'phase': 'upgrading', 'updatedAt': 'now'})
        halted = json.dumps({'commit': COMMIT, 'reason': 'upgrade_failed'})
        for name, text in (('run', run), ('halted', halted), ('run', 'null'), ('halted', '{}')):
            with self.subTest(name=name, text=text):
                self.serve()
                (self.pool / 'state' / f'{name}.json').write_text(text, encoding='utf-8')
                self.assert_refused('release_in_progress', 75)
        for name in ('run', 'halted', 'served'):
            with self.subTest(link=name):
                self.serve()
                path = self.pool / 'state' / f'{name}.json'
                path.unlink(missing_ok=True)
                path.symlink_to(self.root / 'nowhere')
                for extra in ((), ('--dry-run',)):
                    self.assert_changes_nothing(lambda extra=extra: self.upgrade(*extra), 2, message='cannot be read: state_file_unreadable')
        self.assert_untouched()

    @unittest.skipIf(os.geteuid() == 0, 'root reads every file')
    def test_a_release_record_nobody_may_read_is_a_refusal(self):
        self.addCleanup((self.pool / 'state').chmod, 0o700)
        (self.pool / 'state').chmod(0)
        before = self.names.state_path(self.state).read_bytes()
        code, answer, stderr = self.upgrade()
        self.assertEqual((code, answer, self.names.state_path(self.state).read_bytes()), (2, None, before))
        self.assertIn('cannot be read: state_file_unreadable', stderr)
        with self.assertRaises(release_state.CodedRefusalError) as raised:
            release_state.served_release(PROJECT)
        self.assertEqual(raised.exception.CODE, 'served_release_unreadable')

    def test_a_copy_sealed_under_a_key_that_left_the_ring_is_refused_until_the_key_is_back(self):
        self.cluster.sql(self.names.database, f"CREATE TABLE a_secret (name varchar, first_enc varchar, second_enc text); INSERT INTO a_secret VALUES ('k7.gAAAAAB', '{prepared.sealed('k0')}', NULL), "
                                              f"('one', '{prepared.sealed('k0')}', '{prepared.sealed(None, 5000)}'), ('two', '', 'k8.not-a-token')", role=ODOO_RUNTIME_ROLE)
        for ring, missing in ((('k1', 'k2'), 'k0'), (('k2',), 'k0, k1')):
            with self.subTest(ring=ring):
                self.host.rendered = {'stack-services': prepared.with_ring(*ring)}
                self.assert_refused('sealed_key_missing')
                stderr = self.upgrade()[2]
                self.assertTrue(stderr.rstrip().endswith(f': {missing}'), stderr)
        self.host.rendered = {'stack-services': prepared.with_ring('k0', 'k1', 'k2')}
        self.assertEqual(self.upgrade()[0], 0)
        self.assert_upgraded()

    def test_keys_of_the_copy_that_cannot_be_read_refuse(self):
        execute = self.host.execute
        for answer in ('', '{}', '[1]', '["K 1"]'):
            def lying(argv, stage, kwargs, answer=answer):
                return subprocess.CompletedProcess(argv, 0, answer, '') if stage == 'copy-keys' else execute(argv, stage, kwargs)

            with self.subTest(answer=answer), mock.patch.object(self.host, 'execute', lying):
                self.assert_changes_nothing(self.upgrade, 2, message='copy-keys failed: unreadable_answer')

    # -- the copy and who else works on it ---------------------------------------------------------------------------------------

    def test_a_tenant_without_a_finished_copy_is_refused(self):
        state = CopyState.from_payload(json.loads(self.ready))
        self.assertEqual(self.run_discard()[0], 0)
        self.record_path.unlink()
        self.assert_changes_nothing(self.upgrade, 2, 'no_copy')
        self.copy().write_state(state)  # a state file whose database is gone
        self.assert_changes_nothing(self.upgrade, 2, 'copy_unfinished')
        self.names.state_path(self.state).write_text('{', encoding='utf-8')
        self.assert_changes_nothing(self.upgrade, 2, 'copy_unproven')
        self.names.state_path(self.state).unlink()
        self.assertEqual(self.run_killed('restore-db', 'after', self.run_prepare), -signal.SIGKILL)
        self.record_path.unlink()
        self.assert_changes_nothing(self.upgrade, 2, 'copy_unfinished')

    def test_a_copy_nobody_can_prove_is_refused(self):
        self.cluster.sql('postgres', f"COMMENT ON DATABASE {self.names.database} IS 'mine'")
        self.assert_refused('copy_unproven')
        self.publish(databases={'newco': LIVE}, unbound=(TENANT,))
        self.assert_changes_nothing(lambda: self.upgrade(tenant='newco'), 2, 'copy_of_another_tenant')

    def test_a_copy_whose_state_is_of_another_version_is_touched_by_no_command(self):
        """The release that made it removes it: what the fields of its state mean is not guessed."""
        path = self.names.state_path(self.state)
        path.write_text(json.dumps({**json.loads(self.ready), 'schema_version': 1, 'upgrade_required': ['liwan_core']}), encoding='utf-8')
        for run in (self.upgrade, self.run_prepare, self.run_discard):
            self.assert_changes_nothing(run, 2, 'copy_unproven', message='the state is of another version')
        self.assertEqual(self.run_status()['state'], 'unproven')

    def test_a_workspace_whose_deletion_has_begun_is_refused(self):
        self.publish(retired=(TENANT,))
        for extra in ((), ('--dry-run',)):
            self.assert_changes_nothing(lambda extra=extra: self.upgrade(*extra), 2, 'tenant_retiring', message='is retired')
        self.assertEqual(self.upgrade_commands(), [])

    def test_a_deletion_that_begins_before_the_first_write_refuses_the_run(self):
        """Also a registry that cannot be read by then: it is never read as one without a deletion."""
        for changed, reason in ((lambda: self.publish(retired=(TENANT,)), {'status': 'refused', 'reason': 'tenant_retiring'}),
                                (lambda: self.publish(unbound=(TENANT,)), None), (lambda: self.registry_path.write_text('{', encoding='utf-8'), None),
                                (self.registry_path.unlink, None)):
            for extra in ((), ('--dry-run',)):
                with self.subTest(reason=reason, extra=extra):
                    self.publish()
                    self.host.after['copy-size'] = changed
                    self.assertEqual(self.upgrade(*extra)[:2], (2, reason))
                    self.assert_untouched()
                    self.assertFalse(self.record_path.exists())
        self.assertFalse({*CHANGING_STAGES, *STORAGE_STAGES} & {entry['stage'] for entry in self.upgrade_commands()})

    def test_a_deletion_that_begins_during_the_upgrade_leaves_an_orphan_the_discard_removes(self):
        self.host.before['upgrade-odoo'] = lambda: self.publish(retired=(TENANT,))
        self.assertEqual(self.upgrade()[0], 0)
        self.assert_upgraded()
        shown = self.run_status()
        self.assertEqual((shown['state'], shown['tenant_state'], shown['orphan']), ('ready', 'retired', True))
        self.record_path.unlink()
        self.assert_changes_nothing(self.upgrade, 2, 'tenant_retiring')
        self.assertEqual(self.run_discard()[0], 0)
        self.assert_no_copy()

    def test_a_workspace_closed_for_maintenance_is_prepared_and_upgraded_like_an_open_one(self):
        """The maintenance disables the route in the registry both commands read, and the binding stays."""
        self.publish(closed=(TENANT,))
        self.assertEqual(self.upgrade()[0], 0)
        self.assert_upgraded()
        self.record_path.unlink()
        self.assertEqual(self.run_discard()[0], 0)
        self.record_path.unlink()
        self.assertEqual(self.run_prepare()[0], 0)

    def test_a_tenant_that_is_not_bound_is_refused(self):
        self.publish(unbound=(TENANT,))
        self.assert_changes_nothing(self.upgrade, 2)
        self.publish(databases={'newco': self.names.database})
        self.assert_changes_nothing(self.upgrade, 2, message='the name of this copy')
        self.assertEqual(self.upgrade_commands(), [])

    def test_a_container_of_an_earlier_run_or_a_list_that_cannot_be_read_refuses(self):
        services = self.host.containers()
        for state in ('running', 'exited'):
            self.host.save_containers([*services, [f'{PROJECT}{self.names.container_mark}0a1b2c3d-upgrade-odoo', '', state]])
            self.assert_refused('copy_in_use')
        for rows in ([], [row for row in services if row[1] != 'db'], [['one', 'two']]):
            with self.subTest(rows=rows):
                self.host.save_containers(rows)
                self.assert_changes_nothing(self.upgrade, 2)
        self.host.save_containers(services)
        self.assert_untouched()

    def test_the_restore_services_of_the_stack_are_no_helper_of_another_copy(self):
        services = self.host.containers()
        restoring = [*services, *([f'{PROJECT}-{service}-1', service, 'running'] for service in ('restore-db', 'restore-odoo'))]
        self.host.save_containers([*restoring, [f'{PROJECT}{CopyNames(OTHER).container_mark}0a1b2c3d-upgrade-odoo', 'odoo', 'running']])
        self.assert_changes_nothing(self.upgrade, 75, 'restore_in_progress', message=CopyNames(OTHER).database)
        self.host.save_containers(restoring)
        self.assertEqual(self.upgrade()[0], 0)
        self.assert_upgraded()
        self.assertEqual(self.host.containers(), restoring)
        self.host.save_containers(services)

    def test_a_record_that_exists_or_lies_among_the_files_of_the_stack_is_refused(self):
        self.record_path.touch()
        self.assert_changes_nothing(self.upgrade, 2, message='--record')
        self.record_path.unlink()
        for path in (self.names.state_path(self.state), self.root / 'locks' / 'new.json'):
            self.assert_changes_nothing(lambda path=path: self.upgrade('--record', str(path)), 2, message='--record')

    def test_a_disk_without_room_for_the_database_once_more_is_refused(self):
        size = int(self.cluster.sql('postgres', f"SELECT pg_database_size('{self.names.database}')"))
        needed = size + (1 << 30) + (512 << 20)  # the write-ahead log and the reserve
        for total, free in ((1 << 50, needed - 1), (10 * needed, needed + 1)):
            with self.subTest(total=total):
                self.host.docker_total, self.host.docker_free = total, [free]
                self.assert_refused('storage_insufficient')
        self.host.docker_total, self.host.docker_free = 10 * needed, [9 * needed]
        self.assertEqual(self.upgrade()[0], 0)

    def test_one_run_at_a_time_captures_go_on_and_a_release_waits(self):
        seen = {}
        second = ('--record', str(self.root / 'records' / 'second.json'))

        def others() -> None:
            commands = len(self.host.commands())
            seen['refused'] = [run()[:2] for run in (lambda: self.upgrade(*second), lambda: self.run_prepare(*second), lambda: self.run_discard(*second),
                                                     lambda: self.run_prepare(*second, tenant=OTHER_TENANT), lambda: self.upgrade(*second, tenant=OTHER_TENANT))]
            seen['alone'] = len(self.host.commands()) == commands and not Path(second[1]).exists()
            hold = ReleaseHold(lock_directory())
            seen['release'] = hold.acquire([LIVE, RELEASE_DATABASE], wait_seconds=0)
            hold.release()
            with database_lock(LIVE), database_lock(RELEASE_DATABASE):
                seen['shown'] = self.run_status()['state']

        with mock.patch.dict(self.host.before, {'upgrade-odoo': others}), mock.patch.object(prepared.prepare, 'restore_pin'), mock.patch.object(prepared.prepare, 'require_pinned'):
            code = self.upgrade()[0]
        busy = (75, {'status': 'refused', 'reason': 'restore_in_progress'})
        self.assertEqual((code, seen), (0, {'refused': [busy] * 5, 'alone': True, 'release': [LIVE, RELEASE_DATABASE], 'shown': 'upgrading'}))

    def test_a_release_that_holds_the_host_refuses_the_run(self):
        hold = ReleaseHold(lock_directory())
        self.addCleanup(hold.release)
        self.assertEqual(hold.acquire([RELEASE_DATABASE], wait_seconds=0), [])
        self.assert_changes_nothing(self.upgrade, 75, message='held by a release')
        self.assertEqual(self.upgrade_commands(), [])

    # -- failures ------------------------------------------------------------------------------------------------------------------

    def test_a_failed_stage_leaves_a_half_upgraded_copy_that_is_only_discarded(self):
        reasons = {'upgrade-odoo': 'upgrade_failed', 'upgrade-log': 'upgrade_log_rejected', 'upgrade-smoke': 'upgrade_smoke_failed'}
        with self.stashed_copy() as put_back:
            for stage, reason in reasons.items():
                for when in ('before', 'after'):
                    with self.subTest(stage=stage, when=when):
                        put_back()
                        self.host.fail = {stage: (when, 1, 'password=hunter2')}
                        code, record, stderr = self.upgrade()
                        self.host.fail = {}
                        self.assertEqual((code, record['status'], record['copy_status'], record['failure']), (3, 'failed', 'upgrading', {'stage': 'upgrade', 'reason': reason}))
                        self.assertEqual(json.loads(self.record_path.read_text(encoding='utf-8')), record)
                        self.assertIn('discard --copy, then prepare again', stderr)
                        self.assertNotIn('hunter2', stderr + json.dumps(record))
                        self.assertFalse(record['checks']['versions'])
                        self.assert_half_upgraded()
                        self.assert_the_next_commands_settle_it()

    def test_the_log_of_a_failed_upgrade_stays_private_until_the_discard(self):
        self.host.odoo_log = f'ERROR {CUSTOMER_VALUE}\n'
        code, record, stderr = self.upgrade()
        self.assertEqual((code, record['failure']['reason']), (3, 'upgrade_log_rejected'))
        self.assertNotIn(CUSTOMER_VALUE, stderr + json.dumps(record))
        work = self.state / self.assert_half_upgraded().upgrade.work
        self.assertEqual((work.stat().st_mode & 0o777, (work / 'upgrade-odoo.log').read_text(encoding='utf-8')), (0o700, self.host.odoo_log))
        self.assert_the_next_commands_settle_it()
        self.assertFalse(work.exists())

    def test_a_prepare_replaces_a_half_upgraded_copy(self):
        self.host.fail = {'upgrade-smoke': ('after', 1, '')}
        self.assertEqual(self.upgrade()[0], 3)
        self.host.fail = {}
        self.record_path.unlink()
        self.assertEqual(self.run_prepare('--dry-run')[1]['earlier_copy']['status'], 'upgrading')
        code, record, _stderr = self.run_prepare()
        self.assertEqual((code, record['upgrade_required']), (0, PLAN))
        self.assert_ready(record)
        self.assertEqual(self.fingerprint(), self.before)
        self.assertIsNone(self.copy().read_state().upgrade)

    def test_the_discard_of_a_half_upgraded_copy_is_finished_after_a_kill(self):
        self.host.fail = {'upgrade-smoke': ('after', 1, '')}
        with self.stashed_copy() as put_back:
            for full_disk, left in ((False, 'removing'), (True, 'upgrading')):
                with self.subTest(full_disk=full_disk):
                    put_back()
                    self.assertEqual(self.upgrade()[0], 3)
                    self.record_path.unlink()
                    with self.refuse_writes(errno.ENOSPC, self.names.state_path(self.state), when=lambda payload, full_disk=full_disk: full_disk):
                        self.assertEqual(self.run_killed('drop', 'after', self.run_discard), -signal.SIGKILL)
                    self.host.after = {}
                    self.record_path.unlink()
                    self.assertEqual((self.copy().read_state().status, self.run_status()['state']), (left, 'removing'))
                    self.assertEqual(self.run_discard()[0], 0)
                    self.assert_no_copy()

    def test_what_the_copy_does_not_show_after_the_run_is_never_called_done(self):
        services = self.host.containers()
        cases = (
            ("UPDATE ir_module_module SET latest_version = '19.0.1.24.0' WHERE name = 'liwan_core';", 'versions_not_current'),
            ("UPDATE ir_module_module SET state = 'uninstalled' WHERE name = 'liwan_hr';", 'versions_not_current'),
            ("UPDATE ir_module_module SET state = 'to upgrade' WHERE name = 'liwan_api';", 'copy_unsettled'),
            ("UPDATE ir_module_module SET latest_version = '19.0.9.0.0' WHERE name = 'liwan_api';", 'copy_newer'),
            ("UPDATE ir_module_module SET state = 'installed', latest_version = '19.0.1.0' WHERE name = 'website';", 'copy_module_unknown'),
            ('DELETE FROM liwan_tenant_profile;', 'copy_no_tenant_profile'),
            ("INSERT INTO ir_attachment (store_fname, checksum) VALUES ('tenant_files://99/new.pdf', 'ab');", 'external_attachments_changed'),
        )
        with self.stashed_copy() as put_back:
            for sql, reason in cases:
                with self.subTest(reason=reason, sql=sql):
                    put_back()
                    self.host.upgraded_sql = sql
                    code, record, _stderr = self.upgrade()
                    self.assertEqual((code, record['copy_status'], record['failure']), (3, 'upgrading', {'stage': 'proof', 'reason': reason}))
            self.host.upgraded_sql = ''
            put_back()
            self.host.after['upgrade-smoke'] = lambda: self.host.save_containers([*services, [f'{PROJECT}{self.names.container_mark}0a1b2c3d-upgrade-odoo', '', 'running']])
            code, record, _stderr = self.upgrade()
            self.assertEqual((code, record['copy_status'], record['failure']['reason']), (3, 'upgrading', 'container_still_there'))
            self.host.after = {}
            put_back()
            self.host.after['upgrade-smoke'] = lambda: self.cluster.sql('postgres', f"COMMENT ON DATABASE {self.names.database} IS 'mine'")
            self.assertEqual(self.upgrade()[1]['failure']['reason'], 'copy_unproven')

    def test_a_smoke_script_that_does_not_say_its_word_fails_the_upgrade(self):
        with self.stashed_copy() as put_back:
            for answer in ('', 'UPGRADE_SMOKE_FAILED\n', 'UPGRADE_SMOKE_'):
                with self.subTest(answer=answer):
                    put_back()
                    self.host.smoke_answer = answer
                    self.assertEqual(self.upgrade()[1]['failure'], {'stage': 'upgrade', 'reason': 'upgrade_smoke_failed'})
                    self.assert_half_upgraded()

    def test_no_answer_that_lies_ever_yields_an_upgrade_that_did_not_happen(self):
        self.assert_no_lie_is_believed()

    def test_a_state_that_cannot_be_written_leaves_the_copy_as_it_was(self):
        with self.refuse_writes(errno.ENOSPC, self.names.state_path(self.state)):
            code, record, stderr = self.upgrade()
        self.assertEqual((code, record['copy_status'], record['failure']), (3, 'ready', {'stage': 'restore', 'reason': 'OSError'}))
        self.assertFalse(all(record['checks'].values()))
        self.assertNotIn('run upgrade again', stderr)
        self.assert_untouched()
        self.record_path.unlink()
        with self.refuse_writes(errno.EACCES, self.record_path):
            self.assert_changes_nothing(self.upgrade, 2, message='cannot write the record')

    def test_a_proven_upgrade_whose_mark_cannot_be_written_stays_half_upgraded(self):
        with self.refuse_writes(errno.ENOSPC, self.names.state_path(self.state), when=lambda payload: payload['status'] == 'ready'):
            code, record, _stderr = self.upgrade()
        self.assertEqual((code, record['copy_status'], record['checks']['versions']), (3, 'upgrading', True))
        self.assert_the_next_commands_settle_it()

    def test_an_upgrade_without_its_record_exits_4(self):
        with self.refuse_writes(errno.ENOSPC, self.record_path, when=lambda payload: payload['status'] != 'started'):
            code, record, stderr = self.upgrade()
        self.assertEqual((code, record['status'], record['record_written']), (4, 'upgraded', False))
        self.assertIn('the JSON on stdout is the record', stderr)
        self.assert_upgraded()

    def test_a_state_file_nobody_can_read_at_the_end_is_said_to_be_unknown(self):
        self.host.before['upgrade-smoke'] = lambda: self.names.state_path(self.state).write_text('{', encoding='utf-8')
        self.host.fail = {'upgrade-smoke': ('after', 1, '')}
        code, record, _stderr = self.upgrade()
        self.assertEqual((code, record['copy_status']), (3, 'unknown'))

    def test_a_defect_is_recorded_and_the_copy_stays_half_upgraded(self):
        with mock.patch.object(tenant_upgrade, 'upgrade', side_effect=RuntimeError(CUSTOMER_VALUE)):
            code, answer, stderr = self.upgrade()
        self.assertEqual((code, answer), (3, None))
        self.assertNotIn(CUSTOMER_VALUE, stderr)
        self.assertEqual(json.loads(self.record_path.read_text(encoding='utf-8'))['failure'], {'stage': 'upgrade', 'reason': 'RuntimeError'})
        self.assert_the_next_commands_settle_it()

    def test_a_timeout_removes_the_container_and_fails(self):
        def expired() -> None:
            raise subprocess.TimeoutExpired(['docker'], 1)

        self.host.before['upgrade-odoo'] = expired
        code, record, _stderr = self.upgrade()
        self.assertEqual((code, record['failure']), (3, {'stage': 'upgrade-odoo', 'reason': 'timeout'}))
        self.assertEqual([row for row in self.host.containers() if not row[1]], [])
        self.assert_the_next_commands_settle_it()

    # -- signals and kills -----------------------------------------------------------------------------------------------------------

    def test_a_signal_ends_the_run_and_its_container(self):
        with self.stashed_copy() as put_back:
            for stage, copy_status in (('object-storage', 'ready'), ('upgrade-odoo', 'upgrading'), ('upgrade-log', 'upgrading'), ('upgrade-smoke', 'upgrading')):
                with self.subTest(stage=stage):
                    put_back()
                    self.host.before = {stage: lambda: os.kill(os.getpid(), signal.SIGTERM)}
                    code, record, stderr = self.upgrade()
                    self.host.before = {}
                    self.assertEqual((code, self.copy().read_state().status), (3, copy_status))
                    self.assertEqual([row for row in self.host.containers() if not row[1]], [])
                    if copy_status == 'ready':
                        self.assertIn('no copy was made, changed or removed', stderr)
                        self.assert_untouched()
                        self.assertFalse(self.record_path.exists())
                        continue
                    self.assertEqual((record['failure'], record['copy_status']), ({'stage': 'terminated', 'reason': 'SIGTERM'}, 'upgrading'))
                    self.assert_the_next_commands_settle_it()
        self.assertEqual(signal.getsignal(signal.SIGTERM), signal.SIG_DFL)

    def test_a_kill_inside_a_container_leaves_it_to_the_discard(self):
        self.worked_on.append(OTHER)
        with self.stashed_copy() as put_back:
            for stage in ('upgrade-odoo', 'upgrade-smoke'):
                for when in ('before', 'after'):
                    with self.subTest(stage=stage, when=when):
                        put_back()
                        self.assertEqual(self.run_killed(stage, when, self.upgrade), -signal.SIGKILL)
                        self.host.before, self.host.after = {}, {}
                        self.assertEqual(len([row for row in self.host.containers() if not row[1]]), 1)
                        self.assertEqual(json.loads(self.record_path.read_text(encoding='utf-8'))['status'], 'started')
                        self.assert_half_upgraded()
                        self.assert_another_tenant_is_kept_out(True)
                        commands = len(self.host.commands())
                        self.assert_the_next_commands_settle_it()
                        stages = [entry['stage'] or entry['argv'][1] for entry in self.host.commands()[commands:]]
                        self.assertLess(stages.index('rm'), stages.index('drop'))
                        self.assert_another_tenant_is_kept_out(False)

    def test_a_client_that_outlives_its_run_before_any_container_exists_keeps_every_tenant_out(self):
        self.worked_on.append(OTHER)
        again = ('--record', str(self.root / 'records' / 'again.json'))
        with self.stashed_copy() as put_back:
            for stage in ('object-storage', 'upgrade-odoo', 'upgrade-smoke'):
                with self.subTest(stage=stage):
                    put_back()
                    orphan = self.run_orphaned(stage, self.upgrade)
                    self.assert_another_tenant_is_kept_out(True)
                    for run in (self.upgrade, self.run_prepare):
                        self.assert_changes_nothing(lambda run=run: run(*again), 75, 'restore_in_progress', message='an earlier prepare or upgrade')
                    self.end(orphan)
                    self.wait_until_ended(orphan)
                    self.assert_another_tenant_is_kept_out(False)

    def test_a_final_mark_whose_sync_fails_is_told_from_an_untouched_copy(self):
        path, sync = self.names.state_path(self.state), record_files._sync_directory

        def failing(directory: Path) -> None:
            if directory == path.parent and json.loads(path.read_text(encoding='utf-8'))['upgraded']:
                raise OSError(errno.EIO, 'io')
            sync(directory)

        with mock.patch.object(record_files, '_sync_directory', failing):
            code, record, stderr = self.upgrade()
        self.assertEqual((code, record['status'], record['copy_status'], set(record['checks'].values())), (3, 'failed', 'ready', {True}))
        self.assertIn('run upgrade again', stderr)
        self.record_path.unlink()
        self.assertEqual(self.assert_changes_nothing(self.upgrade, 0)['status'], 'current')

    def test_a_run_killed_between_any_two_steps_leaves_what_the_next_command_settles(self):
        self.assert_every_kill_is_settled({'ready', 'upgrading', 'upgraded'})


class TestUpgradeWithObjectStorage(UpgradeCase, prepared.BucketCommandCase):
    """A workspace that keeps its files in a bucket the live database goes on using."""

    @classmethod
    def make_live_database(cls) -> None:
        super().make_live_database()
        cls.cluster.sql(LIVE, (
            'ALTER TABLE fs_storage ADD use_as_default_for_attachments boolean; UPDATE fs_storage SET use_as_default_for_attachments = true;'
            'CREATE TABLE ir_model (id serial PRIMARY KEY, storage_id integer); INSERT INTO ir_model DEFAULT VALUES;'
            'CREATE TABLE ir_model_fields (id serial PRIMARY KEY, storage_id integer); INSERT INTO ir_model_fields DEFAULT VALUES;'
            "CREATE TABLE ir_config_parameter (key varchar, value varchar); INSERT INTO ir_config_parameter VALUES ('ir_attachment.location', 'file');"
        ), role=ODOO_RUNTIME_ROLE)

    def setUp(self) -> None:
        super().setUp()
        # As Odoo does it: a new attachment goes to the default storage when there is one, and to the filestore otherwise.
        self.host.upgraded_sql = ("INSERT INTO ir_attachment (store_fname, checksum) SELECT CASE WHEN EXISTS (SELECT FROM fs_storage WHERE use_as_default_for_attachments) "
                                  "THEN 'tenant_files://logo-79-0.png' ELSE 'ab/abcd' END, 'abcd';")

    def flags(self) -> str:
        return self.cluster.sql(self.names.database, 'SELECT code, use_as_default_for_attachments FROM fs_storage ORDER BY 1')

    def change(self, sql: str) -> None:
        self.cluster.sql(self.names.database, sql, role=ODOO_RUNTIME_ROLE)
        self.before = self.fingerprint()

    def test_new_files_stay_in_the_copy_and_the_storage_is_as_it_was_afterwards(self):
        seen = []
        self.host.before['suspend-storage'] = lambda: seen.append((self.flags(), self.assert_half_upgraded().upgrade.storage_suspended))
        self.host.before['upgrade-odoo'] = lambda: seen.append(self.flags())
        requests = len(self.requests)
        code, record, _stderr = self.upgrade()
        self.assertEqual((code, seen, self.flags()), (0, [('tenant_files|t', ['tenant_files']), 'tenant_files|f'], 'tenant_files|t'))
        self.assert_upgraded()
        self.assertEqual(set(record['checks'].values()), {True})
        self.assertEqual(self.cluster.sql(self.names.database, "SELECT store_fname FROM ir_attachment WHERE checksum = 'abcd'"), 'ab/abcd')
        self.assertEqual(len(self.requests), requests)

    def test_a_storage_nobody_can_read_or_that_is_chosen_by_name_is_refused(self):
        cases = (("UPDATE ir_model SET storage_id = 1", 'storage_routed'), ("UPDATE ir_model SET storage_id = NULL; UPDATE ir_model_fields SET storage_id = 1", 'storage_routed'),
                 ("UPDATE ir_model_fields SET storage_id = NULL; UPDATE ir_config_parameter SET value = 'tenant_files'", 'storage_routed'),
                 ("UPDATE ir_config_parameter SET value = 'file'; UPDATE fs_storage SET code = 'it''s'", 'storage_unknown'),
                 ("UPDATE fs_storage SET code = NULL", 'storage_unknown'),
                 ("UPDATE fs_storage SET code = 'tenant_files'; ALTER TABLE fs_storage RENAME use_as_default_for_attachments TO another", 'storage_unknown'))
        for sql, reason in cases:
            with self.subTest(sql=sql):
                self.change(sql)
                self.assert_refused(reason)

    def test_a_table_the_role_may_not_read_is_not_an_absent_one(self):
        self.cluster.sql(self.names.database, f'ALTER TABLE fs_storage OWNER TO postgres; REVOKE ALL ON fs_storage FROM {ODOO_RUNTIME_ROLE}')
        self.assert_refused('storage_unknown')

    def test_a_storage_that_takes_no_new_file_is_left_as_it_is(self):
        self.change('UPDATE fs_storage SET use_as_default_for_attachments = NULL')
        self.assertEqual((self.upgrade()[0], self.flags()), (0, 'tenant_files|'))
        self.assertFalse({*STORAGE_STAGES} & {entry['stage'] for entry in self.upgrade_commands()})

    def test_an_external_attachment_may_go_and_never_lose_its_bytes(self):
        """The upgrade's SQL runs on the real server, and so does the question the proof asks it."""
        invoice = "WHERE store_fname LIKE 'tenant_files://77%'"
        empty = hashlib.sha1(b'').hexdigest()
        with self.stashed_copy() as put_back:
            for case, sql, removed, passes in (
                ('removed', f'DELETE FROM ir_attachment {invoice}', 1, True),
                ('moved with its bytes', f"UPDATE ir_attachment SET store_fname = 'ab/local' {invoice}", 0, True),
                ('emptied and moved to the filestore', f"UPDATE ir_attachment SET store_fname = 'da/39', checksum = '{empty}' {invoice}", 0, False),
                ('emptied and moved to the database', f"UPDATE ir_attachment SET store_fname = NULL, checksum = '{empty}' {invoice}", 0, False),
                ('moved without a checksum', f"UPDATE ir_attachment SET store_fname = 'ab/local', checksum = NULL {invoice}", 0, False),
                ('another checksum in its place', f"UPDATE ir_attachment SET checksum = '{empty}' {invoice}", 0, False),
                ('another key', f"UPDATE ir_attachment SET store_fname = store_fname || '-1' {invoice}", 0, False),
                ('a new reference', "INSERT INTO ir_attachment (store_fname, checksum) VALUES ('tenant_files://99/new.pdf', 'ab')", 0, False),
                ('a local one sent there', "UPDATE ir_attachment SET store_fname = 'tenant_files://99/new.pdf' WHERE store_fname NOT LIKE '%://%'", 0, False),
            ):
                with self.subTest(case=case):
                    put_back()
                    self.host.upgraded_sql = f'{sql};'
                    code, record, stderr = self.upgrade()
                    self.assertEqual(record['external_attachments'], {'before': 2, 'removed': removed})
                    self.assertEqual((code, record['failure']), (0, None) if passes else (3, {'stage': 'proof', 'reason': 'external_attachments_changed'}))
                    self.assertEqual(record['copy_status'], 'ready' if passes else 'upgrading')
                    self.assertEqual('removed 1 attachment(s)' in stderr, removed == 1)

    def test_no_name_key_or_checksum_of_an_attachment_leaves_the_database(self):
        answer = self.cluster.sql(self.names.database, upgrade.ATTACHMENTS_SQL)
        self.assertEqual(sum(key is not None for _number, key, _checksum in json.loads(answer)), len(self.external))
        stored = self.cluster.sql(self.names.database, "SELECT store_fname FROM ir_attachment WHERE store_fname IS NOT NULL UNION SELECT checksum FROM ir_attachment WHERE checksum IS NOT NULL")
        for value in stored.splitlines():
            self.assertNotIn(value, answer)

    def test_a_storage_that_was_not_suspended_or_changed_meanwhile_fails_the_upgrade(self):
        with self.stashed_copy() as put_back:
            for stage, reason in (('suspend-storage', 'storage_not_suspended'), ('resume-storage', 'storage_changed')):
                with self.subTest(stage=stage):
                    put_back()
                    self.host.after = {stage: lambda: self.cluster.sql(self.names.database, 'UPDATE fs_storage SET use_as_default_for_attachments = NOT use_as_default_for_attachments')}
                    code, record, _stderr = self.upgrade()
                    self.host.after = {}
                    self.assertEqual((code, record['failure']), (3, {'stage': stage, 'reason': reason}))
                    self.assert_the_next_commands_settle_it()

    def test_a_kill_or_a_failure_around_the_storage_leaves_a_copy_that_is_only_discarded(self):
        with self.stashed_copy() as put_back:
            for stage in STORAGE_STAGES:
                for when in ('before', 'after'):
                    with self.subTest(stage=stage, when=when):
                        put_back()
                        self.assertEqual(self.run_killed(stage, when, self.upgrade), -signal.SIGKILL)
                        self.host.before, self.host.after = {}, {}
                        self.assertEqual(self.assert_half_upgraded().upgrade.storage_suspended, ['tenant_files'])
                        self.assert_the_next_commands_settle_it()
                        put_back()
                        self.host.fail = {stage: (when, 1, '')}
                        self.assertEqual(self.upgrade()[1]['failure'], {'stage': stage, 'reason': 'exit_1'})
                        self.host.fail = {}
                        self.assert_the_next_commands_settle_it()


class AiHost(UpgradeHost):
    """A host whose stack serves AI, at the versions of the state the live workspace has."""

    def __init__(self, *arguments) -> None:
        super().__init__(*arguments)
        self.serve_ai('1', 9, 1)


class TestUpgradeWithAi(UpgradeCase):
    """A workspace with an AI state of its own: schema ``liwan_ai``, which only the role of that name may read."""

    host_class = AiHost

    @classmethod
    def make_live_database(cls) -> None:
        available = cls.cluster.sql('postgres', "SELECT count(*) FROM pg_available_extensions WHERE name IN ('vector', 'pgcrypto')")
        if available != '2':
            message = 'the extensions of the AI schema, vector and pgcrypto, are not installed'
            prepared.require_on_ci(False, f'{message}: the workflow step "Postgres extensions" installs them')
            raise unittest.SkipTest(message)
        cls.cluster.sql('postgres', 'CREATE ROLE liwan_ai LOGIN')
        super().make_live_database()
        subprocess.run([str(prepared.CLIENTS / 'psql'), *cls.cluster.argv[1:], '-X', '-q', '-v', 'ON_ERROR_STOP=1', '-v', f'tenant_db={LIVE}', '-d', 'postgres', '-f', str(AI_TENANT_SCHEMA)],
                       capture_output=True, check=True)
        cls.cluster.sql(LIVE, ai_state_sql('1', 9, 1), role='liwan_ai')

    def setUp(self) -> None:
        super().setUp()
        self.host.serve_ai('1', 9, 2)  # the running release has a later schema

    def fingerprint(self) -> str:
        relations = self.cluster.sql(self.names.database, "SELECT json_agg(c ORDER BY oid) FROM (SELECT oid, relname, relacl FROM pg_class WHERE relnamespace = 'liwan_ai'::regnamespace) c")
        return super().fingerprint() + relations + self.ai_versions()

    def ai_versions(self) -> str:
        if not self.cluster.sql(self.names.database, "SELECT to_regclass('liwan_ai.ai_tenant_schema')"):
            return 'none'
        return self.cluster.sql(self.names.database, AI_VERSION_SQL)

    def change_ai(self, sql: str) -> None:
        self.cluster.sql(self.names.database, sql, role='liwan_ai')
        self.before = self.fingerprint()

    def test_the_ai_state_is_brought_forward_before_odoo_and_the_copy_is_accepted_only_with_it(self):
        seen = []
        self.host.before['upgrade-ai'] = lambda: seen.append((self.assert_half_upgraded().status, self.ai_versions(), self.modules() == RUNNING))
        self.host.before['upgrade-odoo'] = lambda: seen.append(self.ai_versions())
        code, record, _stderr = self.upgrade()
        self.assertEqual((code, record['plan'], set(record['checks'].values())), (0, {**PLAN, 'ai': 'upgrade'}, {True}))
        self.assertEqual(seen, [('upgrading', '["1", 9, 1]', False), '["1", 9, 2]'])
        self.assert_upgraded()
        self.record_path.unlink()
        self.assertEqual(self.assert_changes_nothing(self.upgrade, 0)['plan']['ai'], 'none')
        self.host.serve_ai('1', 9, 3)
        self.assertEqual(self.upgrade()[1]['plan'], {**prepared.RELOAD, 'reload': False, 'ai': 'upgrade'})
        self.assertEqual(self.ai_versions(), '["1", 9, 3]')

    def test_the_container_runs_the_services_own_command_on_the_copy_alone_under_the_proven_override(self):
        self.assertEqual(self.upgrade()[0], 0)
        ((argv, override),), (render,) = self.host.ai_runs, self.host.renders
        name = argv[argv.index('--name') + 1]
        self.assertRegex(name, rf'^{PROJECT}-restore-{self.names.digest}-[0-9a-f]{{8}}-upgrade-ai$')
        self.assertEqual(argv[argv.index('run'):], ['run', '--rm', '--no-deps', '--pull', 'never', '-T', '--name', name, 'ai',
                                                    'python', '-m', 'liwan_ai_service.store', '--initialize-tenant', self.names.database])
        self.assertEqual([override, *(given for _argv, given in self.host.odoo_runs)], [render.encode()] * 3)
        self.assertIn('  ai:\n    networks: !override [database]\n    environment:\n      HTTP_PROXY: ""\n', render)

    def test_an_isolation_compose_does_not_show_for_the_ai_service_refuses_the_run(self):
        def ai(**changes):
            return lambda document: {**document, 'services': {**document['services'], 'ai': {**document['services']['ai'], **changes}}}

        cases = ((ai(networks={'database': None, 'ai_internal': None}), 'isolation_unproven'), (ai(network_mode='host'), 'isolation_unproven'),
                 (ai(environment={}), 'isolation_unproven'), (ai(image='liwan-ai-service:latest'), 'stack_not_served_release'),
                 (lambda document: {**document, 'services': {'odoo': document['services']['odoo']}}, 'isolation_unproven'))
        for number, (case, reason) in enumerate(cases):
            with self.subTest(case=number):
                self.host.rendered = {'isolation': case}
                self.assert_refused(reason)
        self.host.rendered = {'stack-services': ai(image='liwan-ai-service:latest')}
        self.assert_refused('stack_not_served_release')

    def test_a_stack_or_versions_nobody_can_read_is_no_host_without_ai(self):
        for stage, rendered, fail in (('stack-services', lambda document: {'services': {}}, None), ('stack-services', lambda document: {'services': {'ai': {}, 'odoo': {}}}, None),
                                      ('stack-services', None, 1), ('ai-versions', None, 1)):
            with self.subTest(stage=stage, fail=fail):
                self.host.rendered = {stage: rendered} if rendered else {}
                self.host.fail = {stage: ('after', fail, 'hunter2')} if fail else {}
                self.assertNotIn('hunter2', self.upgrade()[2])
                self.assert_changes_nothing(self.upgrade, 2, message=stage)
                self.assert_untouched()

    def test_an_ai_state_the_service_cannot_bring_forward_is_refused(self):
        marker = 'liwan_ai.ai_tenant_schema'
        for sql, code in ((f'UPDATE {marker} SET schema_version = 3', 'ai_state_newer'), (f'UPDATE {marker} SET schema_version = 2, checkpoint_version = 10', 'ai_state_partial'),
                          (f'UPDATE {marker} SET checkpoint_version = 8; DELETE FROM liwan_ai.checkpoint_migrations WHERE v = 9', 'ai_state_unsupported'),
                          (f"UPDATE {marker} SET state_version = '2'", 'ai_state_newer'), (f'DELETE FROM {marker}', 'ai_state_partial'),
                          (f'DROP TABLE {marker}', 'ai_state_partial')):
            with self.subTest(sql=sql):
                self.change_ai(sql)
                self.assert_refused(code)

    def test_an_ai_state_the_role_may_not_read_is_not_an_absent_one(self):
        self.cluster.sql(self.names.database, 'REVOKE ALL ON liwan_ai.ai_tenant_schema FROM liwan_ai; ALTER TABLE liwan_ai.ai_tenant_schema OWNER TO postgres')
        self.assert_changes_nothing(self.upgrade, 2, message='copy-ai-versions')
        self.cluster.sql('postgres', f'REVOKE CONNECT ON DATABASE {self.names.database} FROM liwan_ai')
        self.assert_changes_nothing(self.upgrade, 2, message='copy-ai')

    def test_an_ai_state_is_made_or_labelled_where_it_is_absent_or_has_no_schema_version(self):
        every = ', '.join(f'liwan_ai.{table}' for table in AI_TABLES)
        with self.stashed_copy() as put_back:
            for sql, plan in ((f'DROP TABLE {every}', 'create'), ('ALTER TABLE liwan_ai.ai_tenant_schema DROP COLUMN schema_version', 'upgrade')):
                with self.subTest(plan=plan):
                    put_back()
                    self.change_ai(sql)
                    code, record, _stderr = self.upgrade()
                    self.assertEqual((code, record['plan']['ai'], self.ai_versions()), (0, plan, '["1", 9, 2]'))

    def test_a_host_without_ai_leaves_the_ai_state_and_says_so(self):
        self.host.ai = None
        self.change_ai('UPDATE liwan_ai.ai_tenant_schema SET schema_version = 9')
        code, record, _stderr = self.upgrade()
        self.assertEqual((code, record['plan']['ai'], self.ai_versions()), (0, 'not_served', '["1", 9, 9]'))
        self.assertEqual(self.host.ai_runs, [])

    # -- a step that fails ---------------------------------------------------------------------------------------------------------

    def assert_taken_back(self, code: int, record: dict[str, object], stderr: str) -> None:
        """The upgrade is refused, the record says so, and the copy is what it was: the next run can go on."""
        self.assertEqual((code, record['status'], record['copy_status'], record['failure']), (2, 'refused', 'ready', {'stage': 'upgrade-ai', 'reason': 'ai_upgrade_failed'}))
        self.assertEqual(json.loads(self.record_path.read_text(encoding='utf-8')), record)
        self.assertIn('refused: ai_upgrade_failed', stderr)
        self.assertNotIn('hunter2', stderr + json.dumps(record))
        self.assertEqual(self.host.odoo_runs, [])
        self.assert_untouched()

    def test_a_failed_ai_step_that_changed_nothing_refuses_the_upgrade_and_leaves_the_copy_as_it_was(self):
        def expired() -> None:
            raise subprocess.TimeoutExpired(['docker'], 1)

        for case, fail, before, sql in (('refused', ('before', 1, 'AI_DATABASE_URL=hunter2'), None, ''), ('timeout', None, expired, ''), ('says it did', None, None, 'SELECT 1')):
            with self.subTest(case=case):
                self.host.fail = {'upgrade-ai': fail} if fail else {}
                self.host.before = {'upgrade-ai': before} if before else {}
                self.host.ai_sql = sql
                self.assert_taken_back(*self.upgrade())
                self.record_path.unlink()
        self.host.fail, self.host.before, self.host.ai_sql = {}, {}, ''
        self.assertEqual(self.upgrade()[0], 0)
        self.assert_upgraded()

    def test_a_failed_ai_step_whose_copy_is_not_proven_to_be_as_it_was_leaves_it_half_upgraded(self):
        services = self.host.containers()
        left = f'{PROJECT}{self.names.container_mark}0a1b2c3d-upgrade-ai'

        def reading_fails() -> None:
            self.host.fail = {'upgrade-ai': ('after', 1, ''), 'copy-ai': ('before', 1, '')}

        cases = (
            ('a table more', {'sql': 'CREATE TABLE liwan_ai.half_done (id integer)'}), ('another version', {'sql': 'UPDATE liwan_ai.ai_tenant_schema SET schema_version = 0'}),
            ('done and failed', {'sql': ''}), ('a grant more', {'sql': 'GRANT SELECT ON liwan_ai.ai_runs TO odoo'}),
            ('a table made again', {'sql': 'DROP TABLE liwan_ai.ai_runs; CREATE TABLE liwan_ai.ai_runs (id integer)'}),
            ('a table less', {'sql': 'DROP TABLE liwan_ai.ai_runs'}), ('unreadable', {'sql': 'SELECT 1', 'before': reading_fails}),
            ('a container left', {'sql': 'SELECT 1', 'after': lambda: self.host.save_containers([*services, [left, '', 'running']])}))
        with self.stashed_copy() as put_back:
            for case, change in cases:
                with self.subTest(case=case):
                    put_back()
                    self.host.ai_sql = change['sql']
                    self.host.fail = {'upgrade-ai': ('after', 1, '')}
                    self.host.before = {'upgrade-ai': change['before']} if 'before' in change else {}
                    self.host.after = {'upgrade-ai': change['after']} if 'after' in change else {}
                    code, record, stderr = self.upgrade()
                    self.host.fail, self.host.before, self.host.after = {}, {}, {}
                    self.assertEqual((code, record['status'], record['copy_status'], record['failure']), (3, 'failed', 'upgrading', {'stage': 'upgrade-ai', 'reason': 'ai_upgrade_failed'}))
                    self.assertIn('discard --copy, then prepare again', stderr)
                    self.assert_the_next_commands_settle_it()

    def test_a_server_process_the_ai_step_left_behind_keeps_the_copy_half_upgraded(self):
        copy = self.names.database

        def left_behind() -> None:
            client = subprocess.Popen([*self.cluster.argv[:-1], 'liwan_ai', '-X', '-d', copy, '-c', 'SELECT pg_sleep(60)'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.addCleanup(client.wait)
            self.addCleanup(client.kill)
            self.wait_for(f"SELECT count(*) FROM pg_stat_activity WHERE datname = '{copy}' AND state = 'active'", '1')

        self.host.fail = {'upgrade-ai': ('before', 1, '')}
        self.host.after['upgrade-ai'] = left_behind
        code, record, _stderr = self.upgrade()
        self.host.fail, self.host.after = {}, {}
        self.assertEqual((code, record['copy_status']), (3, 'upgrading'))
        self.assert_the_next_commands_settle_it()

    def test_a_signal_in_the_ai_step_ends_the_run_and_leaves_the_copy_as_it_was(self):
        self.host.before['upgrade-ai'] = lambda: os.kill(os.getpid(), signal.SIGTERM)
        code, record, _stderr = self.upgrade()
        self.assertEqual((code, record['status'], record['copy_status'], record['failure']), (3, 'failed', 'ready', {'stage': 'terminated', 'reason': 'SIGTERM'}))
        self.assertEqual([row for row in self.host.containers() if not row[1]], [])
        self.assert_untouched()

    def test_a_copy_that_cannot_be_marked_ready_again_stays_half_upgraded(self):
        self.host.fail = {'upgrade-ai': ('before', 1, '')}
        with self.refuse_writes(errno.ENOSPC, self.names.state_path(self.state), when=lambda payload: payload['status'] == 'ready'):
            code, record, _stderr = self.upgrade()
        self.assertEqual((code, record['status'], record['copy_status']), (3, 'failed', 'upgrading'))
        self.assert_the_next_commands_settle_it()

    # -- kills, and who is kept out ----------------------------------------------------------------------------------------------------

    def test_a_killed_ai_step_leaves_its_container_to_the_discard_and_keeps_another_tenant_out_until_then(self):
        self.worked_on.append(OTHER)
        with self.stashed_copy() as put_back:
            for when in ('before', 'after'):
                with self.subTest(when=when):
                    put_back()
                    self.assertEqual(self.run_killed('upgrade-ai', when, self.upgrade), -signal.SIGKILL)
                    self.host.before, self.host.after = {}, {}
                    ((name, _service, _state),) = [row for row in self.host.containers() if not row[1]]
                    self.assertTrue(name.startswith(f'{PROJECT}{self.names.container_mark}') and name.endswith('-upgrade-ai'), name)
                    self.assert_half_upgraded()
                    self.assert_another_tenant_is_kept_out(True)
                    self.assert_the_next_commands_settle_it()
                    self.assert_another_tenant_is_kept_out(False)

    def test_a_client_of_an_ai_container_that_outlives_its_run_keeps_another_tenant_out(self):
        self.worked_on.append(OTHER)
        with self.stashed_copy() as put_back:
            for stage in ('ai-versions', 'upgrade-ai'):
                with self.subTest(stage=stage):
                    put_back()
                    orphan = self.run_orphaned(stage, self.upgrade)
                    self.assert_another_tenant_is_kept_out(True)
                    self.end(orphan)
                    self.wait_until_ended(orphan)
                    self.assert_another_tenant_is_kept_out(False)

    def test_a_run_killed_between_any_two_steps_of_its_ai_step_leaves_what_the_next_command_settles(self):
        path = self.names.state_path(self.state)
        self.assert_every_kill_is_settled({'upgrading'}, window=lambda: json.loads(path.read_bytes())['status'] == 'upgrading' and not self.host.odoo_runs)

    def test_a_run_killed_while_it_takes_a_failed_ai_step_back_leaves_what_the_next_command_settles(self):
        self.host.fail = {'upgrade-ai': ('before', 1, '')}
        self.assert_every_kill_is_settled({'ready', 'upgrading'}, window=self.record_path.exists, code=2)

    def test_no_answer_that_lies_about_the_ai_state_yields_an_upgrade_that_did_not_happen(self):
        self.assert_no_lie_is_believed('stack-services', 'ai-versions', 'copy-ai', 'copy-ai-versions', 'upgrade-ai', 'writer-check')

    def assert_upgraded(self) -> None:
        super().assert_upgraded()
        self.assertEqual(json.loads(self.ai_versions()), list(self.host.ai))

    # -- prepare --------------------------------------------------------------------------------------------------------------------------

    def test_prepare_reads_the_ai_state_from_the_dump_and_refuses_what_the_upgrade_would(self):
        self.assertEqual(self.run_discard()[0], 0)
        self.record_path.unlink()
        self.assertEqual(self.run_prepare()[1]['upgrade_required'], {**PLAN, 'ai': 'upgrade'})
        self.assertEqual(self.run_discard('--record', str(self.root / 'records' / 'discard.json'))[0], 0)
        self.record_path.unlink()
        self.host.serve_ai('1', 9, 0)
        self.assert_changes_nothing(self.run_prepare, 2, 'ai_state_newer')
        self.host.serve_ai('1', 10, 1)
        self.assert_changes_nothing(self.run_prepare, 2, 'ai_state_unsupported')
        self.host.ai = None
        self.assertFalse({'create', 'restore-db'} & {entry['stage'] for entry in self.host.commands()[-5:]})

    def test_the_dump_and_the_database_say_the_same_of_an_ai_state(self):
        served = release_state.ServedRelease(COMMIT, ODOO_COMMIT, self.checkout)
        self.assertEqual(release_state.served_stack(self.copy().stack, served), release_state.ServedStack(AiVersions('1', 9, 2), frozenset({'k1', 'k2'})))
        (self.root / 'work').mkdir()
        every = ', '.join(f'liwan_ai.{table}' for table in AI_TABLES)
        for sql, found in (('SELECT 1', AiVersions('1', 9, 1)), ('ALTER TABLE liwan_ai.ai_tenant_schema DROP COLUMN schema_version', AiVersions('1', 9, None)),
                           ('DELETE FROM liwan_ai.checkpoint_migrations WHERE v = 9', 'partial'), ('DELETE FROM liwan_ai.ai_tenant_schema', 'partial'),
                           ('DROP TABLE liwan_ai.ai_outbox', 'partial'), (f'DROP TABLE IF EXISTS {every}', 'absent')):
            with self.subTest(sql=sql):
                self.cluster.sql(self.names.database, sql, role='liwan_ai')
                artifact = self.root / 'artifact'
                artifact.mkdir(exist_ok=True)
                subprocess.run([str(prepared.CLIENTS / 'pg_dump'), '-Fc', '-h', str(self.cluster.socket), '-p', self.cluster.port, '-U', 'postgres', '-d', self.names.database,
                                '-f', str(artifact / 'database.dump')], check=True, capture_output=True)
                dumped = release_difference.artifact_facts(self.copy().stack, artifact, self.root / 'work', ai_served=True)
                read = release_difference.copy_facts(self.copy().stack, self.names.database, None, ai_served=True)
                self.assertEqual((dumped.ai.found, read.ai.found), (found, found))
                self.assertEqual((dumped.modules, dumped.profile), (read.modules, read.profile))

    def test_a_listing_or_versions_of_the_dump_that_are_cut_short_are_never_an_absent_state(self):
        execute = self.host.execute
        self.assertEqual(self.run_discard()[0], 0)
        self.record_path.unlink()
        for stage, cut in (('inspect-ai', ''), ('inspect-ai', ';\n; Archive created\n'), ('inspect-ai-versions', ''), ('inspect-ai-versions', 'COPY liwan_ai.ai_tenant_schema (singleton) FROM stdin;\nt\n')):
            def lying(argv, at, kwargs, stage=stage, cut=cut):
                return subprocess.CompletedProcess(argv, 0, cut, '') if at == stage else execute(argv, at, kwargs)

            with self.subTest(stage=stage, cut=cut), mock.patch.object(self.host, 'execute', lying):
                self.assert_changes_nothing(self.run_prepare, 2, message=f'{stage} failed: unreadable_answer')


class TestCopyState(unittest.TestCase):
    """A state file says `upgrading` with the run that did it, or it proves nothing."""

    def payload(self, **changes) -> dict[str, object]:
        moment = prepared.NOW.isoformat()
        return {'schema_version': 2, 'restore_id': '0a' * 16, 'status': 'ready', 'started_at': moment, 'ready_at': moment, 'upgrade_required': None,
                'artifact': {'source': TENANT, 'scope': LIVE, 'kind': 'hourly', 'captured_at': prepared.STAMP, 'manifest_sha256': 'cd' * 32}, 'upgrade': None, 'upgraded': None,
                **changes}

    def test_the_upgrade_is_there_exactly_while_it_runs(self):
        moment = prepared.NOW.isoformat()
        run = {'id': '0b' * 16, 'target_commit': COMMIT, 'odoo_commit': ODOO_COMMIT, 'started_at': moment, 'storage_suspended': ['tenant_files'], 'work': 'w'}
        upgraded = {'commit': COMMIT, 'odoo_commit': ODOO_COMMIT, 'at': moment}
        for changes in ({}, {'upgrade_required': PLAN}, {'status': 'upgrading', 'upgrade': run}, {'upgraded': upgraded}, {'status': 'upgrading', 'upgrade': run, 'upgraded': upgraded}):
            with self.subTest(changes=changes):
                state = CopyState.from_payload(self.payload(**changes))
                self.assertEqual(state.payload(), self.payload(**changes))
        bad = ({'status': 'upgrading'}, {'upgrade': run}, {'status': 'removing', 'upgrade': run}, {'status': 'upgrading', 'upgrade': run, 'ready_at': None},
               *({'status': 'upgrading', 'upgrade': {**run, **change}} for change in ({'id': 'x'}, {'started_at': 'now'}, {'storage_suspended': 'tenant_files'}, {'work': None}, {'more': 1})),
               {'schema_version': 1}, {'schema_version': 3}, {'status': 'upgrading', 'upgrade': ['a']}, {'status': 'upgrading', 'upgrade': 'a'}, {'upgrade_required': []}, {'upgrade_required': ['liwan_core']},
               {'upgrade_required': {**PLAN, 'ai': 'soon'}}, {'upgraded': {'commit': COMMIT}}, {'upgraded': {**upgraded, 'at': 'now'}})
        with tempfile.TemporaryDirectory() as directory:
            path = CopyNames(LIVE).state_path(Path(directory))
            for changes in bad:
                with self.subTest(changes=changes):
                    path.write_text(json.dumps(self.payload(**changes)), encoding='utf-8')
                    with self.assertRaises(CopyUnprovenError):
                        workspace_copy.read_copy_state(path)


class TestLoggedCommand(unittest.TestCase):
    def test_what_a_command_says_on_stderr_is_part_of_its_log(self):
        stack = Stack(RuntimeConfig(PROJECT, Path('/compose.yml'), Path('/env'), Path('/state')), subprocess.run, container_mark='-restore-')
        code, output = stack.run_logged(['/bin/sh', '-c', 'cat; echo one; echo two >&2; exit 3'], 'stage', input='zero\n')
        self.assertEqual((code, output), (3, 'zero\none\ntwo\n'))
        with self.assertRaisesRegex(RestoreStageError, 'command_unavailable'):
            stack.run_logged(['/no/such/program'], 'stage')


prepared.require_on_ci(shutil.which('docker'), 'the docker CLI is needed to render the stack')


@unittest.skipIf(shutil.which('docker') is None, 'docker CLI not installed: cannot render the stack')
class TestRealStack(unittest.TestCase):
    """The override over the stack every environment runs, as compose itself renders it. Nothing is started."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def resolved(self, environment: str, **changes: str) -> RuntimeConfig:
        """The compose file the release writes for the host worker (``Releaser.write_shared_compose``)."""
        template, compose_file = DEPLOY / 'environments' / f'{environment}.env.example', self.root / f'{environment}.json'
        with stack_render.rendered_stack(template) as stack_file:
            subprocess.run(['docker', 'compose', '--project-directory', str(DEPLOY), '-p', PROJECT, '-f', str(stack_file), '--env-file', str(template),
                            '--env-file', str(stack_file.with_name(stack_render.SIZING_FILE)), '--profile', '*', 'config', '--format', 'json', '--output', str(compose_file)],
                           capture_output=True, text=True, check=True, timeout=120, env={**os.environ, 'LIWAN_IMAGE_TAG': COMMIT, 'LIWAN_SECRET_KEYS': 'k1:a-secret', **changes})
        return RuntimeConfig(PROJECT, compose_file, template, self.root)

    def runner(self, argv, **options):
        """Compose renders for real; a container answers what the image would, and none is started."""
        if 'config' not in argv:
            return subprocess.CompletedProcess(argv, 0, '["1", 9, 1]\n', '')
        done = subprocess.run(argv, check=options.pop('check'), **options)
        self.answers.append((argv, done.stdout))
        return done

    def run_of(self, runtime: RuntimeConfig) -> upgrade._Upgrade:
        """An upgrade as far as the versions of the AI service, which say whether the host serves one."""
        self.answers = []
        names = CopyNames(LIVE)
        copy = WorkspaceCopy(names, Stack(runtime, self.runner, container_mark=names.container_mark), tenant=TENANT)
        request = upgrade.UpgradeRequest(TENANT, runtime, self.root / 'record.json', 'operator-one', 'a test')
        served = release_state.ServedRelease(COMMIT, ODOO_COMMIT, REPO)
        run = upgrade._Upgrade(request, copy, served, dict, list, prepared.NOW, lambda: 0.0, 'host-one')
        run.ai = release_state.served_stack(run.stack, served).ai
        return run

    def test_the_override_leaves_the_database_network_alone_and_no_way_out(self):
        ways_out = ('odoo-egress', 'odoo-mail', 'tiktok-relay', 'ai-egress')
        for environment in ('staging', 'production'):
            with self.subTest(environment=environment):
                runtime = self.resolved(environment)
                run = self.run_of(runtime)
                self.assertEqual(run.ai, AiVersions('1', 9, 1))
                run.prove_isolation()
                self.assertTrue(run.checks['isolation'])
                argv, answer = self.answers[-1]
                stack = json.loads(runtime.compose_file.read_text(encoding='utf-8'))['services']
                self.assertEqual(argv[-2:], ['odoo', 'ai'])
                for name in ('odoo', 'ai'):
                    service = json.loads(answer)['services'][name]
                    self.assertEqual(service['networks'], {'database': None})
                    self.assertEqual({key: service['environment'][key] for key in upgrade.ISOLATED_ENVIRONMENT[name]}, upgrade.ISOLATED_ENVIRONMENT[name])
                    self.assertEqual({key for key, value in service['environment'].items() if any(way in value for way in ways_out)}, set())
                    self.assertEqual(set(stack[name]['networks']), set(prepared.STACK_NETWORKS[name]))
                    self.assertEqual({key: value for key, value in service.items() if key not in ('networks', 'environment')},
                                     {key: value for key, value in stack[name].items() if key not in ('networks', 'environment')})
                override = self.root / 'isolation.yml'
                override.write_text(upgrade.isolation_override(run.services), encoding='utf-8')
                from_file = subprocess.run([str(override) if argument == '-' else argument for argument in argv], capture_output=True, text=True, check=True, timeout=120)
                self.assertEqual(from_file.stdout, answer)

    def test_the_versions_of_the_ai_service_are_read_without_any_network(self):
        argv = [*self.resolved('staging').compose(), '--file', '-', 'config', '--format', 'json', 'ai']
        done = subprocess.run(argv, input=release_state.NO_NETWORK_OVERRIDE, capture_output=True, text=True, check=True, timeout=120)
        ai = json.loads(done.stdout)['services']['ai']
        self.assertEqual((ai['network_mode'], ai.get('networks')), ('none', None))

    def test_a_stack_without_a_database_for_the_ai_service_serves_none(self):
        run = self.run_of(self.resolved('staging', AI_DATABASE_URL=''))
        self.assertIsNone(run.ai)
        run.prove_isolation()
        self.assertEqual(self.answers[-1][0][-1], 'odoo')

    def test_an_override_that_only_adds_a_network_is_not_proven(self):
        runtime = self.resolved('staging')
        override = upgrade.isolation_override
        for service in ('odoo', 'ai'):
            def adding(services, service=service):
                return override(services).replace(f'  {service}:\n    networks: !override ', f'  {service}:\n    networks: ')

            with self.subTest(service=service), mock.patch.object(upgrade, 'isolation_override', adding), self.assertRaises(upgrade.CodedRefusalError) as raised:
                self.run_of(runtime).prove_isolation()
            self.assertEqual(raised.exception.CODE, 'isolation_unproven')


if __name__ == '__main__':
    unittest.main()
