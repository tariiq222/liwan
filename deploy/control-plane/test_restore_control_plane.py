"""Control-plane restore unit tests and an opt-in PostgreSQL catalog check.

Offline, ``psql`` and ``pg_restore`` use a scripted runner, while encryption uses real
``openssl``. For the read-only catalog check, set ``LIWAN_CONTROL_RESTORE_CATALOG_DB`` to
an open, migrated scratch control database on loopback, and set ``PGPORT`` and ``PGUSER``.
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from restore_control_plane import (
    EXIT_NOT_VERIFIED,
    EXIT_OK,
    EXIT_REFUSED,
    EMPTINESS_COUNTS,
    EMPTINESS_SQL,
    STAMP_PRESENT_SQL,
    STAMP_SQL,
    VERIFY_ISOLATED_SQL,
    VERIFY_SQL,
    RestoreError,
    checks_for,
    database_exists_sql,
    main,
    require_database_only,
)

from deploy.backup import snapshot
from deploy.backup.artifact import (
    ARTIFACT_CIPHERTEXT_NAME,
    CONTENTS_MEMBER,
    DATABASE_MEMBER,
    MANIFEST_NAME,
    OBJECTS_DIRECTORY,
)
from deploy.backup.capture import CONTROL_PLANE_SOURCE, capture, status
from deploy.backup.keyring import (
    KEY_ID_ENVIRONMENT_VARIABLE,
    KEYRING_ENVIRONMENT_VARIABLE,
    Keyring,
)
from deploy.backup.snapshot import CaptureSource, database_size_sql
from deploy.s3_client import FilesystemStore

PASSPHRASE = 'correct horse battery staple for liwan'
DUMP = b'PGDMP control plane dump'
OBSERVED = {
    'tables': {'customers': 3, 'invoices': 5},
    'invoice_sequence': {'last_value': 41, 'is_called': True},
    'latest_invoice_number': 'NSQ-2026-000040',
    'highest_invoice_serial': 40,
    'migration': 87,
    'service_health_states_acl': {'public_execute': False, 'app_execute': True},
    'control_roles_valid': True,
    'privilege_parity': {'unexpected': [], 'missing': [], 'owners_ok': True},
}


@dataclass
class Completed:
    returncode: int = 0
    stdout: str = ''
    stderr: str = ''


class ScriptedTools:
    """Answers psql and pg_restore like the real tools; openssl and pg_dump run for real or write the dump."""

    def __init__(self, *, observed=None, source=None, create_fails=False, has_state_table=True, roles_valid=True,
                 existing=(), held=None, emptiness_fails=False, drop_fails=False, rename_fails=False,
                 rename_back_fails=False, restore_fails=False, leftover=()) -> None:
        self.calls: list[list[str]] = []
        self._observed = observed or OBSERVED
        self._source = source or OBSERVED
        self._create_fails = create_fails
        self._has_state_table = has_state_table
        self._roles_valid = roles_valid
        self._existing = set(existing)
        self._held = {name: 0 for name in EMPTINESS_COUNTS} | (held or {})
        self._rename_fails = rename_fails
        self._leftover = list(leftover)
        self._rename_back_fails = rename_back_fails
        self._restore_fails = restore_fails
        self._emptiness_fails = emptiness_fails
        self._drop_fails = drop_fails
        self.control_role_connect_granted = False

    def __call__(self, argv, **kwargs):
        argv = [str(argument) for argument in argv]
        self.calls.append(argv)
        name = Path(argv[0]).name
        if name == 'openssl':
            return subprocess.run(argv, check=False, **{k: v for k, v in kwargs.items() if k != 'check'})
        if name == 'pg_dump':
            Path(argv[argv.index('-f') + 1]).write_bytes(DUMP)
            return Completed()
        if name == 'pg_restore':
            return Completed(1, stderr='pg_restore: error: could not execute query\n') if self._restore_fails else Completed()
        statement = argv[argv.index('-c') + 1] if '-c' in argv else ''
        if statement == database_size_sql('liwan_control'):
            return Completed(stdout='8192\n')
        if statement.startswith('SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_database'):
            return Completed(stdout='t\n' if any(statement == database_exists_sql(name) for name in self._existing) else 'f\n')
        if statement.startswith('SELECT datname FROM pg_catalog.pg_database'):
            return Completed(stdout=''.join(f'{name}\n' for name in self._leftover))
        if statement == EMPTINESS_SQL:
            return Completed(1, stderr='ERROR:  permission denied\n') if self._emptiness_fails else Completed(
                stdout=json.dumps(self._held))
        if statement.startswith('ALTER DATABASE') and ' RENAME TO ' in statement:
            back = statement.endswith('"liwan_control"') and '_replace_' in statement
            if self._rename_back_fails and back:
                return Completed(1, stderr='ERROR:  could not rename\n')
            if self._rename_fails and not back:
                return Completed(1, stderr='ERROR:  database "liwan_control" is being accessed by other users\n')
            return Completed()
        if statement.startswith('DROP DATABASE'):
            return Completed(1, stderr='ERROR:  database is being accessed by other users\n') if self._drop_fails else Completed()
        if '-c' in argv and argv[argv.index('-c') + 1].startswith('CREATE DATABASE'):
            return Completed(1, stderr='ERROR:  database already exists\n') if self._create_fails else Completed()
        if '-d' in argv and argv[argv.index('-d') + 1] == 'postgres' and '-At' in argv:
            return Completed(stdout='t\n' if self._roles_valid else 'f\n')
        if '-c' in argv and argv[argv.index('-c') + 1].startswith('GRANT CONNECT ON DATABASE'):
            self.control_role_connect_granted = True
            return Completed()
        if '-c' in argv and argv[argv.index('-c') + 1] == STAMP_PRESENT_SQL:
            return Completed(stdout='t\n' if self._has_state_table else 'f\n')
        if '-c' in argv and argv[argv.index('-c') + 1] == STAMP_SQL:
            return Completed()
        database = argv[argv.index('-d') + 1]
        return Completed(stdout=json.dumps(self._source if database == 'liwan_control_scratch_source' else self._observed))

    def calls_to(self, name: str) -> list[list[str]]:
        return [call for call in self.calls if Path(call[0]).name == name]


class RestoreCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix='liwan-cp-restore-')).resolve()
        patcher = mock.patch.dict(os.environ, {'LIWAN_BACKUP_LOCK_DIR': str(self.root / 'locks')})  # the default is root's
        patcher.start()
        self.addCleanup(patcher.stop)
        self.keyring_dir = self.root / 'keyring'
        self.keyring_dir.mkdir(mode=0o700)
        self.keyring_dir.chmod(0o700)
        self.passphrase = self.keyring_dir / 'k1'
        self.passphrase.write_text(PASSPHRASE + '\n', encoding='utf-8')
        self.passphrase.chmod(0o600)
        self.keyring = Keyring(self.keyring_dir, 'k1')
        self.bucket = self.root / 'bucket'
        pg_dump = self.root / 'pg_dump'
        pg_dump.write_text('', encoding='utf-8')
        (self.root / 'psql').write_text('', encoding='utf-8')
        capture(
            store=FilesystemStore(self.bucket), tenant=CONTROL_PLANE_SOURCE,
            source=CaptureSource('liwan_control', None, pg_dump), kind='hourly',
            work_root=self.root / 'work', keyring=self.keyring,
            now=datetime.now(timezone.utc), runner=ScriptedTools(),
        )
        self._environment = dict(os.environ)
        os.environ[KEYRING_ENVIRONMENT_VARIABLE] = str(self.keyring_dir)
        os.environ[KEY_ID_ENVIRONMENT_VARIABLE] = 'k1'

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._environment)
        for path in sorted(self.root.rglob('*'), key=lambda item: len(item.parts), reverse=True):
            path.unlink() if path.is_file() or path.is_symlink() else path.rmdir()
        self.root.rmdir()

    def run_restore(self, tools: ScriptedTools, *extra: str, scratch: str = 'scratch', target: str = 'liwan_control_scratch_x'):
        argv = ['restore', '--store-root', str(self.bucket), '--scratch-root', str(self.root / scratch),
                '--target-db', target, '--psql', '/bin/psql', '--pg-restore', '/bin/pg_restore', *extra]
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(argv, runner=tools)
        return code, stdout.getvalue(), stderr.getvalue()


class TestRestore(RestoreCase):
    def test_a_good_backup_restores_and_is_recorded_as_verified(self):
        tools = ScriptedTools()
        code, stdout, stderr = self.run_restore(tools, '--expect-migration', '87')
        self.assertEqual((code, stderr), (EXIT_OK, ''))
        record_path = self.root / 'scratch' / 'control-plane-restore.json'
        record = json.loads(record_path.read_text(encoding='utf-8'))
        self.assertEqual(json.loads(stdout), record)
        self.assertTrue(record['restore_verified'])
        self.assertIs(record['control_role_connect_granted'], True)
        self.assertEqual(record['control_role_connect_grantees'],
                         ['liwan_control_owner', 'liwan_control_app', 'liwan_control_health'])
        self.assertTrue(tools.control_role_connect_granted)
        self.assertEqual((record['source'], record['rpo_ok'], record['rto_ok']), ('control-plane', True, True))
        self.assertEqual(record['observed'], OBSERVED)
        self.assertIs(record['checks']['service_health_states_acl'], True)
        self.assertIs(record['checks']['canonical_grants'], True)
        self.assertIs(record['checks']['canonical_ownership'], True)
        started_at = datetime.fromisoformat(record['started_at'])
        finished_at = datetime.fromisoformat(record['finished_at'])
        self.assertEqual(finished_at.utcoffset(), timedelta(0))
        self.assertGreaterEqual(finished_at, started_at)

        status = subprocess.run(
            [sys.executable, '-B', '-m', 'deploy.backup', 'status', '--record', str(record_path)],
            check=False, capture_output=True, text=True,
        )
        self.assertEqual((status.returncode, status.stderr), (EXIT_OK, ''))
        report = json.loads(status.stdout)
        self.assertIs(report['restore_verified'], True)
        self.assertEqual(report['finished_at'], record['finished_at'])

    def test_restore_creates_target_for_the_owner_and_preserves_archive_acls(self):
        tools = ScriptedTools()
        code, _, stderr = self.run_restore(tools, '--pg-user', 'liwan_control')
        self.assertEqual((code, stderr), (EXIT_OK, ''))
        target = 'liwan_control_scratch_x'
        (preflight, create, isolate, prepare, *_reads, grant) = tools.calls_to('psql')
        self.assertEqual(preflight[:-1], ['/bin/psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'liwan_control',
                                          '-d', 'postgres', '-At', '-c'])
        self.assertEqual(create, ['/bin/psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'liwan_control',
                                  '-d', 'postgres', '-c', (f'CREATE DATABASE "{target}" OWNER "liwan_control_owner" '
                                                           'TEMPLATE template0 ALLOW_CONNECTIONS false')])
        self.assertEqual(isolate[-4:], ['-d', 'postgres', '-c',
                                       (f'REVOKE ALL ON DATABASE "{target}" FROM PUBLIC; '
                                        f'REVOKE CONNECT ON DATABASE "{target}" FROM "liwan_control_owner"; '
                                        f'ALTER DATABASE "{target}" ALLOW_CONNECTIONS true')])
        self.assertEqual(prepare[-4:], ['-d', target, '-c', 'ALTER SCHEMA public OWNER TO "liwan_control_owner"'])
        (argv,) = tools.calls_to('pg_restore')
        self.assertEqual(argv[:-1], ['/bin/pg_restore', '--no-owner', '--single-transaction',
                                     '--role', 'liwan_control_owner', '-U', 'liwan_control', '-d', target])
        self.assertEqual(Path(argv[-1]).name, 'database.dump')
        self.assertLess(tools.calls.index(create), tools.calls.index(isolate))
        self.assertLess(tools.calls.index(isolate), tools.calls.index(prepare))
        self.assertLess(tools.calls.index(prepare), tools.calls.index(argv))
        self.assertEqual(grant[-4:], ['-d', 'postgres', '-c', (f'GRANT CONNECT ON DATABASE "{target}" '
                                     'TO "liwan_control_owner", "liwan_control_app", "liwan_control_health"')])
        self.assertEqual(tools.calls[-1], grant)

    def test_owner_option_accepts_only_the_control_plane_owner(self):
        code, _, _ = self.run_restore(ScriptedTools(), '--owner-role', 'liwan_control_owner')
        self.assertEqual(code, EXIT_OK)
        tools = ScriptedTools()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as refused:
            self.run_restore(tools, '--owner-role', 'liwan_control', scratch='refused')
        self.assertEqual(refused.exception.code, EXIT_REFUSED)
        self.assertEqual(tools.calls, [])

    def test_missing_or_unsafe_control_roles_are_refused_before_create(self):
        tools = ScriptedTools(roles_valid=False)
        code, stdout, stderr = self.run_restore(tools)
        self.assertEqual((code, stdout), (EXIT_REFUSED, ''))
        self.assertIn('missing or unsafe control database roles', stderr)
        (preflight,) = tools.calls_to('psql')
        self.assertIn('-At', preflight)
        self.assertEqual(tools.calls_to('pg_restore'), [])
        self.assertFalse((self.root / 'scratch' / 'control-plane-restore.json').exists())

    def test_the_verification_reads_the_restored_database_and_not_a_guess(self):
        tools = ScriptedTools()
        self.run_restore(tools)
        reads = [call for call in tools.calls_to('psql') if VERIFY_ISOLATED_SQL in call]
        self.assertEqual([call[call.index('-d') + 1] for call in reads], ['liwan_control_scratch_x'])
        self.assertFalse(any(VERIFY_SQL in call for call in tools.calls_to('psql')))

    def test_verify_in_isolation_refuses_connect_to_any_other_role(self):
        for grantee in ('dedicated_backup', 'unrelated_login'):
            with self.subTest(grantee=grantee):
                grant = {'kind': 'database', 'object_name': 'liwan_control_scratch_x',
                         'grantee': grantee, 'privilege': 'CONNECT', 'grantable': False}
                parity = {**OBSERVED['privilege_parity'], 'unexpected': [grant]}

                class TargetACL(ScriptedTools):
                    def __call__(self, argv, **kwargs):
                        self._observed = {**OBSERVED, 'privilege_parity': parity} if VERIFY_ISOLATED_SQL in argv else OBSERVED
                        return super().__call__(argv, **kwargs)

                modes = [(['--isolated'], EXIT_NOT_VERIFIED)]
                if grantee == 'dedicated_backup':
                    modes.append(([], EXIT_OK))
                for args, result in modes:
                    tools = TargetACL()
                    stdout = io.StringIO()
                    with contextlib.redirect_stdout(stdout):
                        code = main(['verify', '--target-db', 'liwan_control_scratch_x', '--psql', '/bin/psql',
                                     *args], runner=tools)
                    self.assertEqual(code, result)
                    self.assertIs(json.loads(stdout.getvalue())['checks']['canonical_grants'], result == EXIT_OK)
                    self.assertFalse(tools.control_role_connect_granted)

    def test_verify_can_check_a_repaired_database_while_it_stays_isolated(self):
        for extra, expected_sql in (([], VERIFY_SQL), (['--isolated'], VERIFY_ISOLATED_SQL)):
            with self.subTest(extra=extra):
                tools = ScriptedTools()
                stdout = io.StringIO()
                with contextlib.redirect_stdout(stdout):
                    code = main(['verify', '--target-db', 'liwan_control_scratch_x', '--psql', '/bin/psql',
                                 *extra], runner=tools)
                self.assertEqual(code, EXIT_OK)
                self.assertIs(json.loads(stdout.getvalue())['isolated_verification'], bool(extra))
                (read,) = tools.calls_to('psql')
                self.assertIn(expected_sql, read)
                self.assertFalse(tools.control_role_connect_granted)

    def test_the_restore_time_is_stamped_in_the_restored_database_after_pg_restore(self):
        tools = ScriptedTools()
        code, stdout, _stderr = self.run_restore(tools)
        self.assertEqual(code, EXIT_OK)
        self.assertTrue(json.loads(stdout)['restored_at_stamped'])
        order = [call for call in tools.calls if Path(call[0]).name in ('pg_restore', 'psql')]
        stamp = next(index for index, call in enumerate(order) if STAMP_SQL in call)
        self.assertGreater(stamp, next(index for index, call in enumerate(order) if Path(call[0]).name == 'pg_restore'))
        self.assertEqual(order[stamp][order[stamp].index('-d') + 1], 'liwan_control_scratch_x')
        # The verification reads after the stamp, so a failed stamp can never leave a verified record.
        self.assertGreater(next(index for index, call in enumerate(order) if VERIFY_ISOLATED_SQL in call), stamp)

    def test_a_backup_older_than_the_state_table_is_left_unstamped_and_says_so(self):
        tools = ScriptedTools(
            observed={**OBSERVED, 'migration': 56, 'service_health_states_acl': None},
            has_state_table=False,
        )
        code, stdout, _stderr = self.run_restore(tools)
        self.assertEqual(code, EXIT_OK)
        self.assertFalse(json.loads(stdout)['restored_at_stamped'])
        self.assertFalse([call for call in tools.calls if STAMP_SQL in call])

    def test_a_failed_stamp_is_a_refusal_not_a_verified_copy(self):
        class Broken(ScriptedTools):
            def __call__(self, argv, **kwargs):
                if STAMP_SQL in [str(argument) for argument in argv]:
                    return Completed(1, stderr='ERROR:  permission denied for table control_plane_state\n')
                return super().__call__(argv, **kwargs)
        code, _stdout, stderr = self.run_restore(Broken())
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('stamping the restore time', stderr)

    def test_an_existing_target_database_is_refused_before_pg_restore_runs(self):
        tools = ScriptedTools(create_fails=True)
        code, _stdout, stderr = self.run_restore(tools)
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('already exists', stderr)
        self.assertEqual(tools.calls_to('pg_restore'), [])

    def statements(self, tools):
        return [call[call.index('-c') + 1] for call in tools.calls_to('psql') if '-c' in call]

    def drops(self, tools):
        return [text for text in self.statements(tools) if text.startswith('DROP DATABASE')]

    def renames(self, tools):
        return [text for text in self.statements(tools) if ' RENAME TO ' in text]

    def test_replace_empty_sets_the_target_aside_checks_it_drops_it_then_restores_and_records_its_name(self):
        tools = ScriptedTools(existing=['liwan_control'])
        code, _stdout, stderr = self.run_restore(tools, '--replace-empty', target='liwan_control')
        self.assertEqual((code, stderr), (EXIT_OK, ''))
        statements = self.statements(tools)
        rename = next(i for i, text in enumerate(statements) if text.startswith('ALTER DATABASE "liwan_control" RENAME TO "liwan_control_replace_'))
        parked = statements[rename].rsplit(' TO ', 1)[1]
        drop = statements.index(f'DROP DATABASE {parked}')
        create = next(i for i, text in enumerate(statements) if text.startswith('CREATE DATABASE "liwan_control" OWNER'))
        self.assertLess(rename, statements.index(EMPTINESS_SQL))
        self.assertLess(statements.index(EMPTINESS_SQL), drop)
        self.assertLess(drop, create)
        check = next(call for call in tools.calls_to('psql') if EMPTINESS_SQL in call)
        self.assertEqual(check[check.index('-d') + 1], parked.strip('"'))
        self.assertEqual((len(self.drops(tools)), len(self.renames(tools))), (1, 1))
        self.assertNotIn('FORCE', statements[drop])
        record = json.loads((self.root / 'scratch' / 'control-plane-restore.json').read_text(encoding='utf-8'))
        self.assertEqual((record['target_db'], record['restore_verified'], record['replaced_empty_database']),
                         ('liwan_control', True, True))

    def assert_refused_and_restored_name(self, tools, fragment):
        code, _stdout, stderr = self.run_restore(tools, '--replace-empty', target='liwan_control')
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn(fragment, stderr)
        self.assertEqual(self.drops(tools) if 'dropping' not in stderr else [], [])
        renames = self.renames(tools)
        self.assertEqual(len(renames), 2)
        self.assertEqual(renames[1].split('"')[3], 'liwan_control')  # renamed back to the original name
        self.assertEqual(tools.calls_to('pg_restore'), [])
        return stderr

    def test_replace_empty_refuses_a_target_that_holds_a_table_and_renames_it_back(self):
        stderr = self.assert_refused_and_restored_name(
            ScriptedTools(existing=['liwan_control'], held={'relations': 1}),
            '--replace-empty refuses liwan_control: it is not empty (1 relations')
        self.assertIn('nothing was dropped', stderr)

    def test_replace_empty_refuses_a_target_that_holds_only_an_empty_user_schema(self):
        self.assert_refused_and_restored_name(
            ScriptedTools(existing=['liwan_control'], held={'schemas': 1}), '1 user schemas besides public')

    def test_replace_empty_refuses_a_target_that_holds_only_one_of_the_other_objects(self):
        for index, (name, fragment) in enumerate((
                ('functions', '1 functions'), ('types', '1 types'), ('extensions', '1 extensions besides plpgsql'),
                ('large_objects', '1 large objects'), ('sessions', '1 other sessions'))):
            with self.subTest(name=name):
                tools = ScriptedTools(existing=['liwan_control'], held={name: 1})
                code, _stdout, stderr = self.run_restore(tools, '--replace-empty', scratch=f's{index}', target='liwan_control')
                self.assertEqual(code, EXIT_REFUSED)
                self.assertIn(fragment, stderr)
                self.assertEqual(self.drops(tools), [])
                self.assertEqual(len(self.renames(tools)), 2)

    def test_a_target_another_session_is_connected_to_cannot_be_set_aside(self):
        tools = ScriptedTools(existing=['liwan_control'], rename_fails=True)
        code, _stdout, stderr = self.run_restore(tools, '--replace-empty', target='liwan_control')
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('setting liwan_control aside failed: ERROR:  database "liwan_control" is being accessed by other users', stderr)
        self.assertEqual((self.drops(tools), len(self.renames(tools))), ([], 1))
        self.assertNotIn(EMPTINESS_SQL, self.statements(tools))
        self.assertEqual(tools.calls_to('pg_restore'), [])

    def test_a_failed_drop_renames_the_database_back_and_restores_nothing(self):
        stderr = self.assert_refused_and_restored_name(
            ScriptedTools(existing=['liwan_control'], drop_fails=True),
            'dropping empty liwan_control failed: ERROR:  database is being accessed by other users')
        self.assertIn('dropping empty', stderr)

    def test_if_the_rename_back_fails_the_error_names_the_temporary_database(self):
        tools = ScriptedTools(existing=['liwan_control'], held={'relations': 3}, rename_back_fails=True)
        code, _stdout, stderr = self.run_restore(tools, '--replace-empty', target='liwan_control')
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('is not empty', stderr)
        self.assertRegex(stderr, r'the database is still named liwan_control_replace_[0-9a-f]{12}, rename it back to liwan_control')
        self.assertEqual(self.drops(tools), [])

    def test_replace_empty_refuses_when_the_emptiness_query_fails_and_renames_back(self):
        self.assert_refused_and_restored_name(
            ScriptedTools(existing=['liwan_control'], emptiness_fails=True), 'checking that liwan_control is empty failed')

    def test_replace_empty_refuses_an_emptiness_answer_it_cannot_read(self):
        class Garbled(ScriptedTools):
            def __call__(self, argv, **kwargs):
                if EMPTINESS_SQL in [str(argument) for argument in argv]:
                    return Completed(stdout='{}\n')
                return super().__call__(argv, **kwargs)

        self.assert_refused_and_restored_name(Garbled(existing=['liwan_control']), 'unreadable')

    def test_replace_empty_without_an_existing_target_is_a_plain_restore(self):
        tools = ScriptedTools()
        code, _stdout, stderr = self.run_restore(tools, '--replace-empty', target='liwan_control')
        self.assertEqual((code, stderr), (EXIT_OK, ''))
        self.assertEqual((self.drops(tools), self.renames(tools)), ([], []))
        record = json.loads((self.root / 'scratch' / 'control-plane-restore.json').read_text(encoding='utf-8'))
        self.assertEqual((record['target_db'], record['replaced_empty_database']), ('liwan_control', False))

    def test_without_the_flag_an_existing_target_is_refused_and_no_check_rename_or_drop_runs(self):
        tools = ScriptedTools(existing=['liwan_control'], create_fails=True)
        code, _stdout, stderr = self.run_restore(tools, target='liwan_control')
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('already exists', stderr)
        statements = self.statements(tools)
        self.assertEqual((self.drops(tools), self.renames(tools)), ([], []))
        self.assertNotIn(EMPTINESS_SQL, statements)
        self.assertFalse(any('pg_catalog.pg_database' in text for text in statements))

    def test_a_signal_or_interrupt_before_the_drop_renames_the_database_back_and_reraises(self):
        import signal

        def sigterm():
            os.kill(os.getpid(), signal.SIGTERM)

        def interrupt():
            raise KeyboardInterrupt

        for index, (label, trigger, exception) in enumerate((('sigterm', sigterm, SystemExit),
                                                             ('ctrl-c', interrupt, KeyboardInterrupt))):
            for stage, marker in (('emptiness check', EMPTINESS_SQL), ('drop', 'DROP DATABASE')):
                with self.subTest(label=label, stage=stage):
                    class Interrupted(ScriptedTools):
                        def __call__(self, argv, **kwargs):
                            statement = argv[argv.index('-c') + 1] if '-c' in argv else ''
                            if statement == marker or statement.startswith(marker + ' '):
                                trigger()
                            return super().__call__(argv, **kwargs)

                    tools = Interrupted(existing=['liwan_control'])
                    with self.assertRaises(exception):
                        self.run_restore(tools, '--replace-empty', scratch=f'i{index}{stage[0]}', target='liwan_control')
                    renames = self.renames(tools)
                    self.assertEqual(len(renames), 2)
                    self.assertEqual(renames[1].split('"')[3], 'liwan_control')
                    self.assertEqual(tools.calls_to('pg_restore'), [])
                    self.assertFalse(any(text.startswith('CREATE DATABASE') for text in self.statements(tools)))

    def test_a_leftover_temporary_database_with_no_target_is_refused_by_name(self):
        tools = ScriptedTools(leftover=['liwan_control_replace_0123456789ab'])
        code, _stdout, stderr = self.run_restore(tools, '--replace-empty', target='liwan_control')
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('liwan_control is absent but liwan_control_replace_0123456789ab is left over', stderr)
        self.assertFalse(any(text.startswith('CREATE DATABASE') for text in self.statements(tools)))
        self.assertEqual((self.drops(tools), self.renames(tools), tools.calls_to('pg_restore')), ([], [], []))

    def scratch_contents(self, scratch='scratch'):
        return sorted(path.name for path in (self.root / scratch).iterdir())

    def test_the_decrypted_artifact_is_removed_after_success_and_only_the_record_stays(self):
        code, _stdout, _stderr = self.run_restore(ScriptedTools())
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(self.scratch_contents(), ['control-plane-restore.json'])

    def test_the_decrypted_artifact_is_removed_after_a_not_verified_restore_and_the_record_stays(self):
        code, _stdout, _stderr = self.run_restore(ScriptedTools(), '--expect-migration', '999')
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        self.assertEqual(self.scratch_contents(), ['control-plane-restore.json'])

    def test_the_decrypted_artifact_is_removed_after_a_failure_at_each_stage(self):
        class Broken(ScriptedTools):
            def __init__(self, stage):
                super().__init__(create_fails=stage == 'create', roles_valid=stage != 'roles',
                                 restore_fails=stage == 'pg_restore')
                self.stage = stage

            def __call__(self, argv, **kwargs):
                if self.stage == 'read' and VERIFY_ISOLATED_SQL in [str(argument) for argument in argv]:
                    return Completed(1, stderr='ERROR:  boom\n')
                if self.stage == 'stamp' and STAMP_SQL in [str(argument) for argument in argv]:
                    return Completed(1, stderr='ERROR:  boom\n')
                return super().__call__(argv, **kwargs)

        for index, stage in enumerate(('roles', 'create', 'pg_restore', 'stamp', 'read')):
            with self.subTest(stage=stage):
                code, _stdout, _stderr = self.run_restore(Broken(stage), scratch=f's{index}')
                self.assertEqual(code, EXIT_REFUSED)
                self.assertEqual(self.scratch_contents(f's{index}'), [])

    def test_a_refused_artifact_leaves_no_decrypted_copy(self):
        (self.root / 'bucket').rename(self.root / 'moved')
        (self.root / 'bucket').mkdir()
        code, _stdout, _stderr = self.run_restore(ScriptedTools())
        self.assertEqual(code, EXIT_REFUSED)
        self.assertEqual(self.scratch_contents(), [])

    def test_sigterm_during_the_restore_still_removes_the_decrypted_artifact_and_restores_the_handler(self):
        import signal

        class Killed(ScriptedTools):
            def __call__(self, argv, **kwargs):
                if Path(argv[0]).name == 'pg_restore':
                    os.kill(os.getpid(), signal.SIGTERM)
                return super().__call__(argv, **kwargs)

        before = signal.getsignal(signal.SIGTERM)
        with self.assertRaises(SystemExit) as raised:
            self.run_restore(Killed())
        self.assertEqual(raised.exception.code, 128 + signal.SIGTERM)
        self.assertEqual(self.scratch_contents(), [])
        self.assertEqual(signal.getsignal(signal.SIGTERM), before)

    def test_a_tampered_artifact_is_refused_before_any_database_is_touched(self):
        (artifact,) = self.bucket.rglob(ARTIFACT_CIPHERTEXT_NAME)
        data = bytearray(artifact.read_bytes())
        data[40] ^= 0xFF
        artifact.write_bytes(bytes(data))
        tools = ScriptedTools()
        code, _stdout, stderr = self.run_restore(tools)
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('does not match its manifest', stderr)
        self.assertEqual(tools.calls_to('psql') + tools.calls_to('pg_restore'), [])

    def test_an_artifact_carrying_tenant_objects_is_refused(self):
        """The control plane has no bucket: an artifact that carries object bytes is a tenant's copy."""
        pg_dump = self.root / 'pg_dump'
        write_snapshot = snapshot.snapshot

        def with_tenant_objects(source, destination, **options):
            payload = write_snapshot(source, destination, **options)
            (destination / OBJECTS_DIRECTORY / 'ab').mkdir(parents=True)
            (destination / OBJECTS_DIRECTORY / 'ab' / 'cdef').write_bytes(b'tenant file')
            return payload

        with mock.patch.object(snapshot, 'snapshot', with_tenant_objects):
            capture(
                store=FilesystemStore(self.bucket), tenant=CONTROL_PLANE_SOURCE,
                source=CaptureSource('liwan_control', None, pg_dump), kind='hourly',
                work_root=self.root / 'work', keyring=self.keyring,
                now=datetime.now(timezone.utc) + timedelta(seconds=5), runner=ScriptedTools(),
            )
        tools = ScriptedTools()
        code, _stdout, stderr = self.run_restore(tools)
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('carries no tenant objects', stderr)
        self.assertIn('ab/cdef', stderr)
        self.assertEqual(tools.calls_to('psql') + tools.calls_to('pg_restore'), [])

    def test_an_artifact_with_a_nonempty_or_missing_contents_index_is_refused(self):
        """A control-plane artifact must hold an empty objects.index, not a non-empty or absent one."""
        pg_dump = self.root / 'pg_dump'
        write_snapshot = snapshot.snapshot

        def with_nonempty_index(source, destination, **options):
            payload = write_snapshot(source, destination, **options)
            (destination / CONTENTS_MEMBER).write_bytes(f"{'a' * 64}  ab/cdef\n".encode('ascii'))
            return payload

        with mock.patch.object(snapshot, 'snapshot', with_nonempty_index):
            capture(
                store=FilesystemStore(self.bucket), tenant=CONTROL_PLANE_SOURCE,
                source=CaptureSource('liwan_control', None, pg_dump), kind='hourly',
                work_root=self.root / 'work', keyring=self.keyring,
                now=datetime.now(timezone.utc) + timedelta(seconds=5), runner=ScriptedTools(),
            )
        tools = ScriptedTools()
        code, _stdout, stderr = self.run_restore(tools)
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn(f'empty {CONTENTS_MEMBER}', stderr)
        self.assertEqual(tools.calls_to('psql') + tools.calls_to('pg_restore'), [])

        # Missing objects.index (with empty objects/) is also refused directly.
        artifact_dir = self.root / 'missing-index'
        (artifact_dir / OBJECTS_DIRECTORY).mkdir(parents=True)
        (artifact_dir / DATABASE_MEMBER).write_bytes(DUMP)
        (artifact_dir / MANIFEST_NAME).write_text('{}', encoding='utf-8')
        with self.assertRaisesRegex(RestoreError, f'empty {CONTENTS_MEMBER}'):
            require_database_only(artifact_dir)
        # And a non-empty objects.index with empty objects/ is refused directly too.
        (artifact_dir / CONTENTS_MEMBER).write_bytes(f"{'a' * 64}  ab/cdef\n".encode('ascii'))
        with self.assertRaisesRegex(RestoreError, f'empty {CONTENTS_MEMBER}'):
            require_database_only(artifact_dir)

    def test_a_wrong_passphrase_is_refused(self):
        self.passphrase.write_text('another passphrase of enough length\n', encoding='utf-8')
        tools = ScriptedTools()
        code, _stdout, stderr = self.run_restore(tools)
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('authentication', stderr)
        self.assertEqual(tools.calls_to('psql'), [])

    def test_a_database_that_is_not_a_scratch_name_or_is_a_live_name_is_refused(self):
        for index, name in enumerate(('odoo19', 'postgres', 'bad name', 'drop;table')):
            with self.subTest(name=name):
                tools = ScriptedTools()
                code, _stdout, _stderr = self.run_restore(tools, scratch=f'scratch-{index}', target=name)
                self.assertEqual(code, EXIT_REFUSED)
                self.assertEqual(tools.calls, [])

    def test_an_existing_scratch_root_is_refused(self):
        (self.root / 'scratch').mkdir()
        tools = ScriptedTools()
        code, _stdout, stderr = self.run_restore(tools)
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('--scratch-root', stderr)
        self.assertEqual(tools.calls, [])

    def test_a_restored_copy_older_than_the_control_plane_build_is_not_verified(self):
        code, stdout, _stderr = self.run_restore(ScriptedTools(), '--expect-migration', '88')
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        self.assertFalse(json.loads(stdout)['checks']['migration_at_least_expected'])

    def test_wrong_service_health_function_acl_is_not_verified(self):
        for index, (migration, acl) in enumerate((
            (87, {'public_execute': True, 'app_execute': True}),
            (87, {'public_execute': False, 'app_execute': False}),
            (87, None),
            (86, {'public_execute': True, 'app_execute': False}),
        )):
            with self.subTest(migration=migration, acl=acl):
                observed = {**OBSERVED, 'migration': migration, 'service_health_states_acl': acl}
                scratch = f'acl-{index}'
                code, stdout, stderr = self.run_restore(ScriptedTools(observed=observed), scratch=scratch)
                self.assertEqual((code, stderr), (EXIT_NOT_VERIFIED, ''))
                record = json.loads((self.root / scratch / 'control-plane-restore.json').read_text(encoding='utf-8'))
                self.assertEqual(json.loads(stdout), record)
                self.assertIs(record['restore_verified'], False)
                self.assertIs(record['checks']['service_health_states_acl'], False)

    def test_noncanonical_grants_fail_verification_and_report_the_drift(self):
        for migration, field, object_name, grantee, privilege in (
            (87, 'unexpected', 'customers', 'liwan_control_health', 'SELECT'),
            (87, 'unexpected', 'customers', 'liwan_control_app', 'TRUNCATE'),
            (87, 'missing', 'service_health_states(timestamp with time zone)', 'liwan_control_health', 'EXECUTE'),
            (87, 'unexpected', 'global functions', 'PUBLIC', 'EXECUTE'),
            (87, 'missing', 'public tables', 'liwan_control_app', 'UPDATE'),
            (87, 'missing', 'public sequences', 'liwan_control_app', 'USAGE'),
            (87, 'missing', 'public functions', 'liwan_control_app', 'EXECUTE'),
            (87, 'missing', 'service_heartbeats', 'liwan_control_owner', 'SELECT'),
            (86, 'missing', 'service_heartbeats', 'liwan_control_owner', 'SELECT'),
            (86, 'unexpected', 'customers', 'liwan_control_health', 'SELECT'),
            (76, 'unexpected', 'customers', 'liwan_control_app', 'SELECT'),
        ):
            with self.subTest(migration=migration, field=field, grantee=grantee, privilege=privilege):
                drift = {'object_name': object_name, 'grantee': grantee, 'privilege': privilege, 'grantable': False}
                parity = {**OBSERVED['privilege_parity'], field: [drift]}
                health_acl = {'public_execute': False, 'app_execute': migration >= 87} if migration >= 77 else None
                observed = {**OBSERVED, 'privilege_parity': parity,
                            'migration': migration, 'service_health_states_acl': health_acl}
                scratch = f'acl-{migration}-{grantee}-{privilege.lower()}'
                tools = ScriptedTools(observed=observed)
                code, stdout, stderr = self.run_restore(tools, scratch=scratch)
                self.assertEqual((code, stderr), (EXIT_NOT_VERIFIED, ''))
                record = json.loads((self.root / scratch / 'control-plane-restore.json').read_text(encoding='utf-8'))
                self.assertEqual(json.loads(stdout), record)
                self.assertIs(record['restore_verified'], False)
                self.assertIs(record['control_role_connect_granted'], False)
                self.assertEqual(record['control_role_connect_grantees'], [])
                self.assertFalse(tools.control_role_connect_granted)
                self.assertIs(record['checks']['canonical_grants'], False)
                self.assertEqual(record['observed']['privilege_parity'][field], [drift])
                self.assertIn('left in place', record['acl_failure_action'])
                self.assertIn('canonical grants', record['acl_failure_action'])

    def test_pre_runtime_grant_backup_opens_only_for_the_owner(self):
        observed = {**OBSERVED, 'migration': 86,
                    'service_health_states_acl': {'public_execute': False, 'app_execute': False}}
        tools = ScriptedTools(observed=observed)
        code, stdout, stderr = self.run_restore(tools)
        self.assertEqual((code, stderr), (EXIT_OK, ''))
        record = json.loads(stdout)
        self.assertIs(record['checks']['service_health_states_acl'], True)
        self.assertIs(record['checks']['canonical_grants'], True)
        self.assertEqual(record['control_role_connect_grantees'], ['liwan_control_owner'])
        self.assertEqual(tools.calls_to('psql')[-1][-1],
                         'GRANT CONNECT ON DATABASE "liwan_control_scratch_x" TO "liwan_control_owner"')

    def test_a_difference_from_the_live_source_is_not_verified(self):
        drifted = {**OBSERVED, 'tables': {'customers': 4, 'invoices': 5}}
        code, stdout, _stderr = self.run_restore(
            ScriptedTools(source=drifted), '--compare-with', 'liwan_control_scratch_source')
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        self.assertFalse(json.loads(stdout)['checks']['tables_equal_to_source'])

    def test_a_failed_read_names_the_database_and_is_a_refusal(self):
        class Broken(ScriptedTools):
            def __call__(self, argv, **kwargs):
                if VERIFY_ISOLATED_SQL in [str(argument) for argument in argv]:
                    return Completed(1, stderr='ERROR:  relation "invoices" does not exist\n')
                return super().__call__(argv, **kwargs)

        code, _stdout, stderr = self.run_restore(Broken())
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('invoices', stderr)
        self.assertTrue(stderr.startswith('restore_control_plane:'))


