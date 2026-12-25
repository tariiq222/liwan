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
import re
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
from deploy.backup.verify import expected_modules
from deploy.ci.lib.release_manifest import module_versions
from deploy.release import release, tenant_upgrade
from deploy.release.tenant_postgres import (
    ODOO_RUNTIME_ROLE,
    tenant_isolation_statements,
)
from deploy.restore import record as record_files
from deploy.restore import release_state, upgrade, workspace_copy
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
COMMIT, ODOO_COMMIT = 'c' * 40, 'd' * 40
# What the host runs: one module newer than in the backup, one the backup does not have, the others as they were.
RUNNING = {**prepared.RUNNING, 'liwan_core': '19.0.2.0.0', 'liwan_hr': '19.0.1.0.0'}
# The addon folders of the release; the last one is loaded by the server and never installed, so no copy ever has it.
ADDONS = {**{name: {'version': RUNNING[name]} for name in ('liwan_api', 'liwan_core', 'liwan_hr')},
          'liwan_shared_dbselect': {'version': '19.0.1.0.0', 'installable': False}}
STACK_ENVIRONMENT = {'HTTP_PROXY': 'http://odoo-egress:3128', 'HTTPS_PROXY': 'http://odoo-egress:3128', 'NO_PROXY': 'db', 'ODOO_SMTP_SERVER': 'odoo-mail',
                     'LIWAN_SENTRY_DSN': 'https://sentry', 'LIWAN_TIKTOK_RELAY_URL': 'http://tiktok-relay:8090', 'LIWAN_AUTHENTICA_API_KEY': 'a-key',
                     'PASSWORD': 'hunter2'}
STACK_NETWORKS = ('guard_odoo', 'database', 'relay_odoo', 'odoo_egress', 'odoo_mail')
CUSTOMER_VALUE = 'the salary of Huda'
# The stages that work on the copy itself once its state says `upgrading`.
CHANGING_STAGES = ('upgrade-odoo', 'upgrade-log', 'upgrade-smoke')
STORAGE_STAGES = ('suspend-storage', 'resume-storage')
FINGERPRINT_SQL = "SELECT json_build_array((SELECT json_agg(m ORDER BY id) FROM ir_module_module m), (SELECT json_agg(a ORDER BY id) FROM ir_attachment a))"


