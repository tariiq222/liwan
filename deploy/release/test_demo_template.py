"""Tests for deploy/release/demo_template.py with a fake command runner (never touches Docker or PostgreSQL)."""
from __future__ import annotations

import contextlib
import fcntl
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from deploy.release import demo_template, tenant_template
from deploy.release.demo_template import DemoTemplates
from deploy.release.tenant_template import TemplateError

IMAGE = 'sha256:' + 'a' * 64
OTHER_IMAGE = 'sha256:' + 'b' * 64
MODULES = ['liwan_api', 'liwan_core']
COMPOSE = ['docker', 'compose', '--project-name', 'liwan', '--env-file', '/etc/liwan/shared.env', '--file', '/srv/compose.json']


class NameTests(unittest.TestCase):
    def test_demo_template_name_fits_postgres_and_matches_pattern(self):
        name = demo_template.demo_template_name(IMAGE, MODULES)
        self.assertRegex(name, r'^liwan_demo_template_[0-9a-f]{16}_[0-9a-f]{16}$')
        self.assertEqual(len(name), 53)
        self.assertLessEqual(len(name + tenant_template.BUILD_SUFFIX), 63)
        match = demo_template.DEMO_TEMPLATE_DATABASE.fullmatch(name)
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), tenant_template.image_key(IMAGE))
        self.assertIsNotNone(demo_template.DEMO_TEMPLATE_DATABASE.fullmatch(name + tenant_template.BUILD_SUFFIX))

    def test_order_independent_and_distinct_per_image_or_module_set(self):
        name = demo_template.demo_template_name(IMAGE, MODULES)
        self.assertEqual(name, demo_template.demo_template_name(IMAGE, list(reversed(MODULES))))
        self.assertNotEqual(name, demo_template.demo_template_name(OTHER_IMAGE, MODULES))
        self.assertNotEqual(name, demo_template.demo_template_name(IMAGE, MODULES + ['liwan_hr']))

    def test_disjoint_from_base_templates_and_live_demo_databases(self):
        name = demo_template.demo_template_name(IMAGE, MODULES)
        self.assertIsNone(tenant_template.TEMPLATE_DATABASE.fullmatch(name))
        for other in (
            tenant_template.template_name(IMAGE, MODULES),
            'liwan_demo_0123456789ab',
            'liwan_scratch_' + 'a' * 32,
            'liwan_demo_template_manual',
            'postgres',
        ):
            self.assertIsNone(demo_template.DEMO_TEMPLATE_DATABASE.fullmatch(other))

    def test_invalid_image_or_modules_refused(self):
        with self.assertRaisesRegex(TemplateError, '^template_image_invalid$'):
            demo_template.demo_template_name('sha256:bad', MODULES)
        with self.assertRaisesRegex(TemplateError, '^template_modules_invalid$'):
            demo_template.demo_template_name(IMAGE, [])

    def test_container_suffixes_end_with_base_build_container_suffix(self):
        for suffix in (
            demo_template.DEMO_BUILD_CONTAINER_SUFFIX,
            demo_template.AI_CONTROL_CONTAINER_SUFFIX,
            demo_template.AI_TENANT_CONTAINER_SUFFIX,
        ):
            self.assertTrue(suffix.endswith(tenant_template.BUILD_CONTAINER_SUFFIX), suffix)


