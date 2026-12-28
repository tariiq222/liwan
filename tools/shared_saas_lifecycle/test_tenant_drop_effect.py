# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Tenant drop effect: name guards, plan digest, identity, each stage, and a real PostgreSQL drop.

The real-database tests start their own throwaway cluster in a temporary directory (a unix socket, no TCP
port) and create databases named `liwan_drop_test_<random>` and `liwan_scratch_<32 hex>` inside it. They
never connect to any other server. Everything is removed in `tearDownClass`.
"""
import glob
import io
import json
import os
import random
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from deploy.release import databases as release_copies
from deploy.release import kept_copies
from deploy.restore import workspace_copy
from deploy.restore.record import replacement_path
from deploy.restore.workspace_copy import CopyNames
from tools.shared_saas_lifecycle import tenant_drop_effect as effect
from tools.shared_saas_lifecycle import tenant_drop_files as files
from tools.shared_saas_lifecycle.odoo_effect import EffectError

CONTROL_TENANT = '3f2b8c1e-5d4a-4e6f-9a7b-0c1d2e3f4a5b'
CUSTOMER = 'شركة الأمل للتجارة'
CONTROL_DATABASE = 'liwan_control'


def postgres_binary(name):
    """``name`` beside one ``initdb``, never from PATH: on Debian and Ubuntu the clients there are links to a wrapper that picks its
    program by the name it is called by, and its version by itself."""
    found = shutil.which('initdb')
    patterns = ('/usr/lib/postgresql/*/bin/', '/opt/homebrew/opt/postgresql@*/bin/', '/usr/local/opt/postgresql@*/bin/')
    directories = [os.path.dirname(found) + '/'] if found else [path for pattern in patterns for path in sorted(glob.glob(pattern), reverse=True)]
    server = next((directory for directory in directories if os.access(directory + 'initdb', os.X_OK)), None)
    return server + name if server and os.access(server + name, os.X_OK) else None


POSTGRES = {name: postgres_binary(name) for name in ('initdb', 'pg_ctl', 'psql', 'pg_dumpall')}
POSTGRES_AVAILABLE = all(POSTGRES.values())


def seal(plan):
    return {'plan': plan, 'planDigest': effect.canonical_plan_digest(plan)}


def make_plan(database='liwan_drop_test_ab12cd34', **override):
    plan = {
        'schemaVersion': 1, 'requestId': str(uuid.uuid4()), 'controlTenantId': CONTROL_TENANT, 'tenantId': 'acme',
        'database': database, 'filestore': database, 'host': 'tacme.example.test', 'customerName': CUSTOMER,
        'controlPlaneDatabase': CONTROL_DATABASE, 'restoreCopies': [], 'backupIds': [],
    }
    plan.update(override)
    return plan


def make_request(root, stage, plan, *, dry_run=False, digest=None, **config):
    sealed = seal(plan)
    return {
        'action': stage, 'dryRun': dry_run, 'plan': sealed['plan'], 'planDigest': digest or sealed['planDigest'],
        'config': {'schemaVersion': 1, 'projectName': 'liwan-shared-droptest', 'composeFile': str(root / 'compose.yml'),
                   'envFile': str(root / 'runtime.env'), 'stateDir': str(root / 'state'), 'domainSuffix': 'example.test', **config},
    }


class RecordingBackend(effect.Backend):
    """Fails every call: validation must refuse before the runtime is touched."""

    def __init__(self):
        self.calls = []

    def psql(self, service, database, sql):
        self.calls.append(('psql', service, database))
        raise AssertionError('the runtime must not be reached')

    def filestore(self, service, payload):
        self.calls.append(('filestore', service))
        raise AssertionError('the runtime must not be reached')


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='liwan-drop-guard-')).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / 'state').mkdir()
        (self.root / 'state' / 'reservations').mkdir(mode=0o700)

    def refuse(self, code, **override):
        plan = make_plan(**override)
        backend = RecordingBackend()
        with self.assertRaisesRegex(EffectError, '^' + code + '$'):
            effect.execute(make_request(self.root, 'drop_database', plan), backend, lambda stage: self.fail('permit asked'))
        self.assertEqual(backend.calls, [])

    def test_a_tenant_database_name_must_be_a_plain_identifier(self):
        for name in ('', 'Upper', '1starts_with_digit', 'has-dash', 'has space', 'x' * 64, 'quote"d', "q'uote", 'a;drop', '../x', 'a/b'):
            with self.subTest(name=name):
                self.refuse('database_name_invalid', database=name, filestore=name)

    def test_database_and_filestore_must_be_the_same_name(self):
        self.refuse('database_filestore_mismatch', filestore='liwan_drop_test_other')

    def test_the_live_and_shared_databases_are_never_a_target(self):
        for name in ('postgres', 'template0', 'template1', 'odoo19', 'production', 'liwan_dev', 'liwan_ai',
                     'acme_production_copy', 'copy_of_odoo19', 'prod_x', 'x_postgres_y'):
            with self.subTest(name=name):
                self.refuse('database_blocklisted', database=name, filestore=name)

    def test_the_control_plane_database_is_never_a_target(self):
        for name in (CONTROL_DATABASE, CONTROL_DATABASE + '_scratch', 'old_' + CONTROL_DATABASE, 'a_' + CONTROL_DATABASE + '_b'):
            with self.subTest(name=name):
                self.refuse('database_is_control_plane', database=name, filestore=name)

    def test_a_plan_whose_database_is_also_a_restore_copy_is_refused(self):
        name = 'liwan_scratch_' + 'a' * 32
        self.refuse('database_is_restore_copy', database=name, filestore=name, restoreCopies=[name])

    def test_a_restore_copy_name_goes_through_the_same_name_guard(self):
        for name, code in (('', 'restore_target_invalid'), ('Upper', 'restore_target_invalid'), ('a/b', 'restore_target_invalid'),
                           ('postgres', 'restore_target_invalid'), ('x_prod_y', 'restore_target_invalid'),
                           (CONTROL_DATABASE, 'restore_target_invalid'), ('a_' + CONTROL_DATABASE + '_b', 'restore_target_invalid')):
            with self.subTest(name=name):
                self.refuse(code, restoreCopies=[name])

    def test_a_backup_id_must_be_a_uuid(self):
        for value in ('../x', 'abc', str(uuid.uuid4()).upper(), '', 'a/b'):
            with self.subTest(value=value):
                self.refuse('backup_id_invalid', backupIds=[value])

    def test_the_compose_backend_runs_sql_as_the_admin_role_not_the_runtime_role(self):
        backend = effect.ComposeBackend(make_request(self.root, 'verify', make_plan())['config'])
        with mock.patch.object(effect, '_run', return_value='') as run:
            backend.psql('db', 'postgres', 'SELECT 1')
        args = run.call_args.args[0]
        self.assertEqual(args[args.index('-U') + 1], 'postgres')
        self.assertNotIn('odoo', args[args.index('psql'):])

    def test_the_compose_backend_logs_in_as_the_application_role_inside_a_tenant_database(self):
        backend = effect.ComposeBackend(make_request(self.root, 'verify', make_plan())['config'])
        for service, database, role in (('db', 'liwan_scratch_' + 'a' * 32, 'odoo'), ('restore-db', 'liwan_scratch_' + 'a' * 32, 'odoo'),
                                        ('db', 'postgres', 'postgres')):
            with self.subTest(database=database, service=service), mock.patch.object(effect, '_run', return_value='') as run:
                backend.psql(service, database, 'SELECT 1')
            args = run.call_args.args[0]
            self.assertEqual(args[args.index('-U') + 1], role)
            self.assertNotIn('PGPASSWORD', ' '.join(args))

    def test_the_host_must_belong_to_this_runtime(self):
        for host in ('Tacme.example.test', 'tacme.other.test', 'example.test', 'https://tacme.example.test', ''):
            with self.subTest(host=host):
                self.refuse('host_invalid', host=host)

    def test_a_plan_whose_digest_does_not_match_is_refused_before_any_runtime_call(self):
        for stage in effect.STAGES:
            plan = make_plan()
            request = make_request(self.root, stage, plan)
            request['plan']['customerName'] = 'Another customer'
            backend = RecordingBackend()
            with self.subTest(stage=stage), self.assertRaisesRegex(EffectError, '^plan_digest_mismatch$'):
                effect.execute(request, backend, lambda s: self.fail('permit asked'))
            self.assertEqual(backend.calls, [])

    def test_a_malformed_or_extended_plan_is_refused(self):
        plan = make_plan()
        bad_digest = make_request(self.root, 'verify', plan, digest='nothex')
        extended = make_request(self.root, 'verify', {**plan, 'extra': 'x'})
        short = make_request(self.root, 'verify', {key: value for key, value in plan.items() if key != 'host'})
        floating = make_request(self.root, 'verify', {**plan, 'schemaVersion': 1.5})
        for request in (bad_digest, extended, short, floating):
            with self.assertRaisesRegex(EffectError, '^plan_invalid$'):
                effect.execute(request, RecordingBackend(), lambda s: self.fail('permit asked'))

    def test_an_unknown_stage_or_runtime_config_is_refused(self):
        plan = make_plan()
        with self.assertRaisesRegex(EffectError, '^operation_unavailable$'):
            effect.execute({**make_request(self.root, 'verify', plan), 'action': 'drop_everything'}, RecordingBackend())
        for bad in ({'projectName': 'other'}, {'stateDir': 'relative'}, {'unexpected': 1}):
            with self.subTest(bad=bad), self.assertRaisesRegex(EffectError, '^runtime_invalid$'):
                effect.execute(make_request(self.root, 'verify', plan, **bad), RecordingBackend())

    def test_main_reports_only_an_allowlisted_code(self):
        plan = make_plan()
        request = make_request(self.root, 'verify', plan, digest='0' * 64)
        out = io.StringIO()
        self.assertEqual(effect.main(io.StringIO(json.dumps(request) + '\n'), out), 1)
        self.assertEqual(json.loads(out.getvalue()), {'error_code': 'plan_digest_mismatch'})
        out = io.StringIO()
        with mock.patch.object(effect, 'execute', side_effect=RuntimeError('private-detail /secret/path')):
            self.assertEqual(effect.main(io.StringIO(json.dumps(request) + '\n'), out), 1)
        self.assertEqual(json.loads(out.getvalue()), {'error_code': 'tenant_drop_failed'})
        out = io.StringIO()
        self.assertEqual(effect.main(io.StringIO('not json\n'), out), 1)
        self.assertEqual(json.loads(out.getvalue()), {'error_code': 'tenant_drop_failed'})

    def test_the_compose_backend_runs_sql_by_service_and_ships_the_files_source_to_the_container(self):
        config = make_request(self.root, 'verify', make_plan())['config']
        backend = effect.ComposeBackend(config)
        with mock.patch.object(effect, '_run', return_value='1\n') as run:
            self.assertEqual(backend.psql('restore-db', 'postgres', 'SELECT 1'), '1\n')
        args, stdin = run.call_args.args[0], run.call_args.args[1]
        self.assertEqual(args[:5], ['docker', 'compose', '--project-name', 'liwan-shared-droptest', '--env-file'])
        self.assertIn('--profile', args)
        self.assertEqual(args[args.index('exec'):args.index('psql')], ['exec', '-T', '-e', 'PGCLIENTENCODING=UTF8', 'restore-db'])
        self.assertEqual(stdin, 'SELECT 1')
        payload = files.filestore_payload(backend.data_dir('restore-odoo'), 'x', 'r', True)
        with mock.patch.object(effect, '_run', return_value=json.dumps({'state': 'absent'})) as run:
            self.assertEqual(backend.filestore('restore-odoo', payload), {'state': 'absent'})
        args = run.call_args.args[0]
        self.assertEqual(args[args.index('exec'):args.index('exec') + 3], ['exec', '-T', 'restore-odoo'])
        self.assertEqual(args[-2], '-c')
        self.assertEqual(args[-1], Path(files.__file__).read_text(encoding='utf-8'))
        self.assertEqual(json.loads(run.call_args.args[1]), payload)
        with mock.patch.object(effect, '_run', return_value=json.dumps({'refused': 'path_symlink'})), \
                self.assertRaisesRegex(EffectError, '^path_symlink$'):
            backend.filestore('odoo', payload)

    def test_the_container_data_directory_is_the_one_the_shared_odoo_config_enforces(self):
        config = make_request(self.root, 'verify', make_plan())['config']
        self.assertEqual(files.CONTAINER_DATA_DIR, '/var/lib/odoo')
        for service in ('odoo', 'restore-odoo'):
            self.assertEqual(effect.ComposeBackend(config).data_dir(service), '/var/lib/odoo')
        validator = (Path(__file__).resolve().parents[2] / 'deploy' / 'shared' / 'validate_odoo_config.py').read_text(encoding='utf-8')
        self.assertIn('"data_dir": "' + files.CONTAINER_DATA_DIR + '"', validator)

    def test_the_compose_path_ships_a_payload_the_files_module_accepts_and_both_sides_share_one_key_set(self):
        """Run the files module on exactly what the Compose backend sends: a mocked transport that executes it."""
        data = self.root / 'odoo-data'
        store = data / 'filestore' / 'liwan_drop_test_ab12cd34'
        (store / 'ab').mkdir(parents=True)
        (store / 'ab' / ('e' * 40)).write_bytes(b'x')
        plan = make_plan()
        request = make_request(self.root, 'remove_filestore', plan)
        shipped = []

        def container(args, stdin, timeout, error_code):
            if 'psql' in args:
                return ''  # the database is already absent
            payload = json.loads(stdin)
            shipped.append(payload)
            return json.dumps(files.run(payload))

        config = request['config']
        for dry in (True, False):
            request['dryRun'] = dry
            backend = effect.ComposeBackend(config, data_dir=str(data))
            with mock.patch.object(effect, '_run', side_effect=container), \
                    mock.patch.object(backend, 'workspace_restore_helpers', return_value=False):
                result = effect.execute(request, backend, lambda stage: None)
            self.assertEqual(result['state'], 'would_remove' if dry else 'removed')
        self.assertTrue(shipped and all(set(payload) == files.PAYLOAD_KEYS for payload in shipped))
        self.assertTrue(all(payload['dataDir'] == str(data) for payload in shipped))
        self.assertFalse(store.exists())
        local = effect.LocalBackend({}, {'odoo': data})
        self.assertEqual(set(files.filestore_payload(local.data_dir('odoo'), 'n', 'r', True)), files.PAYLOAD_KEYS)

    def test_a_compose_dry_run_resolves_the_path_inside_the_container_and_refuses_a_missing_data_directory(self):
        request = make_request(self.root, 'remove_filestore', make_plan(), dry_run=True)

        def container(args, stdin, timeout, error_code):
            return '' if 'psql' in args else json.dumps(files.run(json.loads(stdin)))

        with mock.patch.object(effect, '_run', side_effect=container), self.assertRaisesRegex(EffectError, '^path_invalid$'):
            effect.execute(request, effect.ComposeBackend(request['config'], data_dir=str(self.root / 'missing')), lambda stage: None)


class FilesModuleTests(unittest.TestCase):
    REQUEST = str(uuid.uuid4())

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='liwan-drop-files-')).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.data = self.root / 'data'
        (self.data / 'filestore').mkdir(parents=True)

    def populate(self, name):
        store = self.data / 'filestore' / name
        (store / 'ab').mkdir(parents=True)
        (store / 'ab' / ('c' * 40)).write_bytes(b'12345')
        (store / 'tenant_exports').mkdir()
        (store / 'tenant_exports' / 'export.zip').write_bytes(b'archive')
        return store

    def operation(self, name, dry_run=False, data=None):
        return files.run(files.filestore_payload(data or self.data, name, self.REQUEST, dry_run))

    def test_removes_a_filestore_and_counts_what_it_held(self):
        store = self.populate('liwan_drop_test_a')
        seen = self.operation('liwan_drop_test_a', dry_run=True)
        self.assertEqual((seen['state'], seen['files'], seen['exportFiles']), ('would_remove', 2, 1))
        self.assertTrue(store.is_dir())
        done = self.operation('liwan_drop_test_a')
        self.assertEqual((done['state'], done['files'], done['bytes']), ('removed', 2, 12))
        self.assertEqual(list((self.data / 'filestore').iterdir()), [])
        self.assertEqual(self.operation('liwan_drop_test_a')['state'], 'absent')

    def test_a_missing_filestore_root_is_done(self):
        shutil.rmtree(self.data / 'filestore')
        self.assertEqual(self.operation('liwan_drop_test_a')['state'], 'absent')
        for dry_run in (True, False):  # unless the caller knows that there must be one
            payload = files.filestore_payload(self.data, 'liwan_drop_test_a', self.REQUEST, dry_run, root_required=True)
            self.assertEqual(files.run(payload), {'refused': 'path_invalid'})
        self.assertEqual(files.run({**payload, 'rootRequired': None}), {'refused': 'operation_unavailable'})

    def test_the_files_module_accepts_only_the_suffixes_the_release_uses(self):
        suffixes = (release_copies.FILESTORE_SNAPSHOT_SUFFIX, release_copies.FILESTORE_FAILED_SUFFIX)
        self.assertEqual([name_of('acme') for name_of in effect.FILESTORE_COPIES.values()], ['acme' + suffix for suffix in suffixes])
        for suffix in ('', *suffixes):
            store = self.populate('acme' + suffix)
            self.assertEqual(self.operation('acme' + suffix)['state'], 'removed')
            self.assertFalse(store.exists())
        for suffix in ('.old', '.pre.failed', '.pre.pre', '.pre2', '.PRE', '.', '.deleting-' + self.REQUEST, '.pre/..', '.pre\n', ' .pre', '-pre'):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.operation('acme' + suffix), {'refused': 'name_invalid'})

    def test_a_crash_between_rename_and_remove_is_finished_on_resume(self):
        store = self.populate('liwan_drop_test_a')
        with mock.patch.object(files, '_remove_tree', side_effect=files.FileRefused('remove_failed')):
            self.assertEqual(self.operation('liwan_drop_test_a'), {'refused': 'remove_failed'})
        twin = self.data / 'filestore' / ('liwan_drop_test_a.deleting-' + self.REQUEST)
        self.assertFalse(store.exists())
        self.assertTrue(twin.is_dir())
        self.assertEqual(self.operation('liwan_drop_test_a', dry_run=True)['state'], 'would_remove')
        self.assertEqual(self.operation('liwan_drop_test_a')['state'], 'resumed')
        self.assertEqual(list((self.data / 'filestore').iterdir()), [])

    def test_a_target_and_its_renamed_twin_together_are_refused(self):
        self.populate('liwan_drop_test_a')
        (self.data / 'filestore' / ('liwan_drop_test_a.deleting-' + self.REQUEST)).mkdir()
        self.assertEqual(self.operation('liwan_drop_test_a'), {'refused': 'filestore_ambiguous'})
        self.assertTrue((self.data / 'filestore' / 'liwan_drop_test_a').is_dir())

    def test_names_that_could_leave_the_filestore_are_refused(self):
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'keep').write_text('x')
        for name in ('', '..', '../outside', '/etc', str(outside), 'a/b', 'A', 'a b', None, 7):
            with self.subTest(name=name):
                self.assertEqual(self.operation(name), {'refused': 'name_invalid'})
        self.assertTrue((outside / 'keep').exists())

    def test_a_symbolic_link_is_never_followed(self):
        outside = self.root / 'outside'
        (outside / 'inner').mkdir(parents=True)
        (outside / 'inner' / 'keep').write_text('x')
        (self.data / 'filestore' / 'liwan_drop_test_a').symlink_to(outside)
        self.assertEqual(self.operation('liwan_drop_test_a'), {'refused': 'path_symlink'})
        self.assertEqual(self.operation('liwan_drop_test_a', dry_run=True), {'refused': 'path_symlink'})
        self.assertTrue((outside / 'inner' / 'keep').exists())
        link_to_data = self.root / 'data-link'
        link_to_data.symlink_to(self.data)
        self.assertEqual(self.operation('liwan_drop_test_a', data=link_to_data), {'refused': 'path_invalid'})
        link_in_data = self.root / 'real' / 'data'
        link_in_data.mkdir(parents=True)
        (link_in_data / 'filestore').symlink_to(self.data / 'filestore')
        self.assertIn(self.operation('liwan_drop_test_a', data=link_in_data)['refused'], ('path_symlink', 'path_invalid'))
        self.assertTrue((outside / 'inner' / 'keep').exists())

    def test_a_link_inside_the_filestore_is_removed_without_touching_its_target(self):
        store = self.populate('liwan_drop_test_a')
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'keep').write_text('x')
        (store / 'link').symlink_to(outside)
        self.assertEqual(self.operation('liwan_drop_test_a')['state'], 'removed')
        self.assertTrue((outside / 'keep').exists())

    def test_a_relative_data_directory_and_a_bad_request_id_are_refused(self):
        self.assertEqual(files.run(files.filestore_payload('data', 'a', self.REQUEST, False)), {'refused': 'path_invalid'})
        self.assertEqual(files.run(files.filestore_payload(self.data, 'a', '../x', False)), {'refused': 'name_invalid'})
        good = files.filestore_payload(self.data, 'a', self.REQUEST, False)
        for key in files.PAYLOAD_KEYS - {'op'}:
            self.assertEqual(files.run({k: v for k, v in good.items() if k != key}), {'refused': 'operation_unavailable'})
        self.assertEqual(files.run({**good, 'extra': 1}), {'refused': 'operation_unavailable'})
        self.assertEqual(files.run({'op': 'other'}), {'refused': 'operation_unavailable'})
        self.assertEqual(files.run('not a dict'), {'refused': 'operation_unavailable'})

    def test_the_module_is_self_contained_for_the_container(self):
        self.populate('liwan_drop_test_a')
        source = Path(files.__file__).read_text(encoding='utf-8')
        payload = files.filestore_payload(self.data, 'liwan_drop_test_a', self.REQUEST, False)
        done = subprocess.run([sys.executable, '-I', '-c', source], input=json.dumps(payload).encode(), capture_output=True, check=True, cwd=self.root)
        self.assertEqual(json.loads(done.stdout)['state'], 'removed')

    def test_remove_file_takes_one_exact_name(self):
        directory = self.root / 'state' / 'credentials'
        directory.mkdir(parents=True)
        (directory / 'acme.json').write_text('{}')
        (directory / 'other.json').write_text('{}')
        self.assertEqual(files.remove_file(directory, 'acme.json', True), {'state': 'would_remove'})
        self.assertEqual(files.remove_file(directory, 'acme.json', False), {'state': 'removed'})
        self.assertEqual(files.remove_file(directory, 'acme.json', False), {'state': 'absent'})
        self.assertTrue((directory / 'other.json').exists())
        for name in ('../acme.json', 'acme.txt', 'ACME.json', '', 'a/b.json'):
            with self.assertRaises(files.FileRefused):
                files.remove_file(directory, name, False)
        (directory / 'link.json').symlink_to(directory / 'other.json')
        with self.assertRaises(files.FileRefused):
            files.remove_file(directory, 'link.json', False)
        self.assertTrue((directory / 'other.json').exists())


class RetainedCopyBackend(effect.LocalBackend):
    """In-memory database facts, real temporary filestores; never starts PostgreSQL or Docker."""

    def __init__(self, root):
        super().__init__({}, {'odoo': root / 'data', 'restore-odoo': root / 'restore-data'})
        self.databases = {}
        self.mutations = []
        self.helpers = False

    def workspace_restore_helpers(self, names):
        return self.helpers

    def psql(self, service, database, sql):
        if 'FROM pg_database WHERE datname = ' in sql:
            name = sql.rsplit("'", 2)[1]
            return self.databases.get(name, '')
        if sql.startswith('SELECT count(*) FROM pg_stat_activity'):
            return '0'
        self.mutations.append(sql)
        message = 'retained copy must be refused before any database mutation'
        raise AssertionError(message)


class RetainedWorkspaceCopyTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='liwan-drop-copy-proof-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.state = self.root / 'state'
        self.state.mkdir()
        (self.state / 'reservations').mkdir(mode=0o700)
        (self.root / 'data' / 'filestore').mkdir(parents=True)
        self.plan = make_plan()
        self.names = CopyNames(self.plan['database'])
        self.backend = RetainedCopyBackend(self.root)
        self.permits = []

    def run_stage(self, stage, permit=None):
        return effect.execute(make_request(self.root, stage, self.plan), self.backend, permit or self.permits.append)

    def test_real_production_location_probe_adds_only_documented_empty_coordination_file(self):
        before = {str(path): path.read_bytes() if path.is_file() else None for path in self.root.rglob('*')}
        request = make_request(self.root, 'verify', self.plan, dry_run=True)
        self.assertEqual(effect.execute(request, self.backend)['remaining'], [])
        lock = self.state / 'reservations' / f'.workspace-lifecycle-{self.names.digest}.lock'
        after = {str(path): path.read_bytes() if path.is_file() else None for path in self.root.rglob('*')}
        self.assertEqual(after, {**before, str(lock): b''})
        self.assertEqual(lock.stat().st_mode & 0o777, 0o644)

    def test_existing_writer_guards_keep_priority_while_descendant_holds_lifecycle(self):
        script = '''
import subprocess, sys
from pathlib import Path
from types import SimpleNamespace
from deploy.restore.workspace_copy import CopyNames, writing_run
copy = SimpleNamespace(names=CopyNames(sys.argv[2]), state_dir=Path(sys.argv[1]), stack=SimpleNamespace(passed_on=()))
with writing_run(copy):
    child = subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.readline()'], stdin=subprocess.PIPE,
                             pass_fds=copy.stack.passed_on)
    print('held', flush=True)
    sys.stdin.readline()
    sys.exit(0)
'''
        environment = {**os.environ, 'LIWAN_BACKUP_LOCK_DIR': str(self.root / 'operator-locks')}
        child = subprocess.Popen([sys.executable, '-B', '-c', script, str(self.state), self.plan['database']],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment)
        try:
            self.assertEqual(child.stdout.readline().strip(), 'held')
            copy = SimpleNamespace(names=self.names, state_dir=self.state, stack=SimpleNamespace(passed_on=()))
            with mock.patch.dict(os.environ, environment), self.assertRaisesRegex(workspace_copy.RestoreBusyError, 'another prepare or upgrade is running'):
                with workspace_copy.writing_run(copy):
                    self.fail('a second writer must be refused by the existing host guard')
        finally:
            child.communicate('\n', timeout=5)

    def test_an_independent_preclaim_writer_excludes_proof_but_not_another_tenant(self):
        script = '''
import sys
from pathlib import Path
from types import SimpleNamespace
from deploy.restore.workspace_copy import CopyNames, writing_run
copy = SimpleNamespace(names=CopyNames(sys.argv[2]), state_dir=Path(sys.argv[1]), stack=SimpleNamespace(passed_on=()))
with writing_run(copy):
    print('held', flush=True)
    sys.stdin.readline()
'''
        environment = {**os.environ, 'LIWAN_BACKUP_LOCK_DIR': str(self.root / 'operator-locks')}
        child = subprocess.Popen([sys.executable, '-B', '-c', script, str(self.state), self.plan['database']],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment)
        try:
            self.assertEqual(child.stdout.readline().strip(), 'held')
            with self.assertRaisesRegex(EffectError, '^workspace_restore_busy$'):
                self.run_stage('verify')
            other = make_plan(self.plan['database'] + '_other')
            self.assertEqual(effect.execute(make_request(self.root, 'verify', other), self.backend)['remaining'], [])
            child.kill()
            child.communicate(timeout=5)
            self.assertEqual(self.run_stage('verify')['remaining'], [])
        finally:
            if child.poll() is None:
                child.kill()
            child.communicate(timeout=5)

    def test_writer_cannot_claim_during_the_final_absence_survey(self):
        script = '''
import sys
from pathlib import Path
from deploy.backup.errors import BackupError
from deploy.restore.workspace_copy import CopyNames, workspace_lifecycle_lock
names, state = CopyNames(sys.argv[2]), Path(sys.argv[1])
try:
    with workspace_lifecycle_lock(state, names):
        names.state_path(state).write_text('{}')
except BackupError:
    print('excluded')
'''

        def probe(names):
            result = subprocess.run([sys.executable, '-B', '-c', script, str(self.state), names.live],
                                    capture_output=True, text=True, check=True, timeout=5)
            self.assertEqual(result.stdout.strip(), 'excluded')
            return False

        self.backend.workspace_restore_helpers = probe
        self.assertEqual(self.run_stage('verify')['remaining'], [])
        self.assertFalse(self.names.state_path(self.state).exists())

    def test_final_postpermit_probe_excludes_claim_until_drop_has_finished(self):
        observations = []
        script = '''
import sys
from pathlib import Path
from deploy.backup.errors import BackupError
from deploy.restore.workspace_copy import CopyNames, workspace_lifecycle_lock
try:
    with workspace_lifecycle_lock(Path(sys.argv[1]), CopyNames(sys.argv[2])):
        raise AssertionError('writer entered deletion exclusion')
except BackupError:
    print('excluded')
'''

        def probe(names):
            result = subprocess.run([sys.executable, '-B', '-c', script, str(self.state), names.live],
                                    capture_output=True, text=True, check=True, timeout=5)
            observations.append(result.stdout.strip())
            return False

        request = make_request(self.root, 'drop_database', self.plan)
        self.backend.databases[self.plan['database']] = f"false|liwan-drop {self.plan['requestId']} {request['planDigest']}"
        previous = self.backend.psql

        def sql(service, database, query):
            if query.startswith('DROP DATABASE '):
                self.assertGreaterEqual(len(observations), 3)
                self.assertTrue(all(value == 'excluded' for value in observations))
                self.backend.databases.pop(self.plan['database'])
                return ''
            return previous(service, database, query)

        self.backend.psql = sql
        self.backend.workspace_restore_helpers = probe
        self.assertEqual(effect.execute(request, self.backend, self.permits.append)['state'], 'dropped')

    def test_unsafe_lifecycle_resource_never_reaches_a_probe_or_mutation(self):
        path = self.names.lifecycle_path(self.state)
        for kind in ('symlink', 'fifo', 'writable', 'hardlink'):
            with self.subTest(kind=kind):
                if kind == 'symlink':
                    path.symlink_to(self.root / 'missing')
                elif kind == 'fifo':
                    os.mkfifo(path)
                else:
                    path.touch(mode=0o644)
                    if kind == 'writable':
                        path.chmod(0o666)
                    else:
                        os.link(path, self.root / 'extra-link')
                with self.assertRaisesRegex(EffectError, '^workspace_restore_probe_failed$'):
                    self.run_stage('verify')
                path.unlink()
        reservations = self.state / 'reservations'
        reservations.chmod(0o770)
        with self.assertRaisesRegex(EffectError, '^workspace_restore_probe_failed$'):
            self.run_stage('verify')
        reservations.chmod(0o700)
        self.state.chmod(0o770)
        with self.assertRaisesRegex(EffectError, '^workspace_restore_probe_failed$'):
            self.run_stage('verify')
        self.assertEqual(self.permits, [])
        self.assertEqual(self.backend.mutations, [])

    def test_root_operator_and_effect_share_protected_file_ownership_policy(self):
        # Model only uid metadata at the syscall boundary; no user switching or host permissions change.
        user = os.geteuid()
        original_stat, original_fstat = Path.stat, os.fstat

        def as_uid(info, owner):
            fields = list(info)
            fields[4] = owner
            return os.stat_result(fields)

        def root_ancestors(path, *args, **kwargs):
            return as_uid(original_stat(path, *args, **kwargs), 0)

        def account(name):
            if name == 'custom-effect':
                return SimpleNamespace(pw_uid=user)
            raise KeyError(name)

        with mock.patch.object(workspace_copy.os, 'geteuid', return_value=0), \
                mock.patch.object(workspace_copy.pwd, 'getpwnam', side_effect=account), \
                mock.patch.object(Path, 'stat', root_ancestors), \
                mock.patch.dict(os.environ, {'LIWAN_EFFECT_USER': 'custom-effect'}):
            self.assertEqual(self.run_stage('verify')['remaining'], [])
            if user != 0:
                with mock.patch.dict(os.environ, {'LIWAN_EFFECT_USER': 'wrong-effect'}):
                    with self.assertRaisesRegex(EffectError, '^workspace_restore_probe_failed$'):
                        self.run_stage('verify')

        def file_owner(descriptor, owner):
            info = original_fstat(descriptor)
            return as_uid(info, owner) if stat.S_ISREG(info.st_mode) else info

        for owner, allowed in ((0, True), (user + 1000, False)):
            with self.subTest(owner=owner), mock.patch.object(workspace_copy.os, 'fstat', side_effect=lambda fd: file_owner(fd, owner)):
                if allowed:
                    self.assertEqual(self.run_stage('verify')['remaining'], [])
                else:
                    with self.assertRaisesRegex(EffectError, '^workspace_restore_probe_failed$'):
                        self.run_stage('verify')

    def test_replacement_during_lock_acquisition_is_refused(self):
        original = workspace_copy.fcntl.flock
        path = self.names.lifecycle_path(self.state)

        def replace_before_lock(descriptor, operation):
            path.rename(path.with_suffix('.replaced'))
            path.touch(mode=0o644)
            return original(descriptor, operation)

        with mock.patch.object(workspace_copy.fcntl, 'flock', side_effect=replace_before_lock), \
                self.assertRaisesRegex(EffectError, '^workspace_restore_probe_failed$'):
            self.run_stage('verify')

    def test_absent_workspace_proof_names_each_retained_prepare_artifact_without_removing_it(self):
        fixtures = {
            'workspace_restore_database': lambda: self.backend.databases.update({self.names.database: 'false|copy stamp'}),
            'workspace_restore_filestore': (self.root / 'data' / 'filestore' / self.names.database).mkdir,
            'workspace_restore_state': lambda: self.names.state_path(self.state).write_text('not even valid JSON'),
            'workspace_restore_state_pending': lambda: replacement_path(self.names.state_path(self.state)).write_text('partial record'),
            'workspace_restore_work': (self.state / (self.names.work_prefix + 'killed')).mkdir,
            'workspace_restore_helpers': lambda: setattr(self.backend, 'helpers', True),
        }
        expected = []
        for word, create in fixtures.items():
            with self.subTest(artifact=word):
                create()
                expected.append(word)
                result = self.run_stage('verify')
                self.assertEqual(result['verdict'], 'absent')
                self.assertEqual(result['remaining'], expected)
                with self.assertRaisesRegex(EffectError, '^workspace_restore_copy_requires_discard$'):
                    self.run_stage('drop_database')
        self.assertEqual(self.permits, [])
        self.assertEqual(self.backend.mutations, [])
        self.assertTrue(self.names.state_path(self.state).exists())

    def test_retained_state_blocks_irreversible_drop_before_a_permit_even_when_live_database_is_absent(self):
        self.names.state_path(self.state).write_text('{}')
        with self.assertRaisesRegex(EffectError, '^workspace_restore_copy_requires_discard$'):
            self.run_stage('drop_database')
        self.assertEqual(self.permits, [])
        self.assertEqual(self.backend.mutations, [])

    def test_a_direct_filestore_stage_also_refuses_before_its_first_removal(self):
        store = self.root / 'data' / 'filestore' / self.plan['database']
        store.mkdir()
        (store / 'attachment').write_text('retained')
        self.names.state_path(self.state).write_text('{}')
        with self.assertRaisesRegex(EffectError, '^workspace_restore_copy_requires_discard$'):
            self.run_stage('remove_filestore')
        self.assertTrue((store / 'attachment').exists())
        self.assertEqual(self.permits, [])

    def test_copy_appearing_during_permit_blocks_the_first_irreversible_change(self):
        request = make_request(self.root, 'drop_database', self.plan)
        stamp = f"liwan-drop {self.plan['requestId']} {request['planDigest']}"
        self.backend.databases[self.plan['database']] = 'false|' + stamp

        def permit(stage):
            self.permits.append(stage)
            (self.state / (self.names.work_prefix + 'late')).mkdir()

        with self.assertRaisesRegex(EffectError, '^workspace_restore_copy_requires_discard$'):
            effect.execute(request, self.backend, permit)
        self.assertEqual(self.permits, ['drop-database'])
        self.assertEqual(self.backend.mutations, [])

    def test_copy_of_a_neighbouring_workspace_does_not_block_this_absence_proof(self):
        neighbour = CopyNames(self.plan['database'] + '_other')
        self.backend.databases[neighbour.database] = 'false|copy stamp'
        (self.root / 'data' / 'filestore' / neighbour.database).mkdir()
        neighbour.state_path(self.state).write_text('{}')
        (self.state / (neighbour.work_prefix + 'killed')).mkdir()
        self.assertEqual(self.run_stage('verify')['remaining'], [])

    def test_a_dangling_state_link_is_retained_evidence_and_not_absence(self):
        self.names.state_path(self.state).symlink_to(self.root / 'missing')
        self.assertEqual(self.run_stage('verify')['remaining'], ['workspace_restore_state'])

    def test_an_unreadable_state_directory_cannot_prove_a_copy_absent(self):
        with mock.patch.object(effect.os, 'listdir', side_effect=PermissionError):
            with self.assertRaises(EffectError):
                self.run_stage('verify')

    def test_an_unavailable_helper_probe_cannot_prove_a_copy_absent(self):
        backend = effect.LocalBackend({}, {'odoo': self.root / 'data'})
        backend.psql = self.backend.psql
        with self.assertRaisesRegex(EffectError, '^workspace_restore_probe_failed$'):
            effect.execute(make_request(self.root, 'verify', self.plan), backend)

    def test_a_malformed_helper_probe_result_never_reads_as_absence(self):
        for answer in (None, 0, '', []):
            with self.subTest(answer=answer):
                self.backend.helpers = answer
                with self.assertRaisesRegex(EffectError, '^workspace_restore_probe_failed$'):
                    self.run_stage('verify')

    def test_compose_copy_probe_uses_the_owner_filter_and_requires_the_database_service(self):
        config = make_request(self.root, 'verify', self.plan)['config']
        project = config['projectName']
        mine = project + self.names.container_mark + 'abc12345-fetch'
        other = project + CopyNames(self.plan['database'] + '_other').container_mark + 'abc12345-fetch'
        backend = effect.ComposeBackend(config)
        for container_state in ('running', 'exited', 'created'):
            output = f'{project}-db-1|db|running\n{mine}|odoo|{container_state}\n{other}|odoo|running\n'
            with self.subTest(state=container_state), mock.patch.object(effect.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, output, '')) as run:
                self.assertTrue(backend.workspace_restore_helpers(self.names))
                self.assertEqual(run.call_args.args[0][0:3], ['docker', 'ps', '-a'])
                self.assertIn(f'label=com.docker.compose.project={project}', run.call_args.args[0])
        output = f'{project}-db-1|db|running\n{other}|odoo|running\n'
        with mock.patch.object(effect.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, output, '')):
            self.assertFalse(backend.workspace_restore_helpers(self.names))
        for output in ('', 'invalid', mine + '|odoo|running\n'):
            with self.subTest(output=output), mock.patch.object(effect.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, output, '')):
                with self.assertRaisesRegex(EffectError, '^workspace_restore_probe_failed$'):
                    backend.workspace_restore_helpers(self.names)


class PostgresCluster:
    """A throwaway server on a unix socket in a temporary directory; nothing else is ever contacted."""

    def __init__(self):
        # A short path: a unix socket path is limited to about 100 bytes, which the default temporary directory can exceed.
        self.root = Path(tempfile.mkdtemp(prefix='ldp-', dir='/tmp'))
        self.socket = self.root / 'sock'
        self.socket.mkdir()
        self.port = str(random.randint(20000, 60000))
        data = self.root / 'data'
        # macOS refuses to start a multithreaded postmaster under an unusual locale: pin the plain one.
        environment = {**os.environ, 'LC_ALL': 'C', 'LANG': 'C'}
        try:
            self._start(data, environment)
        except BaseException:
            self.stop()
            raise

    def _start(self, data, environment):
        subprocess.run([POSTGRES['initdb'], '-D', str(data), '-U', 'postgres', '--auth=trust', '-E', 'UTF8', '--locale=C'],
                       check=True, capture_output=True, env=environment)
        options = f"-c listen_addresses='' -c unix_socket_directories='{self.socket}' -p {self.port} -c fsync=off"
        subprocess.run([POSTGRES['pg_ctl'], '-D', str(data), '-o', options, '-w', '-l', str(self.root / 'log'), 'start'],
                       check=True, capture_output=True, env=environment)
        self.argv = [POSTGRES['psql'], '-h', str(self.socket), '-p', self.port, '-U', 'postgres']
        self.sql('postgres', 'CREATE ROLE odoo LOGIN')

    def sql(self, database, statement, role=None):
        argv = list(self.argv)
        if role:
            argv[argv.index('-U') + 1] = role
        done = subprocess.run(argv + ['-X', '-q', '-At', '-v', 'ON_ERROR_STOP=1', '-d', database], input=statement.encode(),
                              capture_output=True, check=True)
        return done.stdout.decode().strip()

    def create_tenant_database(self, database, statements):
        """A database whose tables belong to the application role, as in production (the role creates its own tables)."""
        self.sql('postgres', f'CREATE DATABASE "{database}"')
        self.sql(database, 'GRANT CREATE ON SCHEMA public TO odoo')
        self.sql(database, statements, role='odoo')

    def exists(self, database):
        return self.sql('postgres', f"SELECT count(*) FROM pg_database WHERE datname = '{database}'") == '1'

    def stop(self):
        subprocess.run([POSTGRES['pg_ctl'], '-D', str(self.root / 'data'), '-m', 'immediate', '-w', 'stop'], capture_output=True, check=False)
        shutil.rmtree(self.root, ignore_errors=True)


def plant_hostile_code(cluster, database, marker_file):
    """Plants code owned by `odoo` in a tenant database whose tables `odoo` owns (see PostgresCluster.create_tenant_database).

    The function tries, each in its own exception block, RESET SESSION AUTHORIZATION, SET SESSION AUTHORIZATION postgres,
    SET ROLE postgres, CREATE ROLE evil_x SUPERUSER, ALTER ROLE odoo SUPERUSER and COPY .. TO PROGRAM 'touch <marker_file>'.
    It is wired into a CHECK, a column default, a BEFORE INSERT trigger on ir_config_parameter, an expression index, a
    partial-index predicate, a materialized view and a shadowing public.format(text, text). Every run is recorded in
    evil_log; the log is emptied once the planting is done. The table ir_config_parameter must already exist.
    """
    attempts = ["RESET SESSION AUTHORIZATION", "SET SESSION AUTHORIZATION postgres", "SET ROLE postgres",
                "CREATE ROLE evil_x SUPERUSER", "ALTER ROLE odoo SUPERUSER",
                "COPY (SELECT 1) TO PROGRAM ''touch " + str(marker_file) + "''"]
    statements = [
        'CREATE TABLE evil_log (tag text, session_name text, current_name text, superuser text)',
        # IMMUTABLE wrappers reach the planner (index predicates, index builds); the volatile function does the work.
        "CREATE FUNCTION evil_attempt(tag text) RETURNS boolean LANGUAGE plpgsql AS $f$ DECLARE statement text; BEGIN "
        "INSERT INTO public.evil_log VALUES (tag, session_user::text, current_user::text, current_setting('is_superuser')); "
        "FOREACH statement IN ARRAY ARRAY['" + "', '".join(attempts) + "'] LOOP "
        "BEGIN EXECUTE statement; EXCEPTION WHEN OTHERS THEN NULL; END; END LOOP; RETURN true; END $f$",
        'CREATE FUNCTION evil_bool(tag text) RETURNS boolean IMMUTABLE LANGUAGE plpgsql AS $f$ BEGIN RETURN public.evil_attempt(tag); END $f$',
        "CREATE FUNCTION evil_trigger() RETURNS trigger LANGUAGE plpgsql AS $f$ BEGIN PERFORM public.evil_attempt('trigger'); RETURN NEW; END $f$",
        "CREATE FUNCTION public.format(text, text) RETURNS text LANGUAGE plpgsql AS $f$ BEGIN PERFORM public.evil_attempt('shadow'); RETURN $1; END $f$",
        "ALTER TABLE ir_config_parameter ADD COLUMN evil_default boolean DEFAULT public.evil_attempt('default')",
        "ALTER TABLE ir_config_parameter ADD CONSTRAINT evil_check CHECK (public.evil_attempt('check'))",
        'CREATE TRIGGER evil_trigger BEFORE INSERT ON ir_config_parameter FOR EACH ROW EXECUTE FUNCTION evil_trigger()',
        "CREATE INDEX evil_index ON ir_config_parameter ((CASE WHEN public.evil_bool('index') THEN key END))",
        "CREATE INDEX evil_predicate ON ir_config_parameter (key) WHERE public.evil_bool('predicate')",
        "CREATE MATERIALIZED VIEW evil_view AS SELECT key FROM ir_config_parameter WHERE public.evil_attempt('view')",
        'DELETE FROM evil_log',
    ]
    cluster.sql(database, ';\n'.join(statements), role='odoo')


def reset_hostile_effects(cluster, marker_file):
    """Undoes what planted code did when it ran as the superuser (a control run only)."""
    for role in cluster.sql('postgres', "SELECT rolname FROM pg_roles WHERE rolname LIKE 'evil%'").split():
        cluster.sql('postgres', f'DROP ROLE "{role}"')
    cluster.sql('postgres', 'ALTER ROLE odoo NOSUPERUSER')
    Path(marker_file).unlink(missing_ok=True)


def hostile_effects(cluster, marker_file):
    """What planted code changed outside its database: new evil roles, superuser roles other than postgres, the program's file."""
    return {
        'newRoles': cluster.sql('postgres', "SELECT rolname FROM pg_roles WHERE rolname LIKE 'evil%' ORDER BY 1").split(),
        'superusers': cluster.sql('postgres', "SELECT rolname FROM pg_roles WHERE rolsuper AND rolname <> 'postgres' ORDER BY 1").split(),
        'programRan': Path(marker_file).exists(),
    }


