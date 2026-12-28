# Part of Odoo. See LICENSE file for full copyright and licensing details.
import hashlib
import io
import os
import stat
import subprocess
import json
import re
import shutil
import sys
import tarfile
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from unittest.mock import patch
from tools.shared_saas_lifecycle import odoo_effect
try:
    from tools.shared_saas_lifecycle import odoo_backup
except ImportError:
    odoo_backup = None
from deploy.backup import disk_space, snapshot, tenant_restore, watch
from deploy.backup.errors import BackupError, StageCeilingError

class BackupBoundaryTests(unittest.TestCase):
    def test_global_gate_is_not_reclaimed_after_interrupted_owner(self):
        self.assertTrue(hasattr(odoo_effect, 'RuntimeGate'))
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            first = odoo_effect.RuntimeGate(root, {'attemptId': 'first'})
            first.acquire()
            with self.assertRaises(odoo_effect.EffectError):
                odoo_effect.RuntimeGate(root, {'attemptId': 'other-tenant'}).acquire()
            with self.assertRaises(odoo_effect.EffectError):
                odoo_effect.RuntimeGate(root, {'attemptId': 'first'}).acquire()
            self.assertTrue((root / 'runtime-gate').exists())
            first.complete()
            second = odoo_effect.RuntimeGate(root, {'attemptId': 'second'})
            second.acquire()
            second.complete()

    def test_lost_release_authority_keeps_the_global_gate(self):
        with tempfile.TemporaryDirectory() as raw:
            runner = object.__new__(odoo_effect.Runner)
            runner.root = Path(raw).resolve()
            runner.request = {'attemptId':'one','fence':1,'payloadDigest':'a'*64,'job':{'operation':'backup'}}
            runner.database = 'liwan_scratch_' + 'a' * 32
            runner.current_container = runner.child = None
            calls = []
            runner.assert_no_effect_containers = lambda **_: calls.append('drained')
            runner.apply = lambda: calls.append('effect')
            def permit(stage):
                if stage == 'release': raise odoo_effect.EffectError('authority_lost')
            with patch.object(odoo_effect,'permit',permit), self.assertRaises(odoo_effect.EffectError):
                runner.apply_owned()
            self.assertEqual(calls,['drained','effect'])
            self.assertTrue((runner.root/'runtime-gate'/'owner.json').exists())
            with self.assertRaises(odoo_effect.EffectError):
                odoo_effect.RuntimeGate(runner.root,{'attemptId':'second'}).acquire()

    def test_reads_structured_helper_output_with_compose_progress_on_stderr(self):
        runner = object.__new__(odoo_backup.BackupRunner)
        def command_args(*_):
            return [sys.executable, '-c',
                    "import sys; print(' Container scratch-helper Creating', file=sys.stderr); print('{\"projects\": 2}')"]
        runner.helper_args = command_args
        self.assertEqual(json.loads(runner.helper('odoo', 'inventory', '')), {'projects': 2})

    def test_mutating_effect_after_the_gate_refuses_with_the_after_effect_code(self):
        runner = object.__new__(odoo_backup.BackupRunner)
        runner.config = {'projectName': 'liwan-shared-test'}
        runner.command = lambda args, **_: 'liwan-shared-test-effect-12345678-install'
        with self.assertRaises(odoo_effect.EffectError) as caught:
            runner.assert_no_effect_containers(code='runtime_writer_after_effect')
        self.assertEqual(str(caught.exception), 'runtime_writer_after_effect')

    def run_main(self, error):
        import contextlib, io as _io, json
        class Boom:
            def __init__(self, request): pass
            def apply_owned(self): raise error
        out = _io.StringIO()
        with patch.object(odoo_backup, 'BackupRunner', Boom), patch('sys.stdin', _io.StringIO('{"action":"apply"}\n')), contextlib.redirect_stdout(out):
            code = odoo_backup.main()
        return code, json.loads(out.getvalue())

    def test_main_reports_writer_refusals_by_name_and_hides_everything_else(self):
        for name in ('runtime_writer_present', 'runtime_writer_after_effect'):
            self.assertEqual(self.run_main(odoo_effect.EffectError(name)), (1, {'error_code': name}))
        self.assertEqual(self.run_main(odoo_effect.EffectError('secret_path_/x')), (1, {'error_code': 'shared_effect_unverified'}))
        self.assertEqual(self.run_main(RuntimeError('boom')), (1, {'error_code': 'shared_effect_unverified'}))

    def test_database_binary_corruption_fails_without_exposing_bytes(self):
        self.assertTrue(hasattr(odoo_backup, 'database_attachment_digest'))
        original = b'private attachment content'
        checksum = hashlib.sha1(original).hexdigest()
        chunks = lambda start, length: original[start:start+length]
        result = odoo_backup.database_attachment_digest('binary', checksum, len(original), len(original), chunks)
        self.assertEqual(result, {'sha256':hashlib.sha256(original).hexdigest(),'size':len(original)})
        self.assertNotIn(original.decode(), str(result))
        with self.assertRaises(odoo_effect.EffectError):
            odoo_backup.database_attachment_digest('binary', checksum, len(original), len(original), lambda start,length:b'x'*length)
        with self.assertRaises(odoo_effect.EffectError):
            odoo_backup.database_attachment_digest('binary', checksum, len(original)+1, len(original), chunks)
        with self.assertRaises(odoo_effect.EffectError):
            odoo_backup.database_attachment_digest('binary', checksum, len(original), None, chunks)
        self.assertIsNone(odoo_backup.database_attachment_digest('url', None, 0, None, lambda *_:self.fail('URL read')))
        self.assertEqual(odoo_backup.database_attachment_digest('binary', None, 0, None, lambda *_:self.fail('empty read')), {'sha256':hashlib.sha256(b'').hexdigest(),'size':0})
        with self.assertRaises(odoo_effect.EffectError):
            odoo_backup.database_attachment_digest('binary', checksum, len(original), len(original), lambda start,length:b'')

    def test_a_large_database_attachment_is_hashed_in_bounded_chunks(self):
        size, asked = 65 * 1024 * 1024 + 1, []
        def zeros(_start, length):
            asked.append(length)
            return bytes(length)
        result = odoo_backup.database_attachment_digest('binary', hashlib.sha1(bytes(size)).hexdigest(), size, size, zeros)
        self.assertEqual((result['size'], sum(asked), max(asked)), (size, size, 1024 * 1024))

    def archive(self, root, entries):
        path = root / 'filestore.tar'
        with tarfile.open(path, 'w') as archive:
            for name, kind in entries:
                info = tarfile.TarInfo(name)
                info.type = kind
                if kind == tarfile.REGTYPE:
                    info.size = 3
                if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                    info.linkname = '../escape'
                archive.addfile(info, io.BytesIO(b'abc') if kind == tarfile.REGTYPE else None)
        return path

    def test_archive_rejects_traversal_links_duplicates_and_special_files(self):
        self.assertIsNotNone(odoo_backup)
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            for entries in [
                [('../escape', tarfile.REGTYPE)], [('/absolute', tarfile.REGTYPE)],
                [('a/../../escape', tarfile.REGTYPE)], [('a\\escape', tarfile.REGTYPE)],
                [('a', tarfile.SYMTYPE)], [('a', tarfile.LNKTYPE)], [('a', tarfile.FIFOTYPE)],
                [('a', tarfile.REGTYPE), ('a', tarfile.REGTYPE)],
                [('a', tarfile.REGTYPE), ('a/b', tarfile.REGTYPE)],
                [('a/b', tarfile.REGTYPE), ('a', tarfile.REGTYPE)],
            ]:
                with self.subTest(entries=entries), self.assertRaises(BackupError):
                    tenant_restore.validate_archive(self.archive(root, entries), len(entries), 3 * len(entries))
            tenant_restore.validate_archive(self.archive(root, [('aa/file', tarfile.REGTYPE)]), 1, 3)

    def test_an_archive_holds_exactly_what_the_manifest_states(self):
        with tempfile.TemporaryDirectory() as raw:
            archive = self.archive(Path(raw).resolve(), [('aa/one', tarfile.REGTYPE), ('aa/two', tarfile.REGTYPE)])
            tenant_restore.validate_archive(archive, 2, 6)
            for count, size, code in ((1, 6, 'archive_limit'), (2, 5, 'archive_limit'), (3, 6, 'archive_invalid'), (2, 7, 'archive_invalid')):
                with self.subTest(count=count, size=size), self.assertRaisesRegex(BackupError, f'^{code}$'):
                    tenant_restore.validate_archive(archive, count, size)

    def test_artifact_hash_tampering_is_rejected(self):
        self.assertIsNotNone(odoo_backup)
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw).resolve() / 'dump'
            path.write_bytes(b'original')
            expected = odoo_backup.sha256_file(path)
            path.write_bytes(b'tampered')
            with self.assertRaises(odoo_effect.EffectError):
                odoo_backup.require_hash(path, expected)


