# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Isolated tests for tools/shared_saas_lifecycle/demo_effect.py (never invokes Docker or PostgreSQL)."""
from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
import fcntl
import io
import json
import os
from pathlib import Path
import re
import secrets
import signal
import stat
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from deploy.release import demo_template, tenant_template
from deploy.release.tenant_template import TemplateError
from tools.shared_saas_lifecycle import demo_effect as effect
from tools.shared_saas_lifecycle import tenant_drop_files
from tools.shared_saas_lifecycle.demo_effect import DemoEffectError
from tools.shared_saas_lifecycle.odoo_effect import GATE_NAME, MAX_OUTPUT

HEX = '0123456789ab'
DEMO_DB = f'liwan_demo_{HEX}'
DEMO_HOST = f'demo-{HEX}.example.test'
FUTURE_EXPIRY = (datetime.now(timezone.utc) + timedelta(hours=24)).strftime('%Y-%m-%dT%H:%M:%SZ')
PAST_EXPIRY = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M:%SZ')
TEMPLATE_NAME = 'liwan_demo_template_' + 'a' * 16 + '_' + 'b' * 16


def _config(root: Path) -> dict:
    compose = root / 'shared.compose.json'
    envfile = root / 'shared.env'
    state = root / 'state'
    compose.write_text('{}', encoding='utf-8')
    envfile.write_text('', encoding='utf-8')
    state.mkdir(exist_ok=True)
    (state / demo_template.TEMPLATE_LOCK_FILE).touch(mode=0o640)  # init-host.sh creates it on a host; nothing else does
    return {
        'schemaVersion': 1,
        'projectName': 'liwan-shared-test',
        'composeFile': str(compose),
        'envFile': str(envfile),
        'stateDir': str(state),
        'domainSuffix': 'example.test',
    }


def _sentinel(payload: dict) -> str:
    return effect.SENTINEL + json.dumps(payload, separators=(',', ':')) + '\n'


class FakeRunner(effect.ComposeRunner):
    def __init__(
        self,
        config: dict,
        *,
        db_exists: bool = False,
        conn_state: str = 't',
        is_demo_count: str = '1',
        shell_response: str = '',
        shell_error: Exception | None = None,
        template_error: Exception | None = None,
        copy_error: Exception | None = None,
        verify_error: Exception | None = None,
        db_still_present_after_drop: bool = False,
        on_ensure_template=None,
    ):
        super().__init__(config)
        self._db_exists = db_exists
        self._conn_state = conn_state
        self._is_demo_count = is_demo_count
        self._shell_response = shell_response
        self._shell_error = shell_error
        self._template_error = template_error
        self._copy_error = copy_error
        self._verify_error = verify_error
        self._db_still_present_after_drop = db_still_present_after_drop
        self._on_ensure_template = on_ensure_template
        self.events: list[tuple] = []

    def ensure_demo_template(self, hex12: str) -> str:
        self.events.append(('ensure_template', hex12))
        if self._on_ensure_template:
            self._on_ensure_template()
        if self._template_error:
            raise self._template_error
        return TEMPLATE_NAME

    def database_exists(self, database: str) -> bool:
        self.events.append(('database_exists', database))
        return self._db_exists

    def database_allows_connections(self, database: str) -> str:
        self.events.append(('database_allows_connections', database))
        return self._conn_state

    def verify_is_demo_database(self, database: str) -> None:
        self.events.append(('verify_is_demo', database))
        if self._verify_error:
            raise self._verify_error
        if self._is_demo_count != '1':
            raise DemoEffectError('demo_drop_refused_not_demo')

    def psql_admin(self, sql: str, *, timeout: int = effect.COMMAND_TIMEOUT_SECONDS) -> None:
        self.events.append(('psql_admin', sql, timeout))
        if 'DROP DATABASE' in sql and not self._db_still_present_after_drop:
            self._db_exists = False

    def copy_filestore(self, template_name: str, database: str) -> None:
        self.events.append(('copy_filestore', template_name, database))
        if self._copy_error:
            raise self._copy_error

    def remove_filestore(self, database: str) -> dict:
        self.events.append(('remove_filestore', database))
        return {'state': 'removed', 'files': 1, 'directories': 0, 'bytes': 4, 'exportFiles': 0}

    def run_odoo_shell(self, action: str, database: str, hex12: str, script: str, payload: dict) -> str:
        self.events.append(('run_odoo_shell', action, database, hex12, script, payload))
        if self._shell_error:
            raise self._shell_error
        return self._shell_response


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(os.path.realpath(self.tmp.name))
        self.config = _config(self.root)

    def test_strict_database_regex_lock_refuses_all_non_demo_names(self):
        for bad in (
            'liwan_scratch_' + 'a' * 32,
            TEMPLATE_NAME,
            TEMPLATE_NAME + '_build',
            'liwan_acme',
            'postgres',
            'odoo19',
            'liwan_dev',
            'liwan_demo_' + 'a' * 11,
            'liwan_demo_' + 'a' * 13,
            'liwan_demo_' + 'A' * 12,
            'liwan_demo_0123456789ag',
            '../liwan_demo_' + HEX,
            '',
            None,
        ):
            with self.subTest(database=bad):
                with self.assertRaisesRegex(DemoEffectError, '^demo_database_invalid$'):
                    effect.validate_request({'action': 'drop', 'database': bad, 'config': self.config})
                with self.assertRaisesRegex(DemoEffectError, '^demo_database_invalid$'):
                    effect.demo_drop_sql(bad)

    def test_clone_enforces_exact_domain_suffix_and_hex_match(self):
        for bad_host in (
            'demo-fedcba987654.example.test',
            f'demo-{HEX}.other.test',
            f'demo-{HEX}.sub.example.test',
            f't{HEX}.example.test',
            f'DEMO-{HEX}.example.test',
            '',
        ):
            with self.subTest(host=bad_host):
                with self.assertRaisesRegex(DemoEffectError, '^demo_host_invalid$'):
                    effect.validate_request({
                        'action': 'clone', 'database': DEMO_DB, 'host': bad_host,
                        'expires_at': FUTURE_EXPIRY, 'config': self.config,
                    })

    def test_expires_at_rejects_non_z_and_impossible_dates(self):
        for bad in ('2026-12-21T01:00:00+00:00', '2026-12-21', '2026-02-31T00:00:00Z', 'tomorrow', None):
            with self.subTest(expires_at=bad):
                with self.assertRaisesRegex(DemoEffectError, '^demo_expires_at_invalid$'):
                    effect.validate_request({
                        'action': 'extend', 'database': DEMO_DB, 'expires_at': bad, 'config': self.config,
                    })

    def test_closed_keysets_and_optional_clone_fields(self):
        effect.validate_request({
            'action': 'clone', 'database': DEMO_DB, 'host': DEMO_HOST, 'expires_at': FUTURE_EXPIRY,
            'login': 'visitor@company.sa', 'admin_name': 'أحمد العتيبي', 'company_name': 'شركة المدار',
            'config': self.config,
        })
        for bad in (
            {'action': 'clone', 'database': DEMO_DB, 'host': DEMO_HOST, 'expires_at': FUTURE_EXPIRY, 'password': 'x', 'config': self.config},
            {'action': 'clone', 'database': DEMO_DB, 'host': DEMO_HOST, 'expires_at': FUTURE_EXPIRY, 'login': 'not-email', 'config': self.config},
            {'action': 'clone', 'database': DEMO_DB, 'host': DEMO_HOST, 'expires_at': FUTURE_EXPIRY, 'admin_name': '   ', 'config': self.config},
            {'action': 'clone', 'database': DEMO_DB, 'host': DEMO_HOST, 'expires_at': FUTURE_EXPIRY, 'company_name': 'a' * 121, 'config': self.config},
            {'action': 'drop', 'database': DEMO_DB, 'extra': 1, 'config': self.config},
            {'action': 'rotate_credentials', 'database': DEMO_DB, 'host': DEMO_HOST, 'config': self.config},
            {'action': 'extend', 'database': DEMO_DB, 'expires_at': FUTURE_EXPIRY, 'login': 'a@b.sa', 'config': self.config},
        ):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(DemoEffectError, '^input_invalid$'):
                    effect.validate_request(bad)

    def test_unknown_action_and_bad_config_refused(self):
        with self.assertRaisesRegex(DemoEffectError, '^operation_unavailable$'):
            effect.validate_request({'action': 'wipe', 'database': DEMO_DB, 'config': self.config})
        bad_cfg = {**self.config, 'projectName': 'other-project'}
        with self.assertRaisesRegex(DemoEffectError, '^runtime_invalid$'):
            effect.validate_request({'action': 'drop', 'database': DEMO_DB, 'config': bad_cfg})


class ActionFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(os.path.realpath(self.tmp.name))
        self.config = _config(self.root)
        self.state = Path(self.config['stateDir'])
        # A clone rollback ignores the termination signals for the rest of the process and only main() restores them.
        for sig in effect.TERMINATION_SIGNALS:
            self.addCleanup(signal.signal, sig, signal.getsignal(sig))

    def test_all_four_actions_refuse_runtime_busy_and_never_create_runtime_gate(self):
        gate_path = self.state / GATE_NAME
        gate_path.mkdir()
        requests = [
            {'action': 'clone', 'database': DEMO_DB, 'host': DEMO_HOST, 'expires_at': FUTURE_EXPIRY, 'config': self.config},
            {'action': 'rotate_credentials', 'database': DEMO_DB, 'config': self.config},
            {'action': 'extend', 'database': DEMO_DB, 'expires_at': FUTURE_EXPIRY, 'config': self.config},
            {'action': 'drop', 'database': DEMO_DB, 'config': self.config},
        ]
        for req in requests:
            with self.subTest(action=req['action']):
                runner = FakeRunner(self.config)
                with self.assertRaisesRegex(DemoEffectError, '^runtime_busy$'):
                    effect.execute(req, runner)
                self.assertEqual(runner.events, [])

    def test_clone_happy_path_writes_classification_and_returns_credentials(self):
        pwd = 'synthetic-demo-' + secrets.token_hex(8)
        dev = 'synthetic-device-' + secrets.token_hex(8)
        shell_out = _sentinel({
            'database': DEMO_DB, 'host': DEMO_HOST, 'expires_at': FUTURE_EXPIRY,
            'login': 'demo@alrawabi.sa', 'password': pwd, 'device_token': dev,
        })
        runner = FakeRunner(self.config, db_exists=False, shell_response=shell_out)
        req = {'action': 'clone', 'database': DEMO_DB, 'host': DEMO_HOST, 'expires_at': FUTURE_EXPIRY, 'config': self.config}
        result = effect.execute(req, runner)
        self.assertEqual(result, {
            'database': DEMO_DB, 'host': DEMO_HOST, 'expires_at': FUTURE_EXPIRY,
            'login': 'demo@alrawabi.sa', 'password': pwd, 'device_token': dev,
        })
        self.assertFalse((self.state / GATE_NAME).exists())
        class_file = self.state / 'classifications' / f'{DEMO_DB}.json'
        self.assertTrue(class_file.is_file())
        self.assertEqual(stat.S_IMODE(class_file.stat().st_mode), 0o644)
        self.assertEqual(json.loads(class_file.read_text(encoding='utf-8')), tenant_template.classification(DEMO_DB))
        self.assertEqual([ev[0] for ev in runner.events], [
            'ensure_template', 'database_exists', 'psql_admin', 'copy_filestore', 'run_odoo_shell',
        ])
        self.assertEqual(runner.events[2][1], demo_template.demo_clone_sql(TEMPLATE_NAME, DEMO_DB))

    def test_clone_rechecks_runtime_gate_after_lazy_template_ensure(self):
        gate_path = self.state / GATE_NAME
        runner = FakeRunner(self.config, db_exists=False, on_ensure_template=lambda: gate_path.mkdir())
        req = {'action': 'clone', 'database': DEMO_DB, 'host': DEMO_HOST, 'expires_at': FUTURE_EXPIRY, 'config': self.config}
        with self.assertRaisesRegex(DemoEffectError, '^runtime_busy$'):
            effect.execute(req, runner)
        self.assertEqual(runner.events, [('ensure_template', HEX)])
        self.assertFalse((self.state / 'classifications' / f'{DEMO_DB}.json').exists())

    def test_clone_refuses_existing_database_without_dropping_it(self):
        classifications = self.state / 'classifications'
        classifications.mkdir()
        existing_class = classifications / f'{DEMO_DB}.json'
        existing_class.write_text('{"keep":true}', encoding='utf-8')
        runner = FakeRunner(self.config, db_exists=True)
        req = {'action': 'clone', 'database': DEMO_DB, 'host': DEMO_HOST, 'expires_at': FUTURE_EXPIRY, 'config': self.config}
        with self.assertRaisesRegex(DemoEffectError, '^demo_database_exists$'):
            effect.execute(req, runner)
        self.assertFalse(any(ev[0] == 'psql_admin' for ev in runner.events))
        self.assertFalse(any(ev[0] == 'remove_filestore' for ev in runner.events))
        self.assertTrue(existing_class.exists())

    def test_clone_failure_rolls_back_database_filestore_and_classification(self):
        leaked_secret = 'synthetic-never-leak-' + secrets.token_hex(8)
        runner = FakeRunner(self.config, db_exists=False, shell_response=f'crash {leaked_secret}\n')
        req = {'action': 'clone', 'database': DEMO_DB, 'host': DEMO_HOST, 'expires_at': FUTURE_EXPIRY, 'config': self.config}
        with self.assertRaises(DemoEffectError) as raised:
            effect.execute(req, runner)
        self.assertEqual(str(raised.exception), 'demo_script_failed')
        self.assertNotIn(leaked_secret, str(raised.exception))
        self.assertIn(('psql_admin', tenant_template.drop_sql(DEMO_DB), effect.COMMAND_TIMEOUT_SECONDS), runner.events)
        self.assertIn(('remove_filestore', DEMO_DB), runner.events)
        self.assertFalse((self.state / 'classifications' / f'{DEMO_DB}.json').exists())

    def test_rotate_credentials_and_extend_check_missing_database(self):
        runner = FakeRunner(self.config, conn_state='')
        with self.assertRaisesRegex(DemoEffectError, '^demo_database_missing$'):
            effect.execute({'action': 'rotate_credentials', 'database': DEMO_DB, 'config': self.config}, runner)
        with self.assertRaisesRegex(DemoEffectError, '^demo_database_missing$'):
            effect.execute({'action': 'extend', 'database': DEMO_DB, 'expires_at': FUTURE_EXPIRY, 'config': self.config}, runner)

        pwd = 'synthetic-rotated-' + secrets.token_hex(8)
        dev = 'synthetic-rotdev-' + secrets.token_hex(8)
        rot_runner = FakeRunner(
            self.config, conn_state='t',
            shell_response=_sentinel({'database': DEMO_DB, 'login': 'demo@alrawabi.sa', 'password': pwd, 'device_token': dev}),
        )
        self.assertEqual(
            effect.execute({'action': 'rotate_credentials', 'database': DEMO_DB, 'config': self.config}, rot_runner),
            {'database': DEMO_DB, 'login': 'demo@alrawabi.sa', 'password': pwd, 'device_token': dev},
        )
        ext_runner = FakeRunner(
            self.config, conn_state='t',
            shell_response=_sentinel({'database': DEMO_DB, 'expires_at': FUTURE_EXPIRY}),
        )
        self.assertEqual(
            effect.execute({'action': 'extend', 'database': DEMO_DB, 'expires_at': FUTURE_EXPIRY, 'config': self.config}, ext_runner),
            {'database': DEMO_DB, 'expires_at': FUTURE_EXPIRY},
        )

    def test_drop_verifies_is_demo_before_dropping_and_removes_filestore_and_classification(self):
        classifications = self.state / 'classifications'
        classifications.mkdir()
        class_file = classifications / f'{DEMO_DB}.json'
        class_file.write_text('{}', encoding='utf-8')
        runner = FakeRunner(self.config, db_exists=True, conn_state='t', is_demo_count='1')
        result = effect.execute({'action': 'drop', 'database': DEMO_DB, 'config': self.config}, runner)
        self.assertEqual(result, {'database': DEMO_DB, 'dropped': True, 'database_state': 'dropped'})
        self.assertFalse(class_file.exists())
        self.assertEqual([ev[0] for ev in runner.events], [
            'database_allows_connections', 'verify_is_demo', 'psql_admin', 'database_exists', 'remove_filestore',
        ])
        drop_sql = runner.events[2][1]
        self.assertIn(f'REVOKE CONNECT ON DATABASE "{DEMO_DB}" FROM PUBLIC;', drop_sql)
        self.assertIn(f'REVOKE CONNECT ON DATABASE "{DEMO_DB}" FROM "odoo";', drop_sql)
        self.assertIn(f"REVOKE CONNECT ON DATABASE %I FROM %I', '{DEMO_DB}', 'liwan_ai'", drop_sql)
        self.assertIn(f'DROP DATABASE IF EXISTS "{DEMO_DB}" WITH (FORCE);', drop_sql)

    def test_drop_refuses_non_demo_database_without_dropping_or_removing_files(self):
        classifications = self.state / 'classifications'
        classifications.mkdir()
        class_file = classifications / f'{DEMO_DB}.json'
        class_file.write_text('{}', encoding='utf-8')
        for kwargs in (dict(is_demo_count='0'), dict(verify_error=DemoEffectError('demo_drop_refused_not_demo'))):
            with self.subTest(kwargs=kwargs):
                runner = FakeRunner(self.config, db_exists=True, conn_state='t', **kwargs)
                with self.assertRaisesRegex(DemoEffectError, '^demo_drop_refused_not_demo$'):
                    effect.execute({'action': 'drop', 'database': DEMO_DB, 'config': self.config}, runner)
                self.assertFalse(any(ev[0] == 'psql_admin' for ev in runner.events))
                self.assertFalse(any(ev[0] == 'remove_filestore' for ev in runner.events))
                self.assertTrue(class_file.exists())

    def test_drop_absent_database_still_cleans_filestore_and_classification(self):
        classifications = self.state / 'classifications'
        classifications.mkdir()
        class_file = classifications / f'{DEMO_DB}.json'
        class_file.write_text('{}', encoding='utf-8')
        runner = FakeRunner(self.config, db_exists=False, conn_state='')
        result = effect.execute({'action': 'drop', 'database': DEMO_DB, 'config': self.config}, runner)
        self.assertEqual(result, {'database': DEMO_DB, 'dropped': True, 'database_state': 'absent'})
        self.assertEqual([ev[0] for ev in runner.events], ['database_allows_connections', 'remove_filestore'])
        self.assertFalse(class_file.exists())

    def test_drop_fenced_database_resumes_drop_and_cleans_files(self):
        runner = FakeRunner(self.config, db_exists=True, conn_state='f')
        result = effect.execute({'action': 'drop', 'database': DEMO_DB, 'config': self.config}, runner)
        self.assertEqual(result, {'database': DEMO_DB, 'dropped': True, 'database_state': 'dropped'})
        self.assertEqual([ev[0] for ev in runner.events], [
            'database_allows_connections', 'psql_admin', 'database_exists', 'remove_filestore',
        ])

    def test_drop_fails_when_database_still_present_after_drop(self):
        classifications = self.state / 'classifications'
        classifications.mkdir()
        class_file = classifications / f'{DEMO_DB}.json'
        class_file.write_text('{}', encoding='utf-8')
        runner = FakeRunner(self.config, db_exists=True, conn_state='t', is_demo_count='1', db_still_present_after_drop=True)
        with self.assertRaisesRegex(DemoEffectError, '^demo_command_failed$'):
            effect.execute({'action': 'drop', 'database': DEMO_DB, 'config': self.config}, runner)
        self.assertFalse(any(ev[0] == 'remove_filestore' for ev in runner.events))
        self.assertTrue(class_file.exists())

    def test_parse_clone_output_refuses_login_mismatch_and_duplicate_or_unknown_sentinels(self):
        pwd = 'synthetic-demo-' + secrets.token_hex(8)
        dev = 'synthetic-dev-' + secrets.token_hex(8)
        good = _sentinel({
            'database': DEMO_DB, 'host': DEMO_HOST, 'expires_at': FUTURE_EXPIRY,
            'login': 'other@company.sa', 'password': pwd, 'device_token': dev,
        })
        with self.assertRaisesRegex(DemoEffectError, '^demo_script_failed$'):
            effect.parse_clone_output(good, DEMO_DB, DEMO_HOST, FUTURE_EXPIRY, expected_login='visitor@company.sa')
        with self.assertRaisesRegex(DemoEffectError, '^demo_script_failed$'):
            effect.parse_clone_output(good + good, DEMO_DB, DEMO_HOST, FUTURE_EXPIRY)
        with self.assertRaisesRegex(DemoEffectError, '^demo_script_failed$'):
            effect.parse_clone_output(_sentinel({'error_code': 'private_unlisted_error'}), DEMO_DB, DEMO_HOST, FUTURE_EXPIRY)


class ComposeTransportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(os.path.realpath(self.tmp.name))
        self.config = _config(self.root)

    def test_container_names_include_effect_demo_and_verify_uses_odoo_role(self):
        runner = effect.ComposeRunner(self.config)
        seen = []

        def fake_command(args, *, stdin='', timeout=90, stdout_only=True):
            seen.append((args, stdin, timeout, stdout_only))
            if 'psql' in args and '-c' in args:
                return '1\n'
            if '-c' in args and 'tenant_drop_files' in args[-1] or 'remove_filestore' in stdin:
                return json.dumps(tenant_drop_files.run(json.loads(stdin)))
            return _sentinel({'database': DEMO_DB, 'expires_at': FUTURE_EXPIRY})

        with patch.object(runner, 'command', side_effect=fake_command):
            runner.verify_is_demo_database(DEMO_DB)
            runner.run_odoo_shell('rotate_credentials', DEMO_DB, HEX, effect.build_rotate_script(), {'database': DEMO_DB})
        # verify_is_demo_database connects as non-superuser `odoo` role, never `postgres`
        psql_args = seen[0][0]
        self.assertEqual(psql_args[psql_args.index('-U') + 1], 'odoo')
        self.assertEqual(psql_args[psql_args.index('-d') + 1], DEMO_DB)
        # Odoo container name contains `-effect-demo-` so release.py drain_worker() observes it
        shell_args = seen[1][0]
        container = shell_args[shell_args.index('--name') + 1]
        self.assertRegex(container, rf'^liwan-shared-test-effect-demo-rotate-credentials-{HEX}-[0-9a-f]{{8}}$')
        self.assertIn('-effect-', container)
        self.assertTrue(seen[1][3])  # stdout_only=True

    def test_verify_is_demo_database_fails_closed_on_zero_count_or_query_error(self):
        runner = effect.ComposeRunner(self.config)
        for behaviour in (
            dict(return_value='0\n'),
            dict(return_value='\n'),
            dict(return_value='2\n'),
            dict(side_effect=DemoEffectError('demo_command_failed')),
        ):
            with self.subTest(behaviour=behaviour):
                with patch.object(runner, 'command', **behaviour):
                    with self.assertRaisesRegex(DemoEffectError, '^demo_drop_refused_not_demo$'):
                        runner.verify_is_demo_database(DEMO_DB)

    def test_remove_filestore_uses_deterministic_uuid5_resumes_crash_and_refuses_errors(self):
        first_id = effect.filestore_request_id(DEMO_DB)
        second_id = effect.filestore_request_id(DEMO_DB)
        other_id = effect.filestore_request_id('liwan_demo_fedcba987654')
        self.assertEqual(first_id, second_id)
        self.assertNotEqual(first_id, other_id)
        self.assertRegex(first_id, tenant_drop_files.UUID_NAME.pattern)

        runner = effect.ComposeRunner(self.config)
        with tempfile.TemporaryDirectory() as fake_data:
            data_root = Path(os.path.realpath(fake_data))
            store = data_root / 'filestore' / DEMO_DB
            store.mkdir(parents=True)
            (store / 'blob').write_text('x', encoding='utf-8')

            def exec_local(args, *, stdin='', timeout=90, stdout_only=True):
                payload = json.loads(stdin)
                self.assertEqual(payload['op'], 'remove_filestore')
                self.assertEqual(payload['name'], DEMO_DB)
                self.assertEqual(payload['requestId'], first_id)
                payload['dataDir'] = str(data_root)
                return json.dumps(tenant_drop_files.run(payload))

            with patch.object(runner, 'command', side_effect=exec_local):
                outcome = runner.remove_filestore(DEMO_DB)
            self.assertEqual(outcome['state'], 'removed')
            self.assertFalse(store.exists())

            # Simulate a crash after rename: a retry with the deterministic UUIDv5 resumes and cleans the leftover twin.
            twin = data_root / 'filestore' / f'{DEMO_DB}.deleting-{first_id}'
            twin.mkdir(parents=True)
            (twin / 'leftover').write_text('y', encoding='utf-8')
            with patch.object(runner, 'command', side_effect=exec_local):
                resumed = runner.remove_filestore(DEMO_DB)
            self.assertEqual(resumed['state'], 'resumed')
            self.assertFalse(twin.exists())

        for bad_output in (json.dumps({'refused': 'path_symlink'}), 'not-json', json.dumps({'state': 'would_remove'})):
            with self.subTest(bad_output=bad_output), patch.object(runner, 'command', return_value=bad_output):
                with self.assertRaisesRegex(DemoEffectError, '^demo_command_failed$'):
                    runner.remove_filestore(DEMO_DB)

    def test_ensure_demo_template_translates_template_error_and_tracks_effect_build_containers(self):
        class FailingTemplates:
            def __init__(self, compose, run):
                pass

            def ensure(self, modules, *, project, classification_dir, container_prefix=None, build_base=True):
                raise TemplateError('demo_seed_script_missing')

        failing = effect.ComposeRunner(
            self.config, resolve_modules=lambda: ['liwan_core'], templates_cls=FailingTemplates,
        )
        with self.assertRaisesRegex(DemoEffectError, '^demo_template_failed$'):
            failing.ensure_demo_template(HEX)

        # Real DemoTemplates through ComposeRunner._template_run: every container carries `-effect-`,
        # ends with `-template-build`, and is tracked on `runner.current_container` while executing.
        image = 'sha256:' + 'a' * 64
        tracked_containers = []
        with tempfile.TemporaryDirectory() as seed_dir:
            seed = Path(seed_dir) / 'seed_demo.py'
            seed.write_text('# synthetic\n', encoding='utf-8')
            runner = effect.ComposeRunner(self.config, resolve_modules=lambda: ['liwan_api', 'liwan_core'])

            def fake_command(args, *, stdin='', timeout=90, stdout_only=True):
                if 'run' in args and '--name' in args:
                    tracked_containers.append((args[args.index('--name') + 1], runner.current_container))
                if args[:3] == ['docker', 'image', 'inspect']:
                    return image + '\n'
                if 'config' in args:
                    return json.dumps({'name': 'liwan-shared-test', 'services': {
                        'odoo': {'image': 'liwan-odoo:' + 'c' * 40},
                        'ai': {'environment': {'AI_DATABASE_URL': 'postgresql://liwan_ai@db/liwan_ai'}},
                    }})
                if '-At' in args:
                    # The base tenant template is sealed; the demo template is not built yet.
                    return '1\n' if "'liwan_template_" in args[-1] else '0\n'
                if 'shell' in args:
                    if 'template_build' in stdin:
                        return tenant_template.BUILD_MARKER + '{"installed": true, "unlisted_tokens": [], "unlisted_parameters": []}\n'
                    return demo_template.SEED_MARKER + '\n'
                return ''

            with patch.object(demo_template, 'SEED_SCRIPT_PATH', seed), patch.object(runner, 'command', side_effect=fake_command):
                runner.ensure_demo_template(HEX)

        self.assertEqual(len(tracked_containers), 4)
        self.assertIsNone(runner.current_container)
        for arg_name, active_name in tracked_containers:
            self.assertEqual(arg_name, active_name)
            self.assertIn(f'-effect-demo-tpl-{HEX}-', arg_name)
            self.assertTrue(arg_name.endswith(tenant_template.BUILD_CONTAINER_SUFFIX))