class TestChecks(unittest.TestCase):
    def test_status_refuses_any_explicit_failed_check_in_a_verified_record(self):
        now = datetime.now(timezone.utc)
        record = {
            'restore_verified': True,
            'artifact_captured_at': (now - timedelta(seconds=10)).isoformat(),
            'started_at': (now - timedelta(seconds=5)).isoformat(),
            'finished_at': now.isoformat(),
            'elapsed_seconds': 5,
        }
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'restore.json'
            for checks, expected in (
                ({'service_health_states_acl': False}, False),
                ({'canonical_grants': False}, False),
                ({'migration_at_least_expected': False}, False),
                ({'backup_integrity_mismatches': [], 'objects_expected': 0}, True),
            ):
                with self.subTest(checks=checks):
                    path.write_text(json.dumps({**record, 'checks': checks}), encoding='utf-8')
                    self.assertIs(status(record=path, now=now)['restore_verified'], expected)

    def test_noncanonical_object_ownership_and_role_attributes_fail_verification(self):
        wrong_owner = {**OBSERVED, 'privilege_parity': {**OBSERVED['privilege_parity'], 'owners_ok': False}}
        self.assertIs(checks_for(wrong_owner, None, None)['canonical_ownership'], False)
        self.assertIs(checks_for({**OBSERVED, 'control_roles_valid': False}, None, None)['control_roles_valid'], False)

    def test_a_sequence_at_or_behind_the_highest_invoice_would_reuse_a_number(self):
        for last_value, is_called, ok in ((39, True, False), (40, True, True), (40, False, False), (41, False, True)):
            observed = {**OBSERVED, 'invoice_sequence': {'last_value': last_value, 'is_called': is_called}}
            with self.subTest(last_value=last_value, is_called=is_called):
                self.assertEqual(checks_for(observed, None, None)['sequence_ahead_of_invoices'], ok)

    def test_no_invoices_and_a_fresh_sequence_pass(self):
        observed = {**OBSERVED, 'highest_invoice_serial': None, 'invoice_sequence': {'last_value': 1, 'is_called': False}}
        self.assertTrue(all(checks_for(observed, None, None).values()))

    def test_a_database_without_migrations_is_not_the_control_plane(self):
        self.assertFalse(checks_for({**OBSERVED, 'migration': None}, None, None)['migrations_present'])