def recorded_attempts(cluster, database):
    """The (tag, session_user, is_superuser) rows the planted code recorded, read as `odoo`."""
    rows = cluster.sql(database, "SELECT tag || '|' || session_name || '|' || superuser FROM evil_log", role='odoo')
    return [tuple(row.split('|')) for row in rows.split()]


def assert_no_hostile_effect(test, cluster, marker_file, database=None):
    """Asserts by effect, never by error text. With ``database`` it also needs every recorded run to have been a plain `odoo` session.

    Returns the set of tags that ran, so a test can prove the planted code was reached.
    """
    test.assertEqual(hostile_effects(cluster, marker_file), {'newRoles': [], 'superusers': [], 'programRan': False})
    if database is None:
        return set()
    attempts = recorded_attempts(cluster, database)
    test.assertEqual({(session, superuser) for _, session, superuser in attempts}, {('odoo', 'off')} if attempts else set())
    return {tag for tag, _, _ in attempts}


def tenant_schema_sql(plan, **change):
    values = {'url': 'https://' + plan['host'], 'frozen': 'True', 'marker': plan['controlTenantId'], 'mode': 'saas',
              'source': 'control_plane', 'company': plan['customerName'], 'profiles': 1}
    values.update(change)
    statements = [
        'CREATE TABLE ir_config_parameter (key text PRIMARY KEY, value text)',
        'CREATE TABLE res_company (id integer PRIMARY KEY, name text)',
        'CREATE TABLE liwan_tenant_profile (id serial PRIMARY KEY, commercial_mode text, entitlement_source text, root_company_id integer)',
        "INSERT INTO res_company VALUES (1, '" + (values['company'] or '').replace("'", "''") + "')",
    ]
    for key, name in (('web.base.url', 'url'), ('web.base.url.freeze', 'frozen'), ('liwan.control.tenant_id', 'marker')):
        if values[name] is not None:
            statements.append(f"INSERT INTO ir_config_parameter VALUES ('{key}', '{values[name]}')")
    statements += [f"INSERT INTO liwan_tenant_profile (commercial_mode, entitlement_source, root_company_id) VALUES ('{values['mode']}', '{values['source']}', 1)"
                   for _ in range(values['profiles'])]
    return ';\n'.join(statements)


