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


class Base(models.AbstractModel):
    _inherit = 'base'

    def _mail_track(self, tracked_fields, initial):
        return {}
'''
STOCK_PARTNER = '''
from odoo import models


class Partner(models.Model):
    _name = 'res.partner'
    _inherit = ['mail.thread']

    def name_get(self):
        return []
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

    def _mail_track(self, tracked_fields, initial):
        return super()._mail_track(tracked_fields, initial)

    def check_access(self, operation):
        return True

    def _liwan_helper(self):
        return 1


class Partner(models.Model):
    _inherit = 'res.partner'

    def _message_log(self, body, subtype=None):
        return super()._message_log(body, subtype)


class Elsewhere(models.Model):
    _inherit = 'oca.thing'

    def _thing_helper(self):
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


def manifest(depends: list[str], **keys) -> str:
    return HEADER + repr({'name': 'x', 'depends': depends, **keys})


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
        write(self.odoo / 'addons/mail/models/res_partner.py', STOCK_PARTNER)
        write(self.odoo / 'addons/extra/__manifest__.py', manifest(['base', 'mail']))
        write(self.odoo / 'addons/extra/models/res_users.py', STOCK_EXTRA)
        write(self.root / 'odoo-addons/liwan_x/__manifest__.py', manifest(['base', 'mail']))
        self.set_release('liwan_x')
        self.liwan_file = self.root / 'odoo-addons/liwan_x/models/res_users.py'
        write(self.liwan_file, LIWAN_USERS)

    def stock_users(self, text: str) -> None:
        write(self.odoo / 'odoo/addons/base/models/res_users.py', text)

    def entry(self, found, method: str, model: str = 'res.users') -> dict:
        return next(e for e in found.record['overrides'] if e['method'] == method and e['model'] == model)

    def stock_modules(self, method: str = '_check_credentials') -> list[str]:
        return [d['module'] for d in self.entry(scan(self.root, self.odoo), method)['stock']]

    def set_release(self, *modules: str) -> None:
        write(self.root / 'deploy/catalog/solutions/platform_v1.json', json.dumps({'schema_version': 3, 'base_modules': list(modules), 'tiers': []}))

    def set_extra(self, **keys) -> None:
        write(self.odoo / 'addons/extra/__manifest__.py', manifest(['base', 'mail'], **keys))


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

    def test_a_stock_module_the_release_does_not_install_is_not_recorded(self):
        self.assertEqual(self.stock_modules(), ['base'])

    def test_a_module_in_the_dependency_closure_of_a_release_module_is_recorded(self):
        write(self.root / 'odoo-addons/liwan_y/__manifest__.py', manifest(['extra']))
        self.set_release('liwan_x', 'liwan_y')
        self.assertEqual(self.stock_modules(), ['extra', 'base'])

    def test_an_addon_outside_the_release_adds_no_stock_module_and_its_overrides_are_listed_not_recorded(self):
        write(self.root / 'odoo-addons/liwan_y/__manifest__.py', manifest(['extra']))
        write(self.root / 'odoo-addons/liwan_y/models/res_users.py', LIWAN_USERS.replace('class Users', 'class OutsideUsers').split('class Partner')[0])
        found = scan(self.root, self.odoo)
        self.assertEqual([d['module'] for d in self.entry(found, '_check_credentials')['stock']], ['base'])
        self.assertNotIn('liwan_y', [e['addon'] for e in found.record['overrides']])
        self.assertTrue(any(line.startswith('odoo-addons/liwan_y/models/res_users.py:') and 'OutsideUsers._check_credentials' in line
                            for line in found.outside_release), found.outside_release)

    def test_a_release_dependency_that_is_not_a_release_module_is_scanned(self):
        write(self.root / 'odoo-addons/vendored/__manifest__.py', manifest(['base']))
        write(self.root / 'odoo-addons/vendored/models/res_users.py', LIWAN_USERS.replace('class Users', 'class VendoredUsers').split('class Partner')[0])
        write(self.root / 'odoo-addons/liwan_x/__manifest__.py', manifest(['base', 'mail', 'vendored']))
        found = scan(self.root, self.odoo)
        self.assertIn('vendored', [e['addon'] for e in found.record['overrides']])
        self.assertEqual(found.outside_release, [])

    def test_a_release_module_without_a_manifest_is_an_error_not_a_traceback(self):
        self.set_release('liwan_x', 'liwan_missing')
        with self.assertRaisesRegex(tool.OdooSourceError, 'liwan_missing'):
            scan(self.root, self.odoo)
        with contextlib.redirect_stderr(io.StringIO()) as err, mock.patch.object(tool, 'checkout_problem', return_value=None):
            self.assertEqual(main(['--odoo-root', str(self.odoo)], self.root, self.root / 'record.json'), 2)
        self.assertIn('liwan_missing', err.getvalue())

    def test_a_missing_release_solution_is_an_error(self):
        (self.root / 'deploy/catalog/solutions/platform_v1.json').unlink()
        with self.assertRaisesRegex(tool.OdooSourceError, 'no release solution'):
            scan(self.root, self.odoo)

    def test_an_auto_install_module_is_recorded_without_any_addon_depending_on_it(self):
        self.set_extra(auto_install=True)
        self.assertEqual(self.stock_modules(), ['extra', 'base'])

    def test_a_listed_auto_install_needs_every_listed_module(self):
        self.set_extra(auto_install=['base', 'mail'])
        self.assertEqual(self.stock_modules(), ['extra', 'base'])
        self.set_extra(auto_install=['base', 'absent'])
        self.assertEqual(self.stock_modules(), ['base'])

    def test_an_auto_install_module_waits_for_all_its_depends_and_follows_a_chain(self):
        self.set_extra(auto_install=True)
        write(self.odoo / 'addons/chain/__manifest__.py', manifest(['extra', 'absent'], auto_install=True))
        write(self.odoo / 'addons/chain/models/res_users.py', STOCK_EXTRA.replace('ResUsersExtra', 'ResUsersChain'))
        self.assertEqual(self.stock_modules(), ['extra', 'base'])
        write(self.odoo / 'addons/chain/__manifest__.py', manifest(['extra'], auto_install=True))
        self.assertEqual(self.stock_modules(), ['chain', 'extra', 'base'])

    def test_countries_and_installable_limit_auto_install(self):
        self.set_extra(auto_install=True, countries=['fr'])
        self.assertEqual(self.stock_modules(), ['base'])
        self.set_extra(auto_install=True, countries=['SA', 'fr'])
        self.assertEqual(self.stock_modules(), ['extra', 'base'])
        self.set_extra(auto_install=True, installable=False)
        self.assertEqual(self.stock_modules(), ['base'])

    def test_stock_extensions_of_the_base_model_are_followed(self):
        entry = self.entry(scan(self.root, self.odoo), '_mail_track')
        self.assertEqual([(d['module'], d['class']) for d in entry['stock']], [('mail', 'Base')])

    def test_a_mixin_added_by_a_class_without_private_methods_is_followed(self):
        entry = self.entry(scan(self.root, self.odoo), '_message_log', 'res.partner')
        self.assertEqual([d['class'] for d in entry['stock']], ['MailThread'])

    def test_a_class_extending_an_unknown_model_is_reported_but_our_own_model_is_not(self):
        found = scan(self.root, self.odoo)
        self.assertEqual(len(found.foreign), 1)
        self.assertIn('Elsewhere extends oca.thing', found.foreign[0])

    def test_defaults_are_recorded_by_source(self):
        entry = self.entry(scan(self.root, self.odoo), '_search')
        self.assertEqual(entry['stock'][0]['params'], 'self, domain, offset ~ 0, limit ~ None, order ~ None')
        self.assertNotIn('=', json.dumps(entry))

    def test_parameters_render_every_kind(self):
        args = ast.parse("def f(self, a, /, b, c=1, *rest, d, e=(1, 'x'), **kw): pass").body[0].args
        self.assertEqual(tool.parameters(args), ['self', 'a', '/', 'b', "c ~ 1", '*rest', 'd', "e ~ (1, 'x')", '**kw'])

    def test_helpers_imported_from_arch_policy_are_exercised(self):
        # `_addon_files`: tests and migrations of an addon and of a stock module are not read, so a rename or a changed
        # filter there fails here in the static stage; `_class_strings` and `depends_closure` are exercised by the tests above.
        stray = LIWAN_USERS.replace('class Users', 'class Stray')
        for folder in ('tests', 'migrations/19.0.1.0'):
            write(self.root / 'odoo-addons/liwan_x' / folder / 'res_users.py', stray)
        write(self.odoo / 'odoo/addons/base/tests/res_users.py', STOCK_USERS.replace('ResUsers', 'StockTestUsers'))
        found = scan(self.root, self.odoo)
        self.assertNotIn('Stray', [e['class'] for e in found.record['overrides']])
        self.assertEqual([d['class'] for d in self.entry(found, '_check_credentials')['stock']], ['ResUsers'])
        self.assertEqual(self.entry(found, '_check_credentials')['file'], 'odoo-addons/liwan_x/models/res_users.py')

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
        self.assertIn('parameters (self, credential, env) -> (self, credential, env, extra ~ None)', credentials[0])

    def test_changed_stock_body_is_detected_and_moved_lines_are_named(self):
        recorded = self.recorded()
        self.stock_users(STOCK_USERS.replace('return credential', 'return None').replace('from odoo import', '\nfrom odoo import'))
        problems = compare(recorded, scan(self.root, self.odoo).record)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn('odoo/addons/base/models/res_users.py:10 is now odoo/addons/base/models/res_users.py:11', problems[0])
        self.assertIn('body hash', problems[0])

    def test_changed_stock_default_value_is_detected(self):
        recorded = self.recorded()
        write(self.odoo / 'odoo/orm/models.py', BASE_MODEL.replace('offset=0', 'offset=10'))
        problems = compare(recorded, scan(self.root, self.odoo).record)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn('Users._search overrides res.users: stock odoo/orm/models.py:3', problems[0])
        self.assertIn('offset ~ 0, limit ~ None', problems[0])
        self.assertIn('offset ~ 10, limit ~ None', problems[0])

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
        subprocess.run(['git', 'init', '-q', str(self.odoo)], check=True)
        return self.git_commit(commit_message)

    def git_commit(self, commit_message: str) -> str:
        env = {**os.environ, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}
        subprocess.run(['git', '-C', str(self.odoo), 'add', '-A'], check=True)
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
    def test_a_checkout_with_changed_tracked_files_is_refused_but_untracked_files_are_not(self):
        write(self.root / 'deploy/odoo/ODOO_COMMIT', self.git_repo('one') + '\n')
        write(self.odoo / 'untracked.txt', 'x')
        self.assertIsNone(checkout_problem(self.odoo, self.root))
        write(self.odoo / 'odoo/orm/models.py', BASE_MODEL + '\n# local patch\n')
        self.assertIn('has uncommitted changes to tracked files', checkout_problem(self.odoo, self.root))
        record = self.root / 'record.json'
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(['--odoo-root', str(self.odoo), '--write'], self.root, record), 2)
        self.assertFalse(record.exists())
        self.assertIn('uncommitted changes', err.getvalue())

    @unittest.skipIf(tool.sys.version_info < tool.MIN_PYTHON, 'needs the Python that can read Odoo 19')
    def test_an_untracked_python_file_under_the_module_directories_is_refused(self):
        write(self.root / 'deploy/odoo/ODOO_COMMIT', self.git_repo('one') + '\n')
        write(self.odoo / 'backups/dump.py', 'x = 1')
        write(self.odoo / 'addons/extra/models/stray.txt', 'x')
        self.assertIsNone(checkout_problem(self.odoo, self.root))
        for stray in ('addons/stray_module/__manifest__.py', 'odoo/addons/base/models/stray.py'):
            with self.subTest(stray=stray):
                write(self.odoo / stray, "{'depends': []}")
                self.assertRegex(checkout_problem(self.odoo, self.root), f'untracked Python files .* {stray}')
                (self.odoo / stray).unlink()
        record = self.root / 'record.json'
        write(self.odoo / 'addons/stray_module/__manifest__.py', "{'depends': []}")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(['--odoo-root', str(self.odoo), '--write'], self.root, record), 2)
        self.assertFalse(record.exists())

    @unittest.skipIf(tool.sys.version_info < tool.MIN_PYTHON, 'needs the Python that can read Odoo 19')
    def test_write_then_check_then_drift(self):
        write(self.root / 'deploy/odoo/ODOO_COMMIT', self.git_repo('one') + '\n')
        record = self.root / 'record.json'
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(main(['--odoo-root', str(self.odoo), '--write'], self.root, record), 0)
            self.assertEqual(main(['--odoo-root', str(self.odoo)], self.root, record), 0)
            self.stock_users(STOCK_USERS.replace('credential, env', 'credential'))
            self.assertIn('uncommitted changes', checkout_problem(self.odoo, self.root))
            write(self.root / 'deploy/odoo/ODOO_COMMIT', self.git_commit('two') + '\n')
            self.assertEqual(main(['--odoo-root', str(self.odoo)], self.root, record), 1)
        self.assertIn('parameters (self, credential, env) -> (self, credential)', err.getvalue())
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


class TestRequiredCheckout(unittest.TestCase):
    """Where CI sets the flag, a missing or wrong checkout fails the test instead of skipping it."""

    def run_setup(self, flag):
        environment = {REQUIRED_VARIABLE: flag} if flag is not None else {}
        with mock.patch.dict(os.environ, environment), mock.patch(f'{__name__}.checkout_problem', return_value='no checkout here'):
            if flag is None:
                os.environ.pop(REQUIRED_VARIABLE, None)
            TestPinnedOdoo.setUpClass()

    def test_the_flag_turns_the_skip_into_a_failure(self):
        with self.assertRaisesRegex(AssertionError, f'{REQUIRED_VARIABLE}=1 and no checkout here'):
            self.run_setup('1')

    def test_without_the_flag_the_test_skips_with_the_reason(self):
        with self.assertRaisesRegex(unittest.SkipTest, 'no checkout here'):
            self.run_setup(None)

    def test_a_flag_other_than_one_still_skips(self):
        with self.assertRaises(unittest.SkipTest):
            self.run_setup('0')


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
