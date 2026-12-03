"""Tests for deploy/release/tenant_template.py with a fake command runner; the real PostgreSQL run of the same steps is in
tools/shared_saas_lifecycle/test_odoo_effect.py (RealTemplateTests)."""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from deploy.release import tenant_template
from deploy.release.tenant_template import TemplateError, TenantTemplates

IMAGE = 'sha256:' + 'a' * 64
OTHER_IMAGE = 'sha256:' + 'b' * 64
MODULES = ['liwan_api', 'liwan_core']
COMPOSE = ['docker', 'compose', '--project-name', 'liwan', '--env-file', '/etc/liwan/shared.env', '--file', '/srv/compose.json']


class NameTests(unittest.TestCase):
    def test_a_name_is_a_postgres_identifier_made_of_the_image_and_the_modules(self):
        name = tenant_template.template_name(IMAGE, MODULES)
        self.assertRegex(name, r'^liwan_template_[0-9a-f]{16}_[0-9a-f]{16}$')
        self.assertLessEqual(len(name + tenant_template.BUILD_SUFFIX), 63)
        self.assertTrue(tenant_template.TEMPLATE_DATABASE.fullmatch(name))
        self.assertTrue(tenant_template.TEMPLATE_DATABASE.fullmatch(name + tenant_template.BUILD_SUFFIX))
        self.assertEqual(tenant_template.TEMPLATE_DATABASE.fullmatch(name).group(1), tenant_template.image_key(IMAGE))

    def test_another_image_or_another_module_set_is_another_template(self):
        name = tenant_template.template_name(IMAGE, MODULES)
        self.assertEqual(name, tenant_template.template_name(IMAGE, list(reversed(MODULES))))
        self.assertNotEqual(name, tenant_template.template_name(OTHER_IMAGE, MODULES))
        self.assertNotEqual(name, tenant_template.template_name(IMAGE, MODULES + ['liwan_hr']))

    def test_an_unknown_image_or_a_bad_module_list_names_nothing(self):
        for image in ('', 'liwan-odoo:tag', 'sha256:abc', None, IMAGE + '\nError'):
            with self.assertRaisesRegex(TemplateError, '^template_image_invalid$'):
                tenant_template.template_name(image, MODULES)
        for modules in ([], [''], ['liwan_core', 'liwan_core'], ['liwan-core'], ['liwan_core,liwan_api'], 'liwan_core', [1]):
            with self.assertRaisesRegex(TemplateError, '^template_modules_invalid$'):
                tenant_template.template_name(IMAGE, modules)

    def test_a_tenant_database_never_matches_a_template_name(self):
        for name in ('liwan_scratch_' + 'a' * 32, 'liwan_template_x', 'liwan_templates', 'postgres'):
            self.assertIsNone(tenant_template.TEMPLATE_DATABASE.fullmatch(name))