IMAGE = 'sha256:' + 'a' * 64
TEMPLATE_MODULES = ['liwan_api', 'liwan_core']
BASE_TEMPLATE = tenant_template.template_name(IMAGE, TEMPLATE_MODULES)
DEMO_TEMPLATE = demo_template.demo_template_name(IMAGE, TEMPLATE_MODULES)


class TemplateWorld:
    """A thread-safe stand-in for the compose stack: which templates are sealed, and what every runner executed."""

    def __init__(self, sealed=()):
        self.sealed = set(sealed)
        self.calls: dict[str, list[tuple[list[str], str]]] = {}
        self.guard = threading.Lock()
        self.seed_started = threading.Event()
        self.release_seed = threading.Event()

    def command_for(self, label):
        def command(args, *, stdin='', timeout=90, stdout_only=True):
            with self.guard:
                self.calls.setdefault(label, []).append((args, stdin))
            if args[:3] == ['docker', 'image', 'inspect']:
                return IMAGE + '\n'
            if 'config' in args:
                return json.dumps({'name': 'liwan-shared-test', 'services': {'odoo': {'image': 'liwan-odoo:' + 'c' * 40}}})
            if '-At' in args:
                with self.guard:
                    return ('1' if any(f"'{name}'" in args[-1] for name in self.sealed) else '0') + '\n'
            if 'shell' in args:
                if 'template_build' in stdin:
                    return tenant_template.BUILD_MARKER + '{"installed": true, "unlisted_tokens": [], "unlisted_parameters": []}\n'
                self.seed_started.set()
                assert self.release_seed.wait(10), 'the test never released the seed step'
                return demo_template.SEED_MARKER + '\n'
            renamed = re.search(r'RENAME TO "([^"]+)"', stdin)
            if renamed:
                with self.guard:
                    self.sealed.add(renamed.group(1))
            return ''
        return command

    def statements(self, label, text):
        return [stdin for _, stdin in self.calls.get(label, []) if text in stdin]


class TemplateBuildLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(os.path.realpath(self.tmp.name))
        self.config = _config(self.root)
        self.state = Path(self.config['stateDir'])
        seed = self.root / 'seed_demo.py'
        seed.write_text('# synthetic\n', encoding='utf-8')
        for patcher in (
            patch.object(demo_template, 'SEED_SCRIPT_PATH', seed),
            patch.object(demo_template, 'TEMPLATE_LOCK_POLL_SECONDS', 0.01),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def runner(self, world, label, progress=lambda: None):
        runner = effect.ComposeRunner(self.config, resolve_modules=lambda: TEMPLATE_MODULES, progress=progress)
        runner.command = world.command_for(label)
        return runner

    def overlapping_builds(self):
        """Caller A is inside the seed step of the build when caller B starts and has to wait for the lock."""
        world = TemplateWorld(sealed=[BASE_TEMPLATE])
        waiting, progress = threading.Event(), {'a': 0, 'b': 0}

        def a_progress():
            progress['a'] += 1

        def b_progress():
            progress['b'] += 1
            waiting.set()

        results = {}

        def run(label, runner):
            try:
                results[label] = runner.ensure_demo_template(HEX)
            except DemoEffectError as error:
                results[label] = error

        first = threading.Thread(target=run, args=('a', self.runner(world, 'a', a_progress)))
        first.start()
        self.assertTrue(world.seed_started.wait(10))
        second = threading.Thread(target=run, args=('b', self.runner(world, 'b', b_progress)))
        second.start()
        self.assertTrue(waiting.wait(10))
        world.release_seed.set()
        for thread in (first, second):
            thread.join(10)
            self.assertFalse(thread.is_alive())
        return world, results, progress

    def test_two_overlapping_lazy_builds_seal_exactly_one_template(self):
        world, results, _progress = self.overlapping_builds()
        self.assertEqual(results, {'a': DEMO_TEMPLATE, 'b': DEMO_TEMPLATE})
        self.assertEqual(world.sealed, {BASE_TEMPLATE, DEMO_TEMPLATE})
        renames = world.statements('a', 'RENAME TO') + world.statements('b', 'RENAME TO')
        self.assertEqual(len(renames), 1)
        self.assertEqual(len(world.statements('a', 'template_build')), 1)  # the seed ran once, in the first caller

    def test_the_second_caller_rechecks_under_the_lock_and_never_drops_the_first_build(self):
        world, _results, _progress = self.overlapping_builds()
        build_drop = f'DROP DATABASE IF EXISTS "{DEMO_TEMPLATE}_build" WITH (FORCE);\n'
        self.assertEqual(world.statements('a', build_drop), [build_drop])
        for text in ('DROP DATABASE', 'CREATE DATABASE', 'RENAME TO', 'template_build'):
            self.assertEqual(world.statements('b', text), [], text)
        self.assertFalse(any('shell' in args for args, _ in world.calls['b']))

    def test_every_template_command_and_every_lock_wait_writes_a_progress_signal(self):
        _world, _results, progress = self.overlapping_builds()
        self.assertGreater(progress['a'], 10)  # one per command of the build (clone, seed, check, seal, AI schema ...)
        self.assertGreater(progress['b'], 0)  # the waiter was not silent

    def test_a_missing_base_template_is_refused_and_never_built_by_the_demo_effect(self):
        world = TemplateWorld()
        with self.assertRaisesRegex(DemoEffectError, '^demo_template_failed$'):
            self.runner(world, 'a').ensure_demo_template(HEX)
        self.assertEqual(world.sealed, set())
        for text in ('CREATE DATABASE', 'DROP DATABASE', 'RENAME TO', 'template_build'):
            self.assertEqual(world.statements('a', text), [], text)
        self.assertFalse(any('shell' in args or 'run' in args for args, _ in world.calls['a']))

    def test_a_waiter_gives_up_after_one_build_and_the_lock_is_released_on_every_exit(self):
        (self.state / 'classifications').mkdir(exist_ok=True)
        holder = os.open(self.state / demo_template.TEMPLATE_LOCK_FILE, os.O_RDONLY)
        self.addCleanup(lambda: os.close(holder) if holder is not None else None)
        fcntl.flock(holder, fcntl.LOCK_EX)
        ticks = []
        runner = self.runner(TemplateWorld(sealed=[BASE_TEMPLATE]), 'a', lambda: ticks.append(1))
        with patch.object(demo_template, 'DEMO_BUILD_WORST_CASE_SECONDS', 0.05):
            with self.assertRaisesRegex(DemoEffectError, '^demo_template_failed$'):
                runner.ensure_demo_template(HEX)
        self.assertTrue(ticks)
        os.close(holder)
        holder = None
        with demo_template.build_lock(self.state / 'classifications'):  # the failed waiter left nothing locked
            pass

    def test_a_symlinked_classification_directory_is_refused(self):
        (self.root / 'elsewhere').mkdir()
        (self.state / 'classifications').symlink_to(self.root / 'elsewhere')
        with self.assertRaisesRegex(DemoEffectError, '^runtime_invalid$'):
            self.runner(TemplateWorld(sealed=[BASE_TEMPLATE]), 'a').ensure_demo_template(HEX)


class OdooShellScriptTests(unittest.TestCase):
    """Execute the static Odoo shell scripts against a realistic fake `env` (no real Odoo required)."""

    def _run_script(self, script: str, env, values: dict):
        captured = io.StringIO()
        entitlement_mod = SimpleNamespace(OPERATOR_CONTEXT='liwan_platform.operator_policy')
        odoo_fields = SimpleNamespace(Datetime=SimpleNamespace(now=lambda: datetime.now(timezone.utc).replace(tzinfo=None)))
        odoo_mod = SimpleNamespace(fields=odoo_fields)
        ns = {'env': env, 'values': dict(values)}
        with patch.dict('sys.modules', {
            'odoo': odoo_mod,
            'odoo.addons.liwan_platform.models.entitlement_service': entitlement_mod,
        }), contextlib.redirect_stdout(captured):
            exec(script, ns)  # noqa: S102 - module's own static script
        return captured.getvalue(), ns

    def _build_env(self, *, is_demo=True, demo_expires_at=None, support_admin=False, system_visitor=False, missing_visitor=False, regen=True, device_ttl_days=30):
        events = []
        params = {'database.secret': 'tpl-secret', 'database.uuid': 'tpl-uuid'}
        channels = [{'uuid': 'tpl-chan-1'}]
        attendees = [{'access_token': 'tpl-att-1'}]
        written_profile = []
        written_admin = []
        protected_credentials = []
        written_company = []
        origin_calls = []
        revoked = []
        issued_devices = []
        device_domain = []
        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)

        class DeviceRecord:
            def __init__(self, expires_at):
                self.expires_at = expires_at
                self.written = []

            def write(self, vals):
                self.written.append(vals)
                if 'expires_at' in vals:
                    self.expires_at = vals['expires_at']

        class DeviceSet(list):
            def write(self, vals):
                for item in self:
                    item.write(vals)

        existing_device = DeviceRecord(now_naive + timedelta(hours=12))

        class DeviceModel:
            def _liwan_revoke_user(self, user):
                revoked.append(user.id)

            def _liwan_issue(self, user, label):
                rec = DeviceRecord(now_naive + timedelta(days=device_ttl_days))
                raw = 'synthetic-device-' + secrets.token_hex(12)
                issued_devices.append((user.id, label, rec, raw))
                return rec, raw

            def search(self, domain):
                device_domain.extend(domain)
                return DeviceSet([existing_device])

        class Company:
            name = 'شركة الروابي'

            def with_context(self, **ctx):
                self.ctx = ctx
                return self

            def write(self, vals):
                written_company.append((self.ctx, vals))
                if 'name' in vals:
                    self.name = vals['name']

        company = Company()

        class Profile:
            commercial_mode = 'saas'
            entitlement_source = 'control_plane'
            root_company_id = company
            env = None

            def __init__(self):
                self.is_demo = is_demo
                self.demo_expires_at = demo_expires_at
                self.ctx = {}

            def __len__(self):
                return 1

            def _liwan_lock(self):
                events.append('lock')
                return self

            def with_context(self, **ctx):
                self.ctx = ctx
                return self

            def write(self, vals):
                written_profile.append((dict(self.ctx), dict(vals)))
                if 'is_demo' in vals:
                    self.is_demo = vals['is_demo']
                if 'demo_expires_at' in vals:
                    self.demo_expires_at = vals['demo_expires_at']

            def _liwan_set_public_origin(self, host):
                origin_calls.append((dict(self.ctx), host))

        profile = Profile()

        class Admin:
            id = 2
            login = 'demo@alrawabi.sa'
            name = 'مدير العرض'
            active = True
            share = False
            env = None
            ctx = {}

            def exists(self):
                return True

            def has_group(self, group):
                return (support_admin and group == 'liwan_core.group_vendor_support') or (system_visitor and group == 'base.group_system')

            def with_context(self, **ctx):
                self.ctx = ctx
                return self

            def _liwan_access_write(self, vals, capability):
                protected_credentials.append((self.id, capability))
                return self.write(vals)

            def write(self, vals):
                written_admin.append((dict(self.ctx), dict(vals)))
                if 'login' in vals:
                    self.login = vals['login']
                if 'name' in vals:
                    self.name = vals['name']

        admin = Admin()
        visitor = Admin()
        visitor.id = 42

        class Parameters:
            def get_param(self, key):
                return params[key]

            def init(self, force):
                if force and regen:
                    params.update({'database.secret': 'fresh-secret', 'database.uuid': 'fresh-uuid'})

        class TokenModel:
            def __init__(self, records, field, fresh):
                self.records, self.field, self.fresh = records, field, fresh

            def with_context(self, active_test):
                return self

            def search(self, domain):
                return self.records

            def default_get(self, fields):
                return {self.field: self.fresh}

        models = {
            'ir.config_parameter': Parameters(),
            'discuss.channel': TokenModel(channels, 'uuid', 'fresh-chan-1' if regen else 'tpl-chan-1'),
            'calendar.attendee': TokenModel(attendees, 'access_token', 'fresh-att-1' if regen else 'tpl-att-1'),
            'liwan.tenant.profile': SimpleNamespace(search=lambda _d, limit=None: profile),
            'liwan.entitlement.service': SimpleNamespace(_liwan_assert_operator=lambda: events.append('assert_operator')),
            'liwan.login.device': DeviceModel(),
        }

        class Env:
            uid, su = 1, True
            cr = SimpleNamespace(dbname=DEMO_DB, commit=lambda: events.append('commit'), rollback=lambda: events.append('rollback'))
            registry = SimpleNamespace(signal_changes=lambda: events.append('signal'))

            def ref(self, xmlid, **_kwargs):
                return {'base.user_admin': admin, 'liwan_platform.demo_visitor': None if missing_visitor else visitor}.get(xmlid)

            def flush_all(self):
                events.append('flush')

            def __getitem__(self, name):
                return models[name]

            def __contains__(self, name):
                return name in models

        env = Env()
        profile.env = env
        admin.env = env
        visitor.env = env
        return SimpleNamespace(
            env=env, events=events, profile=profile, admin=admin, visitor=visitor, company=company,
            channels=channels, attendees=attendees, written_profile=written_profile,
            written_admin=written_admin, protected_credentials=protected_credentials, written_company=written_company,
            origin_calls=origin_calls, revoked=revoked, issued_devices=issued_devices,
            existing_device=existing_device, device_domain=device_domain,
        )

    def test_scripts_import_real_operator_context_and_never_hardcode_wrong_key(self):
        for builder in (effect.build_clone_script, effect.build_rotate_script, effect.build_extend_script):
            script = builder()
            compile(script, '<demo-effect>', 'exec')
            compile(effect.build_bootstrap(script), '<demo-bootstrap>', 'exec')
            self.assertIn('from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT', script)
            self.assertNotIn('liwan_allow_operator_write', script)

    def test_clone_script_regenerates_identity_sets_demo_profile_and_caps_device(self):
        fx = self._build_env(is_demo=True, demo_expires_at=None)
        values = {
            'database': DEMO_DB, 'host': DEMO_HOST, 'expires_at': FUTURE_EXPIRY,
            'identity_parameters': list(tenant_template.IDENTITY_PARAMETERS),
            'identity_record_tokens': [list(pair) for pair in tenant_template.IDENTITY_RECORD_TOKENS],
            'login': 'guest@almadar.sa', 'admin_name': 'سارة الحربي', 'company_name': 'شركة المدار',
        }
        stdout, ns = self._run_script(effect.build_clone_script(), fx.env, values)
        parsed = effect.parse_clone_output(stdout, DEMO_DB, DEMO_HOST, FUTURE_EXPIRY, expected_login='guest@almadar.sa')
        self.assertEqual(fx.channels, [{'uuid': 'fresh-chan-1'}])
        self.assertEqual(fx.attendees, [{'access_token': 'fresh-att-1'}])
        self.assertEqual(fx.written_profile[0][0], {'liwan_platform.operator_policy': True})
        self.assertTrue(fx.written_profile[0][1]['is_demo'])
        self.assertEqual(fx.origin_calls, [({'liwan_platform.operator_policy': True}, DEMO_HOST)])
        self.assertEqual(fx.company.name, 'شركة المدار')
        self.assertEqual(fx.revoked, [42])
        self.assertEqual(fx.protected_credentials, [(42, 'access.users.update')])
        self.assertEqual(fx.issued_devices[0][1], 'demo')
        self.assertEqual(fx.issued_devices[0][2].expires_at, fx.profile.demo_expires_at)
        self.assertEqual(parsed['device_token'], fx.issued_devices[0][3])
        self.assertEqual(fx.events[-2:], ['commit', 'signal'])
        self.assertIsNone(ns['password'])
        self.assertIsNone(ns['raw_device'])

    def test_clone_script_refuses_when_identity_not_regenerated_or_support_group_present(self):
        for case, kwargs, code in (
            ('identity_stuck', dict(regen=False), 'demo_identity_failed'),
            ('support_admin', dict(support_admin=True), 'demo_script_failed'),
            ('system_visitor', dict(system_visitor=True), 'demo_script_failed'),
            ('missing_visitor', dict(missing_visitor=True), 'demo_script_failed'),
            ('not_demo', dict(is_demo=False), 'demo_not_a_demo'),
        ):
            with self.subTest(case=case):
                fx = self._build_env(**kwargs)
                stdout, _ = self._run_script(effect.build_clone_script(), fx.env, {
                    'database': DEMO_DB, 'host': DEMO_HOST, 'expires_at': FUTURE_EXPIRY,
                    'identity_parameters': list(tenant_template.IDENTITY_PARAMETERS),
                    'identity_record_tokens': [list(pair) for pair in tenant_template.IDENTITY_RECORD_TOKENS],
                })
                with self.assertRaisesRegex(DemoEffectError, f'^{code}$'):
                    effect.parse_clone_output(stdout, DEMO_DB, DEMO_HOST, FUTURE_EXPIRY)
                self.assertIn('rollback', fx.events)
                self.assertNotIn('commit', fx.events)

    def test_rotate_script_checks_demo_active_rotates_password_and_device(self):
        future_naive = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=10)
        fx = self._build_env(is_demo=True, demo_expires_at=future_naive)
        stdout, ns = self._run_script(effect.build_rotate_script(), fx.env, {'database': DEMO_DB})
        parsed = effect.parse_rotate_output(stdout, DEMO_DB)
        self.assertEqual(parsed['login'], 'demo@alrawabi.sa')
        self.assertEqual(fx.revoked, [42])
        self.assertEqual(fx.protected_credentials, [(42, 'access.users.update')])
        self.assertEqual(fx.issued_devices[0][2].expires_at, future_naive)
        self.assertEqual(fx.events[-2:], ['commit', 'signal'])
        self.assertIsNone(ns['password'])
        self.assertIsNone(ns['raw_device'])

        # Expired demo refused
        past_naive = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=5)
        expired_fx = self._build_env(is_demo=True, demo_expires_at=past_naive)
        out_exp, _ = self._run_script(effect.build_rotate_script(), expired_fx.env, {'database': DEMO_DB})
        with self.assertRaisesRegex(DemoEffectError, '^demo_expired$'):
            effect.parse_rotate_output(out_exp, DEMO_DB)

        # Non-demo refused
        non_demo_fx = self._build_env(is_demo=False, demo_expires_at=future_naive)
        out_nd, _ = self._run_script(effect.build_rotate_script(), non_demo_fx.env, {'database': DEMO_DB})
        with self.assertRaisesRegex(DemoEffectError, '^demo_not_a_demo$'):
            effect.parse_rotate_output(out_nd, DEMO_DB)

    def test_extend_script_updates_demo_expiry_and_extends_unrevoked_devices(self):
        fx = self._build_env(is_demo=True)
        stdout, _ = self._run_script(effect.build_extend_script(), fx.env, {'database': DEMO_DB, 'expires_at': FUTURE_EXPIRY})
        self.assertEqual(effect.parse_extend_output(stdout, DEMO_DB, FUTURE_EXPIRY), {'database': DEMO_DB, 'expires_at': FUTURE_EXPIRY})
        self.assertEqual(fx.existing_device.expires_at, fx.profile.demo_expires_at)
        self.assertEqual(fx.device_domain[0], ('user_id', '=', 42))
        self.assertEqual(fx.events[-2:], ['commit', 'signal'])

        # Past expiry refused
        out_past, _ = self._run_script(effect.build_extend_script(), self._build_env(is_demo=True).env, {'database': DEMO_DB, 'expires_at': PAST_EXPIRY})
        with self.assertRaisesRegex(DemoEffectError, '^demo_expires_at_invalid$'):
            effect.parse_extend_output(out_past, DEMO_DB, PAST_EXPIRY)

        # Non-demo refused
        out_nd, _ = self._run_script(effect.build_extend_script(), self._build_env(is_demo=False).env, {'database': DEMO_DB, 'expires_at': FUTURE_EXPIRY})
        with self.assertRaisesRegex(DemoEffectError, '^demo_not_a_demo$'):
            effect.parse_extend_output(out_nd, DEMO_DB, FUTURE_EXPIRY)