class UpgradeHost(prepared.Host):
    """The shared host with a compose that can render, and an Odoo that raises the modules of the database it is given."""

    def __init__(self, *arguments) -> None:
        super().__init__(*arguments)
        self.odoo_runs: list[tuple[list[str], bytes]] = []  # each with the override it ran under
        self.renders: list[str] = []
        self.rendered = lambda document: document  # what a test makes of the answer of `compose config`
        self.upgraded_sql = ''  # what the release's migrations do beside raising the versions
        self.odoo_log = f'INFO {CUSTOMER_VALUE}\n'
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
        if 'config' in argv:
            return self.on_the_host(argv, 'isolation', lambda: self.render(argv, kwargs['input']))
        if argv[0] == 'python3':
            return self.on_the_host(argv, 'upgrade-log', lambda: subprocess.run([sys.executable, *argv[1:]], check=kwargs.pop('check'), **kwargs))
        return super().__call__(argv, **kwargs)

    def on_the_host(self, argv: list[str], stage: str, action) -> subprocess.CompletedProcess:
        when, code, stderr = self.fail.get(stage, (None, 0, ''))
        self.hook(self.before, stage)
        done = subprocess.CompletedProcess(argv, code, '', stderr) if when else action()
        self.hook(self.after, stage)
        self.write_log(argv, stage)
        return done

    def render(self, argv: list[str], override: str) -> subprocess.CompletedProcess:
        self.renders.append(override)
        environment = {name: json.loads(value) for name, value in re.findall(r'^      (\w+): (".*")$', override, re.MULTILINE)}
        networks = ['database'] if 'networks: !override [database]' in override else STACK_NETWORKS
        document = {'services': {'odoo': {'image': f'liwan-odoo:{COMMIT}', 'networks': dict.fromkeys(networks), 'environment': {**STACK_ENVIRONMENT, **environment}}},
                    'networks': {name: {'name': f'{PROJECT}_{name}', 'internal': True} for name in networks}}
        return subprocess.CompletedProcess(argv, 0, json.dumps(self.rendered(document)), '')

    def execute(self, argv: list[str], stage: str, kwargs) -> subprocess.CompletedProcess:
        if stage not in ('upgrade-odoo', 'upgrade-smoke'):
            return super().execute(argv, stage, kwargs)
        assert kwargs['stderr'] == subprocess.STDOUT, 'Odoo writes its log to stderr'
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
        self.releases = self.root / 'releases'
        self.checkout = self.releases / COMMIT
        for name, manifest in ADDONS.items():
            self.add_addon(name, manifest)
        for name in ('tools/upgrade_log_guard.py', 'deploy/odoo/upgrade_smoke.py'):
            (self.checkout / name).parent.mkdir(parents=True)
            shutil.copy(REPO / name, self.checkout / name)
        self.release_paths = release.Paths(config_root=self.root / 'liwan-release', state_root=self.root / 'release-state', releases=self.releases)
        self.serve()
        patcher = mock.patch.object(release_state, 'ROOT', self.checkout)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.make_copy()
        self.ready = self.names.state_path(self.state).read_bytes()
        self.before = self.fingerprint()
        self.host.running_versions(RUNNING)
        self.start = len(self.host.commands())
        self.host.calls = 0

    def add_addon(self, name: str, manifest: dict[str, object]) -> Path:
        path = self.checkout / 'odoo-addons' / name / '__manifest__.py'
        path.parent.mkdir(parents=True)
        path.write_text(repr(manifest), encoding='utf-8')
        return path

    def remove_addon(self, name: str) -> None:
        shutil.rmtree(self.checkout / 'odoo-addons' / name)

    def serve(self) -> None:
        """The records a finished release leaves."""
        config = self.release_paths.config_root / 'staging.env'
        config.parent.mkdir(exist_ok=True)
        config.write_text(''.join(f'{key}=x\n' for key in release.CONFIG_KEYS) + f'LIWAN_RELEASE_PROJECT={PROJECT}\n', encoding='utf-8')
        config.chmod(0o600)
        self.pool = self.release_paths.state_root / 'staging' / 'pools' / 'default'
        shutil.rmtree(self.pool, ignore_errors=True)
        (self.pool / 'state').mkdir(parents=True)
        (self.pool / 'state' / 'served.json').write_text(json.dumps(
            {'commit': COMMIT, 'ref': 'main', 'version': None, 'odooCommit': ODOO_COMMIT, 'at': prepared.NOW.isoformat()}), encoding='utf-8')
        (self.pool / 'state' / 'release.env').write_text(f'LIWAN_IMAGE_TAG={COMMIT}\nODOO_COMMIT={ODOO_COMMIT}\n', encoding='utf-8')
        (self.pool / 'current').symlink_to(self.checkout)

    def assert_the_host_was_left_alone(self) -> None:
        """Every command of the upgrade is a render, a check of a log, or a one-off Odoo on the copy; none names another tenant or the live one."""
        compose = ['docker', 'compose', '--project-name', PROJECT, '--env-file', str(self.root / 'env'), '--file', str(self.root / 'compose.yml')]
        rest = []
        for entry in self.host.commands():
            argv = entry['argv']
            if 'config' in argv:
                self.assertEqual(argv, [*compose, '--file', '-', 'config', '--format', 'json', 'odoo'])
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
                         ('ready', None, [], COMMIT, ODOO_COMMIT))
        self.assertEqual(self.modules(), RUNNING)
        self.assertEqual(list(self.state.glob(f'{self.names.work_prefix}*')), [])
        self.assertEqual(self.cluster.sql('postgres', f"SELECT datistemplate FROM pg_database WHERE datname = '{self.names.database}'"), 't')

    def assert_half_upgraded(self) -> CopyState:
        state = self.copy().read_state()
        self.assertEqual((state.status, state.upgrade.target_commit, state.upgraded), ('upgrading', COMMIT, None))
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


