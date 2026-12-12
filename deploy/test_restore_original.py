# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What ``restore-original`` promises, proven offline against a fake compose stack.

The command restores a tenant's newest retention artifact under the database name and filestore its registry binding
names. Each precondition has a refusal test, in the order the command checks them; a fault injected at each stage must
leave no database, no filestore and no classification file that this run made; and nothing that existed before the run
is ever dropped or removed. ``openssl`` runs for real (the artifact is a real one); PostgreSQL, Odoo and compose are
faked, so nothing here opens a socket or starts a container.
"""
from __future__ import annotations

import contextlib
import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from deploy import test_backup
from deploy.backup import artifact, cli, tenant_restore, verify
from deploy.backup.cli import EXIT_HELD, EXIT_NOT_VERIFIED, EXIT_OK, EXIT_REFUSED, main
from deploy.backup.errors import BackupError
from deploy.backup.lock import ReleaseHold, lock_directory
from deploy.backup.tenant_restore import RestoreRequest, load_runtime_config

TENANT = test_backup.TENANT
DATABASE = 'liwan_scratch'
STAMP = test_backup.STAMP
PROJECT = 'liwan-shared-test'
MODULES = 'liwan_api\nliwan_core\n'
SECRET = 'a-secret-that-must-never-reach-a-record'
ATTACHMENT = 'ab/cdef'


class Completed:
    def __init__(self, returncode: int = 0, stdout: str = '', stderr: str = '') -> None:
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


class Stack:
    """The process seam: openssl for real, a stateful fake of ``docker compose`` and PostgreSQL for the rest."""

    NAME = re.compile(r'-effect-[a-f0-9]{8}-(.+)$')

    def __init__(self, root: Path) -> None:
        self.root = root
        self.running_serving: list[str] = []
        self.running_effects: list[str] = []
        self.database_exists = False
        self.files_exist = False
        self.fail: dict[str, str] = {}
        self.attachments = ATTACHMENT + '\n'
        self.calls: list[tuple[str, list[str]]] = []
        self.classification_seen: list[bool] = []
        self.unpacked = b''
        self.classification = root / 'state' / 'classifications' / f'{DATABASE}.json'

    def stages(self) -> list[str]:
        return [stage for stage, _argv in self.calls]

    def script(self, stage: str) -> str:
        argv = next(argv for name, argv in self.calls if name == stage)
        return argv[argv.index('-c') + 1]

    def __call__(self, argv, **kwargs):
        arguments = [str(argument) for argument in argv]
        if Path(arguments[0]).name == artifact.OPENSSL_BINARY:
            options = {name: value for name, value in kwargs.items() if name != 'check'}
            return subprocess.run(argv, check=False, **options)
        if arguments[:2] == ['docker', 'ps']:
            self.calls.append(('effect-check', arguments))
            return Completed(stdout='\n'.join(self.running_effects))
        if arguments[:2] == ['docker', 'rm']:
            return Completed()
        if '--status' in arguments:
            self.calls.append(('serving-check', arguments))
            return Completed(stdout='\n'.join(self.running_serving))
        stage = self.NAME.search(arguments[arguments.index('--name') + 1]).group(1)
        self.calls.append((stage, arguments))
        self.classification_seen.append(self.classification.exists())
        if stage in self.fail:
            return Completed(returncode=1, stderr=self.fail[stage])
        return Completed(stdout=self.answer(stage, arguments, kwargs))

    def answer(self, stage: str, arguments: list[str], kwargs) -> str:
        if stage == 'exists-db':
            return '1\n' if self.database_exists else '0\n'
        if stage == 'exists-files':
            return json.dumps(self.files_exist) + '\n'
        if stage == 'create':
            self.database_exists = True
        elif stage == 'drop':
            self.database_exists = False
        elif stage == 'unpack':
            self.files_exist = True
            self.unpacked = kwargs['stdin'].read()
        elif stage == 'remove-files':
            self.files_exist = False
        elif stage == 'verify-query':
            return self.query(arguments[-1])
        return ''

    def query(self, sql: str) -> str:
        if sql == verify.SQL_INSTALLED_NAMES:
            return MODULES
        if sql == verify.SQL_STUCK:
            return '0\n'
        if sql == verify.SQL_ATTACHMENTS:
            return self.attachments
        assert sql == tenant_restore.SQL_ATTACHMENT_ROWS
        names = [name for name in self.attachments.split() if '://' not in name]
        return json.dumps([[index, name, 'd' * 40, 7] for index, name in enumerate(names, 1)]) + '\n'


class RestoreCase(test_backup.PipelineCase):
    """A captured artifact of tenant ``acme`` in a store, a published registry and a runtime config."""

    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(verify, 'expected_modules', return_value=['liwan_api', 'liwan_core'])
        patcher.start()
        self.addCleanup(patcher.stop)
        attachment = self.filestore() / 'ab' / 'cdef'
        attachment.parent.mkdir(parents=True)
        attachment.write_bytes(test_backup.ATTACHMENT_BYTES)
        self.manifest = self.capture()
        self.state = self.root / 'state'
        self.state.mkdir()
        self.compose_file, self.env_file = self.root / 'compose.yml', self.root / 'env'
        self.compose_file.write_text('services: {}\n', encoding='utf-8')
        self.env_file.write_text('', encoding='utf-8')
        self.runtime_config = self.root / 'shared-runtime.json'
        self.runtime_config.write_text(json.dumps({
            'schemaVersion': 1, 'projectName': PROJECT, 'composeFile': str(self.compose_file),
            'envFile': str(self.env_file), 'stateDir': str(self.state), 'domainSuffix': 'example.test',
        }), encoding='utf-8')
        self.stack = Stack(self.root)
        self.record = self.root / 'records' / 'restore.json'
        self.record.parent.mkdir()
        self.registry_enabled = True
        self.registry_database = DATABASE

    def environment(self) -> dict[str, str]:
        registry = self.root / 'registry.json'
        registry.write_text(json.dumps({'schemaVersion': 1, 'snapshotRevision': 1, 'targets': [
            {'host': 'acme.example', 'tenantId': TENANT, 'database': self.registry_database,
             'filestore': self.registry_database, 'enabled': self.registry_enabled, 'registryRevision': 1},
            {'host': 'gone.example', 'tenantId': 'gone', 'database': 'liwan_gone', 'filestore': 'liwan_gone',
             'enabled': False, 'retired': True, 'registryRevision': 2},
        ]}), encoding='utf-8')
        return {**self.key_environment(), 'LIWAN_TENANT_REGISTRY_PATH': str(registry),
                'SUDO_USER': 'operator-one'}

    def argv(self, *extra: str, tenant: str = TENANT) -> list[str]:
        return ['restore-original', '--tenant', tenant, '--runtime-config', str(self.runtime_config),
                '--record', str(self.record), '--reason', 'the host was rebuilt', '--store-root',
                str(self.root / 'bucket'), *extra]

    def run_main(self, *extra: str, tenant: str = TENANT) -> tuple[int, str, str]:
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.dict('os.environ', self.environment()), contextlib.redirect_stdout(stdout), \
                contextlib.redirect_stderr(stderr):
            code = main(self.argv(*extra, tenant=tenant), runner=self.stack)
        return code, stdout.getvalue(), stderr.getvalue()

    def assert_refused_with_nothing_done(self, code: int, stderr: str, *, message: str | None = None) -> None:
        self.assertEqual(code, EXIT_REFUSED, stderr)
        if message:
            self.assertIn(message, stderr)
        self.assertFalse({'create', 'restore-db', 'restore-ai', 'unpack', 'drop', 'remove-files'} & set(self.stack.stages()))
        self.assertFalse(self.record.exists())
        self.assertFalse(self.stack.classification.exists())
        self.assertEqual([path.name for path in self.state.iterdir()], [])

    def assert_nothing_left(self) -> None:
        self.assertFalse(self.stack.database_exists)
        self.assertFalse(self.stack.files_exist)
        self.assertFalse(self.stack.classification.exists())
        self.assertEqual([path.name for path in self.state.iterdir() if path.name.startswith('.restore-')], [])


class TestPreconditions(RestoreCase):
    def test_a_retired_tenant_is_refused(self):
        code, _stdout, stderr = self.run_main(tenant='gone')
        self.assert_refused_with_nothing_done(code, stderr, message='retired')
        self.assertEqual(self.stack.calls, [])

    def test_an_unbound_or_malformed_tenant_is_refused(self):
        for tenant in ('nobody', 'Not A Tenant'):
            with self.subTest(tenant=tenant):
                code, _stdout, stderr = self.run_main(tenant=tenant)
                self.assert_refused_with_nothing_done(code, stderr)
        self.assertEqual(self.stack.calls, [])

    def test_a_manifest_that_names_another_tenant_is_refused_before_anything_is_fetched(self):
        key = artifact.artifact_prefix(TENANT, 'hourly', self.manifest.captured_at) + artifact.MANIFEST_NAME
        other = replace(self.manifest, tenant='other')
        self.store.delete(key)
        self.store.put(key, other.to_json(self.keyring).encode('utf-8'))
        calls = []
        original = tenant_restore.fetch_artifact
        with mock.patch.object(tenant_restore, 'fetch_artifact', side_effect=lambda *a, **k: calls.append(1) or original(*a, **k)):
            code, _stdout, stderr = self.run_main()
        self.assert_refused_with_nothing_done(code, stderr, message='does not name the tenant asked for')
        self.assertEqual((calls, self.stack.calls), ([], []))

    def test_a_database_held_by_a_release_exits_75_and_does_nothing(self):
        hold = ReleaseHold(lock_directory())
        self.assertEqual(hold.acquire([DATABASE], wait_seconds=0), [])
        self.addCleanup(hold.release)
        code, _stdout, stderr = self.run_main()
        self.assertEqual(code, EXIT_HELD)
        self.assertIn('held by a release', stderr)
        self.assertEqual(self.stack.calls, [])
        self.assertFalse(self.record.exists())

    def test_an_enabled_tenant_with_odoo_running_is_refused(self):
        self.stack.running_serving = ['abc123']
        code, _stdout, stderr = self.run_main()
        self.assert_refused_with_nothing_done(code, stderr, message='is enabled and odoo or proxy is running')
        self.assertNotIn('exists-db', self.stack.stages())

    def test_a_disabled_tenant_is_accepted_with_odoo_running(self):
        self.registry_enabled = False
        self.stack.running_serving = ['abc123']
        code, _stdout, stderr = self.run_main()
        self.assertEqual((code, stderr), (EXIT_OK, ''))
        self.assertNotIn('serving-check', self.stack.stages())

    def test_a_running_effect_container_is_refused_even_for_a_disabled_tenant(self):
        self.registry_enabled = False
        self.stack.running_effects = [f'{PROJECT}-effect-0a1b2c3d-capture', f'{PROJECT}-odoo-1']
        code, _stdout, stderr = self.run_main()
        self.assert_refused_with_nothing_done(code, stderr, message='an effect container of the project is running')

    def test_an_existing_database_is_refused_and_never_dropped(self):
        self.stack.database_exists = True
        code, _stdout, stderr = self.run_main()
        self.assert_refused_with_nothing_done(code, stderr, message='already exists')
        self.assertTrue(self.stack.database_exists)

    def test_an_existing_filestore_is_refused_and_never_removed(self):
        self.stack.files_exist = True
        code, _stdout, stderr = self.run_main()
        self.assert_refused_with_nothing_done(code, stderr, message='filestore')
        self.assertTrue(self.stack.files_exist)

    def test_a_classification_that_differs_is_refused_and_left_alone(self):
        self.stack.classification.parent.mkdir()
        self.stack.classification.write_text('{"commercial_mode": "non_saas"}', encoding='utf-8')
        code, _stdout, stderr = self.run_main()
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('is not the classification', stderr)
        self.assertEqual(self.stack.classification.read_text(encoding='utf-8'), '{"commercial_mode": "non_saas"}')
        self.assertNotIn('create', self.stack.stages())

    def test_an_identical_classification_is_accepted_and_kept_even_when_the_restore_fails(self):
        self.stack.classification.parent.mkdir()
        self.stack.classification.write_bytes(tenant_restore.classification_bytes(DATABASE))
        self.stack.fail['restore-db'] = 'boom'
        code, _stdout, _stderr = self.run_main()
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        self.assertEqual(self.stack.classification.read_bytes(), tenant_restore.classification_bytes(DATABASE))

    def test_an_artifact_captured_from_another_database_is_refused_after_decrypt_and_before_any_create(self):
        self.registry_database = 'liwan_other'
        code, _stdout, stderr = self.run_main()
        self.assert_refused_with_nothing_done(code, stderr, message='another database than the one the registry binds')
        self.assertTrue(set(self.stack.stages()) <= {'effect-check', 'exists-db', 'exists-files', 'serving-check'})
        self.assertEqual([path for path in self.state.iterdir()], [])

    def test_an_artifact_that_does_not_match_its_pinned_digests_is_refused_before_any_create(self):
        mismatch = {'mismatches': ['database_sha256'], 'objects_expected': 1, 'objects_actual': 1, 'missing_objects': []}
        with mock.patch.object(tenant_restore, 'check_backup_integrity', return_value=mismatch):
            code, _stdout, stderr = self.run_main()
        self.assert_refused_with_nothing_done(code, stderr, message='does not match what its manifest pinned')

    def test_a_candidate_artifact_is_never_restored(self):
        self.capture(kind='candidate', captured_at='2026-11-09T00:00:00+00:00')
        stamp = '2026-11-09T000000Z'
        code, _stdout, stderr = self.run_main('--captured-at', stamp)
        self.assert_refused_with_nothing_done(code, stderr, message='candidate')
        # Without --captured-at the newest retention artifact is taken, never the newer candidate.
        self.stack.calls.clear()
        code, stdout, _stderr = self.run_main()
        self.assertEqual(code, EXIT_OK)
        self.assertTrue(json.loads(stdout)['artifact_key'].startswith(f'{TENANT}/hourly/'))

    def test_a_record_path_that_exists_or_is_relative_is_refused_first(self):
        self.record.write_text('x', encoding='utf-8')
        code, _stdout, stderr = self.run_main()
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('--record', stderr)
        self.assertEqual(self.stack.calls, [])
        self.assertEqual(self.record.read_text(encoding='utf-8'), 'x')

    def test_no_flag_names_another_target(self):
        for flag in ('--db-name', '--target-db', '--filestore', '--control-plane', '--kind', '--pg-host'):
            with self.subTest(flag=flag), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
                cli.build_parser().parse_args([*self.argv(), flag, 'liwan_other'])
            self.assertEqual(raised.exception.code, 2)


class TestRestore(RestoreCase):
    def test_success_restores_under_the_registered_name_and_writes_the_classification_last(self):
        code, stdout, stderr = self.run_main()
        self.assertEqual((code, stderr), (EXIT_OK, ''))
        self.assertEqual(self.stack.stages(), [
            'effect-check', 'serving-check', 'exists-db', 'exists-files', 'create', 'restore-db', 'restore-ai', 'unpack',
            'verify-query', 'verify-query', 'verify-query', 'verify-query', 'check-files',
        ])
        self.assertNotIn('drop', self.stack.stages())
        # The classification file is absent through every stage of the run and present at the end.
        self.assertFalse(any(self.stack.classification_seen))
        self.assertEqual(self.stack.classification.read_bytes(), tenant_restore.classification_bytes(DATABASE))
        self.assertEqual(self.stack.classification.stat().st_mode & 0o777, 0o644)
        self.assertEqual(json.loads(stdout), json.loads(self.record.read_text(encoding='utf-8')))
        with tarfile.open(fileobj=io.BytesIO(self.stack.unpacked)) as unpacked:
            self.assertEqual(unpacked.getnames(), [ATTACHMENT])
        self.assertEqual([path.name for path in self.state.iterdir()], ['classifications'])

    def test_the_record_says_who_why_what_and_when_and_holds_no_secret(self):
        code, stdout, stderr = self.run_main()
        self.assertEqual(code, EXIT_OK)
        record = json.loads(self.record.read_text(encoding='utf-8'))
        self.assertEqual({key: record[key] for key in (
            'status', 'tenant', 'database', 'operator', 'reason', 'restore_verified', 'bucket_references',
            'classification_written', 'failure', 'rollback_incomplete', 'binding_enabled',
        )}, {
            'status': 'restored', 'tenant': TENANT, 'database': DATABASE, 'operator': 'operator-one',
            'reason': 'the host was rebuilt', 'restore_verified': True, 'bucket_references': 0,
            'classification_written': True, 'failure': None, 'rollback_incomplete': [], 'binding_enabled': True,
        })
        self.assertTrue(record['artifact_key'].startswith(f'{TENANT}/hourly/'))
        self.assertEqual(record['artifact_captured_at'], self.manifest.captured_at.isoformat())
        self.assertGreater(record['data_loss_window_seconds'], 0)
        self.assertEqual(record['checks']['missing_attachment_files'], [])
        self.assertEqual(record['checks']['liwan_modules_installed'], 2)
        for field in ('hostname', 'started_at', 'finished_at', 'elapsed_seconds', 'source_manifest_sha256'):
            self.assertIn(field, record)
        for text in (self.record.read_text(encoding='utf-8'), stdout, stderr):
            self.assertNotIn(SECRET, text)
            self.assertNotIn(test_backup.PASSPHRASE, text)

    def test_a_stage_that_fails_with_secret_output_leaves_the_secret_out_of_the_record(self):
        self.stack.fail['restore-db'] = f'password {SECRET} rejected'
        code, stdout, stderr = self.run_main()
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        for text in (self.record.read_text(encoding='utf-8'), stdout, stderr):
            self.assertNotIn(SECRET, text)

    def test_the_restore_runs_on_the_live_db_service_and_grants_the_runtime_role(self):
        self.run_main()
        for stage in ('create', 'restore-db', 'restore-ai'):
            script = self.stack.script(stage)
            self.assertIn('-h db ', script)
            self.assertNotIn('restore-db', script)
        script = self.stack.script('restore-db')
        self.assertIn(f'GRANT CONNECT ON DATABASE "{DATABASE}" TO "odoo"', script)
        self.assertIn('GRANT CREATE ON SCHEMA public TO "odoo"', script)
        self.assertIn('exec pg_restore -h db -U odoo --no-owner -n public --exit-on-error --single-transaction', script)
        self.assertNotIn('--no-acl', script)
        argv = next(argv for stage, argv in self.stack.calls if stage == 'restore-db')
        self.assertEqual(argv[argv.index('db') + 4], DATABASE)
        self.assertEqual(argv[:6], ['docker', 'compose', '--project-name', PROJECT, '--env-file', str(self.env_file)])

    def test_a_fault_while_writing_the_classification_removes_the_restore(self):
        with mock.patch.object(tenant_restore._OriginalRestore, 'write_classification', side_effect=OSError('disk full')):
            code, stdout, _stderr = self.run_main()
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        self.assertFalse(json.loads(stdout)['restore_verified'])
        self.assertEqual(json.loads(stdout)['failure']['stage'], 'restore')
        self.assert_nothing_left()

    def test_a_filestore_that_appeared_meanwhile_is_not_removed(self):
        self.stack.fail['unpack'] = 'Exception: target_exists'
        self.stack.files_exist = False
        code, stdout, _stderr = self.run_main()
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        self.assertEqual(json.loads(stdout)['failure'], {'stage': 'unpack', 'reason': 'target_exists'})
        self.assertNotIn('remove-files', self.stack.stages())
        self.assertIn('drop', self.stack.stages())

    def test_a_read_back_that_does_not_verify_removes_the_restore(self):
        with mock.patch.object(verify, 'expected_modules', return_value=['liwan_api', 'liwan_core', 'liwan_hr']):
            code, stdout, _stderr = self.run_main()
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        record = json.loads(stdout)
        self.assertEqual(record['checks']['missing_modules'], ['liwan_hr'])
        self.assert_nothing_left()

    def test_a_bucket_reference_is_counted_not_checked_and_the_restore_is_not_verified(self):
        self.stack.attachments = f'{ATTACHMENT}\nstorage://abc/def\n'
        code, stdout, _stderr = self.run_main()
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        record = json.loads(stdout)
        self.assertEqual((record['bucket_references'], record['checks']['missing_attachment_files']),
                         (1, ['storage://abc/def']))
        self.assert_nothing_left()

    def test_a_chosen_older_artifact_is_restored(self):
        self.capture(captured_at='2026-11-08T05:00:00+00:00')
        code, stdout, _stderr = self.run_main('--captured-at', '2026-11-08T000000Z')
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(json.loads(stdout)['artifact_captured_at'], '2026-11-08T00:00:00+00:00')

    def test_the_newest_artifact_is_restored_by_default(self):
        self.capture(captured_at='2026-11-08T05:00:00+00:00')
        code, stdout, _stderr = self.run_main()
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(json.loads(stdout)['artifact_captured_at'], '2026-11-08T05:00:00+00:00')

    def test_a_stamp_that_is_not_a_stamp_is_refused(self):
        code, _stdout, stderr = self.run_main('--captured-at', 'yesterday')
        self.assert_refused_with_nothing_done(code, stderr, message='timestamp must look like')

    def test_an_interrupted_run_removes_what_it_created_and_propagates(self):
        with mock.patch.object(tenant_restore._OriginalRestore, 'query', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt), mock.patch.dict('os.environ', self.environment()), \
                    contextlib.redirect_stdout(io.StringIO()):
                main(self.argv(), runner=self.stack)
        self.assert_nothing_left()


def _fault_test(stage: str):
    def test(self):
        self.stack.fail[stage] = 'ai_password_missing' if stage == 'restore-ai' else 'something'
        code, stdout, _stderr = self.run_main()
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        record = json.loads(stdout)
        self.assertEqual((record['status'], record['restore_verified']), ('not_verified', False))
        self.assertEqual(record['failure']['stage'], stage)
        self.assertEqual(record['rollback_incomplete'], [])
        self.assert_nothing_left()
        self.assertEqual(json.loads(self.record.read_text(encoding='utf-8')), record)
        # Only what this run created is removed: no drop when the create itself failed.
        self.assertEqual('drop' in self.stack.stages(), stage != 'create')
        self.assertEqual('remove-files' in self.stack.stages(), stage in ('unpack', 'verify-query', 'check-files'))
    return test


for _stage in ('create', 'restore-db', 'restore-ai', 'unpack', 'verify-query', 'check-files'):
    setattr(TestRestore, f'test_a_fault_at_stage_{_stage.replace("-", "_")}_leaves_nothing_this_run_created', _fault_test(_stage))


class TestPieces(unittest.TestCase):
    def test_the_scratch_restore_and_this_one_read_back_through_the_same_function(self):
        self.assertIs(tenant_restore.read_back, verify.read_back)

    def test_the_service_must_be_one_of_the_two_stack_databases(self):
        for service in ('db', 'restore-db'):
            self.assertIn(f'-h {service} ', tenant_restore.create_database_script('liwan_a', service))
        with self.assertRaises(BackupError):
            tenant_restore.create_database_script('liwan_a', 'pgbouncer')

    def test_the_removal_script_removes_only_the_named_filestore_and_refuses_a_link(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            (root / 'liwan_a' / 'ab').mkdir(parents=True)
            (root / 'liwan_a' / 'ab' / 'cdef').write_text('x', encoding='utf-8')
            (root / 'liwan_b').mkdir()
            script = tenant_restore.remove_filestore_script('liwan_a').replace(tenant_restore.FILESTORE_ROOT, str(root))
            subprocess.run([sys.executable, '-c', script], check=True)
            self.assertEqual(sorted(path.name for path in root.iterdir()), ['liwan_b'])
            (root / 'liwan_c').symlink_to(root / 'liwan_b')
            script = tenant_restore.remove_filestore_script('liwan_c').replace(tenant_restore.FILESTORE_ROOT, str(root))
            done = subprocess.run([sys.executable, '-c', script], capture_output=True, check=False)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn(b'path_invalid', done.stderr)
            self.assertTrue((root / 'liwan_b').is_dir())

    def test_the_runtime_config_is_read_as_the_control_plane_reads_it(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            (root / 'state').mkdir()
            for name in ('compose.yml', 'env'):
                (root / name).write_text('', encoding='utf-8')
            good = {'schemaVersion': 1, 'projectName': PROJECT, 'composeFile': str(root / 'compose.yml'),
                    'envFile': str(root / 'env'), 'stateDir': str(root / 'state'), 'domainSuffix': 'example.test'}
            path = root / 'shared-runtime.json'
            path.write_text(json.dumps(good), encoding='utf-8')
            self.assertEqual(load_runtime_config(path).project_name, PROJECT)
            for bad in ({**good, 'projectName': 'other'}, {**good, 'extra': 1}, {**good, 'stateDir': str(root / 'missing')},
                        {**good, 'composeFile': 'relative'}, {**good, 'schemaVersion': 2}):
                with self.subTest(bad=bad):
                    path.write_text(json.dumps(bad), encoding='utf-8')
                    with self.assertRaises(BackupError):
                        load_runtime_config(path)

    def test_the_reason_is_one_short_printable_line(self):
        with tempfile.TemporaryDirectory() as raw:
            runtime = tenant_restore.RuntimeConfig(PROJECT, Path(raw), Path(raw), Path(raw))
            binding = {'database': 'liwan_a', 'filestore': 'liwan_a', 'enabled': False, 'retired': False}
            for reason in ('', 'two\nlines', 'x' * 501):
                with self.subTest(reason=reason), self.assertRaises(BackupError):
                    RestoreRequest(TENANT, binding, runtime, Path(raw) / 'record.json', reason)

    def test_a_database_name_that_is_not_a_plain_identifier_is_refused_as_a_binding(self):
        with tempfile.TemporaryDirectory() as raw:
            runtime = tenant_restore.RuntimeConfig(PROJECT, Path(raw), Path(raw), Path(raw))
            binding = {'database': 'Liwan-A', 'filestore': 'Liwan-A', 'enabled': False, 'retired': False}
            request = RestoreRequest(TENANT, binding, runtime, Path(raw) / 'record.json', 'because')
            with self.assertRaises(BackupError):
                _ = request.database


if __name__ == '__main__':
    unittest.main()