class SqlAndScriptTests(unittest.TestCase):
    def test_demo_seal_sql_revokes_connect_from_odoo_and_liwan_ai_before_rename(self):
        sql = demo_template.demo_seal_sql('liwan_demo_template_x_build', 'liwan_demo_template_x')
        self.assertIn('ALTER DATABASE "liwan_demo_template_x_build" ALLOW_CONNECTIONS false;', sql)
        self.assertIn("pg_terminate_backend(pid, 10000) FROM pg_stat_activity WHERE datname = 'liwan_demo_template_x_build'", sql)
        self.assertIn('REVOKE CONNECT ON DATABASE "liwan_demo_template_x_build" FROM "odoo";', sql)
        self.assertIn("IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'liwan_ai')", sql)
        self.assertIn("REVOKE CONNECT ON DATABASE %I FROM %I', 'liwan_demo_template_x_build', 'liwan_ai'", sql)
        self.assertIn('ALTER DATABASE "liwan_demo_template_x_build" RENAME TO "liwan_demo_template_x";', sql)
        self.assertLess(sql.index('ALLOW_CONNECTIONS false'), sql.index('pg_terminate_backend'))
        self.assertLess(sql.index('REVOKE CONNECT'), sql.index('RENAME TO'))

    def test_demo_clone_sql_grants_odoo_and_conditionally_liwan_ai(self):
        sql = demo_template.demo_clone_sql('liwan_demo_template_x', 'liwan_demo_0123456789ab')
        self.assertIn('CREATE DATABASE "liwan_demo_0123456789ab" TEMPLATE "liwan_demo_template_x" STRATEGY FILE_COPY;', sql)
        self.assertIn('REVOKE CONNECT ON DATABASE "liwan_demo_0123456789ab" FROM PUBLIC;', sql)
        self.assertIn('GRANT CONNECT ON DATABASE "liwan_demo_0123456789ab" TO "odoo";', sql)
        self.assertIn("IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'liwan_ai')", sql)
        self.assertIn("GRANT CONNECT ON DATABASE %I TO %I', 'liwan_demo_0123456789ab', 'liwan_ai'", sql)

    def test_sql_rejects_non_identifiers(self):
        for bad in ('x"; DROP DATABASE postgres; --', 'A', ''):
            with self.assertRaises(ValueError):
                demo_template.demo_seal_sql(bad, 'liwan_demo_template_x')
            with self.assertRaises(ValueError):
                demo_template.demo_clone_sql('liwan_demo_template_x', bad)

    def test_prune_demo_filestores_keeps_active_demos_base_templates_and_symlinks(self):
        kept = demo_template.demo_template_name(IMAGE, MODULES)
        stale = demo_template.demo_template_name(OTHER_IMAGE, MODULES)
        base_tpl = tenant_template.template_name(OTHER_IMAGE, MODULES)
        live_demo = 'liwan_demo_0123456789ab'
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            for name in (kept, kept + '_build', stale, stale + '_build', base_tpl, live_demo, 'liwan_demo_template_manual'):
                (root / name / 'ab').mkdir(parents=True)
                (root / name / 'ab' / 'file').write_text('x')
            outside = root / live_demo / 'ab'
            link = root / demo_template.demo_template_name('sha256:' + 'c' * 64, MODULES)
            link.symlink_to(outside)
            with mock.patch.object(tenant_template, 'FILESTORE_ROOT', str(root)):
                exec(demo_template.prune_demo_filestores_script([tenant_template.image_key(IMAGE)]), {})  # noqa: S102 -- the module's own fixed script
            self.assertEqual(
                sorted(path.name for path in root.iterdir()),
                sorted([kept, kept + '_build', base_tpl, live_demo, 'liwan_demo_template_manual', link.name]),
            )
            self.assertTrue((outside / 'file').exists())
        for keys in (['x'], ['A' * 16], [None]):
            with self.assertRaisesRegex(TemplateError, '^template_image_invalid$'):
                demo_template.prune_demo_filestores_script(keys)


class FakeStack:
    def __init__(self, databases=(), images=None, *, ai_url='postgresql://liwan_ai@db/liwan_ai', fail=None, seed_ok=True, build_check_ok=True):
        self.databases = set(databases)
        self.images = images or {'liwan-odoo:' + 'c' * 40: IMAGE}
        self.ai_url = ai_url
        self.fail = fail
        self.seed_ok = seed_ok
        self.build_check_ok = build_check_ok
        self.calls = []

    def __call__(self, argv, *, stdin='', timeout=90):
        self.calls.append((argv, stdin, timeout))
        if self.fail and self.fail(argv, stdin):
            raise TemplateError('template_command_failed')
        if argv[:3] == ['docker', 'image', 'inspect']:
            if argv[-1] not in self.images:
                raise TemplateError('template_command_failed')
            return self.images[argv[-1]] + '\n'
        if 'config' in argv:
            services = {'odoo': {'image': 'liwan-odoo:' + 'c' * 40}}
            if self.ai_url is not None:
                services['ai'] = {'environment': {'AI_DATABASE_URL': self.ai_url}}
            return json.dumps({'name': 'liwan', 'services': services})
        if '-At' in argv:
            sql = argv[-1]
            if 'count(*)' in sql:
                return ('1' if any(f"'{name}'" in sql for name in self.databases) else '0') + '\n'
            return ''.join(name + '\n' for name in sorted(self.databases))
        if 'shell' in argv:
            if 'template_build' in stdin:
                payload = '{"installed": true, "unlisted_tokens": [], "unlisted_parameters": []}' if self.build_check_ok else '{"installed": true, "unlisted_tokens": ["x.token"], "unlisted_parameters": []}'
                return tenant_template.BUILD_MARKER + payload + '\n'
            return ('odoo log\n' + demo_template.SEED_MARKER + '\n') if self.seed_ok else 'odoo log\n'
        return ''

    def sql(self):
        return [stdin for argv, stdin, _ in self.calls if 'psql' in argv and '-At' not in argv]