class TestUpgrade(UpgradeCase):
    def test_an_older_copy_ends_at_the_running_versions(self):
        seen = []
        self.host.before['upgrade-odoo'] = lambda: seen.append((json.loads(self.record_path.read_text(encoding='utf-8'))['status'], self.assert_half_upgraded().upgrade))
        code, record, stderr = self.upgrade()
        self.assertEqual((code, stderr), (0, ''))
        self.assert_upgraded()
        ((recorded, run),) = seen
        self.assertEqual((recorded, run.id, run.odoo_commit, run.storage_suspended), ('started', record['upgrade_id'], ODOO_COMMIT, []))
        self.assertEqual(json.loads(self.record_path.read_text(encoding='utf-8')), record)
        self.assertEqual({key: record[key] for key in ('status', 'tenant', 'database', 'copy', 'copy_status', 'operator', 'reason', 'target_commit', 'modules', 'failure')}, {
            'status': 'upgraded', 'tenant': TENANT, 'database': LIVE, 'copy': self.names.database, 'copy_status': 'ready', 'operator': 'operator-one',
            'reason': 'the customer lost records', 'target_commit': COMMIT, 'modules': {'installed': 3, 'older': ['liwan_core'], 'missing': ['liwan_hr']}, 'failure': None})
        self.assertEqual(set(record['checks'].values()), {True})
        self.assertNotIn(CUSTOMER_VALUE, self.record_path.read_text(encoding='utf-8'))
        shown = self.run_status()
        self.assertEqual((shown['state'], shown['upgrade_required'], shown['upgrade'], shown['upgraded']), ('ready', [], None, record['upgraded']))
        self.record_path.unlink()
        self.assertEqual(self.run_prepare()[1], {'status': 'refused', 'reason': 'copy_exists'})
        self.assert_the_next_commands_settle_it()

    def test_a_copy_at_the_running_versions_is_left_untouched_and_says_so(self):
        self.host.running_versions(prepared.RUNNING)
        self.remove_addon('liwan_hr')
        for extra in ((), ('--dry-run',)):
            answer = self.assert_changes_nothing(lambda extra=extra: self.upgrade(*extra), 0, message='has the running versions already')
            self.assertEqual((answer['status'], answer['record_written'], answer['copy_status']), ('current', False, 'ready'))
        self.assert_untouched()
        self.assertEqual(self.host.odoo_runs, [])

    def test_an_upgraded_copy_is_current_until_the_host_serves_a_newer_release(self):
        self.assertEqual(self.upgrade()[0], 0)
        self.record_path.unlink()
        self.assertEqual(self.assert_changes_nothing(self.upgrade, 0)['status'], 'current')
        self.host.running_versions({**RUNNING, 'liwan_hr': '19.0.1.1.0'})
        self.assertEqual(self.upgrade()[1]['modules'], {'installed': 4, 'older': ['liwan_hr'], 'missing': []})

    def test_versions_are_compared_as_odoo_compares_them(self):
        def recorded(version: str) -> None:
            self.cluster.sql(self.names.database, f"UPDATE ir_module_module SET latest_version = '{version}' WHERE name = 'liwan_core'", role=ODOO_RUNTIME_ROLE)

        self.remove_addon('liwan_hr')
        for copy, running, code, answer in (('19.0.1.9.0', '19.0.1.10.0', 0, 'dry_run'), ('19.0.1.10.0', '19.0.1.9.0', 2, 'refused'),
                                            ('1.24.0', '19.0.1.24.0', 0, 'current'), ('19.0.1.24', '19.0.1.24.0', 0, 'dry_run')):
            with self.subTest(copy=copy, running=running):
                recorded(copy)
                self.host.running_versions({**prepared.RUNNING, 'liwan_core': running})
                got, record, _stderr = self.upgrade('--dry-run')
                self.assertEqual((got, record['status']), (code, answer))

    def test_a_newer_copy_is_refused_before_any_write_naming_the_module_and_both_versions(self):
        self.host.running_versions({**RUNNING, 'liwan_core': '19.0.1.23.0'})
        self.assert_refused('copy_newer')
        self.assertIn('liwan_core 19.0.1.24.0 (running 19.0.1.23.0)', self.upgrade()[2])

    def test_a_module_the_running_code_does_not_know_or_cannot_compare_counts_as_newer(self):
        for running, said in (({name: version for name, version in RUNNING.items() if name != 'liwan_api'}, 'liwan_api 19.0.1.5.0 (running none)'),
                              (RUNNING, 'base none (running 19.0.1.3)')):
            with self.subTest(said=said):
                if running is RUNNING:
                    self.cluster.sql(self.names.database, "UPDATE ir_module_module SET latest_version = NULL WHERE name = 'base'", role=ODOO_RUNTIME_ROLE)
                    self.before = self.fingerprint()
                self.host.running_versions(running)
                self.assert_refused('copy_newer')
                self.assertIn(said, self.upgrade()[2])

    def test_a_module_odoo_has_begun_to_change_is_refused(self):
        for state in ('to upgrade', 'to install', 'to remove', 'a state nobody knows'):
            with self.subTest(state=state):
                self.cluster.sql(self.names.database, f"UPDATE ir_module_module SET state = '{state}' WHERE name = 'website'", role=ODOO_RUNTIME_ROLE)
                self.before = self.fingerprint()
                self.assert_refused('copy_unsettled')

    def test_a_copy_without_a_module_the_release_installs_is_older_whatever_the_catalog_says(self):
        self.assertEqual(self.upgrade()[0], 0)
        self.record_path.unlink()
        for name, manifest, answer in (('server_wide_only', {'installable': False}, 'current'), ('test_only', {'installable': True}, 'dry_run')):
            with self.subTest(name=name):
                self.add_addon(name, {'version': '19.0.1.0.0', **manifest})
                record = self.assert_changes_nothing(lambda: self.upgrade('--dry-run'), 0)
                self.assertEqual((record['status'], record['modules']['missing']), (answer, [name] if manifest['installable'] else []))
        self.host.running_versions({**RUNNING, 'test_only': '19.0.1.0.0'})
        self.assertEqual(self.upgrade()[1]['status'], 'upgraded')
        self.assertIn('test_only', self.modules())

    def test_the_modules_of_the_real_checkout_are_the_releases_own_list(self):
        addons = release_state._addons(REPO / 'odoo-addons')
        self.assertEqual(sorted(addons), sorted(module_versions(REPO / 'odoo-addons')))
        self.assertEqual([name for name, installable in addons.items() if not installable], ['liwan_shared_dbselect'])
        outside_the_catalog = {name for name, installable in addons.items() if installable} - set(expected_modules())
        self.assertEqual(outside_the_catalog, {'base_tier_validation', 'liwan_registry_probe'})

    def test_a_dry_run_that_would_pass_creates_nothing(self):
        answer = self.assert_changes_nothing(lambda: self.upgrade('--dry-run'), 0)
        self.assertEqual((answer['status'], answer['copy_status'], answer['record_written'], answer['modules']['older']), ('dry_run', 'ready', False, ['liwan_core']))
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
            '      LIWAN_TIKTOK_RELAY_URL: ""\n      LIWAN_AUTHENTICA_API_KEY: ""\n'))
        copy = self.names.database
        compose = ['docker', 'compose', '--project-name', PROJECT, '--env-file', str(self.root / 'env'), '--file', str(self.root / 'compose.yml'), '--file']
        for argv, stage, arguments in (
            (odoo, 'upgrade-odoo', ['-c', '/etc/odoo/odoo.conf', '-d', copy, '-u', 'base', '-i', ','.join(sorted(ADDONS)), '--stop-after-init', '--no-http']),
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

        def network(**changes):
            return lambda document: {**document, 'networks': {'database': {**document['networks']['database'], **changes}}}

        def environment(**changes):
            return lambda document: service(environment={**document['services']['odoo']['environment'], **changes})(document)

        cases = (service(networks=dict.fromkeys(STACK_NETWORKS)), service(networks={}), service(networks=None), service(network_mode='host'),
                 service(networks={'database': {'gw_priority': 1}}), network(internal=False), network(external=True), lambda document: {**document, 'networks': {}},
                 environment(HTTPS_PROXY='http://odoo-egress:3128'), environment(ODOO_SMTP_SERVER='odoo-mail'), environment(NO_PROXY='db'),
                 service(environment=None), service(image=None, networks=None), lambda document: {}, lambda document: [], lambda document: None)
        for number, case in enumerate(cases):
            with self.subTest(case=number):
                self.host.rendered = case
                self.assert_refused('isolation_unproven')
        self.host.rendered = lambda document: document
        for code, stderr in ((1, "services.odoo.networks: unknown tag !override PASSWORD=hunter2"), (125, '')):
            self.host.fail = {'isolation': ('before', code, stderr)}
            self.assert_refused('isolation_unproven')
            self.assertNotIn('hunter2', self.upgrade()[2])

    def test_a_stack_that_does_not_run_the_served_release_is_refused(self):
        for image in (f'liwan-odoo:{"e" * 40}', 'liwan-odoo:latest', None):
            with self.subTest(image=image):
                self.host.rendered = lambda document, image=image: {**document, 'services': {'odoo': {**document['services']['odoo'], 'image': image}}}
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
            elsewhere = self.releases / ('e' * 40)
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
            (lambda: served.write_text('[]', encoding='utf-8'), 'served_release_unreadable'), (a_link_to_nothing(served), 'served_release_unreadable'),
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

    def test_a_checkout_without_readable_addons_is_refused(self):
        manifest = self.add_addon('one_more', {})
        for text in ('{', '[]', "{'installable': some_name}"):
            with self.subTest(text=text):
                manifest.write_text(text, encoding='utf-8')
                self.assert_refused('served_release_unreadable')
        manifest.unlink()
        manifest.symlink_to(self.root / 'nowhere')
        self.assert_refused('served_release_unreadable')
        if os.geteuid() != 0:
            manifest.parent.chmod(0)
            try:
                with self.assertRaisesRegex(upgrade.CodedRefusalError, 'cannot be read: PermissionError'):
                    release_state.served_release(PROJECT)
            finally:
                manifest.parent.chmod(0o700)
        self.remove_addon('one_more')
        (self.checkout / 'odoo-addons' / 'README.md').touch()
        self.assertEqual(release_state.served_release(PROJECT).modules, sorted(ADDONS))
        shutil.rmtree(self.checkout / 'odoo-addons')
        self.assert_refused('served_release_unreadable')

    def test_an_unfinished_release_is_never_read_as_none(self):
        run = json.dumps({'commit': COMMIT, 'ref': 'main', 'phase': 'upgrading', 'updatedAt': 'now'})
        halted = json.dumps({'commit': COMMIT, 'reason': 'upgrade_failed'})
        for name, text in (('run', run), ('halted', halted), ('run', 'null'), ('halted', '{}')):
            with self.subTest(name=name, text=text):
                self.serve()
                (self.pool / 'state' / f'{name}.json').write_text(text, encoding='utf-8')
                self.assert_refused('release_in_progress', 75)
        self.serve()
        (self.pool / 'state' / 'run.json').symlink_to(self.root / 'nowhere')
        self.assert_refused('release_in_progress', 75)

    @unittest.skipIf(os.geteuid() == 0, 'root reads every file')
    def test_a_release_record_nobody_may_read_is_a_refusal(self):
        self.addCleanup((self.pool / 'state').chmod, 0o700)
        (self.pool / 'state').chmod(0)
        before = self.names.state_path(self.state).read_bytes()
        code, answer, stderr = self.upgrade()
        self.assertEqual((code, answer, self.names.state_path(self.state).read_bytes()), (2, None, before))
        self.assertIn('cannot be read: PermissionError', stderr)
        with self.assertRaises(release_state.CodedRefusalError) as raised:
            release_state.served_release(PROJECT)
        self.assertEqual(raised.exception.CODE, 'served_release_unreadable')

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

    def test_a_tenant_that_is_gone_is_refused(self):
        self.publish(retired=(TENANT,))
        self.assert_changes_nothing(self.upgrade, 2, message='is retired')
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
        self.assertEqual((code, record['upgrade_required']), (0, ['liwan_core']))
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
        """Every command of a run in turn says nothing, nonsense or half of the truth, and that it ended well."""
        with self.stashed_copy() as put_back:
            self.assertEqual(self.upgrade()[0], 0)
            calls = self.host.calls
            self.assertGreater(calls, 15)
            for number in range(1, calls + 1):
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

    def assert_another_tenant_is_kept_out(self, kept_out: bool) -> None:
        """An `upgrade` for another tenant is refused for what the first one left, or gets as far as to look for its own copy."""
        second = ('--record', str(self.root / 'records' / 'second.json'))
        code, reason, message = (75, 'restore_in_progress', self.names.database) if kept_out else (2, 'no_copy', '')
        self.assert_changes_nothing(lambda: self.upgrade(*second, tenant=OTHER_TENANT), code, reason, message=message)

    def test_a_client_that_outlives_its_run_before_any_container_exists_keeps_another_tenant_out(self):
        self.worked_on.append(OTHER)
        with self.stashed_copy() as put_back:
            for stage in ('object-storage', 'upgrade-odoo', 'upgrade-smoke'):
                with self.subTest(stage=stage):
                    put_back()
                    orphan = self.run_orphaned(stage, self.upgrade)
                    self.assert_another_tenant_is_kept_out(True)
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

    def test_a_run_killed_between_any_two_steps_leaves_what_the_next_command_settles(self):
        reached, target = 0, None

        def act() -> None:
            nonlocal reached
            reached += 1
            if reached == target:
                os.kill(os.getpid(), signal.SIGKILL)

        self.steps(act)
        with self.stashed_copy() as put_back:
            self.assertEqual(self.upgrade()[0], 0)
            steps, seen = reached, set()
            for number in range(1, steps + 1):
                with self.subTest(step=number, of=steps):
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
                    seen.add(left)
                    if left == 'ready':
                        self.assert_untouched()
                        self.record_path.unlink(missing_ok=True)
                        self.assertEqual(self.upgrade()[0], 0)
                        self.assert_upgraded()
                    elif left == 'upgraded':
                        self.assert_upgraded()
                    else:
                        self.assert_half_upgraded()
                        self.assert_the_next_commands_settle_it()
        self.assertEqual(seen, {'ready', 'upgrading', 'upgraded'})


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


class TestCopyState(unittest.TestCase):
    """A state file says `upgrading` with the run that did it, or it proves nothing."""

    def payload(self, **changes) -> dict[str, object]:
        moment = prepared.NOW.isoformat()
        return {'schema_version': 1, 'restore_id': '0a' * 16, 'status': 'ready', 'started_at': moment, 'ready_at': moment, 'upgrade_required': [],
                'artifact': {'source': TENANT, 'scope': LIVE, 'kind': 'hourly', 'captured_at': prepared.STAMP, 'manifest_sha256': 'cd' * 32}, 'upgrade': None, 'upgraded': None,
                **changes}

    def test_the_upgrade_is_there_exactly_while_it_runs(self):
        moment = prepared.NOW.isoformat()
        run = {'id': '0b' * 16, 'target_commit': COMMIT, 'odoo_commit': ODOO_COMMIT, 'started_at': moment, 'storage_suspended': ['tenant_files'], 'work': 'w'}
        upgraded = {'commit': COMMIT, 'odoo_commit': ODOO_COMMIT, 'at': moment}
        for changes in ({}, {'status': 'upgrading', 'upgrade': run}, {'upgraded': upgraded}, {'status': 'upgrading', 'upgrade': run, 'upgraded': upgraded}):
            with self.subTest(changes=changes):
                state = CopyState.from_payload(self.payload(**changes))
                self.assertEqual(state.payload(), self.payload(**changes))
        bad = ({'status': 'upgrading'}, {'upgrade': run}, {'status': 'removing', 'upgrade': run}, {'status': 'upgrading', 'upgrade': run, 'ready_at': None},
               *({'status': 'upgrading', 'upgrade': {**run, **change}} for change in ({'id': 'x'}, {'started_at': 'now'}, {'storage_suspended': 'tenant_files'}, {'work': None}, {'more': 1})),
               {'status': 'upgrading', 'upgrade': ['a']}, {'status': 'upgrading', 'upgrade': 'a'}, {'upgraded': {'commit': COMMIT}}, {'upgraded': {**upgraded, 'at': 'now'}})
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


@unittest.skipIf(shutil.which('docker') is None, 'docker CLI not installed: cannot render the stack')
class TestRealStack(unittest.TestCase):
    """The override over the stack every environment runs, as compose itself renders it. Nothing is started."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def resolved(self, environment: str) -> RuntimeConfig:
        """The compose file the release writes for the host worker (``Releaser.write_shared_compose``)."""
        template, compose_file = DEPLOY / 'environments' / f'{environment}.env.example', self.root / f'{environment}.json'
        with stack_render.rendered_stack(template) as stack_file:
            subprocess.run(['docker', 'compose', '--project-directory', str(DEPLOY), '-p', PROJECT, '-f', str(stack_file), '--env-file', str(template),
                            '--env-file', str(stack_file.with_name(stack_render.SIZING_FILE)), '--profile', '*', 'config', '--format', 'json', '--output', str(compose_file)],
                           capture_output=True, text=True, check=True, timeout=120, env={**os.environ, 'LIWAN_IMAGE_TAG': COMMIT})
        return RuntimeConfig(PROJECT, compose_file, template, self.root)

    def run_of(self, runtime: RuntimeConfig, runner=subprocess.run) -> upgrade._Upgrade:
        names = CopyNames(LIVE)
        copy = WorkspaceCopy(names, Stack(runtime, runner, container_mark=names.container_mark), tenant=TENANT)
        request = upgrade.UpgradeRequest(TENANT, runtime, self.root / 'record.json', 'operator-one', 'a test')
        served = release_state.ServedRelease(COMMIT, ODOO_COMMIT, REPO, [], [])
        return upgrade._Upgrade(request, copy, served, prepared.NOW, lambda: 0.0, 'host-one')

    def test_the_override_leaves_the_database_network_alone_and_no_way_out(self):
        for environment in ('staging', 'production'):
            with self.subTest(environment=environment):
                runtime = self.resolved(environment)
                answers = []

                def runner(argv, answers=answers, **options):
                    done = subprocess.run(argv, check=options.pop('check'), **options)
                    answers.append((argv, done.stdout))
                    return done

                run = self.run_of(runtime, runner)
                run.prove_isolation()
                self.assertTrue(run.checks['isolation'])
                ((argv, answer),) = answers
                odoo = json.loads(answer)['services']['odoo']
                self.assertEqual(odoo['networks'], {'database': None})
                self.assertEqual({name: odoo['environment'][name] for name in upgrade.ISOLATED_ENVIRONMENT}, upgrade.ISOLATED_ENVIRONMENT)
                self.assertEqual({name for name, value in odoo['environment'].items() if 'odoo-egress' in value or 'odoo-mail' in value or 'tiktok-relay' in value}, set())
                stack = json.loads(runtime.compose_file.read_text(encoding='utf-8'))['services']['odoo']
                self.assertEqual(set(stack['networks']), set(STACK_NETWORKS))
                self.assertEqual({key: value for key, value in odoo.items() if key not in ('networks', 'environment')},
                                 {key: value for key, value in stack.items() if key not in ('networks', 'environment')})
                override = self.root / 'isolation.yml'
                override.write_text(upgrade.ISOLATION_OVERRIDE, encoding='utf-8')
                from_file = subprocess.run([str(override) if argument == '-' else argument for argument in argv], capture_output=True, text=True, check=True, timeout=120)
                self.assertEqual(from_file.stdout, answer)

    def test_an_override_that_only_adds_a_network_is_not_proven(self):
        runtime = self.resolved('staging')
        with mock.patch.object(upgrade, 'ISOLATION_OVERRIDE', upgrade.ISOLATION_OVERRIDE.replace('!override ', '')), \
                self.assertRaises(upgrade.CodedRefusalError) as raised:
            self.run_of(runtime).prove_isolation()
        self.assertEqual(raised.exception.CODE, 'isolation_unproven')


if __name__ == '__main__':
    unittest.main()
