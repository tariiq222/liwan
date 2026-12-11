# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Tests for tools/odoo_override_signatures.py: the tool on small fixture trees, then the recorded signatures against the pinned Odoo."""
import ast
import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import odoo_override_signatures as tool
from odoo_override_signatures import (
    checkout_problem,
    compare,
    incompatibilities,
    main,
    scan,
)

HEADER = '# Part of Odoo. See LICENSE file for full copyright and licensing details.\n'
PIN = 'a' * 40
REQUIRED_VARIABLE = 'LIWAN_REQUIRE_ODOO_SIGNATURES'

BASE_MODEL = '''
class BaseModel:
    def _search(self, domain, offset=0, limit=None, order=None):
        return []
'''
STOCK_USERS = '''
from odoo import api, models


class ResUsers(models.Model):
    _name = 'res.users'
    _inherit = ['mail.thread']

    @api.model
    def _check_credentials(self, credential, env):
        """Check the credential."""
        # a comment
        return credential

    def _mail_helper(self):
        return 1
'''
STOCK_MAIL = '''
from odoo import models


class MailThread(models.AbstractModel):
    _name = 'mail.thread'

    def _message_log(self, body, subtype=None):
        return body
'''
STOCK_EXTRA = '''
from odoo import models


class ResUsersExtra(models.Model):
    _inherit = 'res.users'

    def _check_credentials(self, credential, env):
        return super()._check_credentials(credential, env)
'''
LIWAN_USERS = '''
from odoo import api, models


class Users(models.Model):
    _inherit = 'res.users'

    @api.model
    def _check_credentials(self, credential, env):
        return super()._check_credentials(credential, env)

    def _search(self, domain, offset=0, limit=None, order=None):
        return super()._search(domain, offset, limit, order)

    def _message_log(self, body, subtype=None):
        return super()._message_log(body, subtype)

    def check_access(self, operation):
        return True

    def _liwan_helper(self):
        return 1


class OwnModel(models.Model):
    _name = 'liwan.own'
    _inherit = 'res.users'

    def _check_credentials(self, credential, env):
        return credential


class Named(models.Model):
    _name = 'res.users'
    _inherit = ['res.users', 'liwan.mixin']

    def _mail_helper(self):
        return 2
'''


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def manifest(depends: list[str]) -> str:
    return HEADER + repr({'name': 'x', 'depends': depends})