class StepTests(unittest.TestCase):
    def make_seed(self, directory: Path) -> Path:
        seed = directory / 'seed_demo.py'
        seed.write_text('# synthetic demo seed\nprint("LIWAN_DEMO_SEED:ok")\n', encoding='utf-8')
        return seed

    def test_ensure_returns_existing_sealed_demo_template_without_building(self):
        name = demo_template.demo_template_name(IMAGE, MODULES)
        stack = FakeStack(databases=[name])
        with tempfile.TemporaryDirectory() as raw:
            result = DemoTemplates(COMPOSE, stack).ensure(MODULES, project='liwan', classification_dir=Path(raw))
        self.assertEqual(result, (name, False))
        self.assertFalse(any('shell' in argv for argv, _, _ in stack.calls))

    def test_ensure_fails_fast_when_seed_script_is_missing(self):
        stack = FakeStack()
        with tempfile.TemporaryDirectory() as raw:
            with self.assertRaisesRegex(TemplateError, '^demo_seed_script_missing$'):
                DemoTemplates(COMPOSE, stack).ensure(
                    MODULES, project='liwan', classification_dir=Path(raw), seed_script=Path(raw) / 'missing.py',
                )
        self.assertFalse(any('-i' in argv for argv, _, _ in stack.calls))

    def test_ensure_builds_from_base_template_pipes_seed_runs_check_ai_and_seals(self):
        base_name = tenant_template.template_name(IMAGE, MODULES)
        demo_name = demo_template.demo_template_name(IMAGE, MODULES)
        build_name = demo_name + tenant_template.BUILD_SUFFIX
        stack = FakeStack(databases=[base_name])
        with tempfile.TemporaryDirectory() as raw:
            raw_path = Path(raw)
            seed = self.make_seed(raw_path)
            result = DemoTemplates(COMPOSE, stack).ensure(
                MODULES, project='liwan', classification_dir=raw_path, seed_script=seed,
            )
            self.assertEqual(result, (demo_name, True))
            self.assertEqual([p.name for p in raw_path.iterdir()], ['seed_demo.py'])  # classification cleaned up
        # Clone from base template into demo build DB
        self.assertTrue(any(f'CREATE DATABASE "{build_name}" TEMPLATE "{base_name}"' in sql for sql in stack.sql()))
        # Seed piped via stdin into demo build container
        seed_calls = [(argv, stdin, timeout) for argv, stdin, timeout in stack.calls if 'shell' in argv and 'synthetic demo seed' in stdin]
        self.assertEqual(len(seed_calls), 1)
        self.assertEqual(seed_calls[0][0][seed_calls[0][0].index('--name') + 1], 'liwan-demo-template-build')
        self.assertEqual(seed_calls[0][2], demo_template.SEED_TIMEOUT_SECONDS)
        # Build check ran after seeding
        check_calls = [argv for argv, stdin, _ in stack.calls if 'shell' in argv and 'template_build' in stdin]
        self.assertEqual(len(check_calls), 1)
        # AI tenant_schema.sql ran with -v tenant_db=<build>
        schema_calls = [argv for argv, stdin, _ in stack.calls if f'tenant_db={build_name}' in argv and 'liwan_ai' in stdin]
        self.assertEqual(len(schema_calls), 1)
        # AI control & tenant init ran with -template-build container names
        ai_calls = [argv for argv, _, _ in stack.calls if 'liwan_ai_service.store' in argv]
        self.assertEqual(len(ai_calls), 2)
        self.assertEqual(ai_calls[0][ai_calls[0].index('--name') + 1], 'liwan-ai-control-demo-template-build')
        self.assertIn('--initialize-control', ai_calls[0])
        self.assertEqual(ai_calls[1][ai_calls[1].index('--name') + 1], 'liwan-ai-tenant-demo-template-build')
        self.assertEqual(ai_calls[1][-2:], ['--initialize-tenant', build_name])
        # Final seal revokes both odoo and liwan_ai and renames to sealed demo name
        self.assertEqual(stack.sql()[-1], demo_template.demo_seal_sql(build_name, demo_name))

    def test_ensure_without_build_base_refuses_a_missing_base_template_and_builds_nothing(self):
        stack = FakeStack()
        with tempfile.TemporaryDirectory() as raw:
            raw_path = Path(raw)
            seed = self.make_seed(raw_path)
            with self.assertRaisesRegex(TemplateError, '^template_base_missing$'):
                DemoTemplates(COMPOSE, stack).ensure(
                    MODULES, project='liwan', classification_dir=raw_path, seed_script=seed, build_base=False,
                )
        self.assertEqual(stack.sql(), [])
        self.assertFalse(any('shell' in argv for argv, _, _ in stack.calls))

    def test_ensure_without_build_base_builds_the_demo_template_from_an_existing_base(self):
        base_name = tenant_template.template_name(IMAGE, MODULES)
        demo_name = demo_template.demo_template_name(IMAGE, MODULES)
        stack = FakeStack(databases=[base_name])
        with tempfile.TemporaryDirectory() as raw:
            raw_path = Path(raw)
            seed = self.make_seed(raw_path)
            result = DemoTemplates(COMPOSE, stack).ensure(
                MODULES, project='liwan', classification_dir=raw_path, seed_script=seed, build_base=False,
            )
        self.assertEqual(result, (demo_name, True))
        self.assertFalse(any(f'CREATE DATABASE "{base_name}"' in sql for sql in stack.sql()))

    def test_container_prefix_applies_to_base_demo_and_ai_build_containers(self):
        prefix = 'liwan-effect-demo-tpl-0123456789ab-deadbeef'
        stack = FakeStack()
        with tempfile.TemporaryDirectory() as raw:
            raw_path = Path(raw)
            seed = self.make_seed(raw_path)
            DemoTemplates(COMPOSE, stack).ensure(
                MODULES, project='liwan', classification_dir=raw_path, seed_script=seed, container_prefix=prefix,
            )
        names = [argv[argv.index('--name') + 1] for argv, _, _ in stack.calls if 'run' in argv and '--name' in argv]
        self.assertEqual(
            names,
            [
                prefix + tenant_template.BUILD_CONTAINER_SUFFIX,
                prefix + tenant_template.BUILD_CONTAINER_SUFFIX,
                prefix + demo_template.DEMO_BUILD_CONTAINER_SUFFIX,
                prefix + demo_template.DEMO_BUILD_CONTAINER_SUFFIX,
                prefix + demo_template.AI_CONTROL_CONTAINER_SUFFIX,
                prefix + demo_template.AI_TENANT_CONTAINER_SUFFIX,
            ],
        )
        for name in names:
            self.assertIn('-effect-', name)
            self.assertTrue(name.endswith(tenant_template.BUILD_CONTAINER_SUFFIX))

    def test_ensure_skips_ai_containers_when_ai_service_or_database_url_absent(self):
        base_name = tenant_template.template_name(IMAGE, MODULES)
        for ai_url in (None, ''):
            with self.subTest(ai_url=ai_url), tempfile.TemporaryDirectory() as raw:
                raw_path = Path(raw)
                seed = self.make_seed(raw_path)
                stack = FakeStack(databases=[base_name], ai_url=ai_url)
                DemoTemplates(COMPOSE, stack).ensure(MODULES, project='liwan', classification_dir=raw_path, seed_script=seed)
                self.assertEqual([argv for argv, _, _ in stack.calls if 'liwan_ai_service.store' in argv], [])
                # tenant_schema.sql still ran (no-op when role liwan_ai is absent)
                self.assertTrue(any('liwan_ai' in stdin for stdin in stack.sql()))

    def test_missing_seed_marker_or_failed_build_check_or_ai_failure_drops_build_db_and_filestore(self):
        base_name = tenant_template.template_name(IMAGE, MODULES)
        demo_name = demo_template.demo_template_name(IMAGE, MODULES)
        build_name = demo_name + tenant_template.BUILD_SUFFIX
        drop = f'DROP DATABASE IF EXISTS "{build_name}" WITH (FORCE);\n'
        cases = [
            ('seed_unverified', dict(seed_ok=False), 'demo_seed_unverified'),
            ('check_failed', dict(build_check_ok=False), 'template_identity_unlisted'),
            ('ai_failed', dict(fail=lambda argv, _: '--initialize-tenant' in argv), 'template_command_failed'),
        ]
        for label, kwargs, expected_code in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as raw:
                raw_path = Path(raw)
                seed = self.make_seed(raw_path)
                stack = FakeStack(databases=[base_name], **kwargs)
                with self.assertRaisesRegex(TemplateError, f'^{expected_code}$'):
                    DemoTemplates(COMPOSE, stack).ensure(MODULES, project='liwan', classification_dir=raw_path, seed_script=seed)
                self.assertEqual(stack.sql().count(drop), 2)
                self.assertFalse(any('RENAME TO' in sql for sql in stack.sql()))
                self.assertEqual([p.name for p in raw_path.iterdir()], ['seed_demo.py'])
                if label == 'ai_failed':
                    self.assertIn(['docker', 'kill', 'liwan-ai-tenant-demo-template-build'], [argv for argv, _, _ in stack.calls])
                    self.assertIn(['docker', 'rm', '--force', 'liwan-ai-tenant-demo-template-build'], [argv for argv, _, _ in stack.calls])

    def test_worst_case_seconds_covers_full_build_and_worst_case_failure(self):
        with tempfile.TemporaryDirectory() as raw:
            raw_path = Path(raw)
            seed = self.make_seed(raw_path)
            full = FakeStack()
            DemoTemplates(COMPOSE, full).ensure(MODULES, project='liwan', classification_dir=raw_path, seed_script=seed)
            failed = FakeStack(fail=lambda argv, _: '--initialize-tenant' in argv)
            with self.assertRaises(TemplateError):
                DemoTemplates(COMPOSE, failed).ensure(MODULES, project='liwan', classification_dir=raw_path, seed_script=seed)
        for calls in (full.calls, failed.calls):
            self.assertLessEqual(sum(timeout for _, _, timeout in calls), demo_template.DEMO_BUILD_WORST_CASE_SECONDS)

    def test_prune_drops_only_unkept_demo_templates_and_prunes_demo_filestores(self):
        kept = demo_template.demo_template_name(IMAGE, MODULES)
        stale = demo_template.demo_template_name(OTHER_IMAGE, MODULES)
        base_stale = tenant_template.template_name(OTHER_IMAGE, MODULES)
        live_demo = 'liwan_demo_0123456789ab'
        stack = FakeStack(databases=[kept, kept + '_build', stale, stale + '_build', base_stale, live_demo, 'liwan_demo_template_manual'])
        self.assertEqual(DemoTemplates(COMPOSE, stack).prune([IMAGE]), [stale, stale + '_build'])
        self.assertEqual(stack.sql(), [
            f'DROP DATABASE IF EXISTS "{stale}" WITH (FORCE);\n',
            f'DROP DATABASE IF EXISTS "{stale}_build" WITH (FORCE);\n',
        ])
        scripts = [argv[-1] for argv, _, _ in stack.calls if '/opt/venv/bin/python' in argv]
        self.assertEqual(scripts, [demo_template.prune_demo_filestores_script([tenant_template.image_key(IMAGE)])])
        listing = next(argv[-1] for argv, _, _ in stack.calls if '-At' in argv)
        self.assertIn(r"LIKE 'liwan\_demo\_template\_%'", listing)


