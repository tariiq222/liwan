# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Offline tests of both stdin scripts with a fake ORM and secret box."""
import base64
import hashlib
import json
import logging
import os
import re
import runpy
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

SCRIPTS = Path(__file__).resolve().parent / 'odoo'
BOX_PATH = SCRIPTS.parent.parent / 'odoo-addons/liwan_core/models/secret_box.py'
CHECK_ENV = 'LIWAN_RESEAL_CHECK'
REQUIRE_SEALED_ENV = 'LIWAN_SMOKE_REQUIRE_SEALED'
REFUSAL_DETAIL = 'fixture error text must not be printed'
SAFE_SETTINGS = {
    'log_statement': 'none',
    'log_min_error_statement': 'panic',
    'log_min_duration_statement': '-1',
    'log_statement_sample_rate': '0',
    'log_transaction_sample_rate': '0',
}


class UserError(Exception):
    pass


class PostgresError(Exception):
    pass


# Load the real parser without importing Odoo or requiring cryptography in static CI.
with patch.dict(sys.modules, {
    'cryptography.fernet': SimpleNamespace(Fernet=Mock(), InvalidToken=ValueError),
    'cryptography.hazmat.primitives': SimpleNamespace(hashes=Mock()),
    'cryptography.hazmat.primitives.kdf.hkdf': SimpleNamespace(HKDF=Mock()),
    'odoo.exceptions': SimpleNamespace(UserError=UserError),
}):
    stored_key_id = runpy.run_path(str(BOX_PATH))['stored_key_id']


class Domain(tuple):
    __slots__ = ()

    def __new__(cls, *condition):
        return super().__new__(cls, condition)

    OR = staticmethod(tuple)


class Model:
    _abstract = False

    def __init__(self, fields, *records):
        self._liwan_sealed_fields = fields
        self.records = records
        self.orm_visible = True
        self.counted = []

    def with_context(self, *, active_test):
        def search_fetch(domain, fields, *, order=None):
            if domain != tuple(Domain(field, '!=', False) for field in fields):
                message = 'expected ORM search for rows with any sealed field set'
                raise AssertionError(message)
            return [row for row in self.records
                    if self.orm_visible and (not active_test or row.active) and any(row[field] for field in fields)]

        def search_count(domain):
            field, operator, value = domain
            assert operator == '!=' and value is False, 'expected only the field-presence predicate'
            self.counted.append((field, active_test))
            return sum((not active_test or row.active) and row[field] is not False and row[field] is not None
                       for row in self.records)

        return SimpleNamespace(search_fetch=search_fetch, search_count=search_count)


class Row(dict):
    active = True

    def __init__(self, **fields):
        super().__init__(fields)
        self.write = Mock(side_effect=self.update_and_return)
        self.flush_recordset = Mock()

    def update_and_return(self, fields):
        self.update(fields)
        return True


class InstalledModules(list):
    def filtered(self, match):
        return [module for module in self if match(module)]


class Env(dict):
    su = True