class ScriptTests(unittest.TestCase):
    def filestore(self, root, script):
        with mock.patch.object(tenant_template, 'FILESTORE_ROOT', str(root)):
            exec(script(), {})  # noqa: S102 - the module's own fixed script

    def test_the_filestore_follows_the_database_through_build_seal_copy_and_drop(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / 'tpl_build').mkdir()
            (root / 'tpl_build' / 'f').write_text('new')
            (root / 'tpl').mkdir()
            (root / 'tpl' / 'stale').write_text('old')
            self.filestore(root, lambda: tenant_template.seal_filestore_script('tpl_build', 'tpl'))
            self.assertEqual(sorted(path.name for path in root.rglob('*')), ['f', 'tpl'])
            self.filestore(root, lambda: tenant_template.copy_filestore_script('tpl', 'tenant'))
            self.assertEqual((root / 'tenant' / 'f').read_text(), 'new')
            with self.assertRaises(FileExistsError):
                self.filestore(root, lambda: tenant_template.copy_filestore_script('tpl', 'tenant'))
            self.filestore(root, lambda: tenant_template.remove_filestore_script('tpl'))
            self.filestore(root, lambda: tenant_template.remove_filestore_script('tpl'))  # absent is fine
            self.assertEqual(sorted(path.name for path in root.iterdir()), ['tenant'])

    def test_the_filestore_prune_removes_unkept_template_directories_with_or_without_a_database(self):
        kept, stale = tenant_template.template_name(IMAGE, MODULES), tenant_template.template_name(OTHER_IMAGE, MODULES)
        tenant = 'liwan_scratch_' + 'a' * 32
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            # No database is consulted: `stale` stands for a prune interrupted after its drop, `stale_build` for a dead build.
            for name in (kept, kept + '_build', stale, stale + '_build', tenant, 'liwan_template_manual'):
                (root / name / 'ab').mkdir(parents=True)
                (root / name / 'ab' / 'file').write_text('x')
            (root / (stale + '.pre')).write_text('not a directory name of a template')
            outside = root / tenant / 'ab'
            link = root / tenant_template.template_name('sha256:' + 'c' * 64, MODULES)
            link.symlink_to(outside)
            self.filestore(root, lambda: tenant_template.prune_filestores_script([tenant_template.image_key(IMAGE)]))
            self.assertEqual(sorted(path.name for path in root.iterdir()),
                             sorted([kept, kept + '_build', tenant, 'liwan_template_manual', stale + '.pre', link.name]))
            self.assertTrue((outside / 'file').exists())  # a link is never followed
            self.filestore(root, lambda: tenant_template.prune_filestores_script([]))
            self.assertFalse((root / kept).exists() or (root / (kept + '_build')).exists())
            self.assertTrue((root / tenant / 'ab' / 'file').exists())
        with tempfile.TemporaryDirectory() as raw:
            self.filestore(Path(raw) / 'absent', lambda: tenant_template.prune_filestores_script([]))  # no filestore root yet
        for keys in (['x'], ['A' * 16], [None], ["'] + __import__('os').listdir('/') + ['"]):
            with self.assertRaisesRegex(TemplateError, '^template_image_invalid$'):
                tenant_template.prune_filestores_script(keys)

    def test_a_template_without_files_gives_a_tenant_without_a_filestore(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            self.filestore(root, lambda: tenant_template.seal_filestore_script('tpl_build', 'tpl'))
            self.filestore(root, lambda: tenant_template.copy_filestore_script('tpl', 'tenant'))
            self.assertEqual(list(root.iterdir()), [])

    def test_a_filestore_script_takes_identifiers_only(self):
        for name in ('../etc', 'a/b', "x'y", ''):
            for script in (tenant_template.remove_filestore_script, lambda value: tenant_template.copy_filestore_script('tpl', value)):
                with self.assertRaises(ValueError):
                    script(name)

    def test_the_identity_script_uses_odoo_s_own_regeneration_and_ends_the_shell_when_a_value_stayed(self):
        script = tenant_template.identity_script()
        compile(script, 'identity', 'exec')
        self.assertIn('parameters.init(force=True)', script)
        self.assertIn('["database.secret", "database.uuid"]', script)
        self.assertIn('[["discuss.channel", "uuid"]]', script)
        self.assertIn('env[model].default_get([field])[field]', script)
        self.assertNotIn('cr.execute', script)  # no SQL on an Odoo table
        self.assertLess(script.index('assert all(fresh) and all(new != old'), script.index('env.cr.commit()'))
        self.assertTrue(script.rstrip().endswith('raise SystemExit(1)'))

    def run_identity(self, regenerate, channels=('template-channel',), fresh_token='own-channel'):
        """The script against a stand-in for `env`: `init(force=True)` either replaces the values or leaves them, and
        a discuss channel's default token is ``fresh_token``."""
        values = {'database.secret': 'template-secret', 'database.uuid': 'template-uuid'}
        events = []
        self.channels = [{'uuid': token} for token in channels or ()]

        class Parameters:
            def get_param(self, key):
                return values[key]

            def init(self, force):
                if force and regenerate:
                    values.update({'database.secret': 'own-secret', 'database.uuid': 'own-uuid'})

        class Channels:
            def __init__(self, records):
                self.records = records

            def with_context(self, active_test):
                return self

            def search(self, domain):
                return self.records

            def default_get(self, fields):
                return {'uuid': fresh_token}

        models = {'ir.config_parameter': Parameters(), **({'discuss.channel': Channels(self.channels)} if channels is not None else {})}
        cursor = type('Cursor', (), {'commit': lambda self: events.append('commit'), 'rollback': lambda self: events.append('rollback')})()
        env = type('Env', (), {'cr': cursor, 'flush_all': lambda self: None, '__getitem__': lambda self, name: models[name],
                               '__contains__': lambda self, name: name in models})()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            try:
                exec(tenant_template.identity_script(), {'env': env})  # noqa: S102 - the module's own fixed script
                ended = False
            except SystemExit:
                ended = True
        return output.getvalue(), events, ended

    def test_a_copy_that_got_new_values_commits_and_reports_them(self):
        output, events, ended = self.run_identity(regenerate=True)
        tenant_template.require_identity(output)
        self.assertEqual((events, ended), (['commit'], False))
        self.assertEqual(self.channels, [{'uuid': 'own-channel'}])

    def test_a_module_set_without_discuss_still_gets_its_identity(self):
        output, events, ended = self.run_identity(regenerate=True, channels=None)
        tenant_template.require_identity(output)
        self.assertEqual((events, ended), (['commit'], False))

    def test_a_record_token_that_stayed_refuses_the_copy(self):
        output, events, ended = self.run_identity(regenerate=True, fresh_token='template-channel')
        self.assertEqual((events, ended), (['rollback'], True))
        with self.assertRaisesRegex(TemplateError, '^tenant_identity_unverified$'):
            tenant_template.require_identity(output)

    def test_a_copy_that_kept_the_template_s_values_rolls_back_and_ends_the_shell(self):
        output, events, ended = self.run_identity(regenerate=False)
        self.assertEqual((events, ended), (['rollback'], True))
        with self.assertRaisesRegex(TemplateError, '^tenant_identity_unverified$'):
            tenant_template.require_identity(output)

    def test_identity_evidence_is_exactly_one_marked_line(self):
        marker = tenant_template.IDENTITY_MARKER
        for output in ('', '{"regenerated": true}', marker + '{"regenerated": false}', marker + 'true',
                       marker + '{"regenerated": true}\n' + marker + '{"regenerated": true}', marker + '{"regenerated": true, "x": 1}'):
            with self.assertRaisesRegex(TemplateError, '^tenant_identity_unverified$'):
                tenant_template.require_identity(output)
        tenant_template.require_identity('odoo log line\n' + marker + '{"regenerated": true}\n')

    def test_the_build_check_reads_module_states_through_the_orm(self):
        script = tenant_template.build_check_script(MODULES)
        compile(script, 'check', 'exec')
        self.assertIn('env["ir.module.module"]', script)
        self.assertNotIn('cr.execute', script)
        self.assertNotIn('commit', script)

    def test_the_seal_closes_the_build_before_it_renames_it(self):
        statements = tenant_template.seal_sql('tpl_build', 'tpl').split(';\n')
        self.assertEqual(statements[0], 'ALTER DATABASE "tpl_build" ALLOW_CONNECTIONS false')
        self.assertIn("pg_terminate_backend(pid, 10000) FROM pg_stat_activity WHERE datname = 'tpl_build'", statements[1])
        self.assertEqual(statements[2:4], ['REVOKE CONNECT ON DATABASE "tpl_build" FROM "odoo"',
                                           'ALTER DATABASE "tpl_build" RENAME TO "tpl"'])

    def test_sql_takes_identifiers_only(self):
        for name in ('x"; DROP DATABASE postgres; --', 'A', ''):
            for sql in (tenant_template.drop_sql, lambda value: tenant_template.clone_sql('tpl', value),
                        lambda value: tenant_template.seal_sql(value, 'tpl')):
                with self.assertRaises(ValueError):
                    sql(name)


class FakeStack:
    """Answers the commands of the template steps and records them."""

    def __init__(self, databases=(), images=None, fail=None):
        self.databases = list(databases)
        self.images = images or {'liwan-odoo:' + 'c' * 40: IMAGE}
        self.fail = fail
        self.calls = []

    def __call__(self, argv, *, stdin='', timeout=90):
        self.calls.append((argv, stdin, timeout))
        if self.fail and self.fail(argv):
            raise TemplateError('template_command_failed')
        if argv[:3] == ['docker', 'image', 'inspect']:
            if argv[-1] not in self.images:
                raise TemplateError('template_command_failed')
            return self.images[argv[-1]] + '\n'
        if 'config' in argv:
            return json.dumps({'name': 'liwan', 'services': {'odoo': {'image': 'liwan-odoo:' + 'c' * 40}}})
        if '-At' in argv:
            sql = argv[-1]
            if 'count(*)' in sql:
                return ('1' if any(f"'{name}'" in sql for name in self.databases) else '0') + '\n'
            return ''.join(name + '\n' for name in sorted(self.databases))
        if 'shell' in argv:
            return tenant_template.BUILD_MARKER + '{"installed": true}\n'
        return ''

    def sql(self):
        return [stdin for argv, stdin, _ in self.calls if 'psql' in argv and '-At' not in argv]


class StepTests(unittest.TestCase):
    def test_the_name_comes_from_the_image_the_rendered_odoo_service_runs(self):
        stack = FakeStack()
        self.assertEqual(TenantTemplates(COMPOSE, stack).name(MODULES), tenant_template.template_name(IMAGE, MODULES))
        self.assertEqual([argv for argv, _, _ in stack.calls],
                         [COMPOSE + ['config', '--format', 'json'],
                          ['docker', 'image', 'inspect', '--format', '{{.Id}}', 'liwan-odoo:' + 'c' * 40]])

    def test_a_render_without_an_odoo_image_names_nothing(self):
        for config in ('{}', '{"services": {"odoo": {}}}', '[]', '{"services": {"odoo": {"image": ""}}}'):
            with self.assertRaisesRegex(TemplateError, '^template_image_invalid$'):
                TenantTemplates(COMPOSE, lambda argv, **_: config).odoo_image()

    def test_an_existing_template_is_one_that_no_longer_accepts_connections(self):
        name = tenant_template.template_name(IMAGE, MODULES)
        stack = FakeStack(databases=[name])
        self.assertTrue(TenantTemplates(COMPOSE, stack).exists(name))
        self.assertIn(f"datname = '{name}' AND NOT datallowconn", stack.calls[-1][0][-1])
        self.assertFalse(TenantTemplates(COMPOSE, FakeStack()).exists(name))
        with self.assertRaisesRegex(TemplateError, '^template_observation_invalid$'):
            TenantTemplates(COMPOSE, lambda argv, **_: 'psql: error').exists(name)

    def test_the_prune_keeps_every_template_of_a_kept_image_and_every_other_database(self):
        kept, stale = tenant_template.template_name(IMAGE, MODULES), tenant_template.template_name(OTHER_IMAGE, MODULES)
        other_modules = tenant_template.template_name(IMAGE, ['liwan_core'])
        stack = FakeStack(databases=[kept, kept + '_build', other_modules, stale, stale + '_build', 'liwan_template_manual',
                                     'liwan_scratch_' + 'a' * 32])
        self.assertEqual(TenantTemplates(COMPOSE, stack).prune([IMAGE]), [stale, stale + '_build'])
        self.assertEqual(stack.sql(), [f'DROP DATABASE IF EXISTS "{stale}" WITH (FORCE);\n',
                                       f'DROP DATABASE IF EXISTS "{stale}_build" WITH (FORCE);\n'])
        # One filestore pass after the drops, by directory name: it does not depend on which databases were found.
        scripts = [argv[-1] for argv, _, _ in stack.calls if '/opt/venv/bin/python' in argv]
        self.assertEqual(scripts, [tenant_template.prune_filestores_script([tenant_template.image_key(IMAGE)])])
        empty = FakeStack()
        self.assertEqual(TenantTemplates(COMPOSE, empty).prune([IMAGE]), [])
        self.assertEqual(len([argv for argv, _, _ in empty.calls if '/opt/venv/bin/python' in argv]), 1)
        listing = next(argv[-1] for argv, _, _ in stack.calls if '-At' in argv)
        self.assertIn(r"LIKE 'liwan\_template\_%'", listing)


class CommandLineTests(unittest.TestCase):
    ARGUMENTS = ['--project', 'liwan', '--compose-file', '/srv/compose.json', '--env-file', '/etc/liwan/shared.env']

    def main(self, arguments, stack):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = tenant_template.main(arguments, run=stack)
        return code, out.getvalue(), err.getvalue()

    def test_build_installs_once_and_then_reports_the_template_it_found(self):
        name = tenant_template.template_name(IMAGE, MODULES)
        with tempfile.TemporaryDirectory() as raw:
            arguments = ['build', *self.ARGUMENTS, '--classification-dir', raw, '--modules', 'liwan_core,liwan_api']
            stack = FakeStack()
            self.assertEqual(self.main(arguments, stack), (0, f'{name} built\n', ''))
            install = next(argv for argv, _, _ in stack.calls if '-i' in argv)
            self.assertEqual(install[:len(COMPOSE)], COMPOSE)
            self.assertEqual(install[install.index('--name') + 1], 'liwan-template-build')
            self.assertEqual(install[install.index('-i') + 1], 'liwan_api,liwan_core')
            self.assertEqual(install[install.index('-d') + 1], name + '_build')
            self.assertEqual(next(timeout for argv, _, timeout in stack.calls if '-i' in argv), tenant_template.INSTALL_TIMEOUT_SECONDS)
            self.assertEqual(list(Path(raw).iterdir()), [])
            stack = FakeStack(databases=[name])
            self.assertEqual(self.main(arguments, stack), (0, f'{name} exists\n', ''))
            self.assertFalse(any('-i' in argv for argv, _, _ in stack.calls))

    def test_a_failed_build_exits_1_with_a_code_and_no_command_output(self):
        with tempfile.TemporaryDirectory() as raw:
            arguments = ['build', *self.ARGUMENTS, '--classification-dir', raw, '--modules', 'liwan_core']
            code, out, err = self.main(arguments, FakeStack(fail=lambda argv: '-i' in argv))
            self.assertEqual((code, out, err), (1, '', 'tenant template: template_command_failed\n'))
            self.assertEqual(list(Path(raw).iterdir()), [])

    def test_prune_keeps_the_images_of_the_given_tags(self):
        kept, stale = tenant_template.template_name(IMAGE, MODULES), tenant_template.template_name(OTHER_IMAGE, MODULES)
        stack = FakeStack(databases=[kept, stale], images={'liwan-odoo:' + 'c' * 40: IMAGE, 'liwan-odoo:' + 'd' * 40: OTHER_IMAGE})
        self.assertEqual(self.main(['prune', *self.ARGUMENTS, '--keep-tag', 'c' * 40], stack), (0, f'{stale} dropped\n', ''))
        stack = FakeStack(databases=[kept, stale], images=stack.images)
        self.assertEqual(self.main(['prune', *self.ARGUMENTS, '--keep-tag', 'c' * 40, '--keep-tag', 'd' * 40], stack), (0, '', ''))

    def test_prune_drops_nothing_when_a_kept_image_cannot_be_read(self):
        stale = tenant_template.template_name(OTHER_IMAGE, MODULES)
        stack = FakeStack(databases=[stale])
        code, out, err = self.main(['prune', *self.ARGUMENTS, '--keep-tag', 'e' * 40], stack)
        self.assertEqual((code, out, err), (1, '', 'tenant template: template_command_failed\n'))
        self.assertEqual(stack.sql(), [])

    def test_the_real_runner_returns_output_and_turns_a_failure_or_a_timeout_into_a_code(self):
        self.assertEqual(tenant_template.run_command(['python3', '-c', 'import sys; print(sys.stdin.read())'], stdin='in'), 'in\n')
        with self.assertRaisesRegex(TemplateError, '^template_command_failed$'):
            tenant_template.run_command(['python3', '-c', 'raise SystemExit(3)'])
        with self.assertRaisesRegex(TemplateError, '^template_command_timeout$'):
            tenant_template.run_command(['python3', '-c', 'import time; time.sleep(5)'], timeout=0.2)


if __name__ == '__main__':
    unittest.main()
