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
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from deploy import test_backup
from deploy.backup import artifact, cli, disk_space, tenant_restore, verify
from deploy.backup.cli import EXIT_HELD, EXIT_NOT_VERIFIED, EXIT_OK, EXIT_REFUSED, main
from deploy.backup.errors import BackupError
from deploy.backup.lock import ReleaseHold, lock_directory
from deploy.backup.cli import EXIT_RECORD_UNWRITTEN
from deploy.backup.tenant_restore import RestoreRequest
from deploy.restore import stack
from deploy.restore.stack import load_runtime_config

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
        self.containers: list[tuple[str, str, str]] = []  # (name, compose service, state)
        self.database_exists = False
        self.files_exist = False
        self.fail: dict[str, str] = {}
        self.fail_on_call: dict[str, int] = {}  # stage -> the call number (1 is the first) that fails
        self.timeout: set[str] = set()
        self.unavailable: set[str] = set()
        self.after: dict[str, object] = {}  # stage -> a callable that runs once the stage has succeeded
        self.removed: list[str] = []
        self.counts: dict[str, int] = {}
        self.stuck_answer = '0\n'
        self.files_answer: str | None = None
        self.docker_disk = [0, 1, 1 << 50]  # the device, the size and the free space of the Docker disk
        self.create_takes_effect = True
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
        if arguments[:3] == ['docker', 'ps', '-a']:
            self.calls.append(('container-check', arguments))
            return Completed(stdout='\n'.join('|'.join(row) for row in self.containers))
        if arguments[:2] == ['docker', 'rm']:
            self.removed.append(arguments[-1])
            return Completed()
        stage = self.NAME.search(arguments[arguments.index('--name') + 1]).group(1)
        self.calls.append((stage, arguments))
        self.classification_seen.append(self.classification.exists())
        self.counts[stage] = self.counts.get(stage, 0) + 1
        if stage in self.unavailable:
            raise OSError(2, 'docker: not found')
        if stage in self.timeout:
            self.answer(stage, arguments, kwargs)  # the work happened, the answer never came
            raise subprocess.TimeoutExpired(arguments, 1)
        if stage in self.fail or self.fail_on_call.get(stage) == self.counts[stage]:
            return Completed(returncode=1, stderr=self.fail.get(stage, 'something'))
        answer = self.answer(stage, arguments, kwargs)
        if stage in self.after:
            self.after[stage]()
        return Completed(stdout=answer)

    def answer(self, stage: str, arguments: list[str], kwargs) -> str:
        if stage == 'inspect-storage':
            return '-- PostgreSQL database dump\n-- PostgreSQL database dump complete\n'
        if stage == 'exists-db':
            return '1\n' if self.database_exists else '0\n'
        if stage == 'exists-files':
            if self.files_answer is not None:
                return self.files_answer
            return json.dumps(self.files_exist) + '\n'
        if stage == 'storage':
            return json.dumps(self.docker_disk) + '\n'
        if stage == 'create':
            self.database_exists = self.create_takes_effect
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
            return self.stuck_answer
        page = re.search(r'(?:WHERE id > (-?\d+) )?ORDER BY id LIMIT (\d+)', sql)
        assert page is not None, sql
        after, size = page.groups()
        names = self.attachments.splitlines()
        rows = [[index, name, 'd' * 40, 7] for index, name in enumerate(names, 1)]
        if len(rows) == 1:
            rows.insert(0, [1, None, None, None])
            rows[1][0] = 2
        return json.dumps([row for row in rows if after is None or row[0] > int(after)][:int(size)]) + '\n'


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
        self.registry_tenant = TENANT
        self.registry_database = DATABASE
        self.registry_retired = False
        self.addCleanup(self.assert_signal_handlers_restored, {number: signal.getsignal(number) for number in (
            signal.SIGTERM, signal.SIGHUP, signal.SIGINT)})

    def publish_registry(self) -> Path:
        registry = self.root / 'registry.json'
        registry.write_text(json.dumps({'schemaVersion': 1, 'snapshotRevision': 1, 'targets': [
            {'host': 'acme.example', 'tenantId': self.registry_tenant, 'database': self.registry_database,
             'filestore': self.registry_database, 'enabled': self.registry_enabled, 'registryRevision': 1,
             **({'enabled': False, 'retired': True} if self.registry_retired else {})},
            {'host': 'gone.example', 'tenantId': 'gone', 'database': 'liwan_gone', 'filestore': 'liwan_gone',
             'enabled': False, 'retired': True, 'registryRevision': 2},
        ]}), encoding='utf-8')
        return registry

    def environment(self) -> dict[str, str]:
        return {**self.key_environment(), 'LIWAN_TENANT_REGISTRY_PATH': str(self.publish_registry()),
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

    def assert_signal_handlers_restored(self, before) -> None:
        self.assertEqual({number: signal.getsignal(number) for number in before}, before)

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

    def test_an_odoo_or_proxy_container_that_can_run_is_refused_whatever_the_registry_says(self):
        for service in ('odoo', 'proxy'):
            for state in ('running', 'restarting', 'paused', 'created'):
                for enabled in (True, False):
                    with self.subTest(service=service, state=state, enabled=enabled):
                        self.registry_enabled = enabled
                        self.stack.calls.clear()
                        self.stack.containers = [(f'{PROJECT}-{service}-1', service, state)]
                        code, _stdout, stderr = self.run_main()
                        self.assert_refused_with_nothing_done(code, stderr, message='is not stopped')
                        self.assertNotIn('exists-db', self.stack.stages())

    def test_stopped_containers_and_other_services_do_not_refuse(self):
        self.stack.containers = [(f'{PROJECT}-odoo-1', 'odoo', 'exited'), (f'{PROJECT}-proxy-1', 'proxy', 'dead'),
                                 (f'{PROJECT}-db-1', 'db', 'running'), (f'{PROJECT}-web-1', 'web', 'running')]
        code, _stdout, stderr = self.run_main()
        self.assertEqual((code, stderr), (EXIT_OK, ''))

    def test_an_effect_container_that_can_run_is_refused(self):
        for state in ('running', 'restarting', 'paused', 'created'):
            with self.subTest(state=state):
                self.stack.containers = [(f'{PROJECT}-effect-0a1b2c3d-capture', '', state)]
                code, _stdout, stderr = self.run_main()
                self.assert_refused_with_nothing_done(code, stderr, message='an effect container of the project is not stopped')

    def test_odoo_appearing_before_the_database_is_created_ends_the_run_without_creating_it(self):
        self.stack.after['exists-files'] = lambda: self.stack.containers.append((f'{PROJECT}-odoo-1', 'odoo', 'running'))
        code, stdout, _stderr = self.run_main()
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        failure = json.loads(stdout)['failure']
        self.assertEqual(failure['stage'], 'pre-create-check')
        self.assertIn('is not stopped', failure['reason'])
        self.assertNotIn('create', self.stack.stages())
        self.assert_nothing_left()

    def test_a_database_that_appears_during_the_fetch_is_refused_before_the_create_and_never_dropped(self):
        self.stack.after['exists-files'] = lambda: setattr(self.stack, 'database_exists', True)
        code, stdout, _stderr = self.run_main()
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        failure = json.loads(stdout)['failure']
        self.assertEqual(failure['stage'], 'pre-create-check')
        self.assertIn('already exists', failure['reason'])
        self.assertFalse({'create', 'drop', 'remove-files'} & set(self.stack.stages()))
        self.assertTrue(self.stack.database_exists)

    def test_a_filestore_that_appears_during_the_fetch_is_refused_before_the_create_and_never_removed(self):
        self.stack.after['exists-db'] = lambda: setattr(self.stack, 'files_exist', self.stack.counts['exists-db'] > 1)
        code, stdout, _stderr = self.run_main()
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        self.assertIn('filestore', json.loads(stdout)['failure']['reason'])
        self.assertFalse({'create', 'drop', 'remove-files', 'unpack'} & set(self.stack.stages()))
        self.assertTrue(self.stack.files_exist)

    def test_an_effect_container_that_appears_during_the_fetch_is_refused_before_the_create(self):
        self.stack.after['exists-files'] = lambda: self.stack.containers.append((f'{PROJECT}-effect-0a1b2c3d-provision', '', 'running'))
        code, stdout, _stderr = self.run_main()
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        self.assertIn('an effect container of the project is not stopped', json.loads(stdout)['failure']['reason'])
        self.assertNotIn('create', self.stack.stages())
        self.assert_nothing_left()

    def test_a_binding_that_changed_during_the_fetch_is_refused_before_the_create(self):
        fetch = tenant_restore.fetch_artifact
        cases = (('registry_retired', True, 'is retired'),
                 ('registry_database', 'liwan_other', 'no longer binds'),
                 ('registry_tenant', 'somebody-else', 'could not read a valid tenant registry binding'))
        for name, value, message in cases:
            with self.subTest(changed=name):
                before = getattr(self, name)
                self.stack.calls.clear()

                def fetch_while_the_registry_changes(*args, name=name, value=value, **kwargs):
                    setattr(self, name, value)
                    self.publish_registry()
                    return fetch(*args, **kwargs)

                with mock.patch.object(tenant_restore, 'fetch_artifact', side_effect=fetch_while_the_registry_changes):
                    code, stdout, _stderr = self.run_main()
                self.assertEqual(code, EXIT_NOT_VERIFIED)
                record = json.loads(stdout)
                self.assertEqual((record['failure']['stage'], record['rollback_incomplete']), ('pre-create-check', []))
                self.assertIn(message, record['failure']['reason'])
                self.assertFalse({'create', 'drop', 'unpack', 'remove-files'} & set(self.stack.stages()))
                self.assert_nothing_left()
                setattr(self, name, before)
                self.record.unlink()

    def test_odoo_appearing_before_the_classification_is_written_removes_the_restore(self):
        self.stack.after['unpack'] = lambda: self.stack.containers.append((f'{PROJECT}-odoo-1', 'odoo', 'restarting'))
        code, stdout, _stderr = self.run_main()
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        record = json.loads(stdout)
        self.assertEqual((record['restore_verified'], record['failure']), (False, {'stage': 'container-check', 'reason': 'odoo_appeared'}))
        self.assertIn('drop', self.stack.stages())
        self.assertIn('remove-files', self.stack.stages())
        self.assert_nothing_left()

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
        self.assertTrue(set(self.stack.stages()) <= {'container-check', 'exists-db', 'exists-files', 'storage'})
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

    def test_keeping_the_bucket_of_a_tenant_without_a_storage_binding_is_refused_first(self):
        code, _stdout, stderr = self.run_main('--keep-bucket')
        self.assert_refused_with_nothing_done(code, stderr, message='--keep-bucket needs a configured original')
        self.assertEqual(self.stack.calls, [])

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
            'container-check', 'exists-db', 'exists-files', 'storage', 'inspect-storage',
            'container-check', 'exists-db', 'exists-files', 'storage', 'create', 'restore-db', 'restore-ai', 'unpack',
            'verify-query', 'verify-query', 'verify-query', 'verify-query', 'check-files', 'container-check',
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

    def run_container_script(self, script: str, stdin: bytes = b''):
        """A script of the ``odoo`` container, run here against a directory of this test."""
        data = self.root / 'odoo-data'
        data.mkdir(exist_ok=True)
        return subprocess.run([sys.executable, '-c', script.replace('/var/lib/odoo', str(data))], input=stdin, capture_output=True,
                              check=False), data / 'filestore' / DATABASE

    def test_the_container_writes_exactly_what_the_manifest_states_or_leaves_nothing(self):
        self.run_main()
        size = len(test_backup.ATTACHMENT_BYTES)
        for count, total, word in ((1, size - 1, b'archive_limit'), (0, size, b'archive_limit'), (2, size, b'archive_invalid')):
            with self.subTest(count=count, total=total):
                done, target = self.run_container_script(tenant_restore.unpack_filestore_script(DATABASE, count, total), self.stack.unpacked)
                self.assertNotEqual(done.returncode, 0)
                self.assertIn(word, done.stderr)
                self.assertFalse(target.exists())
        script = tenant_restore.unpack_filestore_script(DATABASE, 1, size)
        done, target = self.run_container_script(script, self.stack.unpacked)
        self.assertEqual((done.returncode, done.stderr), (0, b''))
        self.assertEqual((target / ATTACHMENT).read_bytes(), test_backup.ATTACHMENT_BYTES)
        done, target = self.run_container_script(script, self.stack.unpacked)
        self.assertIn(b'target_exists', done.stderr)
        self.assertTrue((target / ATTACHMENT).exists())

    def test_the_container_reports_the_disk_its_volumes_are_on(self):
        done, _target = self.run_container_script(tenant_restore.DOCKER_DISK_SCRIPT)
        reported, here = disk_space.Disk.from_figures(json.loads(done.stdout)), disk_space.Disk.of(self.root)
        self.assertEqual((reported.device, reported.total), (here.device, here.total))
        self.assertTrue(reported.shared_with(here))

    def test_a_docker_disk_without_room_refuses_the_run_before_the_fetch(self):
        self.stack.docker_disk[2] = disk_space.STORAGE_RESERVE_BYTES
        code, _stdout, stderr = self.run_main()
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('storage_insufficient', stderr)
        self.assertFalse(self.record.exists())
        self.assertEqual([path.name for path in self.state.iterdir()], [])

    def test_a_docker_disk_past_its_alert_level_does_not_refuse_a_run_it_has_room_for(self):
        self.stack.docker_disk[1:] = [1000 * 1024 ** 3, 10 * 1024 ** 3]
        code, _stdout, stderr = self.run_main()
        self.assertEqual(code, EXIT_OK, stderr)

    def test_a_docker_disk_that_filled_up_during_the_fetch_ends_the_run_before_the_database_is_created(self):
        self.stack.after['storage'] = lambda: self.stack.docker_disk.__setitem__(2, 0)
        code, _stdout, _stderr = self.run_main()
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        self.assertNotIn('create', self.stack.stages())
        self.assertEqual(json.loads(self.record.read_text(encoding='utf-8'))['failure'], {'stage': 'storage', 'reason': 'storage_insufficient'})

    def test_the_record_says_who_why_what_and_when_and_holds_no_secret(self):
        code, stdout, stderr = self.run_main()
        self.assertEqual(code, EXIT_OK)
        record = json.loads(self.record.read_text(encoding='utf-8'))
        self.assertEqual({key: record[key] for key in (
            'status', 'tenant', 'database', 'operator', 'reason', 'restore_verified', 'bucket_references',
            'classification_written', 'failure', 'rollback_incomplete', 'record_written',
        )}, {
            'status': 'restored', 'tenant': TENANT, 'database': DATABASE, 'operator': 'operator-one',
            'reason': 'the host was rebuilt', 'restore_verified': True, 'bucket_references': 0,
            'classification_written': True, 'failure': None, 'rollback_incomplete': [], 'record_written': True,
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

    def test_the_reserved_and_the_final_record_name_the_default_bucket_mode(self):
        reserved = []
        self.stack.after['create'] = lambda: reserved.append(json.loads(self.record.read_text(encoding='utf-8')))
        code, stdout, _stderr = self.run_main()
        self.assertEqual(code, EXIT_OK)
        self.assertEqual([(record['status'], record['bucket_mode']) for record in (*reserved, json.loads(stdout))],
                         [('started', 'empty'), ('restored', 'empty')])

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
        self.assertIn('exec pg_restore -h db -U odoo --no-owner -n public --verbose --exit-on-error --single-transaction', script)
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


class TestFaults(RestoreCase):
    def send(self, signum: int):
        return lambda: os.kill(os.getpid(), signum)

    def test_a_termination_signal_mid_stage_removes_everything_and_records_the_failure(self):
        for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            with self.subTest(signal=signum.name):
                self.stack.database_exists = self.stack.files_exist = False
                self.stack.removed.clear()
                self.stack.after.clear()
                self.record.unlink(missing_ok=True)
                self.stack.after['restore-db'] = self.send(signum)
                code, stdout, _stderr = self.run_main()
                self.assertEqual(code, EXIT_NOT_VERIFIED)
                record = json.loads(stdout)
                self.assertEqual((record['status'], record['failure']), ('not_verified', {'stage': 'terminated', 'reason': signum.name}))
                self.assertEqual(json.loads(self.record.read_text(encoding='utf-8')), record)
                self.assertTrue(self.stack.removed and self.stack.removed[0].endswith('-restore-db'))
                self.assertIn('drop', self.stack.stages())
                self.assert_nothing_left()

    def test_a_second_signal_during_the_clean_up_is_ignored(self):
        self.stack.after['restore-db'] = self.send(signal.SIGTERM)
        self.stack.after['drop'] = self.send(signal.SIGTERM)
        code, stdout, _stderr = self.run_main()
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        self.assertEqual(json.loads(stdout)['rollback_incomplete'], [])
        self.assert_nothing_left()

    def test_a_signal_before_anything_is_created_ends_the_run_cleanly(self):
        self.stack.after['exists-db'] = self.send(signal.SIGTERM)
        code, _stdout, stderr = self.run_main()
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        self.assertIn('terminated by SIGTERM', stderr)
        self.assertFalse({'create', 'unpack'} & set(self.stack.stages()))
        self.assertFalse(self.record.exists())
        self.assertEqual(list(self.state.iterdir()), [])

    def test_a_stale_work_directory_of_this_database_is_removed_and_another_databases_is_not(self):
        stale = self.state / f'.restore-original-{DATABASE}-abc123'
        other = self.state / '.restore-original-liwan_other-abc123'
        for directory in (stale, other):
            directory.mkdir(mode=0o700)
            directory.chmod(0o700)
            (directory / 'database.dump').write_bytes(b'decrypted customer data')
        code, _stdout, stderr = self.run_main()
        self.assertEqual((code, stderr), (EXIT_OK, ''))
        self.assertFalse(stale.exists())
        self.assertTrue(other.exists())

    def test_a_work_directory_that_is_not_provably_this_commands_is_refused_and_kept(self):
        loose = self.state / f'.restore-original-{DATABASE}-loose'
        loose.mkdir()
        loose.chmod(0o755)
        code, _stdout, stderr = self.run_main()
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn(str(loose), stderr)
        self.assertTrue(loose.exists())
        loose.rmdir()
        link = self.state / f'.restore-original-{DATABASE}-link'
        link.symlink_to(self.root)
        code, _stdout, stderr = self.run_main()
        self.assertEqual(code, EXIT_REFUSED)
        self.assertTrue(link.is_symlink())
        self.assertNotIn('create', self.stack.stages())

    def test_an_answer_that_is_not_what_the_query_promised_ends_in_exit_3_with_the_record_updated(self):
        self.stack.stuck_answer = 'not a number\n'
        code, stdout, _stderr = self.run_main()
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        record = json.loads(stdout)
        self.assertEqual(record['failure'], {'stage': 'verify', 'reason': 'unreadable_answer_ValueError'})
        self.assertEqual(json.loads(self.record.read_text(encoding='utf-8'))['status'], 'not_verified')
        self.assert_nothing_left()

    def test_a_filestore_answer_that_is_not_json_is_a_refusal(self):
        self.stack.files_answer = 'oops'
        code, _stdout, stderr = self.run_main()
        self.assert_refused_with_nothing_done(code, stderr, message='could not be inspected')

    def test_a_fetch_that_runs_out_of_disk_is_a_refusal_not_a_traceback(self):
        with mock.patch.object(tenant_restore, 'fetch_artifact', side_effect=OSError(28, 'No space left on device')):
            code, _stdout, stderr = self.run_main()
        self.assert_refused_with_nothing_done(code, stderr, message='No space left on device')

    def test_a_create_that_times_out_is_reported_and_the_database_is_left_alone(self):
        self.stack.timeout = {'create'}
        code, stdout, stderr = self.run_main()
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        record = json.loads(stdout)
        self.assertEqual(record['failure'], {'stage': 'create', 'reason': 'timeout'})
        self.assertEqual(record['rollback_incomplete'], ['database_unconfirmed'])
        self.assertIn('database_unconfirmed', stderr)
        self.assertNotIn('drop', self.stack.stages())
        self.assertTrue(self.stack.removed[0].endswith('-create'))
        self.assertTrue(self.stack.database_exists)

    def test_a_create_that_cannot_start_docker_records_nothing_about_the_database(self):
        self.stack.unavailable = {'create'}
        self.stack.database_exists = False
        code, stdout, _stderr = self.run_main()
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        record = json.loads(stdout)
        self.assertEqual(record['failure'], {'stage': 'create', 'reason': 'command_unavailable'})
        self.assertEqual(record['rollback_incomplete'], [])
        self.assertNotIn('drop', self.stack.stages())

    def test_a_signal_during_the_create_stage_is_reported_as_unconfirmed_not_as_removed(self):
        self.stack.after['create'] = self.send(signal.SIGTERM)
        code, stdout, stderr = self.run_main()
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        record = json.loads(stdout)
        self.assertEqual(record['failure'], {'stage': 'terminated', 'reason': 'SIGTERM'})
        self.assertEqual(record['rollback_incomplete'], ['database_unconfirmed'])
        self.assertIn('not everything this run created could be removed or confirmed', stderr)
        self.assertNotIn('drop', self.stack.stages())
        self.assertTrue(self.stack.database_exists)

    def test_a_database_created_by_this_runs_own_create_is_dropped_when_a_later_stage_fails(self):
        self.stack.fail['restore-db'] = 'boom'
        code, stdout, _stderr = self.run_main()
        self.assertEqual((code, json.loads(stdout)['rollback_incomplete']), (EXIT_NOT_VERIFIED, []))
        self.assertIn('drop', self.stack.stages())
        self.assertFalse(self.stack.database_exists)

    def test_a_verified_restore_whose_record_cannot_be_written_exits_4_and_prints_the_record(self):
        with mock.patch.object(tenant_restore, 'replace_record', side_effect=OSError(28, 'No space left on device')):
            code, stdout, stderr = self.run_main()
        self.assertEqual(code, EXIT_RECORD_UNWRITTEN)
        record = json.loads(stdout)
        self.assertEqual((record['restore_verified'], record['record_written'], record['status']), (True, False, 'restored'))
        self.assertIn('could not be written', stderr)
        self.assertTrue(self.stack.database_exists and self.stack.files_exist)
        self.assertTrue(self.stack.classification.exists())
        self.assertEqual(json.loads(self.record.read_text(encoding='utf-8'))['status'], 'started')

    def test_a_restore_that_does_not_verify_and_cannot_write_its_record_still_exits_3(self):
        self.stack.fail['restore-db'] = 'boom'
        with mock.patch.object(tenant_restore, 'replace_record', side_effect=OSError(28, 'No space left on device')):
            code, stdout, _stderr = self.run_main()
        self.assertEqual((code, json.loads(stdout)['record_written']), (EXIT_NOT_VERIFIED, False))
        self.assert_nothing_left()


class TestPrecedence(RestoreCase):
    """When several refusals hold at once, the documented order decides which one the operator sees."""

    def test_the_documented_order(self):
        hold = ReleaseHold(lock_directory())
        self.stack.containers = [(f'{PROJECT}-odoo-1', 'odoo', 'running')]
        self.stack.database_exists = self.stack.files_exist = True
        self.stack.classification.parent.mkdir()
        self.stack.classification.write_text('{}', encoding='utf-8')
        self.assertEqual(hold.acquire([DATABASE], wait_seconds=0), [])
        self.addCleanup(hold.release)
        # 3 comes before 4: a held database is reported as held, whatever else is wrong.
        self.assertEqual(self.run_main()[0], EXIT_HELD)
        hold.release()
        expected = (
            ('is not stopped', lambda: self.stack.containers.clear()),                      # 4
            ('already exists', lambda: setattr(self.stack, 'database_exists', False)),      # 5, database before files
            ('filestore', lambda: setattr(self.stack, 'files_exist', False)),
            ('is not the classification', lambda: self.stack.classification.write_bytes(
                tenant_restore.classification_bytes(DATABASE))),                            # 6
        )
        for message, fix in expected:
            code, _stdout, stderr = self.run_main()
            self.assertEqual(code, EXIT_REFUSED, stderr)
            self.assertIn(message, stderr)
            fix()
        self.assertEqual(self.run_main()[0], EXIT_OK)

    def test_the_manifest_tenant_comes_before_the_hold_and_the_binding_comes_first(self):
        key = artifact.artifact_prefix(TENANT, 'hourly', self.manifest.captured_at) + artifact.MANIFEST_NAME
        self.store.delete(key)
        self.store.put(key, replace(self.manifest, tenant='other').to_json(self.keyring).encode('utf-8'))
        hold = ReleaseHold(lock_directory())
        self.assertEqual(hold.acquire([DATABASE], wait_seconds=0), [])
        self.addCleanup(hold.release)
        code, _stdout, stderr = self.run_main()
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('does not name the tenant asked for', stderr)
        code, _stdout, stderr = self.run_main(tenant='gone')
        self.assertIn('retired', stderr)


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

    def test_filestore_accepts_a_large_member_with_authenticated_totals(self):
        size = 8 * 1024 ** 3
        with tempfile.TemporaryDirectory() as raw:
            archive = Path(raw).resolve() / 'filestore.tar'
            header = tarfile.TarInfo('ab/cdef')
            header.size = size
            # Seek over the payload so the tar has a regular 8 GiB member without allocating 8 GiB on disk.
            with archive.open('wb') as output:
                output.write(header.tobuf(format=tarfile.GNU_FORMAT))
                output.seek(size, os.SEEK_CUR)
                output.write(bytes(2 * tarfile.BLOCKSIZE))
            tenant_restore.validate_archive(archive, 1, size)
            with self.assertRaisesRegex(tenant_restore.ArchiveRefusedError, 'archive_limit'):
                tenant_restore.validate_archive(archive, 1, size - 1)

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
            script = stack.remove_filestore_script('liwan_a').replace(stack.FILESTORE_ROOT, str(root))
            subprocess.run([sys.executable, '-c', script], check=True)
            self.assertEqual(sorted(path.name for path in root.iterdir()), ['liwan_b'])
            (root / 'liwan_c').symlink_to(root / 'liwan_b')
            script = stack.remove_filestore_script('liwan_c').replace(stack.FILESTORE_ROOT, str(root))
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
            runtime = stack.RuntimeConfig(PROJECT, Path(raw), Path(raw), Path(raw))
            binding = {'database': 'liwan_a', 'filestore': 'liwan_a', 'retired': False}
            for reason in ('', 'two\nlines', 'x' * 501):
                with self.subTest(reason=reason), self.assertRaises(BackupError):
                    RestoreRequest(TENANT, binding, runtime, Path(raw) / 'record.json', reason)

    def test_a_database_name_that_is_not_a_plain_identifier_is_refused_as_a_binding(self):
        with tempfile.TemporaryDirectory() as raw:
            runtime = stack.RuntimeConfig(PROJECT, Path(raw), Path(raw), Path(raw))
            binding = {'database': 'Liwan-A', 'filestore': 'Liwan-A', 'retired': False}
            request = RestoreRequest(TENANT, binding, runtime, Path(raw) / 'record.json', 'because')
            with self.assertRaises(BackupError):
                _ = request.database


if __name__ == '__main__':
    unittest.main()