class MainProtocolTests(unittest.TestCase):
    def test_main_emits_closed_error_and_never_echoes_private_exception_or_template_error(self):
        with tempfile.TemporaryDirectory() as raw:
            cfg = _config(Path(os.path.realpath(raw)))
            req = {'action': 'drop', 'database': DEMO_DB, 'config': cfg}
            out = io.StringIO()
            with patch.object(effect, 'execute', side_effect=RuntimeError('synthetic-secret-in-exception')):
                code = effect.main(io.StringIO(json.dumps(req) + '\n'), out)
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(out.getvalue()), {'error_code': 'demo_script_failed'})
            self.assertNotIn('synthetic-secret-in-exception', out.getvalue())

            out2 = io.StringIO()
            with patch.object(effect, 'execute', side_effect=TemplateError('template_command_failed')):
                code2 = effect.main(io.StringIO(json.dumps(req) + '\n'), out2)
            self.assertEqual(code2, 1)
            self.assertEqual(json.loads(out2.getvalue()), {'error_code': 'demo_template_failed'})

    def test_main_refuses_oversized_and_malformed_stdin(self):
        out_big = io.StringIO()
        self.assertEqual(effect.main(io.StringIO('x' * (MAX_OUTPUT + 2) + '\n'), out_big), 1)
        self.assertEqual(json.loads(out_big.getvalue()), {'error_code': 'input_invalid'})

        out_bad = io.StringIO()
        self.assertEqual(effect.main(io.StringIO('{not-json\n'), out_bad), 1)
        self.assertEqual(json.loads(out_bad.getvalue()), {'error_code': 'demo_script_failed'})

    def test_main_termination_handler_is_non_reentrant_so_rollback_completes(self):
        with tempfile.TemporaryDirectory() as raw:
            cfg = _config(Path(os.path.realpath(raw)))
            req = {'action': 'clone', 'database': DEMO_DB, 'host': DEMO_HOST, 'expires_at': FUTURE_EXPIRY, 'config': cfg}
            events = []
            previous_handlers = {sig: signal.getsignal(sig) for sig in effect.TERMINATION_SIGNALS}
            previous_mask = signal.pthread_sigmask(signal.SIG_BLOCK, ())

            def fake_execute(_request, runner):
                with patch.object(runner, 'cancel', side_effect=lambda: events.append('cancel')):
                    try:
                        os.kill(os.getpid(), signal.SIGTERM)
                    except DemoEffectError as exc:
                        events.append(f'caught:{exc}')
                        # A second SIGTERM mid-rollback (systemd + effect_gate) must be ignored immediately, not queued.
                        self.assertIs(signal.getsignal(signal.SIGTERM), signal.SIG_IGN)
                        self.assertNotIn(signal.SIGTERM, signal.pthread_sigmask(signal.SIG_BLOCK, ()))
                        os.kill(os.getpid(), signal.SIGTERM)
                        self.assertEqual(signal.sigpending() & set(effect.TERMINATION_SIGNALS), set())
                        events.append('rollback_finished')
                        raise

            out = io.StringIO()
            with patch.object(effect, 'execute', side_effect=fake_execute):
                code = effect.main(io.StringIO(json.dumps(req) + '\n'), out)
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(out.getvalue()), {'error_code': 'authority_lost'})
            self.assertEqual(events, ['cancel', 'caught:authority_lost', 'rollback_finished'])
            self.assertEqual(signal.sigpending() & set(effect.TERMINATION_SIGNALS), set())
            self.assertEqual(signal.getsignal(signal.SIGTERM), previous_handlers[signal.SIGTERM])
            self.assertEqual({sig: signal.getsignal(sig) for sig in effect.TERMINATION_SIGNALS}, previous_handlers)
            self.assertEqual(signal.pthread_sigmask(signal.SIG_BLOCK, ()), previous_mask)

    def test_main_writes_progress_lines_before_the_result(self):
        with tempfile.TemporaryDirectory() as raw:
            cfg = _config(Path(os.path.realpath(raw)))
            req = {'action': 'drop', 'database': DEMO_DB, 'config': cfg}

            def fake_execute(_request, runner):
                runner.progress()
                runner.progress()
                return {'database': DEMO_DB}

            out = io.StringIO()
            with patch.object(effect, 'execute', side_effect=fake_execute):
                code = effect.main(io.StringIO(json.dumps(req) + '\n'), out)
        self.assertEqual(code, 0)
        self.assertEqual(
            [json.loads(line) for line in out.getvalue().splitlines()],
            [{'progress': True}, {'progress': True}, {'result': {'database': DEMO_DB}}],
        )

    def test_a_termination_signal_during_the_clone_rollback_cannot_interrupt_it(self):
        class SignalOnDropRunner(FakeRunner):
            def psql_admin(self, sql, *, timeout=effect.COMMAND_TIMEOUT_SECONDS):
                if 'DROP DATABASE' in sql:
                    os.kill(os.getpid(), signal.SIGTERM)  # arrives while the rollback runs
                super().psql_admin(sql, timeout=timeout)

        with tempfile.TemporaryDirectory() as raw:
            cfg = _config(Path(os.path.realpath(raw)))
            req = {'action': 'clone', 'database': DEMO_DB, 'host': DEMO_HOST, 'expires_at': FUTURE_EXPIRY, 'config': cfg}
            runner = SignalOnDropRunner(cfg, shell_error=DemoEffectError('demo_script_failed'))
            previous_handlers = {sig: signal.getsignal(sig) for sig in effect.TERMINATION_SIGNALS}
            out = io.StringIO()
            with patch.object(effect, 'ComposeRunner', return_value=runner):
                code = effect.main(io.StringIO(json.dumps(req) + '\n'), out)
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(out.getvalue()), {'error_code': 'demo_script_failed'})
            kinds = [event[0] for event in runner.events]
            self.assertIn(('psql_admin', tenant_template.drop_sql(DEMO_DB), effect.COMMAND_TIMEOUT_SECONDS), runner.events)
            self.assertEqual(kinds[-2:], ['psql_admin', 'remove_filestore'])
            self.assertFalse((Path(cfg['stateDir']) / 'classifications' / f'{DEMO_DB}.json').exists())
            self.assertEqual({sig: signal.getsignal(sig) for sig in effect.TERMINATION_SIGNALS}, previous_handlers)

    def test_main_unblocks_termination_signals_before_restoring_handlers(self):
        with tempfile.TemporaryDirectory() as raw:
            cfg = _config(Path(os.path.realpath(raw)))
            req = {'action': 'clone', 'database': DEMO_DB, 'host': DEMO_HOST, 'expires_at': FUTURE_EXPIRY, 'config': cfg}
            previous_handlers = {sig: signal.getsignal(sig) for sig in effect.TERMINATION_SIGNALS}
            previous_mask = signal.pthread_sigmask(signal.SIG_BLOCK, ())
            real_sigmask = signal.pthread_sigmask
            real_signal = signal.signal
            trace = []

            def record_sigmask(how, mask):
                active = {sig: signal.getsignal(sig) for sig in effect.TERMINATION_SIGNALS} if how == signal.SIG_SETMASK else None
                trace.append(('mask', how, frozenset(mask), active))
                return real_sigmask(how, mask)

            def record_signal(signum, handler):
                trace.append(('signal', signum, handler))
                return real_signal(signum, handler)

            def fake_execute(_request, runner):
                with patch.object(runner, 'cancel', side_effect=lambda: trace.append('cancel')):
                    try:
                        os.kill(os.getpid(), signal.SIGTERM)
                    except DemoEffectError:
                        os.kill(os.getpid(), signal.SIGTERM)
                        trace.append('rollback_finished')
                        raise

            out = io.StringIO()
            with (
                patch.object(effect.signal, 'pthread_sigmask', side_effect=record_sigmask),
                patch.object(effect.signal, 'signal', side_effect=record_signal),
                patch.object(effect, 'execute', side_effect=fake_execute),
            ):
                code = effect.main(io.StringIO(json.dumps(req) + '\n'), out)

            self.assertEqual(code, 1)
            self.assertEqual(json.loads(out.getvalue()), {'error_code': 'authority_lost'})
            self.assertEqual(signal.sigpending() & set(effect.TERMINATION_SIGNALS), set())

            all_ignored = {sig: signal.SIG_IGN for sig in effect.TERMINATION_SIGNALS}
            install_end = 1 + len(effect.TERMINATION_SIGNALS)
            terminate_calls = trace[install_end:trace.index('cancel')]
            self.assertEqual(
                terminate_calls,
                [
                    ('mask', signal.SIG_BLOCK, frozenset(effect.TERMINATION_SIGNALS), None),
                    *[('signal', sig, signal.SIG_IGN) for sig in effect.TERMINATION_SIGNALS],
                    ('mask', signal.SIG_SETMASK, frozenset(previous_mask), all_ignored),
                ],
            )

            finally_calls = trace[trace.index('rollback_finished') + 1:]
            self.assertEqual(
                finally_calls,
                [
                    ('mask', signal.SIG_SETMASK, frozenset(previous_mask), all_ignored),
                    *[('signal', sig, previous_handlers[sig]) for sig in effect.TERMINATION_SIGNALS],
                ],
            )


if __name__ == '__main__':
    unittest.main()