class TestResealSecrets(unittest.TestCase):
    def setUp(self):
        self.current = 'k1'
        self.gate_reason = None
        self.ring = {'k1', 'k2'}
        self.sealed = {}
        self.box = SimpleNamespace(
            stored_key_id=stored_key_id, _keyring=self.keyring,
            encrypt=Mock(side_effect=self.encrypt), decrypt=Mock(side_effect=self.decrypt),
        )
        modules = Mock(spec=['search'])
        modules.search.side_effect = [InstalledModules([SimpleNamespace(name='liwan_platform')]), []]
        self.env = Env({'liwan.sealed.mixin': SimpleNamespace(), 'ir.module.module': modules})
        self.env.cr = Mock(connection=SimpleNamespace(autocommit=False))
        self.env.cr.execute.side_effect = self.execute
        self.log_settings = {
            'log_statement': 'none', 'log_min_error_statement': 'error',
            'log_min_duration_statement': '25ms', 'log_statement_sample_rate': '1', 'log_transaction_sample_rate': '1',
        }
        self.ignored_set = None
        self.installed_modules = modules
        self.archived = Row(ciphertext=self.encrypt(self.env, 'integrations', 'fixture-disabled'))
        self.archived.active = False
        self.provider = Row(first=self.encrypt(self.env, 'payments', 'fixture-first'), spare=False,
                            second=self.encrypt(self.env, 'payments', 'fixture-second'),
                            code='paymob', state='disabled')
        self.env.update({
            'liwan.integration.secret': Model({'ciphertext': 'integrations'}, self.archived),
            'payment.provider': Model({'first': 'payments', 'spare': 'payments', 'second': 'payments'}, self.provider),
        })
        self.archived.env = self.provider.env = self.env
        self.current = 'k2'
        self.odoo_modules = {
            'odoo': SimpleNamespace(),
            'odoo.exceptions': SimpleNamespace(UserError=UserError),
            'odoo.fields': SimpleNamespace(Domain=Domain),
            'odoo.addons': SimpleNamespace(),
            'odoo.addons.liwan_core': SimpleNamespace(),
            'odoo.addons.liwan_core.models': SimpleNamespace(secret_box=self.box),
            'odoo.addons.liwan_shared_dbselect': SimpleNamespace(schema_problem=self.schema_problem),
            'psycopg2': SimpleNamespace(Error=PostgresError),
        }

    def schema_problem(self, cr):
        self.assertIs(cr, self.env.cr)
        return self.gate_reason

    def execute(self, query, *, log_exceptions=True):
        self.assertFalse(log_exceptions)
        autocommit = self.env.cr.connection.autocommit
        if query == 'SET log_transaction_sample_rate = 0':
            self.assertTrue(autocommit)
            if self.ignored_set != 'log_transaction_sample_rate':
                self.log_settings['log_transaction_sample_rate'] = '0'
        elif query == "SELECT current_setting('log_transaction_sample_rate')::numeric = 0":
            self.assertTrue(autocommit)
            self.env.cr.fetchone.return_value = (self.log_settings['log_transaction_sample_rate'] == '0',)
        elif query.strip().startswith('SET LOCAL'):
            self.assertFalse(autocommit)
            self.assertEqual(self.log_settings['log_transaction_sample_rate'], '0')
            for name, value in re.findall(r"SET LOCAL (\w+) = '?([\w-]+)'?;", query):
                if name != self.ignored_set:
                    self.log_settings[name] = value
        else:
            self.assertFalse(autocommit)
            for name in SAFE_SETTINGS:
                self.assertIn(f"current_setting('{name}')", query)
            safe = (self.log_settings['log_statement'] not in ('mod', 'all')
                    and all(self.log_settings[name] == value for name, value in SAFE_SETTINGS.items() if name != 'log_statement'))
            self.env.cr.fetchone.return_value = (safe,)

    def keyring(self, env):
        if self.current not in self.ring:
            raise UserError(REFUSAL_DETAIL)
        return self.current, self.ring

    def encrypt(self, env, purpose, plain):
        digest = hashlib.sha256(f'{self.current}:{purpose}:{plain}'.encode()).digest()
        body = base64.urlsafe_b64encode(b'\x80' + bytes(24) + digest + digest[:16]).decode()
        token = f'{self.current}.{body}'
        self.sealed[env.cr, purpose, token] = plain
        return token

    def decrypt(self, env, purpose, token):
        if token.partition('.')[0] in self.ring and (env.cr, purpose, token) in self.sealed:
            return self.sealed[env.cr, purpose, token]
        raise UserError(REFUSAL_DETAIL)

    def run_script(self, name, *, check=None, require_sealed=None):
        script = SCRIPTS / f'{name}.py'
        stdout, stderr = StringIO(), StringIO()
        mode = {key: value for key, value in ((CHECK_ENV, check), (REQUIRE_SEALED_ENV, require_sealed))
                if value is not None}
        restore_log_level = logging.root.manager.disable
        before_settings = self.log_settings.copy()
        before = [(row, dict(row)) for row in (self.archived, self.provider)]
        commits = self.env.cr.commit.call_count
        with (patch.dict(sys.modules, self.odoo_modules), patch.dict(os.environ, mode, clear=True),
              redirect_stdout(stdout), redirect_stderr(stderr), self.assertRaises(SystemExit) as exit_info):
            try:
                exec(compile(script.read_text(encoding='utf-8'), str(script), 'exec'),
                     {'__name__': '__main__', 'env': self.env})
            finally:
                logging.disable(restore_log_level)
                self.log_settings = before_settings
                # A piped Odoo shell rolls back uncommitted writes when it closes.
                if self.env.cr.commit.call_count == commits:
                    for row, fields in before:
                        row.clear()
                        row.update(fields)
        output = stdout.getvalue() + stderr.getvalue()
        for value in ('fixture-', 'fixture error', *self.sealed_values()):
            self.assertNotIn(value, output)
        return exit_info.exception.code, stdout.getvalue(), stderr.getvalue()

    def sealed_values(self):
        return {token for _, _, token in self.sealed}

    def reseal(self, *, check=None):
        status, stdout, stderr = self.run_script('reseal_secrets', check=check)
        return status, json.loads(stdout), stderr

    def test_reseal_includes_archived_and_writes_each_row_once(self):
        self.assertEqual(self.reseal()[:2], (0, {'by_key_id': {'k1': 3}, 'opened': 3, 'failed': 0}))
        self.env.cr.commit.assert_called_once_with()
        self.archived.flush_recordset.assert_called_once_with(('ciphertext',))
        self.archived.write.assert_called_once_with({'ciphertext': self.archived['ciphertext']})
        self.provider.write.assert_called_once_with({'first': self.provider['first'], 'second': self.provider['second']})
        self.assertIs(self.provider['spare'], False)
        self.assertTrue(all(value.startswith('k2.') for value in
                            (self.archived['ciphertext'], self.provider['first'], self.provider['second'])))

        self.ring.remove('k1')
        self.assertEqual(self.decrypt(self.env, 'integrations', self.archived['ciphertext']), 'fixture-disabled')
        self.assertEqual(self.decrypt(self.env, 'payments', self.provider['first']), 'fixture-first')
        self.assertEqual(self.decrypt(self.env, 'payments', self.provider['second']), 'fixture-second')
        self.box.encrypt.reset_mock()
        self.env.cr.commit.reset_mock()
        self.assertEqual(self.reseal(check='1')[:2], (0, {'by_key_id': {'k2': 3}, 'opened': 3, 'failed': 0}))
        self.env.cr.commit.assert_not_called()
        self.assertEqual(self.reseal()[:2], (0, {'by_key_id': {'k2': 3}, 'opened': 3, 'failed': 0}))
        self.box.encrypt.assert_not_called()
        self.archived.write.assert_called_once()
        self.provider.write.assert_called_once()

    def test_check_opens_old_values_but_fails_without_writing_sealed_values(self):
        code, census, _ = self.reseal(check='1')
        self.assertEqual((code, census), (1, {'by_key_id': {'k1': 3}, 'opened': 3, 'failed': 0}))
        self.archived.write.assert_not_called()
        self.provider.write.assert_not_called()
        self.env.cr.commit.assert_not_called()

    def test_current_label_does_not_bypass_authentication(self):
        self.provider['first'] = self.provider['first'].replace('k1.', 'k2.', 1)
        for check in ('0', '1'):
            with self.subTest(check=check):
                code, census, _ = self.reseal(check=check)
                self.assertEqual((code, census), (1, {'by_key_id': {'k1': 2, 'k2': 1}, 'opened': 2, 'failed': 1}))
        self.provider.write.assert_not_called()
        self.env.cr.commit.assert_not_called()

    def test_missing_key_fails_and_counts_unopenable_values(self):
        self.ring.remove('k1')
        self.assertEqual(self.reseal()[:2], (1, {'by_key_id': {'k1': 3}, 'opened': 0, 'failed': 3}))
        self.archived.write.assert_not_called()
        self.provider.write.assert_not_called()
        self.env.cr.commit.assert_not_called()

    def test_write_failure_never_commits_or_logs_values(self):
        def fail(fields):
            logging.getLogger('odoo.sql_db').error('fixture-data: %s', fields)
            raise RuntimeError(f'fixture-data: {fields}')

        self.provider.write.side_effect = fail
        original = dict(self.archived)
        code, census, stderr = self.reseal()
        self.assertEqual((code, census), (1, {'by_key_id': {'k1': 3}, 'opened': 3, 'failed': 0}))
        self.assertIn('could not finish', stderr)
        self.archived.write.assert_called_once()
        self.assertEqual(self.archived, original)
        self.env.cr.commit.assert_not_called()

    def test_refuses_invalid_mode_or_non_superuser(self):
        self.assertEqual(self.reseal(check='yes')[0], 1)
        self.env.su = False
        self.assertEqual(self.reseal()[0], 1)
        self.box.decrypt.assert_not_called()
        self.env.cr.commit.assert_not_called()

    def test_upgrade_smoke_allows_old_id_present_in_ring(self):
        code, stdout, stderr = self.run_script('upgrade_smoke')
        self.assertEqual((code, stdout, stderr), (0, 'UPGRADE_SMOKE_SEALED inspected=3\nUPGRADE_SMOKE_OK installed=1\n', ''))
        self.box.decrypt.assert_not_called()
        self.env.cr.commit.assert_not_called()

    def test_upgrade_smoke_names_missing_id_even_if_only_archived_row_uses_it(self):
        self.provider['first'] = self.encrypt(self.env, 'payments', 'fixture-first')
        self.provider['second'] = self.encrypt(self.env, 'payments', 'fixture-second')
        self.ring.remove('k1')
        code, stdout, _ = self.run_script('upgrade_smoke')
        self.assertEqual(code, 1)
        self.assertIn('UPGRADE_SMOKE_FAIL stored values name key ids absent from the ring: k1\n', stdout)
        self.assertNotIn('UPGRADE_SMOKE_OK', stdout)
        self.archived.write.assert_not_called()
        self.env.cr.commit.assert_not_called()

    def test_malformed_plaintext_matching_both_regexes_does_not_leak_prefix(self):
        self.archived['ciphertext'] = 'fixture-prefix.plaintext'
        code, stdout, _ = self.run_script('upgrade_smoke')
        self.assertEqual(code, 1)
        self.assertIn('UPGRADE_SMOKE_SEALED inspected=3', stdout)
        self.assertIn('1 stored sealed values lack a valid key envelope', stdout)
        code, census, stderr = self.reseal(check='1')
        self.assertEqual((code, census), (1, {'by_key_id': {'k1': 2}, 'opened': 2, 'failed': 1}))
        self.assertIn('1 malformed key envelopes', stderr)
        self.box.decrypt.assert_any_call(self.env, 'payments', self.provider['first'])
        self.assertEqual(self.box.decrypt.call_count, 2)

    def empty_sealed_values(self):
        self.env['liwan.integration.secret'].records = ()
        self.provider['first'] = self.provider['second'] = False

    def test_upgrade_smoke_accepts_pending_connection_without_a_stored_secret(self):
        self.empty_sealed_values()
        self.env['liwan.integration.connection'] = Model({}, Row(state='pending'))
        code, stdout, _ = self.run_script('upgrade_smoke')
        self.assertEqual(code, 0)
        self.assertIn('UPGRADE_SMOKE_SEALED inspected=0', stdout)

    def test_upgrade_smoke_refuses_zero_when_orm_misses_disabled_paymob_ciphertext(self):
        self.env['liwan.integration.secret'].records = ()
        self.provider['second'] = False
        self.assertEqual(self.provider['state'], 'disabled')
        self.env['payment.provider'].orm_visible = False
        code, stdout, _ = self.run_script('upgrade_smoke')
        self.assertEqual(code, 1)
        self.assertIn('UPGRADE_SMOKE_SEALED inspected=0', stdout)
        self.assertIn('sealed census mismatch for payment.provider.first: stored=1 inspected=0', stdout)

    def test_upgrade_smoke_rejects_a_partial_miss_even_in_strict_mode(self):
        self.provider['first'] = self.provider['first'].replace('k1.', 'absent.', 1)
        self.provider['second'] = False
        self.env['payment.provider'].orm_visible = False
        for strict in ('0', '1'):
            with self.subTest(strict=strict):
                self.installed_modules.search.side_effect = [InstalledModules([SimpleNamespace(name='liwan_platform')]), []]
                code, stdout, _ = self.run_script('upgrade_smoke', require_sealed=strict)
                self.assertEqual(code, 1)
                self.assertIn('UPGRADE_SMOKE_SEALED inspected=1', stdout)
                self.assertIn('sealed census mismatch for payment.provider.first: stored=1 inspected=0', stdout)
                self.assertNotIn('UPGRADE_SMOKE_OK', stdout)

    def test_upgrade_smoke_accepts_a_tenant_whose_only_ciphertext_was_inspected(self):
        self.env['liwan.integration.secret'].records = ()
        self.provider['second'] = False
        code, stdout, _ = self.run_script('upgrade_smoke')
        self.assertEqual(code, 0)
        self.assertIn('UPGRADE_SMOKE_SEALED inspected=1', stdout)
        self.assertEqual(self.env['liwan.integration.secret'].counted, [('ciphertext', False)])
        self.assertCountEqual(self.env['payment.provider'].counted, [('first', False), ('second', False), ('spare', False)])

    def test_upgrade_smoke_refuses_empty_census_when_required(self):
        self.empty_sealed_values()
        code, stdout, _ = self.run_script('upgrade_smoke', require_sealed='1')
        self.assertEqual(code, 1)
        self.assertIn('UPGRADE_SMOKE_SEALED inspected=0', stdout)
        self.assertIn('no stored sealed values were inspected (LIWAN_SMOKE_REQUIRE_SEALED=1)', stdout)

    def test_both_scripts_refuse_when_postgresql_log_protection_is_denied(self):
        for script in ('reseal_secrets', 'upgrade_smoke'):
            with self.subTest(script=script):
                self.env.cr.execute.side_effect = PostgresError(REFUSAL_DETAIL)
                code, stdout, stderr = self.run_script(script)
                self.assertEqual(code, 1)
                self.assertIn('GRANT SET ON PARAMETER log_min_error_statement, log_min_duration_statement, '
                              'log_statement_sample_rate, log_transaction_sample_rate TO <role>', stdout + stderr)
                self.assertFalse(self.env.cr.connection.autocommit)
                self.box.decrypt.assert_not_called()
                self.installed_modules.search.assert_not_called()
                self.env.cr.commit.assert_not_called()

    def test_both_scripts_refuse_if_any_effective_logging_setting_is_unsafe(self):
        for script in ('reseal_secrets', 'upgrade_smoke'):
            for setting, unsafe_value in (
                ('log_statement', 'mod'), ('log_statement', 'all'), ('log_min_error_statement', 'error'),
                ('log_min_duration_statement', '0'), ('log_min_duration_statement', '25ms'),
                ('log_statement_sample_rate', '1'), ('log_transaction_sample_rate', '1'),
            ):
                with self.subTest(script=script, setting=setting, unsafe_value=unsafe_value):
                    self.log_settings = {**SAFE_SETTINGS, setting: unsafe_value}
                    self.ignored_set = setting
                    code, stdout, stderr = self.run_script(script)
                    self.assertEqual(code, 1)
                    self.assertIn('Unsupported PostgreSQL statement logging', stdout + stderr)
                    self.box.decrypt.assert_not_called()
                    self.installed_modules.search.assert_not_called()
                    self.env.cr.commit.assert_not_called()

    def test_upgrade_smoke_still_refuses_unsettled_modules(self):
        self.installed_modules.search.side_effect = [InstalledModules([SimpleNamespace(name='liwan_platform')]),
                                                     [SimpleNamespace(name='liwan_inbox', state='to upgrade')]]
        code, stdout, _ = self.run_script('upgrade_smoke')
        self.assertEqual(code, 1)
        self.assertIn('UPGRADE_SMOKE_FAIL liwan_inbox state=to upgrade\n', stdout)

    def test_upgrade_smoke_refuses_a_database_the_cron_schema_gate_would_skip(self):
        self.gate_reason = 'module_version_differs'
        code, stdout, _ = self.run_script('upgrade_smoke')
        self.assertEqual(code, 1)
        self.assertIn('UPGRADE_SMOKE_FAIL cron schema gate refuses this database: module_version_differs\n', stdout)
        self.assertIn('UPGRADE_SMOKE_FAILED\n', stdout)
        self.assertNotIn('UPGRADE_SMOKE_OK', stdout)