class CommandLineTests(unittest.TestCase):
    ARGUMENTS = ['--project', 'liwan', '--compose-file', '/srv/compose.json', '--env-file', '/etc/liwan/shared.env']

    def main(self, arguments, stack):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = demo_template.main(arguments, run=stack)
        return code, out.getvalue(), err.getvalue()

    def test_build_and_prune_cli(self):
        base_name = tenant_template.template_name(IMAGE, MODULES)
        demo_name = demo_template.demo_template_name(IMAGE, MODULES)
        stale = demo_template.demo_template_name(OTHER_IMAGE, MODULES)
        with tempfile.TemporaryDirectory() as raw:
            classifications = Path(raw) / 'classifications'
            classifications.mkdir()
            seed = Path(raw) / 'seed_demo.py'
            seed.write_text('# synthetic demo seed\n', encoding='utf-8')
            args = ['build', *self.ARGUMENTS, '--classification-dir', str(classifications), '--modules', 'liwan_core,liwan_api', '--seed-script', str(seed)]
            self.assertEqual(self.main(args, FakeStack(databases=[base_name])), (0, f'{demo_name} built\n', ''))
            self.assertEqual(self.main(args, FakeStack(databases=[demo_name])), (0, f'{demo_name} exists\n', ''))
        stack = FakeStack(
            databases=[demo_name, stale],
            images={'liwan-odoo:' + 'c' * 40: IMAGE, 'liwan-odoo:' + 'd' * 40: OTHER_IMAGE},
        )
        self.assertEqual(self.main(['prune', *self.ARGUMENTS, '--keep-tag', 'c' * 40], stack), (0, f'{stale} dropped\n', ''))

    def test_build_waits_on_the_classification_directory_lock_the_effect_uses_and_gives_up_after_one_build(self):
        base_name = tenant_template.template_name(IMAGE, MODULES)
        with tempfile.TemporaryDirectory() as raw:
            state = Path(raw)
            classifications = state / 'classifications'
            classifications.mkdir()
            seed = state / 'seed_demo.py'
            seed.write_text('# synthetic demo seed\n', encoding='utf-8')
            args = ['build', *self.ARGUMENTS, '--classification-dir', str(classifications),
                    '--modules', 'liwan_core,liwan_api', '--seed-script', str(seed)]
            (state / 'demo-template.lock').write_text('stray', encoding='utf-8')  # a leftover file locks nothing
            holder = os.open(classifications, os.O_RDONLY | os.O_DIRECTORY)
            try:
                fcntl.flock(holder, fcntl.LOCK_EX)  # a lazy effect build is running
                stack = FakeStack(databases=[base_name])
                with mock.patch.object(demo_template, 'DEMO_BUILD_WORST_CASE_SECONDS', 0.05), \
                        mock.patch.object(demo_template, 'TEMPLATE_LOCK_POLL_SECONDS', 0.01):
                    self.assertEqual(self.main(args, stack), (1, '', 'demo template: template_lock_timeout\n'))
                self.assertEqual(stack.calls, [])  # nothing dropped or built while the lock is held
            finally:
                os.close(holder)
            self.assertEqual(self.main(args, FakeStack(databases=[base_name]))[0], 0)  # free again, and released after

    def test_a_stray_lock_file_does_not_block_a_build(self):
        base_name = tenant_template.template_name(IMAGE, MODULES)
        with tempfile.TemporaryDirectory() as raw:
            classifications = Path(raw) / 'classifications'
            classifications.mkdir()
            (Path(raw) / 'demo-template.lock').write_text('stray', encoding='utf-8')
            os.chmod(Path(raw) / 'demo-template.lock', 0)
            seed = Path(raw) / 'seed_demo.py'
            seed.write_text('# synthetic demo seed\n', encoding='utf-8')
            args = ['build', *self.ARGUMENTS, '--classification-dir', str(classifications), '--modules', 'liwan_core,liwan_api', '--seed-script', str(seed)]
            self.assertEqual(self.main(args, FakeStack(databases=[base_name]))[0], 0)

    def test_the_lock_refuses_a_relative_missing_or_non_directory_path(self):
        with tempfile.TemporaryDirectory() as raw:
            plain = Path(raw) / 'file'
            plain.write_text('', encoding='utf-8')
            link = Path(raw) / 'link'
            link.symlink_to(raw)
            for bad in (Path('classifications'), Path(raw) / 'missing', plain, link):
                with self.subTest(path=str(bad)), self.assertRaisesRegex(TemplateError, '^template_lock_unavailable$'):
                    with demo_template.build_lock(bad):
                        self.fail('the lock must not be taken')

    def test_two_holders_of_one_directory_contend_and_the_lock_is_released_after_each(self):
        with tempfile.TemporaryDirectory() as raw:
            directory = Path(raw)
            ticks = []
            with mock.patch.object(demo_template, 'DEMO_BUILD_WORST_CASE_SECONDS', 0.05), \
                    mock.patch.object(demo_template, 'TEMPLATE_LOCK_POLL_SECONDS', 0.01):
                with demo_template.build_lock(directory):
                    with self.assertRaisesRegex(TemplateError, '^template_lock_timeout$'):
                        with demo_template.build_lock(directory, lambda: ticks.append(1)):
                            self.fail('the second holder must wait')
                    self.assertTrue(ticks)
                with demo_template.build_lock(directory):  # free once the first holder leaves
                    pass

    def test_failed_build_exits_1_with_closed_code(self):
        with tempfile.TemporaryDirectory() as raw:
            classifications = Path(raw) / 'classifications'
            classifications.mkdir()
            args = ['build', *self.ARGUMENTS, '--classification-dir', str(classifications), '--modules', 'liwan_core', '--seed-script', str(Path(raw) / 'absent.py')]
            self.assertEqual(self.main(args, FakeStack()), (1, '', 'demo template: demo_seed_script_missing\n'))


if __name__ == '__main__':
    unittest.main()