class StdinWriteTests(unittest.TestCase):
    """A Compose client that never drains its stdin must not block the effect past its own timeout."""
    def test_a_client_that_never_reads_stdin_times_out_instead_of_blocking_the_write(self):
        runner = object.__new__(odoo_effect.Runner)
        runner.child = None
        runner.current_container = None
        with self.assertRaises(odoo_effect.EffectError) as caught:
            runner.command([sys.executable, '-c', 'import time; time.sleep(30)'], stdin='x' * (1024 * 1024), timeout=1)
        self.assertEqual(str(caught.exception), 'runtime_timeout')

    def test_stdin_is_delivered_and_closed_for_a_client_that_reads_it(self):
        runner = object.__new__(odoo_effect.Runner)
        runner.child = None
        runner.current_container = None
        script = 'import sys; print(len(sys.stdin.buffer.read()))'
        self.assertEqual('4', runner.command([sys.executable, '-c', script], stdin='rows').strip())


class ArtifactModeTests(unittest.TestCase):
    """The artifact directory is 0750 for the worker's group: only the manifest is meant to be read there."""

    def test_streamed_artifacts_are_created_0600_even_under_umask_zero(self):
        runner = object.__new__(odoo_backup.BackupRunner)
        modes = []
        real_open = os.open

        def recording_open(path, flags, mode=0o777, **kwargs):
            modes.append(mode)
            return real_open(path, flags, mode, **kwargs)
        old = os.umask(0)
        try:
            with tempfile.TemporaryDirectory() as raw, patch.object(odoo_backup.os, 'open', recording_open):
                destination = Path(raw) / 'database.dump'
                runner.stream(['sh', '-c', 'echo data'], destination=destination)
                self.assertEqual(modes[0], 0o600)
                self.assertEqual(stat.S_IMODE(destination.stat().st_mode), 0o600)
        finally:
            os.umask(old)

class InventoryChannelTests(unittest.TestCase):
    def inventory_runner(self, output):
        runner = object.__new__(odoo_backup.BackupRunner)
        runner.config = {'projectName': 'liwan-shared-test'}
        runner.request = {'attemptId': 'attempt01', 'job': {'requestId': 'req'}}
        runner.base = []
        runner.current_container = None
        runner.child = None
        runner.helper_args = lambda *_: [sys.executable, '-c', output]
        return runner

    def test_inventory_far_above_the_command_buffer_is_read_whole(self):
        rows = 'import json;print(json.dumps({"attachments":[[i,"ab/"+"c"*40,"d"*40,10] for i in range(20000)]}))'
        inventory = self.inventory_runner(rows).inventory('odoo', 'liwan_scratch_a', 20000)
        self.assertEqual(len(inventory['attachments']), 20000)

    def test_runaway_inventory_is_an_explicit_limit_error(self):
        runner = self.inventory_runner('print("x" * 4096)')
        with patch.object(odoo_backup, 'INVENTORY_BASE_BYTES', 1024):
            with self.assertRaisesRegex(odoo_effect.EffectError, '^artifact_limit$'):
                runner.inventory('odoo', 'liwan_scratch_a', 0)
            with self.assertRaises(json.JSONDecodeError):  # within the room its attachment rows give it
                runner.inventory('odoo', 'liwan_scratch_a', 100)