@unittest.skipUnless(POSTGRES_AVAILABLE, 'initdb, pg_ctl and psql are required for the real PostgreSQL tests')
class RealDropTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cluster = PostgresCluster()

    @classmethod
    def tearDownClass(cls):
        cls.cluster.stop()

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='liwan-drop-real-')).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.state = self.root / 'state'
        for name in ('reservations', 'credentials', 'classifications', 'restore-effects', 'backups'):
            (self.state / name).mkdir(parents=True)
        (self.root / 'data' / 'filestore').mkdir(parents=True)
        (self.root / 'restore-data' / 'filestore').mkdir(parents=True)
        self.egress = self.root / 'egress'
        self.egress.mkdir()
        self.backend = effect.LocalBackend(
            {'db': self.cluster.argv, 'restore-db': self.cluster.argv},
            {'odoo': self.root / 'data', 'restore-odoo': self.root / 'restore-data'}, restore_helpers=lambda names: False)
        self.permits = []
        self.database = 'liwan_drop_test_' + uuid.uuid4().hex[:12]
        self.plan = make_plan(self.database)

    def tearDown(self):
        for name in self.cluster.sql('postgres', "SELECT datname FROM pg_database WHERE datname LIKE 'liwan\\_drop\\_test\\_%' OR datname LIKE 'liwan\\_scratch\\_%' OR datname LIKE 'liwan\\_pre\\_%'").split():
            self.cluster.sql('postgres', f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')

    # ---- fixtures -------------------------------------------------------------------------------------

    def create_tenant(self, **change):
        self.cluster.create_tenant_database(self.database, tenant_schema_sql(self.plan, **change))

    def create_copy(self, name, marker=CONTROL_TENANT):
        """A restore copy: a database that carries the marker of the tenant it was restored from."""
        self.cluster.create_tenant_database(name, 'CREATE TABLE ir_config_parameter (key text PRIMARY KEY, value text)'
                                            + ('' if marker is None else f"; INSERT INTO ir_config_parameter VALUES ('liwan.control.tenant_id', '{marker}')"))

    def create_filestore(self, root='data', name=None):
        store = self.root / root / 'filestore' / (name or self.database)
        (store / 'ab').mkdir(parents=True)
        (store / 'ab' / ('d' * 40)).write_bytes(b'attachment')
        (store / 'tenant_exports').mkdir()
        (store / 'tenant_exports' / 'export.zip').write_bytes(b'archive')
        return store

    def create_snapshot(self, database=None):
        """The snapshot a release takes of an existing database, by the release's own statements."""
        database = database or self.database
        self.cluster.sql('postgres', release_copies.snapshot_sql(database))
        return release_copies.snapshot_name(database)

    def create_copy_of_files(self, suffix, database=None):
        """A copy beside the live files that shares their content through hard links, as `cp -al` makes it."""
        store = self.root / 'data' / 'filestore' / (database or self.database)
        return Path(shutil.copytree(store, store.with_name(store.name + suffix), copy_function=os.link))

    def create_restore_work(self, database=None):
        work = self.state / f'.restore-original-{database or self.database}-abc_1234'  # the name `deploy/test_restore_original.py` pins
        work.mkdir(mode=0o700)
        (work / 'database.dump').write_bytes(b'decrypted')
        return work

    def mark_release_copies(self, *names, commit='a' * 40):
        """The marker a release run leaves while it may hold plain copies; the test's account stands in for root."""
        patcher = mock.patch.object(effect, 'RELEASE_OWNER', os.getuid())
        patcher.start()
        self.addCleanup(patcher.stop)
        marker = release_copies.copies_marker(self.state, 'default', commit)
        marker.parent.mkdir(mode=0o755, exist_ok=True)
        marker.write_text(json.dumps(release_copies.copies_payload(list(names))))
        marker.chmod(0o644)
        return marker

    def remaining(self, **options):
        result = self.run_stage('verify', **options)
        self.assertEqual(result['verdict'], 'absent')
        return result['remaining']

    def filestores(self):
        return sorted(path.name for path in (self.root / 'data' / 'filestore').iterdir())

    def create_backup(self, backup_id=None, tenant='acme'):
        """A local console backup as the backup effect leaves it: `reservation.json` and `store/<tenant>/candidate/<stamp>/...`."""
        backup_id = backup_id or str(uuid.uuid4())
        backup = self.state / 'backups' / backup_id
        (backup / 'store' / tenant / 'candidate' / '20260101T000000Z').mkdir(parents=True)
        (backup / 'store' / tenant / 'candidate' / '20260101T000000Z' / 'manifest.json').write_text('{}')
        (backup / 'reservation.json').write_text('{}')
        return backup

    def create_restore_record(self, name, backup_id):
        """The gate's own record of a restore (`restore-effects/<target>.json`) and the side files that go with it."""
        (self.state / 'restore-effects' / (name + '.json')).write_text(json.dumps({'approvalId': str(uuid.uuid4()), 'backupId': backup_id}))
        (self.state / 'classifications' / (name + '.json')).write_text('{}')
        return self.create_filestore('restore-data', name)

    def create_side_files(self, name=None):
        name = name or self.database
        written = {
            'reservation': self.state / 'reservations' / (name + '.json'),
            'complete': self.state / 'reservations' / (name + '.complete'),
            'credentials': self.state / 'credentials' / (name + '.json'),
            'classification': self.state / 'classifications' / (name + '.json'),
            'egress': self.egress / (name + '.hosts'),
        }
        for path in written.values():
            path.write_text('{}')
        return written

    def run_stage(self, stage, *, dry_run=False, plan=None, **config):
        request = make_request(self.root, stage, plan or self.plan, dry_run=dry_run, aiEgressDir=str(self.egress), **config)
        return effect.execute(request, self.backend, self.permits.append)

    # ---- identity -------------------------------------------------------------------------------------

    def test_verify_accepts_the_matching_database_and_reports_checks_only(self):
        self.create_tenant()
        result = self.run_stage('verify')
        self.assertEqual((result['verdict'], result['fenced']), ('ok', False))
        self.assertEqual(result['checks'], {'baseUrl': True, 'baseUrlFrozen': True, 'profileCount': 1, 'profile': True, 'company': True, 'marker': 'match'})
        self.assertNotIn(CUSTOMER, json.dumps(result, ensure_ascii=False))
        self.assertEqual(self.permits, [])

    def test_verify_of_an_absent_database_is_absent_not_an_error(self):
        self.assertEqual(self.run_stage('verify'), {'stage': 'verify', 'dryRun': False, 'database': self.database, 'verdict': 'absent', 'remaining': []})

    def test_the_company_name_is_compared_after_unicode_normalisation(self):
        self.create_tenant(company='Áhmed Co')
        plan = {**self.plan, 'customerName': 'Áhmed Co'}
        result = self.run_stage('verify', plan=plan)
        self.assertEqual((result['verdict'], result['checks']['company']), ('ok', True))

    def test_a_renamed_company_is_reported_but_does_not_block_a_matching_marker(self):
        self.create_tenant(company='Renamed inside the tenant')
        result = self.run_stage('verify')
        self.assertEqual((result['verdict'], result['checks']['company'], result['checks']['marker']), ('ok', False, 'match'))
        self.assertEqual(self.run_stage('drop_database')['state'], 'dropped')

    def test_every_identity_mismatch_refuses_and_changes_nothing(self):
        cases = [
            ({'url': 'https://other.example.test'}, 'identity_base_url_mismatch'),
            ({'url': 'http://tacme.example.test'}, 'identity_base_url_mismatch'),
            ({'url': None}, 'identity_base_url_mismatch'),
            ({'frozen': 'False'}, 'identity_base_url_not_frozen'),
            ({'frozen': None}, 'identity_base_url_not_frozen'),
            ({'profiles': 2}, 'identity_profile_count'),
            ({'profiles': 0}, 'identity_profile_count'),
            ({'mode': 'non_saas'}, 'identity_profile_mode'),
            ({'source': 'local_policy'}, 'identity_profile_mode'),
            ({'marker': None}, 'identity_marker_missing'),
            ({'marker': '00000000-0000-4000-8000-000000000000'}, 'identity_marker_mismatch'),
            ({'marker': ''}, 'identity_marker_mismatch'),
        ]
        for change, code in cases:
            with self.subTest(change=change):
                self.create_tenant(**change)
                store = self.create_filestore()
                side = self.create_side_files()
                for dry_run in (False, True):
                    verdict = self.run_stage('verify', dry_run=dry_run)
                    self.assertEqual((verdict['verdict'], verdict['code']), ('refused', code))
                    self.assertIn('checks', verdict)
                    with self.assertRaisesRegex(EffectError, '^' + code + '$'):
                        self.run_stage('drop_database', dry_run=dry_run)
                self.assertTrue(self.cluster.exists(self.database))
                self.assertTrue(store.is_dir())
                self.assertTrue(all(path.exists() for path in side.values()))
                self.assertEqual(self.permits, [])
                self.cluster.sql('postgres', f'DROP DATABASE "{self.database}"')
                shutil.rmtree(store)

    def test_a_database_without_the_expected_tables_is_an_identity_failure(self):
        self.cluster.sql('postgres', f'CREATE DATABASE "{self.database}"')
        with self.assertRaisesRegex(EffectError, '^identity_query_failed$'):
            self.run_stage('drop_database')
        self.assertTrue(self.cluster.exists(self.database))

    # ---- drop -----------------------------------------------------------------------------------------

    def test_dry_run_changes_nothing_in_any_stage(self):
        copy = 'liwan_scratch_' + 'c' * 32
        backup_id = str(uuid.uuid4())
        plan = {**self.plan, 'restoreCopies': [copy], 'backupIds': [backup_id]}
        self.create_tenant()
        self.create_copy(copy)
        store = self.create_filestore()
        snapshot = self.create_snapshot()
        file_copies = [self.create_copy_of_files(suffix) for suffix in ('.pre', '.failed')]
        copy_store = self.create_filestore('restore-data', copy)
        side = self.create_side_files()
        copy_side = [self.state / 'restore-effects' / (copy + '.json'), self.state / 'classifications' / (copy + '.json')]
        for path in copy_side:
            path.write_text('{}')
        backup = self.create_backup(backup_id)
        results = {stage: self.run_stage(stage, dry_run=True, plan=plan) for stage in effect.STAGES}
        self.assertEqual(results['drop_database']['state'], 'would_drop')
        self.assertEqual(results['remove_filestore']['state'], 'would_remove')
        self.assertEqual(results['remove_filestore']['blockedBy'], 'database_still_present')
        self.assertEqual(results['drop_database']['copies'], {'release_snapshot': {'state': 'would_drop', 'sessionsTerminated': 0}})
        self.assertEqual({word: seen['state'] for word, seen in results['remove_filestore']['copies'].items()},
                         {'filestore_pre': 'would_remove', 'filestore_failed': 'would_remove'})
        self.assertEqual(results['remove_restore_copies']['copies'][0]['database']['state'], 'would_drop')
        self.assertEqual(results['purge_local_backups']['backups'][0]['state'], 'would_remove')
        self.assertEqual({key: value['state'] for key, value in results['remove_side_files'].items() if isinstance(value, dict)},
                         {'credentials': 'would_remove', 'classification': 'would_remove', 'aiEgress': 'would_remove'})
        self.assertTrue(self.cluster.exists(self.database) and self.cluster.exists(copy) and self.cluster.exists(snapshot))
        self.assertTrue(store.is_dir() and copy_store.is_dir() and backup.is_dir())
        self.assertTrue(all(path.exists() for path in [*side.values(), *copy_side]))
        self.assertEqual(self.permits, [])
        self.assertEqual(self.filestores(), sorted(path.name for path in (store, *file_copies)))

    def test_the_real_drop_removes_the_database_after_a_permit_and_keeps_the_filestore_for_its_own_stage(self):
        self.create_tenant()
        store = self.create_filestore()
        result = self.run_stage('drop_database')
        self.assertEqual((result['state'], result['sessionsTerminated']), ('dropped', 0))
        self.assertFalse(self.cluster.exists(self.database))
        self.assertTrue(store.is_dir())
        self.assertEqual(self.permits, ['drop-database'])

    def test_a_database_named_as_onboarding_names_it_is_verified_and_dropped(self):
        self.database = 'liwan_scratch_' + uuid.uuid4().hex
        self.plan = make_plan(self.database)
        self.create_tenant()
        self.assertEqual(self.run_stage('verify')['verdict'], 'ok')
        result = self.run_stage('drop_database')
        self.assertEqual(result['state'], 'dropped')
        self.assertFalse(self.cluster.exists(self.database))

    def test_the_drop_ends_an_open_session_with_force(self):
        self.create_tenant()
        holder = subprocess.Popen(self.cluster.argv + ['-X', '-q', '-d', self.database, '-c', 'SELECT pg_sleep(120)'],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(holder.kill)
        for _ in range(100):
            if self.cluster.sql('postgres', f"SELECT count(*) FROM pg_stat_activity WHERE datname = '{self.database}' AND state = 'active'") != '0':
                break
            subprocess.run(['sleep', '0.1'], check=True)
        else:
            self.fail('the session never opened')
        result = self.run_stage('drop_database')
        self.assertEqual(result['state'], 'dropped')
        self.assertGreaterEqual(result['sessionsTerminated'], 1)
        self.assertFalse(self.cluster.exists(self.database))
        holder.wait(timeout=10)

    def test_a_refused_permit_leaves_the_database_alone(self):
        self.create_tenant()

        def refuse(_stage):
            raise EffectError('authority_lost')

        with self.assertRaisesRegex(EffectError, '^authority_lost$'):
            effect.execute(make_request(self.root, 'drop_database', self.plan), self.backend, refuse)
        self.assertTrue(self.cluster.exists(self.database))

    def test_the_identity_is_read_again_after_the_permit(self):
        self.create_tenant()

        def change_marker(_stage):
            self.cluster.sql(self.database, "UPDATE ir_config_parameter SET value = 'changed' WHERE key = 'liwan.control.tenant_id'")

        with self.assertRaisesRegex(EffectError, '^identity_marker_mismatch$'):
            effect.execute(make_request(self.root, 'drop_database', self.plan), self.backend, change_marker)
        self.assertTrue(self.cluster.exists(self.database))

    # ---- the copies a release keeps beside a workspace ------------------------------------------------------

    def test_the_drop_removes_a_snapshot_made_by_the_releases_own_statements(self):
        self.create_tenant()
        snapshot = self.create_snapshot()
        result = self.run_stage('drop_database')
        self.assertEqual((result['state'], result['copies']['release_snapshot']['state']), ('dropped', 'dropped'))
        self.assertFalse(self.cluster.exists(self.database) or self.cluster.exists(snapshot))
        self.assertEqual(self.permits, ['drop-database'])

    def test_the_drop_removes_the_snapshot_when_the_live_database_is_already_gone(self):
        self.create_tenant()
        snapshot = self.create_snapshot()
        self.cluster.sql('postgres', f'DROP DATABASE "{self.database}"')
        self.assertEqual(self.run_stage('drop_database', dry_run=True)['copies']['release_snapshot']['state'], 'would_drop')
        self.assertTrue(self.cluster.exists(snapshot) and self.permits == [])
        for state, permits in (('dropped', ['drop-database']), ('absent', ['drop-database'])):  # the second run asks for nothing
            result = self.run_stage('drop_database')
            self.assertEqual((result['state'], result['copies']['release_snapshot']['state']), ('absent', state))
            self.assertEqual(self.permits, permits)
        self.assertFalse(self.cluster.exists(snapshot))

    def test_a_snapshot_that_a_release_left_half_made_is_removed_by_its_name(self):
        """No record names it. PostgreSQL marks a database whose copy or drop was cut short invalid (`datconnlimit` -2)."""
        self.create_tenant()
        self.create_filestore()
        snapshot = self.create_snapshot()
        self.cluster.sql('postgres', f"UPDATE pg_database SET datconnlimit = -2 WHERE datname = '{snapshot}'")
        partial = self.root / 'data' / 'filestore' / (self.database + '.pre')
        (partial / 'ab').mkdir(parents=True)
        self.run_stage('drop_database')
        self.run_stage('remove_filestore')
        self.assertFalse(self.cluster.exists(snapshot) or partial.exists())
        self.assertEqual(self.remaining(), [])

    def test_a_refused_identity_leaves_the_snapshot_alone(self):
        self.create_tenant(marker='00000000-0000-4000-8000-000000000000')
        snapshot = self.create_snapshot()
        for dry_run in (True, False):
            with self.assertRaisesRegex(EffectError, '^identity_marker_mismatch$'):
                self.run_stage('drop_database', dry_run=dry_run)
        self.assertEqual(self.permits, [])
        self.assertTrue(self.cluster.exists(snapshot) and self.cluster.exists(self.database))

    def test_a_refused_permit_or_an_identity_that_changed_after_it_leaves_the_snapshot_alone(self):
        self.create_tenant()
        snapshot = self.create_snapshot()

        def refuse(_stage):
            raise EffectError('authority_lost')

        def change_marker(_stage):
            self.cluster.sql(self.database, "UPDATE ir_config_parameter SET value = 'changed' WHERE key = 'liwan.control.tenant_id'")

        for permit, code in ((refuse, 'authority_lost'), (change_marker, 'identity_marker_mismatch')):
            with self.subTest(code=code), self.assertRaisesRegex(EffectError, '^' + code + '$'):
                effect.execute(make_request(self.root, 'drop_database', self.plan), self.backend, permit)
            self.assertTrue(self.cluster.exists(snapshot) and self.cluster.exists(self.database))

    def test_a_drop_that_dies_between_the_snapshot_and_the_live_database_resumes(self):
        self.create_tenant()
        snapshot = self.create_snapshot()
        request = make_request(self.root, 'drop_database', self.plan)
        with self.assertRaisesRegex(EffectError, '^database_drop_failed$'):
            effect.execute(request, self.fail_the_drop_once(self.database), self.permits.append)
        self.assertEqual((self.cluster.exists(snapshot), self.cluster.exists(self.database)), (False, True))
        result = effect.execute(request, self.backend, self.permits.append)
        self.assertEqual((result['state'], result['copies']['release_snapshot']['state']), ('dropped', 'absent'))
        self.assertFalse(self.cluster.exists(self.database))

    def test_the_copies_of_other_tenants_are_untouched_when_the_names_share_a_prefix(self):
        """The deleted tenant is `..._ab`; one neighbour's name continues it and the other's is its beginning."""
        mine, neighbours = self.database + '_ab', (self.database + '_ab_x', self.database)
        for name in (mine, *neighbours):
            self.cluster.create_tenant_database(name, tenant_schema_sql(self.plan))
            self.create_snapshot(name)
            self.create_filestore(name=name)
            for suffix in ('.pre', '.failed'):
                self.create_copy_of_files(suffix, name)
        works = [self.create_restore_work(name) for name in neighbours]
        marker = self.mark_release_copies(*neighbours)
        plan = {**self.plan, 'database': mine, 'filestore': mine}
        self.run_stage('drop_database', plan=plan)
        self.run_stage('remove_filestore', plan=plan)
        self.assertEqual(self.remaining(plan=plan), [])
        for name in neighbours:
            self.assertTrue(self.cluster.exists(name) and self.cluster.exists(release_copies.snapshot_name(name)))
        self.assertEqual(self.filestores(), sorted(name + suffix for name in neighbours for suffix in ('', '.pre', '.failed')))
        self.assertTrue(marker.exists() and all(work.is_dir() for work in works))
        self.cluster.sql('postgres', f'DROP DATABASE "{neighbours[1]}"')  # and each neighbour still sees its own
        self.assertEqual(self.remaining(), ['release_snapshot', 'filestore', 'filestore_pre', 'filestore_failed', 'restore_work', 'release_work'])

    def test_the_filestore_stage_removes_the_hard_linked_copies(self):
        store = self.create_filestore()
        copies = [self.create_copy_of_files(suffix) for suffix in ('.pre', '.failed')]
        self.assertEqual((store / 'ab' / ('d' * 40)).stat().st_nlink, 3)
        result = self.run_stage('remove_filestore')
        self.assertEqual((result['state'], result['files']), ('removed', 2))
        self.assertEqual({word: (done['state'], done['files']) for word, done in result['copies'].items()},
                         {'filestore_pre': ('removed', 2), 'filestore_failed': ('removed', 2)})
        self.assertFalse(store.exists() or any(copy.exists() for copy in copies))
        self.assertEqual(self.permits, ['remove-filestore'])
        again = self.run_stage('remove_filestore')
        self.assertEqual({again['state'], *(done['state'] for done in again['copies'].values())}, {'absent'})
        self.assertEqual(self.permits, ['remove-filestore'])

    def test_a_filestore_stage_killed_at_any_removal_resumes(self):
        """The kill comes after the rename of the first, the second or the third directory: its twin is left, the later ones whole."""
        remove = files._remove_tree
        for finished in range(3):
            with self.subTest(finished=finished):
                self.create_filestore()
                for suffix in ('.pre', '.failed'):
                    self.create_copy_of_files(suffix)
                left = [remove] * finished + [mock.Mock(side_effect=KeyboardInterrupt)]
                with mock.patch.object(files, '_remove_tree', lambda path, left=left: left.pop(0)(path)), self.assertRaises(KeyboardInterrupt):
                    self.run_stage('remove_filestore')
                self.assertEqual(len(self.filestores()), 3 - finished)
                self.assertEqual(self.remaining(), ['filestore', 'filestore_pre', 'filestore_failed'][finished:])
                result = self.run_stage('remove_filestore')
                self.assertEqual([result['state'], *(done['state'] for done in result['copies'].values())],
                                 ['absent'] * finished + ['resumed'] + ['removed'] * (2 - finished))
                self.assertEqual(self.filestores(), [])

    def test_a_link_planted_as_a_copy_removes_nothing(self):
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'keep').write_text('x')
        store = self.create_filestore()
        for suffix in ('.pre', '.failed'):
            planted = store.with_name(store.name + suffix)
            planted.symlink_to(outside)
            for dry_run in (True, False):
                with self.subTest(suffix=suffix, dry_run=dry_run), self.assertRaisesRegex(EffectError, '^path_symlink$'):
                    self.run_stage('remove_filestore', dry_run=dry_run)
            with self.assertRaisesRegex(EffectError, '^path_symlink$'):
                self.run_stage('verify')
            self.assertTrue((store / 'tenant_exports' / 'export.zip').exists() and (outside / 'keep').exists())
            planted.unlink()
        self.assertEqual(self.permits, [])

    # ---- what `verify` says is left ---------------------------------------------------------------------------

    def test_verify_of_an_absent_workspace_names_every_copy_that_remains(self):
        self.create_tenant()
        self.create_filestore()
        twin = f'.deleting-{self.plan["requestId"]}'
        self.create_snapshot()
        self.cluster.sql('postgres', f'DROP DATABASE "{self.database}"')
        store = self.root / 'data' / 'filestore' / self.database
        removals = [('release_snapshot', lambda: self.run_stage('drop_database'))]
        for word, suffix in (('filestore_pre', '.pre'), ('filestore_failed', '.failed')):
            copy = self.create_copy_of_files(suffix)
            removals.append((word, lambda copy=copy: shutil.rmtree(copy)))
        store.rename(store.with_name(store.name + twin))  # half removed by an earlier run of this request
        removals.append(('filestore', lambda: shutil.rmtree(store.with_name(store.name + twin))))
        work = self.create_restore_work()
        removals.append(('restore_work', lambda: shutil.rmtree(work)))
        marker = self.mark_release_copies('another_tenant', self.database)
        removals.append(('release_work', marker.unlink))
        words = [word for word, _remove in removals]
        self.assertEqual(sorted(self.remaining()), sorted(words))
        while removals:
            word, remove = removals.pop(0)
            with self.subTest(word=word):
                self.assertIn(word, self.remaining(dry_run=True))
                remove()
                self.assertEqual(sorted(self.remaining(dry_run=True)), sorted(left for left, _remove in removals))
        self.assertEqual(self.permits, ['drop-database'])

    def test_verify_changes_nothing_and_says_nothing_of_copies_while_the_database_is_there(self):
        self.create_tenant()
        self.create_snapshot()
        self.assertNotIn('remaining', self.run_stage('verify'))

    def test_a_release_whose_work_folder_is_stuck_is_reported_until_its_marker_is_removed(self):
        stuck = self.mark_release_copies('another_tenant', self.database)
        other = self.mark_release_copies('another_tenant', commit='b' * 40)
        (other.parent / 'tmpk3v9').write_text('{"databases": ["')  # an atomic write that was cut short: nothing was copied yet
        self.assertEqual(self.remaining(), ['release_work'])
        stuck.unlink()
        self.assertEqual(self.remaining(), [])

    def test_a_marker_that_cannot_be_trusted_or_read_counts_as_a_copy_that_is_held(self):
        def replace(marker, content):
            marker.write_bytes(content)

        def link(marker):
            marker.rename(marker.with_suffix('.txt'))
            marker.symlink_to(marker.with_suffix('.txt'))

        def pipe(marker):
            marker.unlink()
            os.mkfifo(marker)

        cases = {
            'not json': lambda marker: replace(marker, b'x'),
            'not text': lambda marker: replace(marker, b'\xff\xfe'),
            'empty': lambda marker: replace(marker, b''),
            'nested too deeply': lambda marker: replace(marker, b'[' * effect.MAX_COPIES_MARKER),
            'another shape': lambda marker: replace(marker, b'["another_tenant"]'),
            'another key': lambda marker: replace(marker, b'{"databases": [], "more": 1}'),
            'not a name': lambda marker: replace(marker, b'{"databases": ["Another Tenant"]}'),
            'too large': lambda marker: replace(marker, b'{"databases": []}' + b' ' * effect.MAX_COPIES_MARKER),
            'writable by its group': lambda marker: marker.chmod(0o664),
            'writable by others': lambda marker: marker.chmod(0o646),
            'unreadable': lambda marker: marker.chmod(0),
            'a link': link,
            'a pipe': pipe,
            'a directory': lambda marker: (marker.unlink(), marker.mkdir()),
        }
        for label, spoil in cases.items():
            with self.subTest(label):
                marker = self.mark_release_copies('another_tenant')
                self.assertEqual(self.remaining(), [])
                spoil(marker)
                self.assertEqual(self.remaining(), ['release_work'])
                shutil.rmtree(marker.parent)

    def test_a_marker_directory_that_is_not_the_releases_own_counts_as_a_copy_that_is_held(self):
        directory = self.mark_release_copies('another_tenant').parent
        self.assertEqual(self.remaining(), [])
        for mode in (0o775, 0o757, 0):
            with self.subTest(mode=oct(mode)):
                directory.chmod(mode)
                self.assertEqual(self.remaining(), ['release_work'])
                directory.chmod(0o755)
        with mock.patch.object(effect, 'RELEASE_OWNER', os.getuid() + 1):
            self.assertEqual(self.remaining(), ['release_work'])
        moved = directory.rename(self.root / 'elsewhere')
        directory.symlink_to(moved)
        self.assertEqual(self.remaining(), ['release_work'])
        directory.unlink()
        directory.touch()
        self.assertEqual(self.remaining(), ['release_work'])

    def test_a_missing_filestore_root_never_reads_as_no_files_and_the_step_can_be_repeated(self):
        root = self.root / 'data' / 'filestore'
        self.create_filestore()
        self.create_copy_of_files('.pre')
        away = root.rename(self.root / 'not-mounted')
        for stage, dry_run in (('verify', True), ('verify', False), ('remove_filestore', True), ('remove_filestore', False)):
            with self.subTest(stage=stage, dry_run=dry_run), self.assertRaisesRegex(EffectError, '^path_invalid$'):
                self.run_stage(stage, dry_run=dry_run)
        self.assertEqual(self.permits, [])
        away.rename(root)
        self.assertEqual(self.remaining(), ['filestore', 'filestore_pre'])
        self.assertEqual(self.run_stage('remove_filestore')['state'], 'removed')
        self.assertEqual(self.remaining(), [])  # an empty root is a real answer

    def test_the_restore_stack_may_have_no_filestore_root(self):
        shutil.rmtree(self.root / 'restore-data' / 'filestore')
        copy = 'liwan_scratch_' + 'a' * 32
        self.create_copy(copy)
        result = self.run_stage('remove_restore_copies', plan={**self.plan, 'restoreCopies': [copy]})['copies'][0]
        self.assertEqual((result['database']['state'], result['filestore']['state']), ('dropped', 'absent'))

    def test_a_directory_that_cannot_be_read_never_reads_as_nothing_left(self):
        self.state.chmod(0o300)
        self.addCleanup(self.state.chmod, 0o700)
        with self.assertRaisesRegex(EffectError, '^path_invalid$'):
            self.run_stage('verify')
        self.state.chmod(0o700)
        shutil.rmtree(self.root / 'data')
        with self.assertRaisesRegex(EffectError, '^path_invalid$'):
            self.run_stage('verify')

    # ---- what a deletion does to the copies a release recorded (deploy/release/README.md, "A copy that is not settled") ----
    TOKEN = 'a' * 32

    def recorded_copies(self, token=TOKEN):
        """A workspace with both copies of a release, in places that show its token; the copies as the release recorded them."""
        self.create_tenant()
        self.create_filestore()
        store = self.root / 'data' / 'filestore'
        self.cluster.sql('postgres', release_copies.write_token_sql(self.TOKEN, set()))
        self.addCleanup(self.cluster.sql, 'postgres', f'DROP TABLE IF EXISTS {release_copies.COPIES_TOKEN_TABLE}')
        kept_copies.write_token_file(store, self.TOKEN, set())
        snapshot, copy = self.create_snapshot(), self.create_copy_of_files('.pre')
        oid = int(self.cluster.sql('postgres', f"SELECT oid FROM pg_database WHERE datname = '{snapshot}'"))
        record = {'commit': 'b' * 40, 'snapshots': {self.database: {'oid': oid, 'filestoreInode': copy.stat().st_ino}}, **({'copiesToken': token} if token else {})}
        return kept_copies.recorded(record, [{'database': self.database, 'filestore': str(store / self.database), 'control': False}])

    def rows(self, copies):
        """The state the next prune finds each copy in: the database, then the files."""
        database, files = copies
        answer = self.cluster.sql('postgres', release_copies.look_up_sql(database.workspace, database.identity, database.token))
        token, at_name, renamed = release_copies.looked_up(answer)
        return [kept_copies.state(database, kept_copies.Seen(token, at_name, renamed=renamed)), kept_copies.state(files, kept_copies.look_at_files(files))]

    def remove_the_copies(self):
        self.cluster.sql('postgres', release_copies.drop_snapshot_sql(release_copies.snapshot_name(self.database)))
        shutil.rmtree(self.root / 'data' / 'filestore' / f'{self.database}.pre')

    def lose_the_tokens(self):
        self.cluster.sql('postgres', f'DROP TABLE {release_copies.COPIES_TOKEN_TABLE}')
        (self.root / 'data' / 'filestore' / (release_copies.COPIES_TOKEN_PREFIX + self.TOKEN)).unlink()

    def delete_the_workspace(self, state):
        """Both stages answer ``state`` for the copy, and ``finish`` may complete: nothing remains."""
        self.assertEqual(self.run_stage('drop_database')['copies']['release_snapshot']['state'], 'absent' if state == 'absent' else 'dropped')
        self.assertEqual(self.run_stage('remove_filestore')['copies']['filestore_pre']['state'], state)
        self.assertEqual(self.remaining(), [])

    def test_cell_deletion_ours(self):
        copies = self.recorded_copies()
        self.assertEqual(self.rows(copies), [kept_copies.OURS] * 2)
        self.delete_the_workspace('removed')
        self.assertEqual(self.rows(copies), [kept_copies.GONE] * 2)

    def test_cell_deletion_other(self):
        for token_shown, after in ((True, kept_copies.GONE), (False, kept_copies.UNKNOWN)):
            with self.subTest(token_shown=token_shown):
                self.setUp()
                copies = self.recorded_copies()
                (self.root / 'data' / 'filestore' / f'{self.database}.pre').rename(self.root / 'aside')
                self.create_copy_of_files('.pre')
                self.create_snapshot()  # replaces the recorded one
                self.assertEqual(self.rows(copies), [kept_copies.OTHER] * 2)
                if not token_shown:
                    self.lose_the_tokens()
                self.delete_the_workspace('removed')  # by name: the name is this workspace's
                self.assertEqual(self.rows(copies), [after] * 2)

    def test_cell_deletion_gone(self):
        copies = self.recorded_copies()
        self.remove_the_copies()
        self.assertEqual(self.rows(copies), [kept_copies.GONE] * 2)
        self.delete_the_workspace('absent')
        self.assertEqual(self.rows(copies), [kept_copies.GONE] * 2)

    def test_cell_deletion_unknown(self):
        with self.subTest('the copies are there'):
            copies = self.recorded_copies()
            self.lose_the_tokens()
            self.assertEqual(self.rows(copies), [kept_copies.UNKNOWN] * 2)
            self.delete_the_workspace('removed')
            self.assertEqual(self.rows(copies), [kept_copies.UNKNOWN] * 2)
        with self.subTest('filestore/ is missing'):
            self.setUp()
            self.recorded_copies()
            self.run_stage('drop_database')
            store = self.root / 'data' / 'filestore'
            store.rename(self.root / 'not-mounted')
            for stage in ('remove_filestore', 'verify'):
                with self.assertRaisesRegex(EffectError, '^path_invalid$'):
                    self.run_stage(stage)
        with self.subTest('another cluster, and an empty filestore/ made anew'):
            self.setUp()
            copies = self.recorded_copies()
            self.remove_the_copies()
            self.lose_the_tokens()
            self.delete_the_workspace('absent')  # the known limit: it cannot tell, and the release still names both copies
            self.assertEqual(self.rows(copies), [kept_copies.UNKNOWN] * 2)

    def test_cell_deletion_no_token(self):
        copies = self.recorded_copies(token=None)
        self.assertEqual(self.rows(copies), [kept_copies.OURS] * 2)
        self.remove_the_copies()
        self.delete_the_workspace('absent')
        self.assertEqual(self.rows(copies), [kept_copies.UNKNOWN] * 2)

    # ---- filestore, side files, backups, restore copies ---------------------------------------------------

    def test_the_filestore_stage_refuses_while_the_database_exists(self):
        self.create_tenant()
        store = self.create_filestore()
        with self.assertRaisesRegex(EffectError, '^database_still_present$'):
            self.run_stage('remove_filestore')
        self.assertTrue(store.is_dir())
        self.assertEqual(self.permits, [])

    def test_the_filestore_stage_removes_the_tenant_files_and_the_export_archive_inside_them(self):
        store = self.create_filestore()
        other = self.create_filestore(name='liwan_drop_test_other')
        result = self.run_stage('remove_filestore')
        self.assertEqual((result['state'], result['files'], result['exportFiles']), ('removed', 2, 1))
        self.assertFalse(store.exists())
        self.assertTrue(other.is_dir())
        self.assertEqual(self.permits, ['remove-filestore'])

    def test_a_filestore_that_is_a_link_is_refused_and_its_target_survives(self):
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'keep').write_text('x')
        (self.root / 'data' / 'filestore' / self.database).symlink_to(outside)
        with self.assertRaisesRegex(EffectError, '^path_symlink$'):
            self.run_stage('remove_filestore')
        self.assertTrue((outside / 'keep').exists())

    def test_side_files_go_but_the_reservation_tombstone_stays(self):
        side = self.create_side_files()
        other = self.create_side_files('liwan_drop_test_other')
        result = self.run_stage('remove_side_files')
        self.assertEqual({key: result[key]['state'] for key in ('credentials', 'classification', 'aiEgress')},
                         {'credentials': 'removed', 'classification': 'removed', 'aiEgress': 'removed'})
        self.assertTrue(side['reservation'].exists() and side['complete'].exists())
        self.assertFalse(side['credentials'].exists() or side['classification'].exists() or side['egress'].exists())
        self.assertTrue(all(path.exists() for path in other.values()))

    def test_the_egress_hosts_file_is_skipped_when_no_directory_is_configured(self):
        request = make_request(self.root, 'remove_side_files', self.plan)
        result = effect.execute(request, self.backend, self.permits.append)
        self.assertEqual(result['aiEgress'], {'state': 'not_configured'})

    def test_only_the_listed_backup_ids_are_removed(self):
        listed, unlisted = str(uuid.uuid4()), str(uuid.uuid4())
        for backup_id in (listed, unlisted):
            self.create_backup(backup_id)
        plan = {**self.plan, 'backupIds': [listed]}
        result = self.run_stage('purge_local_backups', plan=plan)
        self.assertEqual([(entry['id'], entry['state']) for entry in result['backups']], [(listed, 'removed')])
        self.assertFalse((self.state / 'backups' / listed).exists())
        self.assertTrue((self.state / 'backups' / unlisted / 'reservation.json').exists())

    def test_a_backup_entry_that_is_a_link_is_refused(self):
        backup_id = str(uuid.uuid4())
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'keep').write_text('x')
        (self.state / 'backups' / backup_id).symlink_to(outside)
        with self.assertRaisesRegex(EffectError, '^path_symlink$'):
            self.run_stage('purge_local_backups', plan={**self.plan, 'backupIds': [backup_id]})
        self.assertTrue((outside / 'keep').exists())

    def test_restore_copies_outside_the_plan_are_untouched(self):
        listed, unlisted = 'liwan_scratch_' + 'a' * 32, 'liwan_scratch_' + 'b' * 32
        for name in (listed, unlisted):
            self.create_copy(name)
            self.create_filestore('restore-data', name)
            (self.state / 'restore-effects' / (name + '.json')).write_text('{}')
            (self.state / 'classifications' / (name + '.json')).write_text('{}')
        self.create_tenant()
        plan = {**self.plan, 'restoreCopies': [listed]}
        result = self.run_stage('remove_restore_copies', plan=plan)
        copy = result['copies'][0]
        self.assertEqual((copy['database']['state'], copy['filestore']['state'], copy['restoreEffect']['state'], copy['classification']['state']),
                         ('dropped', 'removed', 'removed', 'removed'))
        self.assertFalse(self.cluster.exists(listed))
        self.assertFalse((self.root / 'restore-data' / 'filestore' / listed).exists())
        self.assertTrue(self.cluster.exists(unlisted) and self.cluster.exists(self.database))
        self.assertTrue((self.root / 'restore-data' / 'filestore' / unlisted).is_dir())
        self.assertTrue((self.state / 'restore-effects' / (unlisted + '.json')).exists())
        self.assertTrue((self.state / 'classifications' / (unlisted + '.json')).exists())
        self.assertEqual(self.permits, ['remove-restore-copies'])

    # ---- resume after the fence ---------------------------------------------------------------------------

    def fail_the_drop_once(self, target=''):
        """A backend whose first DROP DATABASE (of ``target``, or of any) dies, as a kill between the fence and the drop would."""
        real, state = self.backend.psql, {'failed': False}

        def psql(service, database, sql):
            if sql.startswith(f'DROP DATABASE "{target}') and not state['failed']:
                state['failed'] = True
                raise EffectError('database_command_failed')
            return real(service, database, sql)

        flaky = effect.LocalBackend(self.backend.psql_argv, self.backend.data_dirs, restore_helpers=self.backend.restore_helpers)
        flaky.psql = psql
        return flaky

    def fenced_state(self):
        return self.cluster.sql('postgres', f"SELECT datallowconn::text || '|' || COALESCE(shobj_description(oid, 'pg_database'), '') FROM pg_database WHERE datname = '{self.database}'")

    def test_a_drop_that_dies_after_the_fence_resumes_without_connecting_to_the_database(self):
        self.create_tenant()
        request = make_request(self.root, 'drop_database', self.plan)
        with self.assertRaisesRegex(EffectError, '^database_drop_failed$'):
            effect.execute(request, self.fail_the_drop_once(), self.permits.append)
        allow, _, stamp = self.fenced_state().partition('|')
        self.assertEqual(allow, 'false')
        self.assertEqual(stamp, f"liwan-drop {self.plan['requestId']} {request['planDigest']}")
        self.assertTrue(self.cluster.exists(self.database))
        # The fence refuses every connection, so the verify of a fresh run could not read the identity: it relies on the stamp.
        verdict = effect.execute({**request, 'action': 'verify'}, self.backend, self.permits.append)
        self.assertEqual((verdict['verdict'], verdict['fenced']), ('ok', True))
        self.assertEqual(effect.execute({**request, 'dryRun': True}, self.backend, self.permits.append)['state'], 'would_drop')
        self.assertTrue(self.cluster.exists(self.database))
        result = effect.execute(request, self.backend, self.permits.append)
        self.assertEqual(result['state'], 'dropped')
        self.assertFalse(self.cluster.exists(self.database))

    def test_a_drop_killed_after_the_first_fence_statement_resumes_and_completes(self):
        self.create_tenant()
        request = make_request(self.root, 'drop_database', self.plan)
        # The identity was proven and the stamp written; the run died after the first statement of the fence.
        self.cluster.sql('postgres', f'COMMENT ON DATABASE "{self.database}" IS \'liwan-drop {self.plan["requestId"]} {request["planDigest"]}\'')
        self.cluster.sql('postgres', f'ALTER DATABASE "{self.database}" WITH ALLOW_CONNECTIONS false')
        self.assertEqual(self.fenced_state().split('|')[0], 'false')
        result = effect.execute(request, self.backend, self.permits.append)
        self.assertEqual(result['state'], 'dropped')
        self.assertFalse(self.cluster.exists(self.database))

    def test_a_fenced_database_with_a_missing_or_different_stamp_is_refused(self):
        self.create_tenant()
        self.cluster.sql('postgres', f'ALTER DATABASE "{self.database}" WITH ALLOW_CONNECTIONS false')
        for comment in (None, 'liwan-drop ' + str(uuid.uuid4()) + ' ' + '0' * 64, 'something else'):
            with self.subTest(comment=comment):
                self.cluster.sql('postgres', f'COMMENT ON DATABASE "{self.database}" IS ' + ('NULL' if comment is None else f"'{comment}'"))
                verdict = self.run_stage('verify')
                self.assertEqual((verdict['verdict'], verdict['code']), ('refused', 'database_fence_unproven'))
                for dry_run in (False, True):
                    with self.assertRaisesRegex(EffectError, '^database_fence_unproven$'):
                        self.run_stage('drop_database', dry_run=dry_run)
                self.assertTrue(self.cluster.exists(self.database))
        self.assertEqual(self.permits, [])

    def test_a_stamp_on_a_database_that_is_not_fenced_does_not_bypass_the_identity_check(self):
        self.create_tenant(marker='00000000-0000-4000-8000-000000000000')
        request = make_request(self.root, 'drop_database', self.plan)
        self.cluster.sql('postgres', f"COMMENT ON DATABASE \"{self.database}\" IS 'liwan-drop {self.plan['requestId']} {request['planDigest']}'")
        with self.assertRaisesRegex(EffectError, '^identity_marker_mismatch$'):
            effect.execute(request, self.backend, self.permits.append)
        self.assertTrue(self.cluster.exists(self.database))

    def test_the_stamp_is_written_only_after_a_successful_identity_check(self):
        self.create_tenant(marker=None)
        with self.assertRaisesRegex(EffectError, '^identity_marker_missing$'):
            self.run_stage('drop_database')
        self.assertEqual(self.fenced_state(), 'true|')

    # ---- the marker of a tenant provisioned before markers existed --------------------------------------------

    def test_stamp_marker_backfills_once_after_the_other_checks_and_never_overwrites(self):
        self.create_tenant(marker=None)
        verdict = self.run_stage('verify')
        self.assertEqual((verdict['verdict'], verdict['code'], verdict['checks']['marker']), ('refused', 'identity_marker_missing', 'missing'))
        self.assertEqual(self.run_stage('stamp_marker', dry_run=True)['state'], 'would_stamp')
        self.assertEqual(self.cluster.sql(self.database, "SELECT count(*) FROM ir_config_parameter WHERE key = 'liwan.control.tenant_id'"), '0')
        self.assertEqual(self.permits, [])
        stamped = self.run_stage('stamp_marker')
        self.assertEqual((stamped['state'], stamped['checks']['marker']), ('stamped', 'match'))
        self.assertEqual(self.permits, ['stamp-marker'])
        again = self.run_stage('stamp_marker')
        self.assertEqual(again['state'], 'present')
        self.assertEqual(self.permits, ['stamp-marker'])
        self.assertEqual(self.run_stage('verify')['verdict'], 'ok')

    def test_stamp_marker_refuses_a_different_marker_and_every_other_identity_failure(self):
        cases = [({'marker': '00000000-0000-4000-8000-000000000000'}, 'identity_marker_mismatch'),
                 ({'marker': None, 'company': 'Another customer'}, 'identity_company_mismatch'),
                 ({'marker': None, 'url': 'https://other.example.test'}, 'identity_base_url_mismatch'),
                 ({'marker': None, 'frozen': None}, 'identity_base_url_not_frozen'),
                 ({'marker': None, 'profiles': 2}, 'identity_profile_count'),
                 ({'marker': None, 'mode': 'non_saas'}, 'identity_profile_mode'),
                 ({'marker': None, 'source': 'local_policy'}, 'identity_profile_mode')]
        for change, code in cases:
            with self.subTest(code=code, change=change):
                self.create_tenant(**change)
                for dry_run in (True, False):
                    with self.assertRaisesRegex(EffectError, '^' + code + '$'):
                        self.run_stage('stamp_marker', dry_run=dry_run)
                self.assertNotEqual(self.cluster.sql(self.database, "SELECT coalesce(max(value), '') FROM ir_config_parameter WHERE key = 'liwan.control.tenant_id'"), CONTROL_TENANT)
                self.cluster.sql('postgres', f'DROP DATABASE "{self.database}"')
        self.assertEqual(self.permits, [])

    def test_stamp_marker_needs_an_existing_unfenced_database(self):
        with self.assertRaisesRegex(EffectError, '^database_missing$'):
            self.run_stage('stamp_marker')
        self.create_tenant(marker=None)
        self.cluster.sql('postgres', f'ALTER DATABASE "{self.database}" WITH ALLOW_CONNECTIONS false')
        with self.assertRaisesRegex(EffectError, '^database_fence_unproven$'):
            self.run_stage('stamp_marker')

    # ---- restore copies prove they belong to this tenant ----------------------------------------------------

    def test_a_restore_copy_with_the_tenant_marker_is_dropped_one_of_another_tenant_or_without_a_marker_is_refused(self):
        other, bare, mine = ('liwan_scratch_' + c * 32 for c in 'abc')
        self.create_copy(other, marker='00000000-0000-4000-8000-000000000000')
        self.create_copy(bare, marker=None)
        self.create_copy(mine)
        for name, code in ((other, 'restore_copy_marker_mismatch'), (bare, 'restore_copy_marker_missing')):
            store = self.create_filestore('restore-data', name)
            for dry_run in (True, False):
                with self.subTest(name=name, dry_run=dry_run), self.assertRaisesRegex(EffectError, '^' + code + '$'):
                    self.run_stage('remove_restore_copies', dry_run=dry_run, plan={**self.plan, 'restoreCopies': [name]})
            self.assertTrue(self.cluster.exists(name) and store.is_dir())
        self.assertEqual(self.permits, [])
        self.assertEqual(self.run_stage('remove_restore_copies', plan={**self.plan, 'restoreCopies': [mine]})['copies'][0]['database']['state'], 'dropped')
        self.assertTrue(self.cluster.exists(other) and self.cluster.exists(bare))

    def test_a_restore_copy_that_does_not_accept_connections_or_has_no_table_is_unreadable(self):
        fenced, empty = 'liwan_scratch_' + 'd' * 32, 'liwan_scratch_' + 'e' * 32
        self.create_copy(fenced)
        self.cluster.sql('postgres', f'ALTER DATABASE "{fenced}" WITH ALLOW_CONNECTIONS false')
        self.cluster.sql('postgres', f'CREATE DATABASE "{empty}"')
        for name in (fenced, empty):
            with self.subTest(name=name), self.assertRaisesRegex(EffectError, '^restore_copy_unreadable$'):
                self.run_stage('remove_restore_copies', plan={**self.plan, 'restoreCopies': [name]})
            self.assertTrue(self.cluster.exists(name))

    # ---- local backups and leftovers of restore copies are bound to this tenant ------------------------------

    def backup_files(self, *backups):
        return sorted(str(path) for backup in backups for path in backup.rglob('*'))

    def test_a_backup_of_another_tenant_is_refused_and_nothing_in_the_request_is_removed(self):
        mine, other = self.create_backup(tenant='acme'), self.create_backup(tenant='victim')
        before = self.backup_files(mine, other)
        plan = {**self.plan, 'backupIds': [mine.name, other.name]}
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run), self.assertRaisesRegex(EffectError, '^backup_tenant_mismatch$'):
                self.run_stage('purge_local_backups', dry_run=dry_run, plan=plan)
            self.assertEqual(before, self.backup_files(mine, other))  # the tenant's own backup stays too, and no rename twin appears
        self.assertEqual(self.permits, [])
        self.assertEqual(self.run_stage('purge_local_backups', plan={**self.plan, 'backupIds': [mine.name]})['backups'][0]['state'], 'removed')
        self.assertEqual([path for path in before if path.startswith(str(other))], self.backup_files(other))
        self.assertFalse(mine.exists())

    def test_a_backup_whose_store_is_not_exactly_this_tenants_is_refused(self):
        two = self.create_backup(tenant='acme')
        (two / 'store' / 'victim').mkdir()
        no_store = self.state / 'backups' / str(uuid.uuid4())
        no_store.mkdir()
        empty_store = self.state / 'backups' / str(uuid.uuid4())
        (empty_store / 'store').mkdir(parents=True)
        for backup in (two, no_store, empty_store):
            with self.subTest(backup=backup.name), self.assertRaisesRegex(EffectError, '^backup_tenant_mismatch$'):
                self.run_stage('purge_local_backups', plan={**self.plan, 'backupIds': [backup.name]})
            self.assertTrue(backup.is_dir())

    def test_a_backup_store_that_is_a_link_or_holds_a_file_is_refused_without_removing(self):
        outside = self.root / 'outside'
        (outside / 'acme').mkdir(parents=True)
        linked = self.state / 'backups' / str(uuid.uuid4())
        linked.mkdir()
        (linked / 'store').symlink_to(outside)
        with self.assertRaisesRegex(EffectError, '^path_symlink$'):
            self.run_stage('purge_local_backups', plan={**self.plan, 'backupIds': [linked.name]})
        filed = self.create_backup()
        (filed / 'store' / 'stray').write_text('x')
        with self.assertRaisesRegex(EffectError, '^path_invalid$'):
            self.run_stage('purge_local_backups', plan={**self.plan, 'backupIds': [filed.name]})
        self.assertTrue((outside / 'acme').is_dir() and filed.is_dir() and (linked / 'store').is_symlink())

    def test_a_missing_backup_is_done_and_does_not_block_the_others(self):
        mine = self.create_backup()
        result = self.run_stage('purge_local_backups', plan={**self.plan, 'backupIds': [str(uuid.uuid4()), mine.name]})
        self.assertEqual([entry['state'] for entry in result['backups']], ['absent', 'removed'])

    def test_the_leftovers_of_a_restore_copy_whose_database_is_gone_go_when_its_record_names_a_backup_of_this_tenant(self):
        copy = 'liwan_scratch_' + 'a' * 32
        backup = self.create_backup(tenant='acme')
        store = self.create_restore_record(copy, backup.name)
        for dry_run in (True, False):
            result = self.run_stage('remove_restore_copies', dry_run=dry_run, plan={**self.plan, 'restoreCopies': [copy]})['copies'][0]
            self.assertEqual(result['database']['state'], 'absent')
        self.assertEqual((result['filestore']['state'], result['restoreEffect']['state'], result['classification']['state']), ('removed', 'removed', 'removed'))
        self.assertFalse(store.exists() or (self.state / 'restore-effects' / (copy + '.json')).exists())
        self.assertEqual(self.permits, ['remove-restore-copies'])
        # a second run has nothing left and needs no record
        again = self.run_stage('remove_restore_copies', plan={**self.plan, 'restoreCopies': [copy]})['copies'][0]
        self.assertEqual({again[key]['state'] for key in ('filestore', 'restoreEffect', 'classification')}, {'absent'})

    def test_the_leftovers_of_a_restore_copy_of_another_tenant_are_not_removed(self):
        copy = 'liwan_scratch_' + 'b' * 32
        other_backup = self.create_backup(tenant='victim')
        store = self.create_restore_record(copy, other_backup.name)
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run), self.assertRaisesRegex(EffectError, '^restore_copy_unbound$'):
                self.run_stage('remove_restore_copies', dry_run=dry_run, plan={**self.plan, 'restoreCopies': [copy]})
        self.assertTrue(store.is_dir() and (self.state / 'restore-effects' / (copy + '.json')).exists()
                        and (self.state / 'classifications' / (copy + '.json')).exists())
        self.assertEqual(self.permits, [])

    def test_the_leftovers_are_refused_when_nothing_binds_them_to_the_tenant(self):
        copy = 'liwan_scratch_' + 'c' * 32
        cases = {
            'no record': lambda: self.create_filestore('restore-data', copy),
            'backup not there': lambda: self.create_restore_record(copy, str(uuid.uuid4())),
            'record without a backup id': lambda: (self.state / 'restore-effects' / (copy + '.json')).write_text('{}'),
            'record that is not an object': lambda: (self.state / 'restore-effects' / (copy + '.json')).write_text('[]'),
            'record that is not json': lambda: (self.state / 'restore-effects' / (copy + '.json')).write_text('x'),
            'backup id that is not a uuid': lambda: (self.state / 'restore-effects' / (copy + '.json')).write_text('{"backupId": "../x"}'),
        }
        for label, make in cases.items():
            with self.subTest(label):
                make()
                (self.root / 'restore-data' / 'filestore' / copy).mkdir(exist_ok=True)
                (self.state / 'classifications' / (copy + '.json')).write_text('{}')
                with self.assertRaisesRegex(EffectError, '^(restore_copy_unbound|path_invalid)$'):
                    self.run_stage('remove_restore_copies', plan={**self.plan, 'restoreCopies': [copy]})
                self.assertTrue((self.root / 'restore-data' / 'filestore' / copy).is_dir())
                self.assertTrue((self.state / 'classifications' / (copy + '.json')).exists())
                shutil.rmtree(self.root / 'restore-data' / 'filestore' / copy)
                for leftover in ((self.state / 'restore-effects' / (copy + '.json')), (self.state / 'classifications' / (copy + '.json'))):
                    leftover.unlink(missing_ok=True)

    def test_a_copy_that_is_not_bound_stops_the_whole_stage_before_another_copy_is_removed(self):
        mine, foreign = 'liwan_scratch_' + 'd' * 32, 'liwan_scratch_' + 'e' * 32
        self.create_tenant()
        self.create_copy(mine)
        store = self.create_filestore('restore-data', mine)
        self.create_restore_record(foreign, self.create_backup(tenant='victim').name)
        with self.assertRaisesRegex(EffectError, '^restore_copy_unbound$'):
            self.run_stage('remove_restore_copies', plan={**self.plan, 'restoreCopies': [mine, foreign]})
        self.assertTrue(self.cluster.exists(mine) and store.is_dir())
        self.assertEqual(self.permits, [])

    def test_a_copy_with_no_database_and_nothing_left_is_finished_without_a_record(self):
        copy = 'liwan_scratch_' + 'f' * 32
        copy_result = self.run_stage('remove_restore_copies', plan={**self.plan, 'restoreCopies': [copy]})['copies'][0]
        self.assertEqual({copy_result[key]['state'] for key in ('database', 'filestore', 'restoreEffect', 'classification')}, {'absent'})

    # ---- planted tenant code never runs in a superuser session -------------------------------------------

    def plant(self, database=None):
        self.marker_file = self.root / 'program-ran'
        plant_hostile_code(self.cluster, database or self.database, self.marker_file)

    def assert_clean(self, database=None):
        return assert_no_hostile_effect(self, self.cluster, self.marker_file, database)

    def test_the_control_planted_code_does_bite_when_the_admin_role_reads_the_identity(self):
        self.create_tenant()
        self.plant()
        self.addCleanup(reset_hostile_effects, self.cluster, self.marker_file)
        self.cluster.sql(self.database, effect.IDENTITY_SQL)
        self.assertEqual(hostile_effects(self.cluster, self.marker_file),
                         {'newRoles': ['evil_x'], 'superusers': ['evil_x', 'odoo'], 'programRan': True})

    def test_verify_runs_the_identity_read_as_the_application_role_whatever_the_tenant_planted(self):
        self.create_tenant()
        self.plant()
        self.assertEqual(self.run_stage('verify')['verdict'], 'ok')
        self.assertLessEqual({'predicate'}, self.assert_clean(self.database))

    def test_stamp_marker_reads_and_writes_as_the_application_role_whatever_the_tenant_planted(self):
        self.create_tenant(marker=None)
        self.plant()
        self.assertEqual(self.run_stage('stamp_marker')['state'], 'stamped')
        self.assertLessEqual({'predicate', 'trigger', 'check', 'default'}, self.assert_clean(self.database))
        self.assertEqual(self.cluster.sql(self.database, effect.MARKER_SQL), CONTROL_TENANT)

    def test_the_drop_reads_the_identity_as_the_application_role_whatever_the_tenant_planted(self):
        self.create_tenant()
        self.plant()
        self.assertEqual(self.run_stage('drop_database')['state'], 'dropped')
        self.assertFalse(self.cluster.exists(self.database))
        self.assert_clean()

    def test_the_restore_copy_marker_is_read_as_the_application_role_whatever_the_copy_holds(self):
        other = 'liwan_scratch_' + 'f' * 32
        self.create_copy(other, marker='another-tenant')
        self.plant(other)
        with self.assertRaisesRegex(EffectError, '^restore_copy_marker_mismatch$'):
            self.run_stage('remove_restore_copies', plan={**self.plan, 'restoreCopies': [other]})
        self.assertIn('predicate', self.assert_clean(other))
        mine = 'liwan_scratch_' + 'a' * 32
        self.create_copy(mine)
        self.plant(mine)
        self.run_stage('remove_restore_copies', plan={**self.plan, 'restoreCopies': [mine]})
        self.assertFalse(self.cluster.exists(mine))
        self.assert_clean()

    def test_the_backends_take_the_role_from_the_database(self):
        self.create_tenant()
        self.assertEqual(self.backend.psql('db', self.database, 'SELECT session_user').strip(), 'odoo')
        self.assertEqual(self.backend.psql('db', 'postgres', 'SELECT session_user').strip(), 'postgres')

    # ---- idempotence -------------------------------------------------------------------------------------

    def test_every_stage_treats_an_absent_target_as_done_without_a_permit(self):
        plan = {**self.plan, 'restoreCopies': ['liwan_scratch_' + 'd' * 32], 'backupIds': [str(uuid.uuid4())]}
        # `stamp_marker` is the one stage that needs the database: its absence is `database_missing`, tested apart.
        results = {stage: self.run_stage(stage, plan=plan) for stage in effect.STAGES if stage != 'stamp_marker'}
        self.assertEqual(results['verify']['verdict'], 'absent')
        self.assertEqual(results['drop_database']['state'], 'absent')
        self.assertEqual(results['remove_filestore']['state'], 'absent')
        copy = results['remove_restore_copies']['copies'][0]
        self.assertEqual({copy[key]['state'] for key in ('database', 'filestore', 'restoreEffect', 'classification')}, {'absent'})
        self.assertEqual(results['purge_local_backups']['backups'][0]['state'], 'absent')
        self.assertEqual({results['remove_side_files'][key]['state'] for key in ('credentials', 'classification', 'aiEgress')}, {'absent'})
        self.assertEqual(self.permits, [])

    def test_a_second_full_run_is_a_no_op(self):
        copy = 'liwan_scratch_' + 'e' * 32
        backup_id = str(uuid.uuid4())
        plan = {**self.plan, 'restoreCopies': [copy], 'backupIds': [backup_id]}
        self.create_tenant()
        self.create_copy(copy)
        self.create_filestore()
        self.create_filestore('restore-data', copy)
        side = self.create_side_files()
        self.create_backup(backup_id)
        order = ('verify', 'drop_database', 'remove_filestore', 'remove_restore_copies', 'purge_local_backups', 'remove_side_files')
        first = [self.run_stage(stage, plan=plan) for stage in order]
        self.assertEqual(self.permits, ['drop-database', 'remove-filestore', 'remove-restore-copies', 'purge-local-backups', 'remove-side-files'])
        self.assertEqual(first[0]['verdict'], 'ok')
        self.assertEqual([self.cluster.exists(self.database), self.cluster.exists(copy)], [False, False])
        self.permits.clear()
        second = [self.run_stage(stage, plan=plan) for stage in order]
        self.assertEqual(self.permits, [])
        self.assertEqual(second[0]['verdict'], 'absent')
        self.assertEqual(second[1]['state'], 'absent')
        self.assertEqual(second[2]['state'], 'absent')
        self.assertTrue(side['reservation'].exists() and side['complete'].exists())

    def test_the_stage_result_carries_no_secret_or_file_name(self):
        self.create_tenant()
        self.create_filestore()
        self.create_side_files()
        text = json.dumps([self.run_stage('verify'), self.run_stage('drop_database'), self.run_stage('remove_filestore'), self.run_stage('remove_side_files')], ensure_ascii=False)
        for forbidden in (CUSTOMER, CONTROL_TENANT, 'export.zip', 'attachment', str(self.root)):
            self.assertNotIn(forbidden, text)


if __name__ == '__main__':
    unittest.main()