class Trees(unittest.TestCase):
    """A repository root with one addon and an Odoo checkout with stock modules base, mail and extra."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / 'repo'
        self.odoo = Path(self._tmp.name) / 'odoo'
        write(self.root / 'deploy/odoo/ODOO_COMMIT', PIN + '\n')
        write(self.odoo / 'odoo/orm/models.py', BASE_MODEL)
        write(self.odoo / 'odoo/addons/base/__manifest__.py', manifest([]))
        write(self.odoo / 'odoo/addons/base/models/res_users.py', STOCK_USERS)
        write(self.odoo / 'addons/mail/__manifest__.py', manifest(['base']))
        write(self.odoo / 'addons/mail/models/mail_thread.py', STOCK_MAIL)
        write(self.odoo / 'addons/extra/__manifest__.py', manifest(['base', 'mail']))
        write(self.odoo / 'addons/extra/models/res_users.py', STOCK_EXTRA)
        write(self.root / 'odoo-addons/liwan_x/__manifest__.py', manifest(['base', 'mail']))
        self.liwan_file = self.root / 'odoo-addons/liwan_x/models/res_users.py'
        write(self.liwan_file, LIWAN_USERS)

    def stock_users(self, text: str) -> None:
        write(self.odoo / 'odoo/addons/base/models/res_users.py', text)

    def entry(self, found, method: str) -> dict:
        return next(e for e in found.record['overrides'] if e['method'] == method)


class TestDetection(Trees):
    def test_override_is_recorded_with_its_stock_definition(self):
        found = scan(self.root, self.odoo)
        entry = self.entry(found, '_check_credentials')
        self.assertEqual(
            {k: entry[k] for k in ('addon', 'file', 'line', 'class', 'model', 'method')},
            {'addon': 'liwan_x', 'file': 'odoo-addons/liwan_x/models/res_users.py', 'line': 9, 'class': 'Users', 'model': 'res.users', 'method': '_check_credentials'},
        )
        self.assertEqual(entry['stock'], [{
            'module': 'base', 'file': 'odoo/addons/base/models/res_users.py', 'line': 10, 'class': 'ResUsers',
            'decorators': ['api.model'], 'params': 'self, credential, env', 'body_sha256': entry['stock'][0]['body_sha256'],
        }])
        self.assertEqual(found.record['odoo_commit'], PIN)

    def test_public_helper_and_unknown_private_method_are_not_recorded(self):
        found = scan(self.root, self.odoo)
        self.assertNotIn('check_access', [e['method'] for e in found.record['overrides']])
        self.assertNotIn('_liwan_helper', [e['method'] for e in found.record['overrides']])
        self.assertTrue(any('Users._liwan_helper' in line for line in found.unresolved))

    def test_a_model_with_its_own_name_is_not_an_override(self):
        found = scan(self.root, self.odoo)
        self.assertNotIn('OwnModel', [e['class'] for e in found.record['overrides']])

    def test_name_that_is_also_inherited_is_an_override(self):
        found = scan(self.root, self.odoo)
        entry = self.entry(found, '_mail_helper')
        self.assertEqual((entry['class'], entry['model']), ('Named', 'res.users'))

    def test_inherited_mixin_and_base_model_definitions_are_followed(self):
        found = scan(self.root, self.odoo)
        self.assertEqual([d['class'] for d in self.entry(found, '_message_log')['stock']], ['MailThread'])
        search = self.entry(found, '_search')['stock']
        self.assertEqual([(d['module'], d['file']) for d in search], [('odoo.orm', 'odoo/orm/models.py')])

    def test_only_stock_modules_in_the_dependency_closure_are_recorded(self):
        self.assertEqual([d['module'] for d in self.entry(scan(self.root, self.odoo), '_check_credentials')['stock']], ['base'])
        write(self.root / 'odoo-addons/liwan_x/__manifest__.py', manifest(['base', 'mail', 'extra']))
        stock = self.entry(scan(self.root, self.odoo), '_check_credentials')['stock']
        self.assertEqual([d['module'] for d in stock], ['extra', 'base'])

    def test_output_is_deterministic_and_has_no_absolute_paths(self):
        first, second = tool.render(scan(self.root, self.odoo).record), tool.render(scan(self.root, self.odoo).record)
        self.assertEqual(first, second)
        self.assertNotIn(self._tmp.name, first)
        self.assertNotIn('/Users/', first)
        entries = json.loads(first)['overrides']
        self.assertEqual(entries, sorted(entries, key=lambda e: (e['file'], e['line'], e['method'])))


class TestCompare(Trees):
    def recorded(self) -> dict:
        return json.loads(tool.render(scan(self.root, self.odoo).record))

    def test_unchanged_trees_match(self):
        self.assertEqual(compare(self.recorded(), scan(self.root, self.odoo).record), [])

    def test_changed_stock_signature_names_both_sides(self):
        recorded = self.recorded()
        self.stock_users(STOCK_USERS.replace('credential, env', 'credential, env, extra=None'))
        problems = compare(recorded, scan(self.root, self.odoo).record)
        credentials = [p for p in problems if 'Users._check_credentials' in p]
        self.assertEqual(len(credentials), 1, problems)
        self.assertIn('odoo-addons/liwan_x/models/res_users.py:9 Users._check_credentials', credentials[0])
        self.assertIn('stock odoo/addons/base/models/res_users.py:10 is now odoo/addons/base/models/res_users.py:10', credentials[0])
        self.assertIn('parameters (self, credential, env) -> (self, credential, env, extra?)', credentials[0])

    def test_changed_stock_body_is_detected_and_moved_lines_are_named(self):
        recorded = self.recorded()
        self.stock_users(STOCK_USERS.replace('return credential', 'return None').replace('from odoo import', '\nfrom odoo import'))
        problems = compare(recorded, scan(self.root, self.odoo).record)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn('odoo/addons/base/models/res_users.py:10 is now odoo/addons/base/models/res_users.py:11', problems[0])
        self.assertIn('body hash', problems[0])

    def test_changed_decorator_is_detected(self):
        recorded = self.recorded()
        self.stock_users(STOCK_USERS.replace('    @api.model\n', ''))
        self.assertIn('decorators', ' '.join(compare(recorded, scan(self.root, self.odoo).record)))

    def test_comment_whitespace_and_docstring_changes_are_ignored(self):
        recorded = self.recorded()
        self.stock_users(STOCK_USERS.replace('# a comment', '# another comment, longer').replace('"""Check the credential."""', '"""Rewritten."""')
                         .replace('return credential', 'return   credential  # trailing'))
        self.assertEqual(compare(recorded, scan(self.root, self.odoo).record), [])

    def test_override_missing_from_the_record_is_reported(self):
        recorded = self.recorded()
        write(self.liwan_file, LIWAN_USERS + '\n\nclass More(models.Model):\n    _inherit = "mail.thread"\n\n    def _message_post(self, body):\n        return body\n')
        write(self.odoo / 'addons/mail/models/mail_thread.py', STOCK_MAIL + '\n    def _message_post(self, body):\n        return body\n')
        problems = compare(recorded, scan(self.root, self.odoo).record)
        self.assertEqual(len(problems), 1, problems)
        self.assertRegex(problems[0], r'odoo-addons/liwan_x/models/res_users\.py:\d+ More\._message_post overrides mail\.thread: not in the record')

    def test_stale_record_entry_is_reported(self):
        recorded = self.recorded()
        write(self.liwan_file, LIWAN_USERS.replace('_check_credentials', '_renamed_credentials', 1))
        problems = compare(recorded, scan(self.root, self.odoo).record)
        self.assertEqual([p for p in problems if 'stale' in p], [
            'odoo-addons/liwan_x/models/res_users.py:9 Users._check_credentials: stale record entry, no such override in the tree',
        ])

    def test_line_move_of_an_override_needs_no_refresh(self):
        recorded = self.recorded()
        write(self.liwan_file, LIWAN_USERS.replace('class Users', '\n\nclass Users'))
        self.assertEqual(compare(recorded, scan(self.root, self.odoo).record), [])

    def test_record_for_another_commit_is_reported(self):
        recorded = self.recorded()
        write(self.root / 'deploy/odoo/ODOO_COMMIT', 'b' * 40 + '\n')
        problems = compare(recorded, scan(self.root, self.odoo).record)
        self.assertEqual(len(problems), 1)
        self.assertIn(PIN, problems[0])

    def test_new_stock_definition_is_reported(self):
        recorded = self.recorded()
        write(self.root / 'odoo-addons/liwan_x/__manifest__.py', manifest(['base', 'mail', 'extra']))
        problems = compare(recorded, scan(self.root, self.odoo).record)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn('addons/extra/models/res_users.py:8 (ResUsersExtra) is a definition the record lacks', problems[0])

    def test_vanished_stock_definition_is_reported(self):
        write(self.root / 'odoo-addons/liwan_x/__manifest__.py', manifest(['base', 'mail', 'extra']))
        recorded = self.recorded()
        write(self.odoo / 'addons/extra/models/res_users.py', STOCK_EXTRA.replace('_check_credentials', '_other'))
        problems = compare(recorded, scan(self.root, self.odoo).record)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn('recorded stock addons/extra/models/res_users.py:8 (ResUsersExtra) no longer defines it', problems[0])


class TestIncompatibilities(unittest.TestCase):
    def check(self, own: str, stock: str) -> list[str]:
        return incompatibilities(ast.parse(f'def f({own}): pass').body[0].args, ast.parse(f'def f({stock}): pass').body[0].args)

    def test_compatible_signatures(self):
        self.assertEqual(self.check('self, a, b=1', 'self, a, b=1'), [])
        self.assertEqual(self.check('self, *args, **kwargs', 'self, a, b=1, *, c=2'), [])
        self.assertEqual(self.check('self, a, b=1, extra=None', 'self, a, b=1'), [])

    def test_stock_kwargs_missing(self):
        self.assertEqual(self.check('self, a', 'self, a, **kwargs'), ['no **kwargs'])

    def test_missing_renamed_defaultless_and_extra_required_parameters(self):
        self.assertIn('missing parameter b', self.check('self, a', 'self, a, b=1'))
        self.assertIn('parameter b has no default', self.check('self, a, b', 'self, a, b=1'))
        self.assertIn('required parameter c is not in stock', self.check('self, a, c', 'self, a'))
        self.assertIn('parameter b moved from position 1 to 2', self.check('self, a, b', 'self, b, a'))


class TestCheckout(Trees):
    def git_repo(self, commit_message: str) -> str:
        env = {**os.environ, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}
        subprocess.run(['git', 'init', '-q', str(self.odoo)], check=True)
        subprocess.run(['git', '-C', str(self.odoo), 'commit', '-q', '--allow-empty', '-m', commit_message], check=True, env=env)
        return subprocess.run(['git', '-C', str(self.odoo), 'rev-parse', 'HEAD'], check=True, capture_output=True, text=True).stdout.strip()

    @unittest.skipIf(tool.sys.version_info < tool.MIN_PYTHON, 'needs the Python that can read Odoo 19')
    def test_missing_checkout_and_other_commit_are_reported_not_accepted(self):
        self.assertIn('is not an Odoo source checkout', checkout_problem(self.root / 'absent', self.root))
        self.assertIn('cannot read the Odoo commit', checkout_problem(self.odoo, self.root))
        head = self.git_repo('one')
        self.assertIn(f'is at {head}, not at the pinned commit {PIN}', checkout_problem(self.odoo, self.root))
        write(self.root / 'deploy/odoo/ODOO_COMMIT', head + '\n')
        self.assertIsNone(checkout_problem(self.odoo, self.root))

    @unittest.skipIf(tool.sys.version_info < tool.MIN_PYTHON, 'needs the Python that can read Odoo 19')
    def test_write_then_check_then_drift(self):
        write(self.root / 'deploy/odoo/ODOO_COMMIT', self.git_repo('one') + '\n')
        record = self.root / 'record.json'
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(main(['--odoo-root', str(self.odoo), '--write'], self.root, record), 0)
            self.assertEqual(main(['--odoo-root', str(self.odoo)], self.root, record), 0)
            self.stock_users(STOCK_USERS.replace('credential, env', 'credential'))
            self.assertEqual(main(['--odoo-root', str(self.odoo)], self.root, record), 1)
        self.assertIn('wrote record.json', out.getvalue())
        self.assertIn('refresh the record: python3 -B tools/odoo_override_signatures.py --write', err.getvalue())

    @unittest.skipIf(tool.sys.version_info < tool.MIN_PYTHON, 'needs the Python that can read Odoo 19')
    def test_write_refuses_a_checkout_that_is_not_at_the_pin(self):
        self.git_repo('one')
        record = self.root / 'record.json'
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(['--odoo-root', str(self.odoo), '--write'], self.root, record), 2)
        self.assertFalse(record.exists())
        self.assertIn('not at the pinned commit', err.getvalue())

    def test_odoo_root_comes_from_the_environment(self):
        with mock.patch.dict(os.environ, {tool.ODOO_ROOT_VARIABLE: '/elsewhere/odoo'}):
            self.assertEqual(tool.default_odoo_root(), Path('/elsewhere/odoo'))


class TestPinnedOdoo(unittest.TestCase):
    """The recorded signatures against the Odoo checkout at the pinned commit; skipped where there is none (CI's odoo stage has it)."""

    @classmethod
    def setUpClass(cls):
        odoo_root = tool.default_odoo_root()
        reason = checkout_problem(odoo_root)
        if reason:
            if os.environ.get(REQUIRED_VARIABLE) == '1':
                raise AssertionError(f'{REQUIRED_VARIABLE}=1 and {reason}')
            raise unittest.SkipTest(f'{reason}; the signatures are checked where ${tool.ODOO_ROOT_VARIABLE} is at the pin')
        cls.found = scan(tool.ROOT, odoo_root)

    def test_recorded_stock_signatures_match_the_pinned_odoo(self):
        recorded = json.loads(tool.RECORD_FILE.read_text(encoding='utf-8'))
        problems = compare(recorded, self.found.record)
        self.assertEqual(problems, [], '\n'.join(problems) + f'\nreview the change, then refresh the record: {tool.REFRESH_COMMAND}')


if __name__ == '__main__':
    unittest.main()