class HelperArgvTests(unittest.TestCase):
    """One argv string is capped at 128 KiB: attachment rows must travel on stdin, never in the helper's -c script."""
    LIMIT = 128 * 1024
    TARGET = 'liwan_scratch_' + 'b' * 32

    def runner(self):
        runner = object.__new__(odoo_backup.BackupRunner)
        runner.config = {'projectName': 'liwan-shared-test'}
        runner.request = {'attemptId': 'attempt01', 'job': {'requestId': 'req'}}
        runner.base = []
        runner.current_container = None
        calls = []
        runner.stream = lambda args, *, source: calls.append((args, Path(source).read_bytes()))
        return runner, calls

    def rows(self, count=20000, name=None):
        return [[i, name, 'd' * 40, 10] for i in range(count)]

    def test_check_files_keeps_every_argv_element_small_and_sends_the_rows_on_stdin(self):
        runner, calls = self.runner()
        rows = self.rows(name='ab/' + 'c' * 40)
        runner.check_files('odoo', 'liwan_scratch_a', {'attachments': rows})
        args, sent = calls[0]
        self.assertTrue(all(len(item.encode()) < self.LIMIT // 8 for item in args))
        self.assertEqual(json.loads(sent), rows)

    def test_the_check_files_helper_reads_the_rows_from_stdin(self):
        runner, calls = self.runner()
        runner.check_files('odoo', 'liwan_scratch_a', {'attachments': self.rows()})
        args, sent = calls[0]
        script = args[args.index('-c') + 1]
        done = subprocess.run([sys.executable, '-c', script], input=sent, capture_output=True)
        self.assertEqual((done.returncode, done.stdout), (0, b''))
        bad = json.dumps([[1, 'not-a-path', 'd' * 40, 10]]).encode()
        done = subprocess.run([sys.executable, '-c', script], input=bad, capture_output=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(b'attachment_path', done.stderr)

    def test_verify_restore_keeps_argv_small_with_many_attachments(self):
        runner, calls = self.runner()
        rows = self.rows()
        inventory = {'attachments': rows, 'databaseAttachments': [], 'profile': [{'id': 1}]}
        runner.target = self.TARGET
        runner.inventory = lambda *_: inventory
        runner.verify_odoo_readiness = lambda *_: None
        self.assertEqual(runner.restored_inventory(unittest.mock.Mock(attachment_count=7)), inventory)
        args, sent = calls[0]
        self.assertTrue(all(len(item.encode()) < self.LIMIT // 8 for item in args))
        self.assertEqual(json.loads(sent), rows)


class ReportedErrorCodeTests(unittest.TestCase):
    def emitted(self, code):
        class Failing:
            def __init__(self, _request): pass
            def apply_owned(self): raise odoo_effect.EffectError(code)
        out = io.StringIO()
        request = {'action': 'apply'}
        with patch.object(odoo_backup, 'BackupRunner', Failing), patch.object(odoo_backup, 'install_termination_handler', lambda _r: None), \
                patch.object(sys, 'stdin', io.StringIO(json.dumps(request) + '\n')), patch.object(sys, 'stdout', out):
            status = odoo_backup.main()
        return status, json.loads(out.getvalue().strip())

    def test_main_emits_the_missing_key_code_as_it_is(self):
        self.assertEqual(self.emitted('backup_key_unavailable'), (1, {'error_code': 'backup_key_unavailable'}))

    def test_the_codes_of_the_removed_stop_are_no_longer_reported(self):
        for code in ('odoo_restart_failed', 'inventory_too_large', 'capture_refused'):
            self.assertEqual(self.emitted(code), (1, {'error_code': 'shared_effect_unverified'}))

    def test_main_names_what_refused_a_large_workspace(self):
        for code in ('artifact_limit', 'archive_limit', 'storage_insufficient', 'artifact_stalled', 'backup_format_retired'):
            self.assertEqual(self.emitted(code), (1, {'error_code': code}))

    def test_an_unlisted_code_stays_opaque(self):
        self.assertEqual(self.emitted('boom'), (1, {'error_code': 'shared_effect_unverified'}))


class RestoreIsolationTests(unittest.TestCase):
    DATABASE = 'liwan_scratch_' + 'b' * 32

    def test_create_stage_is_one_admin_statement_in_database_postgres(self):
        script = tenant_restore.create_database_script(self.DATABASE, 'restore-db')
        create = script.index('CREATE DATABASE "' + self.DATABASE + '"')
        # shlex.quote splits the recipe's single quotes, so the options are checked after the name.
        self.assertTrue(create < script.index('LC_COLLATE') < script.index('TEMPLATE template0'))
        self.assertTrue(script.startswith('set -eu\nexport PGPASSWORD="$POSTGRES_PASSWORD"\n'))
        self.assertIn('-U postgres -v ON_ERROR_STOP=1 -q -d postgres -c ', script)
        self.assertEqual(script.count('-U postgres'), 1)
        self.assertNotIn('CREATE DATABASE', tenant_restore.restore_database_script(self.DATABASE, 'restore-db'))

    def test_restore_script_prepares_as_admin_then_restores_as_the_runtime_role_only(self):
        script = tenant_restore.restore_database_script(self.DATABASE, 'restore-db')
        revoke = script.index('REVOKE CONNECT ON DATABASE "' + self.DATABASE + '" FROM PUBLIC')
        grant, assertion = script.index('GRANT CONNECT ON DATABASE'), script.index('public_connect_not_revoked')
        bootstrap, skeleton = script.index('CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public'), script.index("<<'LIWAN_TENANT_SCHEMA'")
        restore = script.index('exec pg_restore ')
        self.assertTrue(revoke < grant < assertion < bootstrap < skeleton < restore)
        self.assertTrue(script.startswith('set -eu\n'))
        self.assertNotIn('createdb', script)
        # Admin: isolation, bootstrap in the target, skeleton script. Odoo: the archive, schema public only.
        self.assertEqual(script.count('-U postgres'), 3)
        self.assertEqual(script[:skeleton].count('-v ON_ERROR_STOP=1'), 3)
        self.assertIn('exec pg_restore -h restore-db -U odoo --no-owner -n public --verbose --exit-on-error --single-transaction -d "$1"', script)
        self.assertEqual(script.count('exec pg_restore'), 1)
        self.assertNotIn('-U postgres --', script)
        self.assertNotIn('--use-set-session-authorization', script)
        # The password of each login comes from the container environment, never from a command line.
        self.assertTrue(script.index('export PGPASSWORD="$POSTGRES_PASSWORD"') < revoke)
        self.assertTrue(skeleton < script.index('export PGPASSWORD="$ODOO_DB_PASSWORD"') < restore)
        # The skeleton script is the repository file itself, in a quoted here-document, run in database postgres.
        self.assertIn(tenant_restore.AI_TENANT_SCHEMA.read_text().rstrip('\n'), script)
        self.assertIn('-d postgres -v tenant_db="$1" -f - <<', script)

    def test_ai_stage_logs_in_as_the_ai_role_or_drains_the_archive_without_one(self):
        script = tenant_restore.restore_ai_script('restore-db')
        self.assertIn('exec pg_restore -h restore-db -U liwan_ai --no-owner -n liwan_ai --verbose --exit-on-error --single-transaction -d "$1"', script)
        self.assertEqual(script.count('pg_restore '), 2)  # the archive listing and the exec line
        self.assertTrue(script.index('ai_data_without_role') < script.index('exit 0') < script.index('export PGPASSWORD="$AI_DB_PASSWORD"'))
        # The admin role only looks the AI role up in the catalog of database postgres; it never touches the archive.
        self.assertEqual(script.count('-U postgres'), 1)
        self.assertIn("-d postgres -c 'SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = '\"'\"'liwan_ai'\"'\"''", script)
        self.assertTrue(script.index('-U postgres') < script.index('ai_password_missing') < script.index('ai_data_without_role'))

    def test_drop_stage_removes_only_the_target_in_database_postgres(self):
        script = tenant_restore.drop_target_script(self.DATABASE, 'restore-db')
        self.assertIn('-d postgres -c \'DROP DATABASE IF EXISTS "' + self.DATABASE + '" WITH (FORCE)\'', script)
        self.assertEqual(script.count('-U postgres'), 1)

    def test_drop_stage_quotes_the_name_as_an_identifier_and_refuses_a_malformed_one(self):
        with self.assertRaisesRegex(ValueError, '^database_identifier_rejected$'):
            tenant_restore.drop_target_script('liwan_scratch_x" CASCADE; --', 'restore-db')
        with self.assertRaisesRegex(ValueError, '^database_identifier_rejected$'):
            tenant_restore.drop_target_script('', 'restore-db')

    def test_restore_operation_passes_the_isolating_script_to_the_restore_container(self):
        self.assertTrue(odoo_backup)
        with tempfile.TemporaryDirectory() as raw:
            runner = object.__new__(odoo_backup.BackupRunner)
            runner.root = Path(raw).resolve()
            (runner.root / 'classifications').mkdir()
            runner.target = self.DATABASE
            runner.artifact = Path(raw) / 'artifact'
            runner.authority = {'approvalId': 'a'}
            runner.backup_id = 'b'
            runner.request = {'payloadDigest': 'c' * 64, 'attemptId': 'd' * 32, 'fence': 1}
            runner.read_artifact = lambda: ('ref', 'manifest', {'sourceImageId': 'i', 'postgresImageId': 'p'})
            runner.inspect_service = lambda service: {'Image': 'i' if service == 'restore-odoo' else 'p'}
            runner.database_exists = lambda *_: False
            runner.files_exist = lambda *_: False
            runner.require_restore_room = lambda _manifest, fetched: None
            runner.database = 'liwan_scratch_a'
            # The plaintext of the artifact is fetched by the restore; these tests stub the fetch.
            runner.artifact.mkdir()
            runner.fetch_plaintext = lambda _ref, _manifest, private: (private / 'database.dump', private / 'objects', [])
            streams = []
            def pg_stream(service, stage, script, database, **kwargs):
                streams.append((stage, script, database))
                if stage != 'restore-create':
                    raise odoo_effect.EffectError('restore_stopped_after_database')
            runner.pg_stream = pg_stream
            with patch.object(odoo_backup, 'permit', lambda stage: None), \
                    patch.object(odoo_backup, 'reserve', lambda path, payload: Path(path).write_text('{}')):
                with self.assertRaisesRegex(odoo_effect.EffectError, '^restore_stopped_after_database$'):
                    runner.restore()
        # The failing first stage is followed by the drop of the fresh target; the AI stage never starts.
        self.assertEqual(streams, [('restore-create', tenant_restore.create_database_script(self.DATABASE, 'restore-db'), self.DATABASE),
                                   ('restore-db', tenant_restore.restore_database_script(self.DATABASE, 'restore-db'), self.DATABASE),
                                   ('restore-drop', tenant_restore.drop_target_script(self.DATABASE, 'restore-db'), self.DATABASE)])

    def test_a_failed_create_never_drops_the_name(self):
        with tempfile.TemporaryDirectory() as raw:
            runner = object.__new__(odoo_backup.BackupRunner)
            runner.root = Path(raw).resolve()
            (runner.root / 'classifications').mkdir()
            runner.target, runner.artifact = self.DATABASE, Path(raw) / 'artifact'
            runner.authority, runner.backup_id = {'approvalId': 'a'}, 'b'
            runner.request = {'payloadDigest': 'c' * 64, 'attemptId': 'd' * 32, 'fence': 1}
            runner.read_artifact = lambda: ('ref', 'manifest', {'sourceImageId': 'i', 'postgresImageId': 'p'})
            runner.inspect_service = lambda service: {'Image': 'i' if service == 'restore-odoo' else 'p'}
            runner.database_exists = lambda *_: False
            runner.files_exist = lambda *_: False
            runner.require_restore_room = lambda _manifest, fetched: None
            runner.database = 'liwan_scratch_a'
            # The plaintext of the artifact is fetched by the restore; these tests stub the fetch.
            runner.artifact.mkdir()
            runner.fetch_plaintext = lambda _ref, _manifest, private: (private / 'database.dump', private / 'objects', [])
            streams = []
            def pg_stream(service, stage, script, database, **kwargs):
                streams.append(stage)
                raise odoo_effect.EffectError('artifact_command_failed')  # the name already exists, made by someone else
            runner.pg_stream = pg_stream
            with patch.object(odoo_backup, 'permit', lambda stage: None), \
                    patch.object(odoo_backup, 'reserve', lambda path, payload: Path(path).write_text('{}')):
                with self.assertRaisesRegex(odoo_effect.EffectError, '^artifact_command_failed$'):
                    runner.restore()
        self.assertEqual(streams, ['restore-create'])

    def test_both_restore_stages_run_in_order_and_a_failing_ai_stage_drops_the_target(self):
        with tempfile.TemporaryDirectory() as raw:
            runner = object.__new__(odoo_backup.BackupRunner)
            runner.root = Path(raw).resolve()
            (runner.root / 'classifications').mkdir()
            runner.target, runner.artifact = self.DATABASE, Path(raw) / 'artifact'
            runner.authority, runner.backup_id = {'approvalId': 'a'}, 'b'
            runner.request = {'payloadDigest': 'c' * 64, 'attemptId': 'd' * 32, 'fence': 1}
            runner.read_artifact = lambda: ('ref', 'manifest', {'sourceImageId': 'i', 'postgresImageId': 'p'})
            runner.inspect_service = lambda service: {'Image': 'i' if service == 'restore-odoo' else 'p'}
            runner.database_exists = lambda *_: False
            runner.files_exist = lambda *_: False
            runner.require_restore_room = lambda _manifest, fetched: None
            runner.database = 'liwan_scratch_a'
            # The plaintext of the artifact is fetched by the restore; these tests stub the fetch.
            runner.artifact.mkdir()
            runner.fetch_plaintext = lambda _ref, _manifest, private: (private / 'database.dump', private / 'objects', [])
            streams = []
            def pg_stream(service, stage, script, database, **kwargs):
                streams.append((service, stage, kwargs.get('source') is not None))
                if stage == 'restore-ai':
                    raise odoo_effect.EffectError('artifact_command_failed')
                if stage == 'restore-drop':
                    return
            runner.pg_stream = pg_stream
            with patch.object(odoo_backup, 'permit', lambda stage: None), \
                    patch.object(odoo_backup, 'reserve', lambda path, payload: Path(path).write_text('{}')):
                with self.assertRaisesRegex(odoo_effect.EffectError, '^artifact_command_failed$'):
                    runner.restore()
        self.assertEqual(streams, [('restore-db', 'restore-create', False), ('restore-db', 'restore-db', True), ('restore-db', 'restore-ai', True),
                                   ('restore-db', 'restore-drop', False)])


class StreamRefusalTests(unittest.TestCase):
    """A restore stage's fixed refusal word on stderr is the error code; any other stderr text is never reported."""

    def run_stream(self, stderr_text):
        runner = object.__new__(odoo_backup.BackupRunner)
        runner.child = None
        runner.stream([sys.executable, '-c', 'import sys; sys.stderr.write(' + repr(stderr_text) + '); sys.exit(1)'])

    def test_a_known_refusal_word_reaches_the_error_code(self):
        for code in ('ai_password_missing', 'ai_data_without_role'):
            with self.subTest(code=code):
                with self.assertRaisesRegex(odoo_effect.EffectError, '^' + code + '$'):
                    self.run_stream(code + '\n')

    def test_other_stderr_text_stays_out_of_the_error(self):
        with self.assertRaisesRegex(odoo_effect.EffectError, '^artifact_command_failed$'):
            self.run_stream('FATAL: password authentication failed for secret-value')

    def test_a_refusal_word_after_a_long_report_is_still_found(self):
        with self.assertRaisesRegex(odoo_effect.EffectError, '^storage_insufficient$'):
            self.run_stream('restoring an item\n' * 5000 + 'storage_insufficient\n')

    def test_the_refusal_codes_are_reported_as_themselves(self):
        for code in odoo_effect.STREAM_REFUSALS:
            self.assertEqual(odoo_effect.classify_error(odoo_effect.EffectError(code)), code)


class StreamProgressTests(unittest.TestCase):
    """A stage is stopped for standing still, never for the time a large workspace takes."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.lines = []
        for name, value in (('STALL_SECONDS', 0.8), ('PROGRESS_SECONDS', 0)):
            patcher = patch.object(watch, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(odoo_backup, 'emit', self.lines.append)
        patcher.start()
        self.addCleanup(patcher.stop)

    def stream(self, script, **files):
        runner = object.__new__(odoo_backup.BackupRunner)
        runner.child = runner.current_container = None
        runner.stream([sys.executable, '-c', script], **files)

    def test_a_stage_that_stands_still_is_stopped_under_its_own_code(self):
        with self.assertRaisesRegex(odoo_effect.EffectError, '^artifact_stalled$'):
            self.stream('import time; time.sleep(30)', destination=self.root / 'out')

    def test_a_stage_that_reads_writes_or_reports_outlasts_the_stall_limit_and_says_so(self):
        source = self.root / 'in'
        source.write_bytes(bytes(8))
        loop = 'import os,time\nfor _ in range(8): {};time.sleep(0.2)'
        for step, files in (('os.read(0,1)', {'source': source}), ('os.write(1,b"x")', {'destination': self.root / 'out'}), ('os.write(2,b".")', {})):
            with self.subTest(step=step):
                self.lines.clear()
                self.stream(loop.format(step), **files)
                self.assertIn({'progress': True}, self.lines)

    def test_a_ceiling_reached_outside_a_stage_is_reported_under_its_own_code(self):
        self.assertEqual(odoo_effect.classify_error(StageCeilingError()), 'stage_ceiling')
        with patch.object(watch, 'CEILING_FLOOR_SECONDS', 0.3), self.assertRaisesRegex(odoo_effect.EffectError, '^stage_ceiling$'), \
                watch.ceiling():
            self.stream('import os,time\nwhile True: os.write(2,b"."); time.sleep(0.05)')

    def test_a_stage_stops_before_it_fills_the_disk(self):
        with patch.object(watch, 'STORAGE_RESERVE_BYTES', shutil.disk_usage(self.root).total + 1), \
                self.assertRaisesRegex(odoo_effect.EffectError, '^storage_insufficient$'):
            self.stream('import time; time.sleep(30)', destination=self.root / 'out')

    def test_a_stage_that_writes_more_than_its_workspace_holds_is_stopped(self):
        with self.assertRaisesRegex(odoo_effect.EffectError, '^artifact_limit$'):
            self.stream('print("x" * 4096)', destination=self.root / 'out', limit=1024)


class RestoreServicesDeclaredTests(unittest.TestCase):
    """The services the restore runner drives must exist in the compose file it is pointed at."""

    ROOT = Path(__file__).resolve().parents[2]

    def test_every_restore_service_the_runner_names_is_declared_under_the_restore_profile(self):
        source = Path(odoo_backup.__file__).read_text(encoding='utf-8')
        required = set(re.findall(r"'(restore-(?:odoo|db))'", source))
        self.assertEqual(required, {'restore-odoo', 'restore-db'})
        self.assertIn("'--profile', 'restore'", source)
        compose = (self.ROOT / 'deploy/stack/compose.yml').read_text(encoding='utf-8')
        for service in required:
            block = re.search(r'^  ' + service + r':\n((?:    .*\n|\n)+)', compose, re.M)
            with self.subTest(service=service):
                self.assertIsNotNone(block, service + ' is not declared in deploy/stack/compose.yml')
                self.assertIn('profiles: [restore]', block.group(1))


if __name__ == '__main__':
    unittest.main()


class CommercialRestoreInventoryTests(unittest.TestCase):
    def test_authorized_policy_changes_preserve_backed_up_data_and_identity(self):
        original = {
            'attachments': [[1, '01/file', 'sha1', 4]], 'databaseAttachments': [],
            'projects': 3, 'tasks': 4, 'modules': [['liwan_platform', '1', 'installed']],
            'profile': [{'id': 1, 'root_company_id': 5, 'commercial_revision_id': 'old',
                         'commercial_digest': 'old', 'features': {}, 'policy_revision': 1}],
        }
        current = {**original, 'profile': [{**original['profile'][0],
            'commercial_revision_id': 'paid', 'commercial_digest': 'digest',
            'features': {'users.limit': 4}, 'policy_revision': 2}]}
        repaired = {'revisionId': 'paid', 'digest': 'digest'}
        self.assertTrue(odoo_backup.restore_inventory_matches(original, current, repaired))
        for change in (
            {'tasks': 3}, {'attachments': []}, {'modules': []},
            {'profile': [{**current['profile'][0], 'root_company_id': 6}]},
            {'profile': [{**current['profile'][0], 'commercial_digest': 'wrong'}]},
        ):
            self.assertFalse(odoo_backup.restore_inventory_matches(original, {**current, **change}, repaired))
        self.assertFalse(odoo_backup.restore_inventory_matches(original, current))

class OdooReadinessTests(unittest.TestCase):
    SOURCE = 'liwan_scratch_' + 'a' * 32
    TARGET = 'liwan_scratch_' + 'b' * 32

    def test_restore_checks_exact_service_and_database_after_inventory_and_filestore(self):
        runner = object.__new__(odoo_backup.BackupRunner)
        runner.target = self.TARGET
        inventory = {'profile': [{'id': 1, 'root_company_id': 1}]}
        probes = unittest.mock.Mock()
        runner.inventory = probes.inventory
        runner.inventory.return_value = inventory
        runner.check_files = probes.check_files
        runner.verify_odoo_readiness = probes.verify_odoo_readiness
        self.assertEqual(runner.restored_inventory(unittest.mock.Mock(attachment_count=7)), inventory)
        self.assertEqual(probes.mock_calls, [
            unittest.mock.call.inventory('restore-odoo', self.TARGET, 7),
            unittest.mock.call.check_files('restore-odoo', self.TARGET, inventory),
            unittest.mock.call.verify_odoo_readiness('restore-odoo', self.TARGET),
        ])

    def test_readiness_probes_the_db_scoped_public_route_without_credentials_or_redirects(self):
        with patch('http.client.HTTPConnection') as connection:
            http = connection.return_value
            response = http.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"name":"Fixture company","primary_color":"#14102a"}'
            config = {'dbfilter': '^%h$', 'db_host': 'restore-db'}
            self.assertEqual(odoo_backup.read_odoo_readiness(config, self.TARGET, restore=True), {'database': self.TARGET})
            connection.assert_called_once_with('127.0.0.1', 8069, timeout=25)
            http.request.assert_called_once_with('GET', '/api/v1/branding', headers={'Host': self.TARGET})
            self.assertEqual(http.close.call_count, 1)
            response.status = 302
            with self.assertRaises(ValueError):
                odoo_backup.read_odoo_readiness(config, self.TARGET, restore=True)

    def test_restore_readiness_rejects_the_source_db_host_and_an_ambiguous_dbfilter(self):
        for config in ({'dbfilter': '^%h$', 'db_host': 'db'},
                       {'dbfilter': '.*', 'db_host': 'restore-db'}):
            with patch('http.client.HTTPConnection') as connection, self.assertRaises(ValueError):
                odoo_backup.read_odoo_readiness(config, self.TARGET, restore=True)
            connection.assert_not_called()


SOURCE_IMAGE = 'sha256:' + 'a' * 64
POSTGRES_IMAGE = 'sha256:' + 'b' * 64


def attachment(content):
    """One filestore object as Odoo names it, and the row the dump holds for it."""
    sha1 = hashlib.sha1(content).hexdigest()
    return sha1[:2] + '/' + sha1, sha1, len(content)


class ComposeFixture:
    """A tenant behind fake compose streams: a filestore directory, and the rows each new dump holds.

    The dump and the table listings are written by the fixture; the file transport runs the effect's own
    container script with the local interpreter against the fixture's filestore.
    """
    DATABASE = 'liwan_scratch_' + 'a' * 32
    TARGET = 'liwan_scratch_' + 'b' * 32
    TENANT = 'talpha'
    BACKUP = '00000000-0000-4000-8000-000000000000'
    ATTEMPT = '11111111-1111-4111-8111-111111111111'

    def __init__(self, root, contents=(b'first file', b'second file')):
        self.root = root
        self.filestore = root / 'filestore' / self.DATABASE
        self.rows = []
        for content in contents:
            self.add(content)
        self.modules = ['installed', 'installed', 'uninstalled']
        self.dumps = 0
        self.streams = []
        self.before_dump = lambda number: None
        self.database_bytes = '8192\n'
        keyring = root / 'keyring'
        keyring.mkdir(mode=0o700)
        keyring.chmod(0o700)
        passphrase = keyring / 'k2'
        passphrase.write_text('one console backup passphrase\n', encoding='utf-8')
        passphrase.chmod(0o600)
        self.environment = patch.dict(os.environ, {'LIWAN_BACKUP_KEYRING_DIR': str(keyring), 'LIWAN_BACKUP_KEY_ID': 'k2',
                                                   'LIWAN_BACKUP_LOCK_DIR': str(root / 'locks')})  # the default is root's

    def add(self, content, store=True):
        key, sha1, size = attachment(content)
        if store:
            (self.filestore / key).parent.mkdir(parents=True, exist_ok=True)
            (self.filestore / key).write_bytes(content)
        self.rows.append((key, sha1, size))
        return key

    def runner(self, operation='backup', **authority):
        runner = object.__new__(odoo_backup.BackupRunner)
        runner.root = self.root
        runner.base = ['compose']
        runner.config = {'projectName': 'liwan-shared-test'}
        runner.database, runner.tenant, runner.backup_id = self.DATABASE, self.TENANT, self.BACKUP
        runner.artifact = self.root / 'backups' / self.BACKUP
        runner.store_root = runner.artifact / odoo_backup.STORE_DIRECTORY
        runner.work_root = None
        runner.operation = operation
        runner.authority = {'controlTenantId': 'tenant', **authority}
        runner.request = {'payloadDigest': 'd' * 64, 'attemptId': self.ATTEMPT, 'businessKey': 'b', 'fence': 1,
                          'job': {'requestId': self.BACKUP, 'binding': {'tenantId': self.TENANT}}}
        runner.current_container = runner.child = None
        runner.commands = []
        def command(args, **_kwargs):
            runner.commands.append(args)
            return self.database_bytes if 'psql' in args else ''
        runner.command = command
        runner.inspect_service = lambda service: {'Image': SOURCE_IMAGE if 'odoo' in service else POSTGRES_IMAGE}
        runner.stream = self.stream
        return runner

    def copy_script(self, table):
        if table == 'fs_storage':
            return '-- PostgreSQL database dump complete\n'
        if table == 'ir_module_module':
            header, rows = 'id, name, state', [f'{number}\tmodule_{number}\t{state}' for number, state in enumerate(self.modules, 1)]
        else:
            header, rows = 'id, store_fname, checksum, file_size', [
                f'{number}\t{key}\t{sha1}\t{size}' for number, (key, sha1, size) in enumerate(self.rows, 1)]
            rows.append(f'{len(rows) + 1}\t\\N\t\\N\t0')  # a row stored in the database names no object
        return f'--\n\nCOPY public.{table} ({header}) FROM stdin;\n' + ''.join(row + '\n' for row in rows) + '\\.\n\n'

    def stream(self, args, *, destination=None, source=None, limit=None):
        self.streams.append(args)
        if 'pg_dump' in args:
            self.dumps += 1
            self.before_dump(self.dumps)
            Path(destination).write_bytes(b'custom format archive %d ' % self.dumps * 64)
        elif 'pg_restore' in args:
            table = next(item for item in args if item.startswith('--table='))[len('--table='):]
            Path(destination).write_text(self.copy_script(table), encoding='utf-8')
        else:
            script = args[-1].replace(repr('/var/lib/odoo/filestore/' + self.DATABASE), repr(str(self.filestore)))
            with open(source, 'rb') as keys, open(destination, 'xb') as archive:
                subprocess.run([sys.executable, '-c', script], stdin=keys, stdout=archive, check=True)

    def capture(self, runner):
        stages = []
        with self.environment, patch.object(odoo_backup, 'permit', stages.append):
            runner.capture()
        return stages

    def manifests(self, runner):
        return sorted(runner.store_root.rglob('manifest.json')) if runner.store_root.exists() else []

    def plaintext_left(self, runner):
        return sorted(entry.name for entry in runner.artifact.iterdir() if entry.name.startswith(odoo_backup.PLAINTEXT_DIRECTORY))


class LiveCaptureTests(unittest.TestCase):
    """A console backup is the package's one capture, taken while the shared Odoo keeps serving."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.fixture = ComposeFixture(Path(self.directory.name).resolve())

    def test_a_capture_writes_one_candidate_artifact_without_stopping_anything(self):
        runner = self.fixture.runner()
        old = os.umask(0o077)  # the effect unit's UMask
        try:
            stages = self.fixture.capture(runner)
        finally:
            os.umask(old)
        self.assertEqual(stages, ['reserve', 'capture', 'complete'])
        # Nothing stops, starts or restarts a service, and no writer session is counted.
        issued = runner.commands + self.fixture.streams
        self.assertFalse([args for args in issued if {'stop', 'start', 'restart'} & set(args)])
        # The admin asks how large the database is, before the capture and before its dump, from database `postgres` and nowhere else.
        size_sql = snapshot.database_size_sql(self.fixture.DATABASE)
        asked = [args for args in issued if 'psql' in args]
        self.assertEqual([args[-1] for args in asked], [size_sql, size_sql])
        self.assertEqual({args[args.index('-d') + 1] for args in asked}, {'postgres'})
        self.assertFalse((self.fixture.root / 'backup-intent.json').exists())
        [manifest_path] = self.fixture.manifests(runner)
        capture_directory = manifest_path.parent
        self.assertEqual(capture_directory.parent, runner.store_root / self.fixture.TENANT / 'candidate')
        manifest = json.loads(manifest_path.read_text())
        self.assertEqual((manifest['format'], manifest['kind'], manifest['consistency'], manifest['tenant']),
                         ('odoo-pg-bucket-v4', 'candidate', 'SNAPSHOT', self.fixture.TENANT))
        self.assertEqual(manifest['key_id'], 'k2')
        self.assertEqual((manifest['contents_object_count'], manifest['contents_object_bytes']), (2, 21))
        self.assertEqual((manifest['attachment_count'], manifest['database_bytes']), (3, 8192))
        self.assertEqual(json.loads((runner.artifact / 'reservation.json').read_text()), {
            'digest': 'd' * 64, 'attemptId': self.fixture.ATTEMPT, 'sourceImageId': SOURCE_IMAGE, 'postgresImageId': POSTGRES_IMAGE})
        mode = lambda path: stat.S_IMODE(path.stat().st_mode)
        # The worker's group reads the reservation and the manifest; the ciphertext stays the effect account's.
        self.assertEqual([mode(runner.artifact), mode(runner.artifact / 'reservation.json')], [0o750, 0o640])
        self.assertEqual({mode(entry) for entry in (runner.store_root, runner.store_root / self.fixture.TENANT,
                                                    capture_directory.parent, capture_directory)}, {0o750})
        self.assertEqual({entry.name: mode(entry) for entry in capture_directory.iterdir()},
                         {'manifest.json': 0o640, 'artifact.tar.enc': 0o600, 'checksums.sha256': 0o600})
        # Only ciphertext outlives the capture.
        self.assertEqual(self.fixture.plaintext_left(runner), [])
        self.assertNotIn(b'first file', (capture_directory / 'artifact.tar.enc').read_bytes())

    def test_the_artifact_stays_closed_to_the_worker_until_the_complete_permit(self):
        runner = self.fixture.runner()
        seen = {}
        def permit(stage):
            if stage == 'complete':
                [manifest] = self.fixture.manifests(runner)
                seen['manifest'] = stat.S_IMODE(manifest.stat().st_mode)
                seen['store'] = stat.S_IMODE(runner.store_root.stat().st_mode)
                raise odoo_effect.EffectError('authority_lost')
        old = os.umask(0o077)
        try:
            with self.fixture.environment, patch.object(odoo_backup, 'permit', permit), \
                    self.assertRaisesRegex(odoo_effect.EffectError, '^authority_lost$'):
                runner.capture()
        finally:
            os.umask(old)
        self.assertEqual(seen, {'manifest': 0o600, 'store': 0o700})

    def test_the_transports_run_the_package_argv_in_the_db_and_odoo_containers(self):
        runner = self.fixture.runner()
        self.fixture.capture(runner)
        dump, modules, attachments, storage, pack = self.fixture.streams
        prefix = ['compose', 'run', '--rm', '--no-deps', '-T', '--name']
        client = ['--entrypoint', '/bin/sh', 'db', '-c', odoo_backup.DB_CLIENT_SCRIPT, 'sh']
        self.assertEqual(dump, prefix + ['liwan-shared-test-effect-11111111-dump'] + client + [
            'pg_dump', '-Fc', '--serializable-deferrable', '--no-password', '-d', self.fixture.DATABASE, '-h', 'db', '-U', 'postgres'])
        for stream, table in ((modules, 'ir_module_module'), (attachments, 'ir_attachment'), (storage, 'fs_storage')):
            self.assertEqual(stream, prefix + ['liwan-shared-test-effect-11111111-table-data'] + client + [
                'pg_restore', '--data-only', '--schema=public', '--table=' + table, '-f', '-'])
        self.assertEqual(pack[:10], prefix + ['liwan-shared-test-effect-11111111-pack', '--entrypoint', '/opt/venv/bin/python', 'odoo'])
        # The secret travels through the service environment: never a password flag, never a value.
        self.assertFalse({'-W', '--password'} & {item for args in self.fixture.streams for item in args})
        # The attachment keys travel on stdin, never in the helper's argv.
        self.assertFalse([key for key, _sha1, _size in self.fixture.rows if key in pack[-1]])

    def test_a_source_that_loses_a_key_after_the_first_dump_succeeds_on_a_new_dump(self):
        # The row was deleted after the first snapshot and garbage collection removed its file: the next dump
        # no longer references it.
        lost = self.fixture.add(b'collected after the snapshot')
        def before_dump(number):
            if number == 1:
                (self.fixture.filestore / lost).unlink()
            else:
                self.fixture.rows = [row for row in self.fixture.rows if row[0] != lost]
        self.fixture.before_dump = before_dump
        runner = self.fixture.runner()
        self.fixture.capture(runner)
        self.assertEqual(self.fixture.dumps, 2)
        [manifest] = self.fixture.manifests(runner)
        self.assertEqual(json.loads(manifest.read_text())['contents_object_count'], 2)

    def assert_refused(self, runner):
        with self.assertRaises(odoo_effect.EffectError) as caught:
            self.fixture.capture(runner)
        self.assertEqual(self.fixture.manifests(runner), [])
        self.assertEqual(self.fixture.plaintext_left(runner), [])
        return str(caught.exception)

    def test_a_referenced_object_that_stays_missing_writes_no_manifest(self):
        self.fixture.add(b'never written', store=False)
        runner = self.fixture.runner()
        self.assertEqual(self.assert_refused(runner), 'capture_refused')
        self.assertEqual(self.fixture.dumps, 3)
        self.assertEqual(odoo_effect.classify_error(odoo_effect.EffectError('capture_refused')), 'shared_effect_unverified')

    def test_a_referenced_object_with_other_bytes_writes_no_manifest(self):
        key = self.fixture.add(b'what the row describes')
        (self.fixture.filestore / key).write_bytes(b'what the disk holds now')
        self.assertEqual(self.assert_refused(self.fixture.runner()), 'capture_refused')

    def test_a_link_in_the_filestore_is_never_followed(self):
        key = self.fixture.add(b'linked elsewhere', store=False)
        outside = self.fixture.root / 'outside'
        outside.write_bytes(b'linked elsewhere')
        (self.fixture.filestore / key).parent.mkdir(parents=True, exist_ok=True)
        (self.fixture.filestore / key).symlink_to(outside)
        self.assertEqual(self.assert_refused(self.fixture.runner()), 'capture_refused')

    def test_a_database_the_disk_cannot_hold_is_refused_before_its_first_byte(self):
        self.fixture.database_bytes = str(shutil.disk_usage(self.fixture.root).free)
        self.assertEqual(self.assert_refused(self.fixture.runner()), 'storage_insufficient')
        self.assertEqual((self.fixture.dumps, self.fixture.streams), (0, []))

    def test_a_workspace_on_object_storage_is_refused_under_its_own_code(self):
        key, sha1, size = attachment(b'in the bucket')
        self.fixture.rows.append(('tenant_s3://' + key, sha1, size))
        self.assertEqual(self.assert_refused(self.fixture.runner()), 'object_storage_unsupported')
        self.assertEqual(odoo_effect.classify_error(odoo_effect.EffectError('object_storage_unsupported')), 'object_storage_unsupported')

    def test_a_row_that_lies_about_its_size_costs_only_this_capture(self):
        free = shutil.disk_usage(self.fixture.root).free
        for stated, code in ((free, 'storage_insufficient'), (1, 'capture_refused')):
            with self.subTest(stated=stated):
                key, sha1, _size = attachment(b'a file of another size')
                self.fixture.add(b'a file of another size')
                self.fixture.rows[-1] = (key, sha1, stated)
                self.assertEqual(self.assert_refused(self.fixture.runner()), code)
                shutil.rmtree(self.fixture.root / 'backups')
                self.fixture.rows.pop()

    def test_the_dump_and_the_files_are_limited_by_what_the_source_reports(self):
        limits = {}
        runner = self.fixture.runner()
        def stream(args, *, limit=None, **files):
            limits[args[args.index('--name') + 1].rsplit('-', 1)[-1]] = limit
            self.fixture.stream(args, **files)
        runner.stream = stream
        self.fixture.capture(runner)
        margin = odoo_backup.CAPTURE_MARGIN_BYTES
        self.assertEqual(limits, {'dump': 2 * 8192 + margin, 'data': None, 'pack': 21 + 2 * odoo_backup.TAR_MEMBER_BYTES + margin})

    def test_a_dump_with_a_module_mid_transition_is_refused_at_once(self):
        self.fixture.modules.append('to upgrade')
        self.assertEqual(self.assert_refused(self.fixture.runner()), 'capture_refused')
        self.assertEqual(self.fixture.dumps, 1)

    def test_an_attachment_named_like_a_bucket_object_or_a_path_is_refused(self):
        source = odoo_backup.ComposeFilestore(None)
        key, _sha1, _size = attachment(b'x')
        self.assertEqual(source.reference_key(key), key)
        for name in ('s3://' + key, '../' + key, key + '/x', key.upper(), 'ab/short'):
            with self.subTest(name=name), self.assertRaises((odoo_effect.EffectError, odoo_backup.BackupError)):
                source.reference_key(name)

    def test_a_capture_without_a_usable_key_is_refused_before_anything_is_reserved(self):
        runner = self.fixture.runner()
        stages = []
        with patch.dict(os.environ, {'LIWAN_BACKUP_KEYRING_DIR': str(self.fixture.root / 'absent')}), \
                patch.object(odoo_backup, 'permit', stages.append), \
                self.assertRaisesRegex(odoo_effect.EffectError, '^backup_key_unavailable$'):
            runner.capture()
        self.assertEqual((stages, self.fixture.streams), ([], []))
        self.assertFalse((self.fixture.root / 'backups').exists())

    def test_a_busy_project_is_refused_before_anything_is_reserved(self):
        runner = self.fixture.runner()
        runner.command = lambda args, **_kwargs: 'liwan-shared-test-effect-12345678-install' if args[:2] == ['docker', 'ps'] else ''
        stages = []
        with self.fixture.environment, patch.object(odoo_backup, 'permit', stages.append), \
                self.assertRaisesRegex(odoo_effect.EffectError, '^runtime_writer_present$'):
            runner.capture()
        self.assertEqual((stages, self.fixture.streams), ([], []))
        self.assertFalse((self.fixture.root / 'backups').exists())

    def test_a_termination_signal_aborts_the_capture_and_leaves_no_plaintext(self):
        import signal
        runner = self.fixture.runner()
        runner.cancel = lambda: None
        self.fixture.before_dump = lambda _number: os.kill(os.getpid(), signal.SIGTERM)
        previous = {signum: signal.getsignal(signum) for signum in odoo_effect.TERMINATION_SIGNALS}
        try:
            odoo_effect.install_termination_handler(runner)
            self.assertEqual(self.assert_refused(runner), 'authority_lost')
            # Every later signal is ignored, so the removal of the plaintext is never cut short.
            self.assertEqual({signal.getsignal(signum) for signum in odoo_effect.TERMINATION_SIGNALS}, {signal.SIG_IGN})
        finally:
            for signum, handler in previous.items():
                signal.signal(signum, handler)
            signal.pthread_sigmask(signal.SIG_UNBLOCK, odoo_effect.TERMINATION_SIGNALS)

    def test_a_plaintext_directory_a_killed_attempt_left_is_removed_by_the_next_capture(self):
        abandoned = self.fixture.root / 'backups' / '22222222-2222-4222-8222-222222222222' / (odoo_backup.PLAINTEXT_DIRECTORY + 'dead')
        abandoned.mkdir(parents=True)
        (abandoned / 'database.dump').write_bytes(b'plaintext tenant dump')
        self.fixture.capture(self.fixture.runner())
        self.assertFalse(abandoned.exists())

    def test_a_plaintext_directory_that_cannot_be_removed_is_named_and_the_capture_goes_on(self):
        abandoned = self.fixture.root / 'backups' / '22222222-2222-4222-8222-222222222222' / (odoo_backup.PLAINTEXT_DIRECTORY + 'dead')
        abandoned.mkdir(parents=True)
        errors = io.StringIO()
        with patch.object(odoo_backup.shutil, 'rmtree', side_effect=OSError('busy')), patch.object(sys, 'stderr', errors):
            self.fixture.runner().remove_plaintext_orphans()
        self.assertIn(str(abandoned), errors.getvalue())

    def test_the_file_transport_accepts_only_regular_files_at_the_requested_keys(self):
        key, _sha1, _size = attachment(b'abc')
        def archive(entries):
            path = self.fixture.root / 'objects.tar'
            path.unlink(missing_ok=True)
            with tarfile.open(path, 'w') as bundle:
                for name, kind in entries:
                    member = tarfile.TarInfo(name)
                    member.type, member.size, member.linkname = kind, 3 if kind == tarfile.REGTYPE else 0, '../escape'
                    bundle.addfile(member, io.BytesIO(b'abc') if kind == tarfile.REGTYPE else None)
            return path
        for entries in ([('zz/' + 'f' * 40, tarfile.REGTYPE)], [(key, tarfile.SYMTYPE)], [(key, tarfile.DIRTYPE)],
                        [(key, tarfile.REGTYPE), (key, tarfile.REGTYPE)], [('../' + key, tarfile.REGTYPE)]):
            target = Path(tempfile.mkdtemp(dir=self.fixture.root))
            with self.subTest(entries=entries), self.assertRaisesRegex(odoo_effect.EffectError, '^archive_invalid$'):
                odoo_backup.unpack_objects(archive(entries), {key: 3}, target)
        target = Path(tempfile.mkdtemp(dir=self.fixture.root))
        odoo_backup.unpack_objects(archive([(key, tarfile.REGTYPE)]), {key: 3, 'ab/' + 'c' * 40: 3}, target)
        self.assertEqual([path.relative_to(target).as_posix() for path in target.rglob('*') if path.is_file()], [key])


class ArtifactReadTests(unittest.TestCase):
    """What an observation and a restore accept as this backup's artifact, before anything is decrypted."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.fixture = ComposeFixture(Path(self.directory.name).resolve())
        self.runner = self.fixture.runner()
        self.fixture.capture(self.runner)
        [self.manifest_path] = self.fixture.manifests(self.runner)
        self.manifest = json.loads(self.manifest_path.read_text())
        self.environment = self.fixture.environment
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def restoring(self, **changes):
        authority = {'approvalId': 'approval', 'manifestSha256': odoo_backup.sha256_file(self.manifest_path),
                     'databaseSha256': self.manifest['database_sha256'], 'filestoreSha256': self.manifest['contents_sha256'], **changes}
        runner = self.fixture.runner('restore', **authority)
        runner.target = self.fixture.TARGET
        runner.complete_path = self.fixture.root / 'restore-effects' / (self.fixture.BACKUP + '.complete')
        return runner

    def test_an_observation_verifies_the_recorded_manifest_and_its_authentication_tag(self):
        self.runner.authority['manifestSha256'] = odoo_backup.sha256_file(self.manifest_path)
        self.runner.preflight = lambda: None
        self.assertEqual(self.runner.observe()['state'], 'present')
        # A manifest rewritten by someone without the key keeps its shape and loses its tag.
        self.manifest_path.chmod(0o600)
        self.manifest_path.write_text(json.dumps({**self.manifest, 'contents_object_count': 0, 'contents_object_bytes': 0}))
        self.runner.authority['manifestSha256'] = odoo_backup.sha256_file(self.manifest_path)
        with self.assertRaisesRegex(odoo_effect.EffectError, '^manifest_invalid$'):
            self.runner.observe()

    def test_an_observation_before_the_record_exists_claims_nothing(self):
        self.runner.preflight = lambda: None
        self.assertEqual(self.runner.observe(), {'state': 'unknown'})
        other = self.fixture.runner()
        other.preflight = lambda: None
        other.artifact = self.fixture.root / 'backups' / '33333333-3333-4333-8333-333333333333'
        other.store_root = other.artifact / odoo_backup.STORE_DIRECTORY
        self.assertEqual(other.observe(), {'state': 'absent'})
        self.assertFalse(other.artifact.exists())

    def test_a_manifest_other_than_the_recorded_one_is_refused(self):
        self.runner.authority['manifestSha256'] = 'e' * 64
        with self.assertRaisesRegex(odoo_effect.EffectError, '^artifact_hash_mismatch$'):
            self.runner.read_artifact()

    def test_an_artifact_reserved_by_another_job_is_refused(self):
        self.runner.request['payloadDigest'] = 'e' * 64
        with self.assertRaisesRegex(odoo_effect.EffectError, '^artifact_identity_invalid$'):
            self.runner.read_artifact()

    def test_a_ciphertext_that_changed_is_refused_before_it_is_decrypted(self):
        ciphertext = self.manifest_path.parent / 'artifact.tar.enc'
        data = ciphertext.read_bytes()
        ciphertext.write_bytes(data[:-1] + bytes([data[-1] ^ 0xFF]))
        with patch.object(odoo_backup, 'fetch_artifact', side_effect=AssertionError('decrypted')), \
                self.assertRaisesRegex(odoo_effect.EffectError, '^artifact_hash_mismatch$'):
            self.runner.read_artifact()

    def test_an_artifact_directory_without_its_store_or_reservation_is_refused_and_nothing_is_created(self):
        shutil.rmtree(self.runner.store_root)
        with self.assertRaisesRegex(odoo_effect.EffectError, '^artifact_invalid$'):
            self.runner.read_artifact()
        self.assertFalse(self.runner.store_root.exists())

    def test_a_restore_is_bound_to_the_digests_its_approval_pinned(self):
        ref, manifest, reservation = self.restoring().read_artifact()
        self.assertEqual((ref.kind, manifest.database_sha256, reservation['sourceImageId']),
                         ('candidate', self.manifest['database_sha256'], SOURCE_IMAGE))
        for field in ('databaseSha256', 'filestoreSha256'):
            with self.subTest(field=field), self.assertRaisesRegex(odoo_effect.EffectError, '^artifact_hash_mismatch$'):
                self.restoring(**{field: 'e' * 64}).read_artifact()

    docker_disk = [0, 1, 1 << 50]  # the device, the size and the free space the container reports

    def restore(self, runner, inventory):
        """One restore through fake restore services; returns what reached them."""
        (self.fixture.root / 'classifications').mkdir(exist_ok=True)
        reached = {'stages': [], 'dumps': set(), 'files': {}}
        runner.database_exists = runner.files_exist = lambda *_: False
        def pg_stream(_service, stage, _script, _database, source=None, **_kwargs):
            reached['stages'].append(stage)
            if source:
                reached['dumps'].add(Path(source).read_bytes())
        def stream(args, source=None, **_kwargs):
            reached['plaintext'] = self.fixture.plaintext_left(runner)
            with tarfile.open(source) as bundle:
                reached['files'] = {member.name: bundle.extractfile(member).read() for member in bundle}
        runner.pg_stream, runner.stream = pg_stream, stream
        def helper(_service, stage, _script):
            reached['stages'].append(stage)
            return json.dumps(self.docker_disk)
        runner.helper = helper
        runner.inventory = lambda *_: inventory()
        runner.check_files = runner.verify_odoo_readiness = lambda *_: None
        stages = []
        with patch.object(odoo_backup, 'permit', stages.append):
            runner.restore()
        reached['permits'] = stages
        return reached

    def restored_rows(self):
        return {'attachments': [[number, key, sha1, size] for number, (key, sha1, size) in enumerate(self.fixture.rows, 1)] + [[9, None, None, 0]],
                'databaseAttachments': [], 'projects': 1, 'tasks': 2, 'modules': [], 'profile': [{'policy_revision': 1}]}

    def test_a_restore_streams_the_captured_dump_and_exactly_the_captured_files(self):
        runner = self.restoring()
        reached = self.restore(runner, self.restored_rows)
        self.assertEqual(reached['permits'], ['reserve', 'restore-database', 'restore-filestore', 'verify', 'complete'])
        self.assertEqual(reached['stages'], ['storage', 'storage', 'restore-create', 'restore-db', 'restore-ai'])
        self.assertEqual(reached['dumps'], {b'custom format archive 1 ' * 64})
        self.assertEqual(reached['files'], {attachment(content)[0]: content for content in (b'first file', b'second file')})
        # The plaintext lived in one private directory during the restore and is gone after it.
        self.assertEqual(len(reached['plaintext']), 1)
        self.assertEqual(self.fixture.plaintext_left(runner), [])
        completion = json.loads(runner.complete_path.read_text())
        self.assertEqual(completion['inventory'], self.restored_rows())
        self.assertEqual((completion['targetDatabase'], completion['manifestSha256']), (self.fixture.TARGET, runner.authority['manifestSha256']))

    def test_a_restore_whose_rows_name_other_files_than_the_artifact_carried_is_refused(self):
        def short():
            rows = self.restored_rows()
            rows['attachments'] = rows['attachments'][1:]
            return rows
        runner = self.restoring()
        with self.assertRaisesRegex(odoo_effect.EffectError, '^restore_readback_mismatch$'):
            self.restore(runner, short)
        self.assertFalse(runner.complete_path.exists())

    def test_a_disk_without_room_refuses_the_restore_before_anything_is_reserved(self):
        runner, stages = self.restoring(), []
        runner.database_exists = runner.files_exist = lambda *_: False
        runner.helper = lambda *_: json.dumps([0, 1, disk_space.STORAGE_RESERVE_BYTES])
        with patch.object(odoo_backup, 'permit', stages.append), self.assertRaisesRegex(odoo_effect.EffectError, '^storage_insufficient$'):
            runner.restore()
        self.assertEqual(stages, [])

    def test_a_backup_of_an_earlier_format_is_refused_by_name(self):
        self.manifest_path.chmod(0o600)
        self.manifest_path.write_text(json.dumps({**self.manifest, 'format': 'odoo-pg-bucket-v3'}))
        with self.assertRaisesRegex(odoo_effect.EffectError, '^backup_format_retired$'):
            self.restoring().read_artifact()

    def test_an_image_other_than_the_captured_one_refuses_the_restore(self):
        runner = self.restoring()
        runner.inspect_service = lambda _service: {'Image': 'sha256:' + 'c' * 64}
        with self.assertRaisesRegex(odoo_effect.EffectError, '^restore_image_mismatch$'):
            runner.restore()

    def test_a_restore_observation_compares_the_target_with_the_inventory_the_restore_recorded(self):
        runner = self.restoring()
        self.restore(runner, self.restored_rows)
        runner.preflight = lambda: None
        self.assertEqual(runner.observe()['state'], 'present')
        changed = self.restored_rows()
        changed['tasks'] = 3
        runner.inventory = lambda *_: changed
        with self.assertRaisesRegex(odoo_effect.EffectError, '^restore_readback_mismatch$'):
            runner.observe()

    def test_restore_observe_writer_after_completion_is_not_retryable(self):
        runner = self.restoring()
        self.restore(runner, self.restored_rows)
        runner.preflight = lambda: None
        runner.command = lambda args, **_: 'liwan-shared-test-effect-12345678-install'
        with self.assertRaisesRegex(odoo_effect.EffectError, '^runtime_writer_after_effect$'):
            runner.observe()


class ReconcileTests(unittest.TestCase):
    """A reconcile only sweeps the plaintext a killed attempt left, and only when nothing else is live."""

    def runner(self, root, calls, attempt='attempt-a'):
        runner = object.__new__(odoo_backup.BackupRunner)
        runner.root = root
        runner.config = {'projectName': 'liwan-shared-test'}
        runner.request = {'attemptId': attempt}
        runner.command = lambda args, **_kwargs: calls.append(args) or ''
        return runner

    def abandoned(self, root):
        directory = root / 'backups' / '22222222-2222-4222-8222-222222222222' / (odoo_backup.PLAINTEXT_DIRECTORY + 'dead')
        directory.mkdir(parents=True)
        (directory / 'database.dump').write_bytes(b'plaintext tenant dump')
        return directory

    def test_a_reconcile_removes_the_plaintext_a_killed_attempt_left_and_touches_no_service(self):
        with tempfile.TemporaryDirectory() as raw:
            root, calls = Path(raw).resolve(), []
            abandoned = self.abandoned(root)
            self.assertEqual(self.runner(root, calls).reconcile(), 'done')
            self.assertFalse(abandoned.exists())
            self.assertTrue(abandoned.parent.exists())
            self.assertEqual([args[:2] for args in calls], [['docker', 'ps']])

    def test_a_gate_another_attempt_left_refuses_the_sweep(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            abandoned, attempt = self.abandoned(root), self.runner(root, [])
            gate = root / odoo_effect.GATE_NAME
            gate.mkdir(mode=0o700)
            odoo_effect.reserve(gate / 'owner.json', {'attemptId': 'attempt-b', 'fence': 1, 'digest': 'd'})
            with self.assertRaisesRegex(odoo_effect.EffectError, '^runtime_requires_intervention$'):
                attempt.reconcile()
            self.assertTrue(abandoned.exists())
            shutil.rmtree(gate)
            self.assertEqual(attempt.reconcile(), 'done')
            self.assertFalse(abandoned.exists())

    def test_a_live_effect_container_of_another_attempt_refuses_the_sweep_and_its_own_does_not(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            abandoned, attempt = self.abandoned(root), self.runner(root, [], attempt='aaaa1111')
            attempt.command = lambda args, **_kwargs: 'liwan-shared-test-effect-bbbb2222-capture\n' if args[:2] == ['docker', 'ps'] else ''
            with self.assertRaisesRegex(odoo_effect.EffectError, '^runtime_requires_intervention$'):
                attempt.reconcile()
            self.assertTrue(abandoned.exists())
            attempt.command = lambda args, **_kwargs: 'liwan-shared-test-effect-aaaa1111-capture\n' if args[:2] == ['docker', 'ps'] else ''
            self.assertEqual(attempt.reconcile(), 'done')
            self.assertFalse(abandoned.exists())

    def test_main_reconciles_on_the_reconcile_action(self):
        class Reconciling:
            def __init__(self, _request): pass
            def reconcile(self): return 'done'
        out = io.StringIO()
        with patch.object(odoo_backup, 'BackupRunner', Reconciling), \
                patch.object(odoo_backup, 'install_termination_handler', lambda _runner: None), \
                patch.object(sys, 'stdin', io.StringIO('{"action":"reconcile"}\n')), patch.object(sys, 'stdout', out):
            status = odoo_backup.main()
        self.assertEqual((status, json.loads(out.getvalue())), (0, {'result': {'state': 'done'}}))


class NoStopInTheCapturePathTests(unittest.TestCase):
    def test_the_effect_never_stops_a_service_and_imports_no_quiesce(self):
        source = Path(odoo_backup.__file__).read_text() + Path(odoo_effect.__file__).read_text()
        for word in ("'stop'", "'start'", 'quiet', 'quiesce', 'backup-intent', 'restart_after_failure', 'odoo_restart_failed', 'inventory_too_large'):
            self.assertNotIn(word, source)