@unittest.skipUnless(os.environ.get('LIWAN_CONTROL_RESTORE_CATALOG_DB'), 'requires a migrated scratch PostgreSQL database')
class TestPostgresCatalog(unittest.TestCase):
    def test_migrated_catalog_verifies_with_schema_scoped_default_acls(self):
        database = os.environ['LIWAN_CONTROL_RESTORE_CATALOG_DB']
        self.assertRegex(database, r'\Aliwan_control_scratch_[a-z0-9_]+\Z')
        port = os.environ['PGPORT']
        self.assertTrue(port.isascii() and port.isdecimal())  # libpq also accepts a list of ports
        # Run the production ACL query, not the scripted cursor. Schema 87 supplies
        # real per-schema pg_default_acl rows even when their native baseline is empty.
        result = subprocess.run(
            ['psql', '-X', '-w', '-At', '-v', 'ON_ERROR_STOP=1', '-h', '127.0.0.1', '-p', port,
             '-U', os.environ['PGUSER'], '-d', database, '-c', VERIFY_SQL],
            env={**os.environ, 'PGOPTIONS': '-c default_transaction_read_only=on'},
            capture_output=True, text=True, check=False, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        checks = checks_for(json.loads(result.stdout), None, 87)
        self.assertTrue(all(checks.values()), checks)


@unittest.skipUnless(shutil.which('bash'), 'the scheduled script is a bash script')
class TestBackupScript(unittest.TestCase):
    """backup-control-plane.sh with a stand-in ``python3``: a held capture (exit 75) is skipped, an owed daily is retried."""

    SCRIPT = Path(__file__).resolve().parent / 'backup-control-plane.sh'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'bin').mkdir()
        (self.root / 'bin' / 'python3').write_text(
            '#!/bin/sh\n'
            'echo "$*" >> "$CALL_LOG"\n'
            'case "$*" in\n'
            '  *" capture "*"--kind daily"*) exit "${DAILY_EXIT:-0}" ;;\n'
            '  *" capture "*) exit "${HOURLY_EXIT:-0}" ;;\n'
            'esac\n'
            'exit 0\n', encoding='utf-8')
        (self.root / 'bin' / 'python3').chmod(0o755)
        self.log = self.root / 'calls'
        self.marker = self.root / 'state' / 'daily-owed'

    def run_script(self, mode='hourly', *, hourly=0, daily=0, state=True):
        env = {
            'PATH': f'{self.root}/bin:/usr/bin:/bin', 'CALL_LOG': str(self.log),
            'HOURLY_EXIT': str(hourly), 'DAILY_EXIT': str(daily),
            'LIWAN_CONTROL_BACKUP_DB_NAME': 'liwan_control', 'LIWAN_CONTROL_BACKUP_PG_DUMP': '/usr/bin/pg_dump',
            'LIWAN_CONTROL_BACKUP_WORK_ROOT': f'{self.root}/work', 'LIWAN_BACKUP_KEYRING_DIR': f'{self.root}/keys',
            'LIWAN_BACKUP_KEY_ID': 'k1',
        }
        if state:
            env['LIWAN_CONTROL_BACKUP_STATE_DIR'] = str(self.marker.parent)
        self.log.write_text('', encoding='utf-8')
        done = subprocess.run(['bash', str(self.SCRIPT), mode], env=env, capture_output=True, text=True, check=False)
        return done, self.log.read_text(encoding='utf-8').splitlines()

    @staticmethod
    def kinds(calls):
        return [call.split('--kind ')[1].split()[0] for call in calls if ' capture ' in call]

    @staticmethod
    def alerts(calls):
        return [call for call in calls if 'alerts.py' in call]

    def test_a_capture_held_by_a_release_is_skipped_without_an_alert(self):
        done, calls = self.run_script(hourly=75)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('hourly capture skipped, held by a release', done.stderr)
        self.assertFalse(self.alerts(calls))
        self.assertTrue([call for call in calls if ' prune ' in call])  # the retention prune still runs
        self.assertFalse(self.marker.exists())  # only a daily is owed

    def test_any_other_capture_failure_still_alerts_and_fails(self):
        done, calls = self.run_script(hourly=2)
        self.assertEqual(done.returncode, 1)
        self.assertTrue([call for call in calls if 'alerts.py backup_failed' in call])
        self.assertFalse([call for call in calls if ' prune ' in call])

    def test_a_held_daily_writes_the_marker_and_raises_no_alert(self):
        done, calls = self.run_script('daily', daily=75)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(self.alerts(calls))
        self.assertTrue(self.marker.exists())

    def test_the_next_hourly_run_takes_the_owed_daily_too_and_clears_the_marker(self):
        self.run_script('daily', daily=75)
        done, calls = self.run_script('hourly')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.kinds(calls), ['hourly', 'daily'])
        self.assertFalse(self.marker.exists())
        _done, later = self.run_script('hourly')
        self.assertEqual(self.kinds(later), ['hourly'])  # nothing is owed any more

    def test_an_owed_daily_that_is_held_again_stays_owed_without_an_alert(self):
        self.run_script('daily', daily=75)
        done, calls = self.run_script('hourly', daily=75)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(self.alerts(calls))
        self.assertTrue(self.marker.exists())

    def test_an_owed_daily_that_fails_keeps_the_marker_and_alerts(self):
        self.run_script('daily', daily=75)
        done, calls = self.run_script('hourly', daily=2)
        self.assertEqual(done.returncode, 1)
        self.assertTrue([call for call in calls if 'alerts.py backup_failed' in call and 'daily capture failed' in call])
        self.assertTrue(self.marker.exists())

    def test_a_daily_that_succeeds_clears_a_marker_left_earlier(self):
        self.run_script('daily', daily=75)
        done, _calls = self.run_script('daily')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(self.marker.exists())

    def test_a_marker_that_cannot_be_written_is_an_alert_not_silence(self):
        (self.root / 'state').write_text('x', encoding='utf-8')  # the state directory is a file: nothing can be made in it
        done, calls = self.run_script('daily', daily=75)
        self.assertEqual(done.returncode, 1)
        self.assertTrue([call for call in calls if 'alerts.py backup_failed' in call and 'marker could not be written' in call])

    def test_without_a_state_variable_the_marker_sits_beside_the_work_root(self):
        done, _calls = self.run_script('daily', daily=75, state=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.root / 'work.state' / 'daily-owed').exists())
        self.assertFalse((self.root / 'work').exists())  # not under the work root, which is emptied after each run

    def test_check_mode_is_not_affected_by_an_owed_daily(self):
        self.run_script('daily', daily=75)
        done, calls = self.run_script('check')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.kinds(calls), [])
        self.assertTrue([call for call in calls if ' age ' in call])
        self.assertTrue(self.marker.exists())


if __name__ == '__main__':
    unittest.main()
