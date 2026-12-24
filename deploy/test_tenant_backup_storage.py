# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Exercise the registry CLI and encrypted artifact with an isolated S3 transport."""
import hashlib
import http.client
import io
import json
import os
import re
import signal
import tarfile
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from deploy import s3_client, test_backup, test_restore_original
from deploy.backup import artifact, cli, verify
from deploy.backup.verify import RestoreTools
from deploy.test_backup_bucket import FakeS3Transport

TENANT = test_backup.TENANT
DATABASE = 'liwan_scratch'
DRILL_DATABASE = 'liwan_scratch_round_trip'
STORAGE_ENV = 'LIWAN_TENANT_BACKUP_STORAGE_CONFIG'
ENDPOINT = 'https://fixture.compat.objectstorage.me-jeddah-1.oraclecloud.com'
DRILL_ENDPOINT = 'https://fixturedrill.compat.objectstorage.me-jeddah-1.oraclecloud.com'
EXTERNAL = '77/invoice-47-checksum.pdf'
LOCAL = '77/local-file'
PREFIX = '@bucket/tenant_files'
PAYLOAD = b'invoice bytes from remote'
UNRELATED = {'90/written-after-the-capture': b'live object the artifact does not name'}
LOCAL_PAYLOAD = b'local filestore bytes'


def location(bucket, endpoint=ENDPOINT):
    return {
        'endpoint': endpoint, 'bucket': bucket, 'access_key': 'fixture-access-key',
        'secret_key': 'fixture-secret-key',
    }


def locations():
    return {'database': DATABASE, 'source': location('liwan-tenant-acme'),
            'original': location('liwan-tenant-acme'),
            'drills': {DRILL_DATABASE: location('liwan-scratch-acme', DRILL_ENDPOINT)}}


class KeptBucket:
    """The live bucket of a moving workspace: reads are answered, anything else is recorded and fails the test."""

    def __init__(self, name, objects, nothing_created):
        self.store = FakeS3Transport(name, objects)
        self.nothing_created = nothing_created
        self.refuse = {}  # method -> the HTTP status the provider answers, or the error the transport raises
        self.reads = []  # (method, whether the run had created nothing yet)
        self.mutations = []

    def __call__(self, request):
        if request.method not in ('GET', 'HEAD'):
            self.mutations.append(request.method)
            raise AssertionError(f'{request.method} reached the kept bucket')
        self.reads.append((request.method, self.nothing_created()))
        if request.method in self.refuse:
            refusal = self.refuse[request.method]
            if isinstance(refusal, Exception):
                raise refusal
            return refusal, {}, b''
        return self.store(request)


class TestRegistryBucketCapture(test_backup.PipelineCase):
    def setUp(self):
        super().setUp()
        self.local = self.filestore() / LOCAL
        self.local.parent.mkdir()
        self.local.write_bytes(LOCAL_PAYLOAD)
        self.config = self.root / 'storage.json'
        self.tenant_location = locations()
        self.write_config()
        self.code = 'tenant_files'
        self.external_attachment = True
        self.duplicate_attachment = False
        self.attachment_pages = []
        self.change_read_back = lambda rows: rows
        self.shell = self.root / 'odoo-drill'
        self.shell.touch(mode=0o700)
        self.shell_attestation = 'LIWAN_DRILL_BUCKET_VERIFIED 1\n'
        self.storage_overrides = {}
        self.storage_codes = ('tenant_files',)
        self.live_endpoint = ENDPOINT
        self.live_bucket = 'liwan-tenant-acme'
        self.source_objects = FakeS3Transport(self.live_bucket, {EXTERNAL: PAYLOAD})
        self.drill_objects = FakeS3Transport('liwan-scratch-acme')
        self.requests = []
        transport = patch.object(s3_client, 'urlopen_transport', self.transport)
        transport.start()
        self.addCleanup(transport.stop)
        self.runner = test_backup.Runner(self.capture_command)

    def write_config(self):
        self.config.write_text(json.dumps({'schema_version': 1, 'tenants': {TENANT: self.tenant_location}}))
        self.config.chmod(0o600)

    def transport(self, request):
        self.requests.append((request.method, request.url))
        host = urlsplit(request.url).hostname
        if host == urlsplit(ENDPOINT).hostname:
            return self.source_objects(request)
        assert host == urlsplit(DRILL_ENDPOINT).hostname, request.url
        return self.drill_objects(request)

    def capture_command(self, argv, **kwargs):
        if '--table=fs_storage' in argv:
            target = Path(argv[argv.index('-f') + 1])
            target.write_text(test_backup.copy_script('fs_storage', ('code', 'protocol', 'directory_path', 'options', 'eval_options_from_env'), [
                (code, 's3', self.live_bucket, json.dumps(dict(self.storage_options(), **self.storage_overrides)), 'f')
                for code in self.storage_codes
            ]))
            return test_backup.Completed()
        def rows():
            local = test_backup.attachment_rows(self.filestore())
            if not self.external_attachment:
                return local
            external = (47, 'External invoice', f'{self.code}://{EXTERNAL}', len(PAYLOAD), hashlib.sha1(PAYLOAD).hexdigest())
            if self.duplicate_attachment:
                return [*local, external, (48, *external[1:])]
            return [*local, external]
        return self.postgres(attachments=rows)(argv, **kwargs)

    def storage_options(self):
        return {
            'endpoint_url': self.live_endpoint,
            'key': 'fixture-access-key',
            'secret': 'fixture-secret-key',
            'client_kwargs': {'region_name': 'us-east-1'},
            'config_kwargs': {'s3': {'addressing_style': 'path'}, 'request_checksum_calculation': 'when_required',
                              'response_checksum_validation': 'when_required'},
            's3_additional_kwargs': {'ChecksumAlgorithm': 'SHA256'},
        }

    def environment(self):
        from deploy.test_backup import TestCommandLine
        return {**self.key_environment(), **TestCommandLine.registry_environment(self), STORAGE_ENV: str(self.config),
                'LIWAN_BACKUP_DRILL_ODOO_SHELL': str(self.shell)}

    def run_command(self, argv, *, runner=None, tools=None):
        import contextlib
        import io

        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, self.environment()), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = cli.main(argv, runner=runner or self.runner, tools=tools)
        return code, stdout.getvalue(), stderr.getvalue()

    def capture_cli(self):
        return self.run_command(test_backup.TestCommandLine.capture_argv(self))

    def check_no_capture(self):
        code, stdout, stderr = self.capture_cli()
        self.assertEqual(code, cli.EXIT_REFUSED, (stdout, stderr))
        self.assertFalse(s3_client.FilesystemStore(self.root / 'cli-bucket').list(TENANT))
        self.assertNotIn('fixture-secret-key', stderr)
        return stderr

    def test_registry_capture_round_trips_mixed_store_into_isolated_verify(self):
        code, stdout, stderr = self.capture_cli()
        self.assertEqual((code, stderr), (0, ''))
        self.assertEqual(json.loads(stdout)['contents_object_count'], 2)
        from deploy.s3_client import FilesystemStore
        captured = test_backup.TestCommandLine.fetch_artifact_dir(self, FilesystemStore(self.root / 'cli-bucket'))
        self.assertEqual((captured / artifact.OBJECTS_DIRECTORY / PREFIX / EXTERNAL).read_bytes(), PAYLOAD)
        self.assertEqual((captured / artifact.OBJECTS_DIRECTORY / LOCAL).read_bytes(), LOCAL_PAYLOAD)
        self.restore_sql = []
        target = self.root / 'drill' / DRILL_DATABASE
        before_drill = list(self.requests)
        with patch.object(verify, 'expected_modules', return_value=['liwan_core']):
            self.pg_dump()
            code, stdout, stderr = self.run_command([
                'verify', '--tenant', TENANT, '--backup-dir', str(captured), '--target-db', DRILL_DATABASE,
                '--target-filestore', str(target), '--pg-restore', str(self.root / 'pg_restore'),
                '--psql', str(self.root / 'pg_dump'), '--pg-user', 'postgres',
            ], runner=self.verify_command)
        self.assertEqual((code, stderr), (0, ''))
        report = json.loads(stdout)
        self.assertTrue(report['restore_verified'])
        self.assertTrue(report['odoo_bucket_verified'])
        self.assertEqual((target / LOCAL).read_bytes(), LOCAL_PAYLOAD)
        self.assertEqual(self.drill_objects.objects, {EXTERNAL: PAYLOAD})
        self.assertEqual(self.source_objects.objects, {EXTERNAL: PAYLOAD})
        self.assertTrue(all(DRILL_ENDPOINT in url for _, url in self.requests[len(before_drill):]))
        self.assertTrue(any('ALLOW_CONNECTIONS false' in cmd for cmd in self.restore_sql))

    def verify_command(self, argv, **kwargs):
        if argv[0] == str(self.shell):
            self.assertEqual((argv[1], argv[3]), (DRILL_DATABASE, urlsplit(DRILL_ENDPOINT).hostname))
            self.assertNotIn('fixture-secret-key', ' '.join(argv))
            self.assertIn(DRILL_ENDPOINT, kwargs['input'])
            self.assertNotIn(ENDPOINT, kwargs['input'])
            self.assertEqual(self.drill_objects.objects, {EXTERNAL: PAYLOAD})
            self.assertNotIn(STORAGE_ENV, kwargs['env'])
            return test_backup.Completed(stdout=self.shell_attestation)
        self.restore_sql.append(kwargs.get('input') or ' '.join(argv))
        sql = argv[-1]
        if sql == verify.SQL_POWERFUL_ROLES:
            return test_backup.Completed(stdout='0\n')
        if sql == verify.SQL_ATTACHMENTS:
            return test_backup.Completed(stdout=f'{LOCAL}\n' + (f'tenant_files://{EXTERNAL}\n' if self.external_attachment else ''))
        if sql == verify.SQL_INSTALLED_NAMES:
            return test_backup.Completed(stdout='liwan_core\n')
        if sql == verify.SQL_STUCK:
            return test_backup.Completed(stdout='0\n')
        if 'checksum' in sql:
            return test_backup.Completed(stdout=self.attachment_answer(sql))
        return test_backup.Completed()

    def attachment_answer(self, sql):
        rows = [[1, None, hashlib.sha1(b'abc').hexdigest(), 3],
                [2, LOCAL, hashlib.sha1(LOCAL_PAYLOAD).hexdigest(), len(LOCAL_PAYLOAD)]]
        if self.external_attachment:
            external = [47, f'tenant_files://{EXTERNAL}', hashlib.sha1(PAYLOAD).hexdigest(), len(PAYLOAD)]
            rows.append(external)
            if self.duplicate_attachment:
                rows.append([48, *external[1:]])
        rows = self.change_read_back(rows)
        page = re.search(r'(?:WHERE id > (-?\d+) )?ORDER BY id LIMIT (\d+)', sql)
        self.assertIsNotNone(page, sql)
        after, size = page.groups()
        after, size = None if after is None else int(after), int(size)
        self.attachment_pages.append((after, size))
        return json.dumps([row for row in rows if after is None or row[0] > after][:size])

    def drill_cli(self):
        self.restore_sql = []
        self.pg_dump()
        tools = RestoreTools(pg_restore=self.root / 'pg_restore', psql=self.root / 'pg_dump', runner=self.verify_command)
        before_drill = list(self.requests)
        with patch.object(verify, 'expected_modules', return_value=['liwan_core']):
            result = self.run_command([
                'drill', '--tenant', TENANT, '--scratch-root', str(self.root / 'drill'), '--target-db', DRILL_DATABASE,
                '--pg-user', 'postgres', '--store-root', str(self.root / 'cli-bucket'), '--now', test_backup.STAMP,
            ], tools=tools)
        self.assertTrue(all(DRILL_ENDPOINT in url for _, url in self.requests[len(before_drill):]))
        return result

    def test_drill_authenticates_and_restores_from_offsite_artifact(self):
        self.assertEqual(self.capture_cli()[0], 0)
        code, out, err = self.drill_cli()
        self.assertEqual((code, err), (0, ''))
        self.assertTrue(json.loads(out)['restore_verified'])
        self.assertEqual(self.drill_objects.objects, {EXTERNAL: PAYLOAD})

    def test_drill_verifies_duplicates_across_bounded_pages(self):
        self.duplicate_attachment = True
        self.assertEqual(self.capture_cli()[0], 0)
        with patch.object(verify, 'ATTACHMENT_PAGE_SIZE', 1):
            code, out, err = self.drill_cli()
        self.assertEqual((code, err), (0, ''))
        self.assertTrue(json.loads(out)['restore_verified'])
        self.assertEqual(self.attachment_pages, [(None, 1), (1, 1), (2, 1), (47, 1), (48, 1)])
        self.assertEqual(self.drill_objects.objects, {EXTERNAL: PAYLOAD})

    def test_drill_refuses_short_and_excess_rows_before_writing_objects(self):
        self.assertEqual(self.capture_cli()[0], 0)
        changes = {'missing inline row': lambda rows: rows[1:],
                   'extra inline row': lambda rows: [*rows, [99, None, None, None]]}
        for change_name, change in changes.items():
            with self.subTest(change=change_name):
                self.change_read_back = change
                with patch.object(verify, 'ATTACHMENT_PAGE_SIZE', 1):
                    code, out, err = self.drill_cli()
                self.assertEqual(code, cli.EXIT_REFUSED, (out, err))
                self.assertIn('attachment count', err)
                self.assertTrue(any('DROP DATABASE' in sql for sql in self.restore_sql))
                self.assertEqual(self.drill_objects.objects, {})

    def test_drill_fails_closed_without_odoo_attestation_and_does_not_forward_shell_output(self):
        self.assertEqual(self.capture_cli()[0], 0)
        self.shell_attestation = 'unexpected child output including fixture-secret-key'
        code, out, err = self.drill_cli()
        self.assertEqual(code, cli.EXIT_REFUSED, (out, err))
        self.assertIn('destination attachment bucket', err)
        self.assertNotIn('fixture-secret-key', err + out)
        self.assertTrue(any('DROP DATABASE' in sql for sql in self.restore_sql))
        self.assertFalse((self.root / 'drill' / 'filestore' / DRILL_DATABASE).exists())

    def test_drill_requires_an_egress_boundary_distinct_from_live_hostname(self):
        self.tenant_location['drills'][DRILL_DATABASE]['endpoint'] = ENDPOINT
        self.write_config()
        self.assertIn('distinct OCI endpoint', self.check_no_capture())
        self.assertEqual(self.requests, [])

    def test_capture_rejects_storage_state_original_restore_cannot_rebind(self):
        for external, codes in ((True, ('tenant_files', 'tenant_files_next')),
                                (False, ('tenant_files', 'tenant_files_next')),
                                (False, ()), (False, ('foreign_files',))):
            with self.subTest(external=external, storage=codes):
                self.external_attachment, self.storage_codes = external, codes
                self.assertIn('storage binding', self.check_no_capture())
        self.assertEqual(self.requests, [])

    def test_local_only_drill_with_oci_binding_has_verified_status(self):
        self.external_attachment = False
        self.assertEqual(self.capture_cli()[0], 0)
        code, out, err = self.drill_cli()
        self.assertEqual((code, err), (0, ''))
        self.assertNotIn('odoo_bucket_verified', json.loads(out)['checks'])
        code, out, err = self.run_command([
            'status', '--record', str(self.root / 'drill' / 'restore-drill.json'), '--now', '2026-11-08T00:01:00+00:00',
        ])
        self.assertEqual((code, err), (0, ''))
        self.assertTrue(json.loads(out)['restore_verified'])

    def test_capture_refuses_client_endpoint_override(self):
        self.storage_overrides = {'client_kwargs': {'region_name': 'us-east-1', 'endpoint_url': DRILL_ENDPOINT}}
        self.assertIn('storage binding', self.check_no_capture())
        self.assertEqual(self.requests, [])

    def test_capture_refuses_an_insecure_operator_configuration(self):
        self.config.chmod(0o644)
        self.assertIn('private operator-owned', self.check_no_capture())
        self.assertEqual(self.requests, [])

    def test_capture_refuses_another_registry_database_before_any_storage_access(self):
        self.tenant_location['database'] = 'liwan_other'
        self.write_config()
        self.assertIn('registry', self.check_no_capture())
        self.assertEqual(self.requests, [])

    def test_capture_refuses_another_namespace_in_dump_before_any_storage_access(self):
        self.live_endpoint = 'https://another.compat.objectstorage.me-jeddah-1.oraclecloud.com'
        self.assertIn('storage binding', self.check_no_capture())
        self.assertEqual(self.requests, [])

    def test_capture_refuses_an_unbound_storage_code_before_any_storage_access(self):
        self.code = 'foreign_files'
        self.assertIn('storage code', self.check_no_capture())
        self.assertEqual(self.requests, [])

    def test_capture_refuses_missing_object(self):
        self.source_objects.objects.pop(EXTERNAL)
        self.assertIn('1 referenced object(s) missing and 0 altered', self.check_no_capture())

    def test_capture_refuses_altered_object(self):
        self.source_objects.objects[EXTERNAL] = b'!' * len(PAYLOAD)
        self.assertIn('0 referenced object(s) missing and 1 altered', self.check_no_capture())

    def test_capture_reports_confirmed_remote_throttling_for_scheduler_retry(self):
        self.source_objects = lambda request: (429, {}, b'')
        code, stdout, stderr = self.capture_cli()
        self.assertEqual(code, 76, (stdout, stderr))

    def test_capture_refuses_a_drill_destination_that_is_the_live_bucket(self):
        self.tenant_location['drills'][DRILL_DATABASE] = self.tenant_location['source']
        self.write_config()
        self.assertIn('isolated', self.check_no_capture())
        self.assertEqual(self.requests, [])

    def original_setup(self):
        self.original_objects = FakeS3Transport(self.live_bucket)
        config = self.root / 'runtime.json'
        state = self.root / 'state'
        compose_file = self.root / 'compose.yaml'
        env_file = self.root / 'compose.env'
        state.mkdir()
        compose_file.touch()
        env_file.touch()
        config.write_text(json.dumps({
            'schemaVersion': 1, 'projectName': 'liwan-shared-test', 'composeFile': str(compose_file),
            'envFile': str(env_file), 'stateDir': str(state), 'domainSuffix': 'example.test',
        }))
        stack = test_restore_original.Stack(self.root)
        stack.attachments = f'{LOCAL}\n' + (f'tenant_files://{EXTERNAL}\n' if self.external_attachment else '')
        answer = stack.answer

        def fake_stack(stage, arguments, kwargs):
            if stage == 'inspect-storage':
                if not kwargs['stdin'].read().startswith(b'PGDMP'):
                    raise AssertionError('storage read did not use the artifact dump')
                return test_backup.copy_script('fs_storage',
                    ('code', 'protocol', 'directory_path', 'options', 'eval_options_from_env'),
                    [('tenant_files', 's3', self.live_bucket, json.dumps(self.storage_options()), 'f')])
            if stage == 'verify-query' and 'checksum' in arguments[-1]:
                return self.attachment_answer(arguments[-1])
            return answer(stage, arguments, kwargs)
        stack.answer = fake_stack
        command = [
            'restore-original', '--tenant', TENANT, '--runtime-config', str(config),
            '--record', str(self.root / 'restore.json'), '--reason', 'test recovery',
            '--store-root', str(self.root / 'cli-bucket'),
        ]
        return command, stack

    def restore_original_cli(self, command, stack):
        capture, _, err = self.capture_cli()
        self.assertEqual((capture, err), (0, ''))
        def original_transport(request):
            self.assertEqual(urlsplit(request.url).path.split('/')[1], self.live_bucket)
            self.requests.append((request.method, request.url))
            return self.original_objects(request)
        with patch.object(verify, 'expected_modules', return_value=['liwan_api', 'liwan_core']), \
                patch.object(s3_client, 'urlopen_transport', original_transport):
            return self.run_command(command, runner=stack)

    def test_restore_original_mixed_capture_reads_back_objects_and_enables_database(self):
        self.duplicate_attachment = True
        command, stack = self.original_setup()
        with patch.object(verify, 'ATTACHMENT_PAGE_SIZE', 1):
            code, out, err = self.restore_original_cli(command, stack)
        self.assertEqual((code, err), (0, ''))
        record = json.loads(out)
        self.assertTrue(record['restore_verified'])
        self.assertTrue(record['bucket_binding_verified'])
        self.assertEqual(record['bucket_objects_verified'], 1)
        self.assertEqual(record['checks']['attachment_files_referenced'], 2)
        self.assertEqual(self.attachment_pages, [(None, 1), (1, 1), (2, 1), (47, 1), (48, 1)])
        self.assertEqual(self.original_objects.objects, {EXTERNAL: PAYLOAD})
        with tarfile.open(fileobj=io.BytesIO(stack.unpacked)) as unpacked:
            self.assertEqual(unpacked.getnames(), [LOCAL])
            self.assertEqual(unpacked.extractfile(LOCAL).read(), LOCAL_PAYLOAD)
        self.assertEqual(self.source_objects.objects, {EXTERNAL: PAYLOAD})
        self.assertTrue(stack.classification.exists())
        self.assertNotIn('fixture-secret-key', out)

    def test_restore_original_rolls_back_when_attachment_rows_are_missing(self):
        command, stack = self.original_setup()
        self.change_read_back = lambda rows: rows[1:]

        code, out, err = self.restore_original_cli(command, stack)

        self.assertEqual(code, cli.EXIT_NOT_VERIFIED, (out, err))
        self.assertIn('attachment count', json.loads(out)['failure']['reason'])
        self.assertFalse(stack.database_exists)
        self.assertFalse(stack.files_exist)
        self.assertFalse(stack.classification.exists())
        self.assertEqual(self.original_objects.objects, {})

    def test_restore_original_refuses_a_nonempty_attachment_bucket_before_database_create(self):
        command, stack = self.original_setup()
        self.original_objects.objects['unrelated'] = b'keep this'
        code, out, err = self.restore_original_cli(command, stack)
        self.assertEqual(code, 2, (out, err))
        self.assertIn('not empty', err)
        self.assertNotIn('create', stack.stages())
        self.assertEqual(self.original_objects.objects, {'unrelated': b'keep this'})

    def test_restore_original_rolls_back_database_filestore_and_marks_uncertain_objects_on_readback_failure(self):
        command, stack = self.original_setup()
        send = self.original_objects
        def corrupt(request):
            if request.method == 'GET' and request.download is not None:
                request.download.write(b'!' * len(PAYLOAD))
                return 200, {}, b''
            return send(request)
        self.original_objects = corrupt
        code, out, err = self.restore_original_cli(command, stack)
        self.assertEqual(code, 3, (out, err))
        record = json.loads(out)
        self.assertFalse(record['restore_verified'])
        self.assertEqual(record['rollback_incomplete'], ['bucket_objects'])
        self.assertFalse(stack.database_exists)
        self.assertFalse(stack.files_exist)
        self.assertFalse(stack.classification.exists())
        self.assertEqual(send.objects, {EXTERNAL: PAYLOAD})

    def test_restore_original_refuses_a_mismatched_runtime_key(self):
        command, stack = self.original_setup()
        self.tenant_location['original']['secret_key'] = 'rotated-runtime-key'
        self.write_config()
        code, out, err = self.restore_original_cli(command, stack)
        self.assertEqual(code, 2, (out, err))
        self.assertIn('storage binding', err)
        self.assertNotIn('create', stack.stages())
        self.assertNotIn('rotated-runtime-key', err)
        self.assertEqual(self.original_objects.objects, {})

    def test_restore_original_refuses_untrusted_storage_even_with_no_external_attachments(self):
        self.external_attachment = False
        command, stack = self.original_setup()
        self.tenant_location['original']['secret_key'] = 'rotated-runtime-key'
        self.write_config()
        code, out, err = self.restore_original_cli(command, stack)
        self.assertEqual(code, 2, (out, err))
        self.assertIn('storage binding', err)
        self.assertNotIn('create', stack.stages())

    def test_restore_original_requires_a_trusted_target_when_only_storage_configuration_exists(self):
        self.external_attachment = False
        command, stack = self.original_setup()
        del self.tenant_location['original']
        self.write_config()
        code, out, err = self.restore_original_cli(command, stack)
        self.assertEqual(code, 2, (out, err))
        self.assertIn('original attachment bucket', err)
        self.assertNotIn('create', stack.stages())

    def test_restore_original_binds_configured_storage_even_with_zero_external_references(self):
        self.external_attachment = False
        command, stack = self.original_setup()
        code, out, err = self.restore_original_cli(command, stack)
        self.assertEqual((code, err), (0, ''))
        report = json.loads(out)
        self.assertTrue(report['bucket_binding_verified'])
        self.assertEqual(report['bucket_objects_verified'], 0)
        self.assertEqual(self.original_objects.objects, {})

    def keep_setup(self, objects=None):
        command, stack = self.original_setup()
        self.record = self.root / 'restore.json'
        self.original_objects = KeptBucket(self.live_bucket, {EXTERNAL: PAYLOAD, **UNRELATED} if objects is None else objects,
                                           lambda: not stack.database_exists and not self.record.exists())
        return [*command, '--keep-bucket'], stack

    def restore_keeping_bucket(self, command, stack, *, pinned=True):
        """Run the command; whatever its outcome, the bucket saw no write and no key or credential was printed."""
        kept = self.original_objects
        before = dict(kept.store.objects)
        capture = self.capture_cli

        def capture_and_pin():
            code, out, err = capture()
            if pinned:
                command.extend(['--artifact-ref', json.dumps(json.loads(out)['artifact_ref'])])
            return code, out, err

        with patch.object(self, 'capture_cli', capture_and_pin):
            code, out, err = self.restore_original_cli(command, stack)
        self.assertEqual(kept.mutations, [])
        self.assertEqual(kept.store.objects, before)
        self.assertTrue(all(nothing_created for _, nothing_created in kept.reads), kept.reads)
        record = self.record.read_text() if self.record.exists() else ''
        for secret in (EXTERNAL, Path(EXTERNAL).name, *UNRELATED, 'fixture-access-key', 'fixture-secret-key'):
            self.assertNotIn(secret, out + err + record)
        return code, out, err

    def check_keep_refused(self, command, stack, *, pinned=True):
        code, out, err = self.restore_keeping_bucket(command, stack, pinned=pinned)
        self.assertEqual(code, cli.EXIT_REFUSED, (out, err))
        self.assertFalse({'create', 'restore-db', 'unpack', 'drop', 'remove-files'} & set(stack.stages()))
        self.assertFalse(self.record.exists())
        self.assertFalse(stack.classification.exists())
        self.assertEqual(list((self.root / 'state').iterdir()), [])
        return out, err

    def check_keep_unproven(self, counts, command, stack):
        out, err = self.check_keep_refused(command, stack)
        self.assertEqual(json.loads(out), {'status': 'refused', 'reason': 'kept_bucket_unproven'})
        self.assertIn(counts, err)

    def check_keep_rolled_back(self, command, stack):
        code, out, err = self.restore_keeping_bucket(command, stack)
        self.assertEqual(code, cli.EXIT_NOT_VERIFIED, (out, err))
        self.assertIn('drop', stack.stages())
        self.assertFalse(stack.database_exists)
        self.assertFalse(stack.files_exist)
        self.assertFalse(stack.classification.exists())
        record = json.loads(out)
        self.assertEqual((record['restore_verified'], record['bucket_mode'], record['rollback_incomplete']), (False, 'keep', []))
        return record

    def test_restore_original_keeps_a_live_bucket_that_proves_every_external_object(self):
        self.duplicate_attachment = True
        command, stack = self.keep_setup()
        reserved = []
        stack.after['create'] = lambda: reserved.append(json.loads(self.record.read_text()))
        code, out, err = self.restore_keeping_bucket(command, stack)
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(self.original_objects.reads, [('HEAD', True), ('GET', True)])
        record = json.loads(out)
        self.assertEqual([(entry['status'], entry['bucket_mode']) for entry in (*reserved, record)],
                         [('started', 'keep'), ('restored', 'keep')])
        self.assertTrue(record['restore_verified'])
        self.assertTrue(record['bucket_binding_verified'])
        self.assertEqual((record['bucket_references'], record['bucket_objects_verified']), (1, 1))
        self.assertTrue(stack.database_exists and stack.classification.exists())
        with tarfile.open(fileobj=io.BytesIO(stack.unpacked)) as unpacked:
            self.assertEqual(unpacked.getnames(), [LOCAL])

    def test_restore_original_keeps_a_bound_bucket_the_artifact_references_nothing_in(self):
        self.external_attachment = False
        command, stack = self.keep_setup()
        code, out, err = self.restore_keeping_bucket(command, stack)
        self.assertEqual((code, err), (0, ''))
        record = json.loads(out)
        self.assertEqual((record['bucket_references'], record['bucket_objects_verified']), (0, 0))
        self.assertTrue(record['bucket_binding_verified'])

    def test_restore_original_refuses_to_keep_a_bucket_that_misses_an_object(self):
        self.check_keep_unproven('1 missing, 0 altered, 0 of another size', *self.keep_setup(UNRELATED))

    def test_restore_original_refuses_to_keep_an_altered_object_of_the_same_size(self):
        self.check_keep_unproven('0 missing, 1 altered, 0 of another size', *self.keep_setup({EXTERNAL: b'!' * len(PAYLOAD)}))

    def test_restore_original_refuses_to_keep_an_altered_object_of_another_size(self):
        self.check_keep_unproven('0 missing, 0 altered, 1 of another size', *self.keep_setup({EXTERNAL: PAYLOAD + b'!'}))

    def test_restore_original_refuses_to_keep_a_bucket_it_may_not_read(self):
        command, stack = self.keep_setup()
        self.original_objects.refuse['HEAD'] = 403
        self.check_keep_unproven('0 missing, 0 altered, 1 of another size or unreadable', command, stack)

    def test_restore_original_refuses_to_keep_a_bucket_whose_download_is_denied(self):
        command, stack = self.keep_setup()
        self.original_objects.refuse['GET'] = 403
        self.check_keep_unproven('0 missing, 0 altered, 1 of another size or unreadable', command, stack)

    def test_restore_original_refuses_to_keep_a_bucket_that_answers_a_broken_status_line(self):
        command, stack = self.keep_setup()
        self.original_objects.refuse['HEAD'] = http.client.BadStatusLine(f'broken {EXTERNAL}')
        self.check_keep_unproven('0 missing, 0 altered, 1 of another size or unreadable', command, stack)

    def test_restore_original_refuses_to_keep_a_bucket_whose_download_is_truncated(self):
        command, stack = self.keep_setup()
        self.original_objects.refuse['GET'] = http.client.IncompleteRead(PAYLOAD[:3], len(PAYLOAD) - 3)
        self.check_keep_unproven('0 missing, 0 altered, 1 of another size or unreadable', command, stack)

    def test_restore_original_counts_a_server_error_of_a_kept_bucket_as_unreadable(self):
        command, stack = self.keep_setup()
        self.original_objects.refuse['GET'] = 500
        self.check_keep_unproven('0 missing, 0 altered, 1 of another size or unreadable', command, stack)

    def test_restore_original_reports_a_transient_failure_of_a_kept_bucket_as_transient(self):
        command, stack = self.keep_setup()
        self.original_objects.refuse['GET'] = 503
        out, err = self.check_keep_refused(command, stack)
        self.assertEqual(out, '')
        self.assertIn('temporarily unavailable', err)

    def test_restore_original_refuses_to_keep_a_bucket_with_a_mismatched_runtime_key(self):
        command, stack = self.keep_setup()
        self.tenant_location['original']['secret_key'] = 'rotated-runtime-key'
        self.write_config()
        _out, err = self.check_keep_refused(command, stack)
        self.assertIn('storage binding', err)
        self.assertNotIn('rotated-runtime-key', err)
        self.assertEqual(self.original_objects.reads, [])

    def test_restore_original_refuses_to_keep_another_bucket_than_the_dump_names(self):
        command, stack = self.keep_setup()
        self.tenant_location['original']['bucket'] = 'liwan-tenant-other'
        self.write_config()
        _out, err = self.check_keep_refused(command, stack)
        self.assertIn('storage binding', err)
        self.assertEqual(self.original_objects.reads, [])

    def test_restore_original_refuses_to_keep_a_bucket_that_is_not_configured(self):
        command, stack = self.keep_setup()
        del self.tenant_location['original']
        self.write_config()
        _out, err = self.check_keep_refused(command, stack)
        self.assertIn('--keep-bucket needs a configured original', err)
        self.assertEqual(stack.calls, [])

    def check_keep_needs_a_pin(self, *selection):
        command, stack = self.keep_setup()
        _out, err = self.check_keep_refused([*command, *selection], stack, pinned=False)
        self.assertIn('--keep-bucket needs --artifact-ref', err)
        self.assertEqual((stack.calls, self.original_objects.reads), ([], []))

    def test_restore_original_refuses_to_keep_a_bucket_with_the_newest_artifact(self):
        self.check_keep_needs_a_pin()

    def test_restore_original_refuses_to_keep_a_bucket_with_an_artifact_chosen_by_its_time(self):
        self.check_keep_needs_a_pin('--captured-at', '2026-11-08T000000Z')

    def test_restore_original_refuses_to_keep_a_bucket_for_an_artifact_without_a_storage_record(self):
        self.external_attachment = False
        command, stack = self.keep_setup()
        answer = stack.answer
        stack.answer = lambda stage, arguments, kwargs: (
            '-- PostgreSQL database dump\n-- PostgreSQL database dump complete\n' if stage == 'inspect-storage'
            else answer(stage, arguments, kwargs))
        _out, err = self.check_keep_refused(command, stack)
        self.assertIn('lacks the expected original storage binding', err)
        self.assertEqual(self.original_objects.reads, [])

    def test_restore_original_leaves_a_kept_bucket_alone_when_the_attachment_read_back_fails(self):
        command, stack = self.keep_setup()
        self.change_read_back = lambda rows: rows[1:]
        record = self.check_keep_rolled_back(command, stack)
        self.assertIn('attachment count', record['failure']['reason'])

    def test_restore_original_leaves_a_kept_bucket_alone_when_a_stage_fails(self):
        command, stack = self.keep_setup()
        stack.fail['check-files'] = 'attachment_bytes'
        record = self.check_keep_rolled_back(command, stack)
        self.assertEqual(record['failure'], {'stage': 'check-files', 'reason': 'attachment_bytes'})

    def test_restore_original_leaves_a_kept_bucket_alone_when_it_is_terminated(self):
        command, stack = self.keep_setup()
        stack.after['restore-db'] = lambda: os.kill(os.getpid(), signal.SIGTERM)
        record = self.check_keep_rolled_back(command, stack)
        self.assertEqual(record['failure'], {'stage': 'terminated', 'reason': 'SIGTERM'})

    def test_restore_original_without_the_flag_refuses_a_bucket_that_holds_the_same_objects(self):
        command, stack = self.keep_setup()
        command.remove('--keep-bucket')
        _out, err = self.check_keep_refused(command, stack)
        self.assertIn('not empty', err)
