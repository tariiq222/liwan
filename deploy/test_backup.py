# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What the backup package promises, proven offline against a filesystem store.

Every rule here is checked by a test that fails when the rule is removed: the passphrase
travels as a file path, an output is never overwritten, a capture uploads three objects
with the manifest last, the dump runs through the one pg_dump argv, a second capture of
the same stamp is refused, pruning never empties a tenant, and ``status`` follows a fresh
passing drill record instead of a constant.

The real ``openssl`` binary does the encryption, so a wrong flag is a failing test rather
than a surprise during an incident. Nothing here opens a socket, starts a database, or
sleeps.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tracemalloc
import unittest
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from deploy.backup import artifact, bucket, disk_space, watch, lock as lock_module, recover, snapshot, store as store_module
from deploy.backup.capture import (
    CONTROL_PLANE_SOURCE,
    DELETE_BEYOND_WINDOW,
    KEEP_NEWEST,
    KEEP_UNRECOGNISED,
    RPO_SECONDS,
    RTO_SECONDS,
    PurgeReport,
    RetentionPolicy,
    capture,
    newest_age,
    prune,
    purge_tenant,
    recovery_objectives,
    status,
)
from deploy.backup.cli import (
    EXIT_HELD,
    EXIT_NOT_VERIFIED,
    EXIT_OBJECT_STORAGE,
    EXIT_OK,
    EXIT_REFUSED,
    REGISTRY_ENVIRONMENT_VARIABLE,
    main,
)
from deploy.backup.dump import (
    build_pg_dump_argv,
    build_pg_restore_table_argv,
    copy_rows,
    pg_restore_beside,
    validate_db_name,
)
from deploy.backup.errors import (
    BackupBusyError, BackupError, BackupFormatError, BackupHeldError, PurgeIncompleteError, StorageInsufficientError,
)
from deploy.backup.keyring import (
    KEY_ID_ENVIRONMENT_VARIABLE,
    KEYRING_ENVIRONMENT_VARIABLE,
    Keyring,
    keyring_from_environment,
    read_passphrase,
)
from deploy.backup.lock import (
    BACKUP_HOLD_WAIT_SECONDS, DEFAULT_LOCK_DIR, LOCK_DIR_ENV, LOCK_DIR_NAME, ReleaseHold, database_lock, lock_directory,
)
from deploy.backup.manifest import (
    BackupManifest,
    STAMP_FORMAT,
    as_utc,
    parse_stamp,
)
from deploy.backup.snapshot import CaptureSource, validate_filestore
from deploy.backup.verify import SQL_ATTACHMENTS, SQL_INSTALLED_NAMES, SQL_POWERFUL_ROLES, SQL_STUCK, expected_modules
from deploy.s3_client import FilesystemStore, StorageError

def drill_record_verified(record: Path, now: datetime | None = None) -> bool:
    """Whether the drill record at ``record`` reads as a verified restore right now."""
    return status(record=record, now=now)['restore_verified']


PASSPHRASE = 'correct horse battery staple for liwan'
TENANT = 'acme'
DUMP_BYTES = b'PGDMP a candidate dump'
ATTACHMENT_BYTES = b'attachment payload'
STAMP = '2026-11-08T00:00:00+00:00'
DATABASE_BYTES = 8192


@dataclass
class Completed:
    """The bit of ``subprocess.CompletedProcess`` the pipeline reads."""

    returncode: int = 0
    stdout: str = ''


class Runner:
    """A process runner that runs ``openssl`` for real and fakes everything else.

    Faking is what keeps the tests offline: the pipeline's own commands (the capture
    and the restore) are Python scripts that need a database, while the encryption is
    one binary that must not be faked, because the point of the test is that the
    exact argv produces a file openssl itself can decrypt. A test that needs openssl
    itself to fail asks for the handler with ``real_openssl=False``.
    """

    def __init__(self, handler=None, *, real_openssl: bool = True) -> None:
        self.calls: list[list[str]] = []
        self._handler = handler or _no_command
        self._real_openssl = real_openssl

    def __call__(self, argv, **kwargs):
        arguments = [str(argument) for argument in argv]
        self.calls.append(arguments)
        options = {name: value for name, value in kwargs.items() if name != 'check'}
        if self._real_openssl and Path(argv[0]).name == artifact.OPENSSL_BINARY:
            return subprocess.run(argv, check=False, **options)
        return self._handler(arguments, **options)

    def calls_to(self, name: str) -> list[list[str]]:
        return [call for call in self.calls if Path(call[0]).name == name]

    def every_argument(self) -> str:
        return '\n'.join(argument for call in self.calls for argument in call)


def _no_command(argv, **_kwargs) -> Completed:
    message = f'no command was expected in this test: {argv}'
    raise AssertionError(message)


SETTLED_MODULES = (('base', 'installed'), ('liwan_core', 'installed'), ('web_tour', 'uninstalled'))


def copy_script(table: str, columns: tuple[str, ...], rows) -> str:
    """The script ``pg_restore --data-only --table`` prints: preamble, one COPY block, trailer."""
    lines = ['--', '-- PostgreSQL database dump', '--', '', "SET statement_timeout = 0;", '',
             f'COPY public.{table} ({", ".join(columns)}) FROM stdin;']
    lines += ['\t'.join('\\N' if value is None else str(value) for value in row) for row in rows]
    return '\n'.join([*lines, '\\.', '', '--', '-- PostgreSQL database dump complete', '--', ''])


def attachment_rows(filestore: Path | None) -> list[tuple[object, ...]]:
    """The rows a dump of this filestore's database holds: one per file, and one stored in the database."""
    rows: list[tuple[object, ...]] = [(1, 'in the database', None, 3, hashlib.sha1(b'abc').hexdigest())]
    if filestore is not None and filestore.is_dir():
        for path in sorted(path for path in filestore.rglob('*') if path.is_file() and not path.is_symlink()):
            payload = path.read_bytes()
            rows.append((len(rows) + 1, path.name, path.relative_to(filestore).as_posix(),
                         len(payload), hashlib.sha1(payload).hexdigest()))
    return rows


def fake_pg_dump(writes: bool = True, *, filestore: Path | None = None, modules=SETTLED_MODULES,
                 attachments=None, database_bytes=DATABASE_BYTES):
    """A stand-in for ``pg_dump`` and its ``pg_restore``.

    ``pg_dump`` writes the file named by ``-f``, like the real one. ``pg_restore`` prints the
    table the capture asks for: the modules given, and one attachment row per file the
    filestore holds at that moment (or the rows ``attachments()`` returns), so the dump
    references exactly what the test put there.
    """

    def handler(argv, **_kwargs) -> Completed:
        if Path(argv[0]).name == 'psql':
            return Completed(stdout=f'{database_bytes}\n')
        target = Path(argv[argv.index('-f') + 1])
        if Path(argv[0]).name == 'pg_restore':
            table = next(argument for argument in argv if argument.startswith('--table=')).split('=', 1)[1]
            if table == 'ir_module_module':
                script = copy_script(table, ('id', 'name', 'state'),
                                     [(index, name, state) for index, (name, state) in enumerate(modules, 1)])
            elif table == 'fs_storage':
                script = '-- PostgreSQL database dump complete\n'
            else:
                rows = attachments() if attachments is not None else attachment_rows(filestore)
                script = copy_script(table, ('id', 'name', 'store_fname', 'file_size', 'checksum'), rows)
            target.write_text(script, encoding='utf-8')
            return Completed()
        if not writes:
            return Completed(returncode=1)
        target.write_bytes(DUMP_BYTES)
        return Completed()

    return handler


class PipelineCase(unittest.TestCase):
    """A temporary tree with a keyring (current key ``k1``), a store and a work root."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix='liwan-pipeline-')).resolve()
        self.locks = self.root / 'locks'  # the default lock directory is root's; a test names its own
        patcher = mock.patch.dict(os.environ, {LOCK_DIR_ENV: str(self.locks)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.keyring_dir = self.root / 'keyring'
        self.keyring_dir.mkdir(mode=0o700)
        self.keyring_dir.chmod(0o700)
        self.passphrase_file = self.write_passphrase()
        self.keyring = Keyring(self.keyring_dir, 'k1')
        self.store = FilesystemStore(self.root / 'bucket')
        self.work_root = self.root / 'work'
        self.runner = Runner(self.postgres())

    def postgres(self, writes: bool = True, **options):
        """The fake clients of the tenant database whose files are ``self.filestore()``."""
        options.setdefault('filestore', self.root / 'data' / 'filestore' / 'liwan_scratch')
        return fake_pg_dump(writes, **options)

    def tearDown(self) -> None:
        for path in sorted(self.root.rglob('*'), reverse=True):
            if path.is_symlink() or not path.is_dir():
                path.unlink()
            else:
                path.rmdir()
        self.root.rmdir()

    def write_passphrase(self, content: str = PASSPHRASE, mode: int = 0o600, key_id: str = 'k1') -> Path:
        """One key file of the ring, named by its id."""
        path = self.keyring_dir / key_id
        path.unlink(missing_ok=True)
        path.write_text(content + '\n', encoding='utf-8')
        path.chmod(mode)
        return path

    def key_environment(self, key_id: str = 'k1') -> dict[str, str]:
        """The two variables a command line reads the ring from."""
        return {KEYRING_ENVIRONMENT_VARIABLE: str(self.keyring_dir), KEY_ID_ENVIRONMENT_VARIABLE: key_id}

    def filestore(self, name: str = 'liwan_scratch') -> Path:
        """The tenant's own directory, read as a bucket by the local source."""
        path = self.root / 'data' / 'filestore' / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    def pg_dump(self) -> Path:
        """The configured ``pg_dump``, with the clients a capture expects beside it."""
        for name in ('pg_dump', 'pg_restore', 'psql'):
            (self.root / name).write_text('', encoding='utf-8')
        return self.root / 'pg_dump'

    def source(self) -> CaptureSource:
        pg_dump = self.pg_dump()
        return CaptureSource(
            db_name='liwan_scratch', bucket=bucket.DirectoryBucket(self.filestore()), pg_dump=pg_dump,
        )

    def control_plane_source(self, db_name: str = 'liwan_control') -> CaptureSource:
        pg_dump = self.pg_dump()
        return CaptureSource(db_name=db_name, bucket=None, pg_dump=pg_dump)

    def capture_control_plane(self, *, kind: str = 'hourly', captured_at: str = STAMP,
                              runner=None, source: CaptureSource | None = None) -> BackupManifest:
        return capture(
            store=self.store,
            tenant=CONTROL_PLANE_SOURCE,
            source=source or self.control_plane_source(),
            kind=kind,
            work_root=self.work_root,
            keyring=self.keyring,
            now=datetime.fromisoformat(captured_at),
            runner=runner or Runner(self.postgres()),
        )

    def capture(self, *, kind: str = 'hourly', captured_at: str = STAMP,
                runner=None) -> BackupManifest:
        return capture(
            store=self.store,
            tenant=TENANT,
            source=self.source(),
            kind=kind,
            work_root=self.work_root,
            keyring=self.keyring,
            now=datetime.fromisoformat(captured_at),
            runner=runner or self.runner,
        )

    def put_artifact(self, kind: str, captured_at: datetime) -> str:
        """A placeholder artifact under the real key layout, enough for a prune."""
        prefix = artifact.artifact_prefix(TENANT, kind, captured_at)
        for name in (artifact.ARTIFACT_CIPHERTEXT_NAME, artifact.CHECKSUMS_NAME, artifact.MANIFEST_NAME):
            self.store.put(prefix + name, b'placeholder')
        return prefix

    def write_record(self, payload, *, name: str = 'restore-drill.json') -> Path:
        path = self.root / name
        text = payload if isinstance(payload, str) else json.dumps(payload)
        path.write_text(text, encoding='utf-8')
        return path


class TestEncryption(PipelineCase):
    def test_round_trip_with_the_real_openssl_binary(self):
        plaintext = self.root / 'plain.bin'
        plaintext.write_bytes(b'\x00binary payload\xff' * 200)
        ciphertext = self.root / 'cipher.bin'
        decrypted = self.root / 'decrypted.bin'

        ciphertext_sha256 = artifact.encrypt_file(
            plaintext, ciphertext, key_file=self.passphrase_file, runner=self.runner,
        )
        plaintext_sha256 = artifact.decrypt_file(
            ciphertext, decrypted, key_file=self.passphrase_file, runner=self.runner,
        )

        self.assertEqual(ciphertext_sha256, artifact.sha256_file(ciphertext))
        self.assertEqual(plaintext_sha256, artifact.sha256_file(plaintext))
        self.assertEqual(decrypted.read_bytes(), plaintext.read_bytes())
        self.assertNotEqual(ciphertext.read_bytes(), plaintext.read_bytes())

    def test_the_passphrase_never_appears_in_any_argv(self):
        plaintext = self.root / 'plain.bin'
        plaintext.write_text('payload', encoding='utf-8')
        artifact.encrypt_file(
            plaintext, self.root / 'cipher.bin',
            key_file=self.passphrase_file, runner=self.runner,
        )
        encrypted = self.runner.calls_to(artifact.OPENSSL_BINARY)
        self.assertEqual(len(encrypted), 1)
        self.assertNotIn(PASSPHRASE, self.runner.every_argument())
        self.assertIn('file:' + str(self.passphrase_file), encrypted[0])
        self.assertEqual(encrypted[0][encrypted[0].index('-pass') + 1],
                         'file:' + str(self.passphrase_file))
        self.assertNotIn('shell=True', self.runner.every_argument())

    def test_an_existing_ciphertext_is_never_overwritten(self):
        plaintext = self.root / 'plain.bin'
        plaintext.write_bytes(b'payload')
        ciphertext = self.root / 'cipher.bin'
        ciphertext.write_bytes(b'already here')
        with self.assertRaises(BackupError):
            artifact.encrypt_file(plaintext, ciphertext, key_file=self.passphrase_file,
                            runner=self.runner)
        self.assertEqual(ciphertext.read_bytes(), b'already here')
        self.assertEqual(self.runner.calls_to(artifact.OPENSSL_BINARY), [])

    def test_an_existing_plaintext_is_never_overwritten_on_decrypt(self):
        source = self.root / 'source.bin'
        source.write_bytes(b'ciphertext stand-in')
        target = self.root / 'target.bin'
        target.write_bytes(b'already here')
        with self.assertRaises(BackupError):
            artifact.decrypt_file(source, target, key_file=self.passphrase_file,
                            runner=self.runner)
        self.assertEqual(target.read_bytes(), b'already here')

    def test_an_empty_or_short_passphrase_is_refused(self):
        plaintext = self.root / 'plain.bin'
        plaintext.write_bytes(b'payload')
        for content in ('', 'short', 'still-too-short'):
            with self.subTest(content=content):
                path = self.write_passphrase(content)
                with self.assertRaises(BackupError):
                    artifact.encrypt_file(plaintext, self.root / f'cipher-{len(content)}.bin',
                                    key_file=path, runner=self.runner)

    def test_a_passphrase_must_be_one_line_openssl_will_use(self):
        for content in ('\n' + PASSPHRASE, PASSPHRASE + '\nignored',
                        PASSPHRASE + '\x00ignored', 'x' * 1024):
            with self.subTest(content=repr(content[:20])), self.assertRaises(BackupError):
                read_passphrase(self.write_passphrase(content))

    def test_a_passphrase_file_others_can_read_is_refused(self):
        path = self.write_passphrase(mode=0o644)
        with self.assertRaises(BackupError):
            read_passphrase(path)
        with self.assertRaisesRegex(BackupError, "'k1'"):
            self.keyring.key_file('k1')

    def test_a_key_the_ring_lacks_is_refused_by_its_id(self):
        with self.assertRaisesRegex(BackupError, "'k9' is not in the keyring"):
            self.keyring.key_file('k9')

    def test_a_key_id_outside_the_grammar_is_refused(self):
        for bad in ('', 'K1', '../k1', 'k1/..', 'a' * 33, 'k 1', 'k.1'):
            with self.subTest(key_id=bad), self.assertRaises(BackupError):
                self.keyring.key_file(bad)
            with self.subTest(current=bad), self.assertRaises(BackupError):
                Keyring(self.keyring_dir, bad)

    def test_a_ring_that_is_not_an_owner_only_directory_is_refused(self):
        self.keyring_dir.chmod(0o750)
        with self.assertRaisesRegex(BackupError, '0700'):
            Keyring(self.keyring_dir, 'k1')
        self.keyring_dir.chmod(0o700)
        with self.assertRaises(BackupError):
            Keyring(Path('keyring'), 'k1')
        with self.assertRaises(BackupError):
            Keyring(self.root / 'absent', 'k1')
        with self.assertRaises(BackupError):
            Keyring(self.keyring_dir, 'k9')

    def test_the_ring_comes_from_two_variables_and_both_are_required(self):
        self.assertEqual(keyring_from_environment(self.key_environment()), self.keyring)
        for missing in (KEYRING_ENVIRONMENT_VARIABLE, KEY_ID_ENVIRONMENT_VARIABLE):
            environ = {name: value for name, value in self.key_environment().items() if name != missing}
            with self.subTest(missing=missing), self.assertRaisesRegex(BackupError, missing):
                keyring_from_environment(environ)

    def test_a_failed_openssl_run_raises_and_returns_no_digest(self):
        plaintext = self.root / 'plain.bin'
        plaintext.write_bytes(b'payload')
        failing = Runner(lambda argv, **_kwargs: Completed(returncode=1), real_openssl=False)
        with self.assertRaises(BackupError):
            artifact.encrypt_file(plaintext, self.root / 'cipher.bin',
                            key_file=self.passphrase_file, runner=failing)

    def test_the_openssl_argv_is_a_list_the_passphrase_never_enters(self):
        plaintext = self.root / 'plain.bin'
        ciphertext = self.root / 'cipher.bin'
        encrypt = artifact.openssl_argv(plaintext, ciphertext, self.passphrase_file, decrypt=False)
        decrypt = artifact.openssl_argv(ciphertext, plaintext, self.passphrase_file, decrypt=True)
        self.assertIsInstance(encrypt, list)
        self.assertEqual(encrypt[:3], ['openssl', 'enc', '-aes-256-cbc'])
        self.assertEqual(decrypt[:3], ['openssl', 'enc', '-d'])
        for argv in (encrypt, decrypt):
            self.assertIn('-pbkdf2', argv)
            self.assertIn('-salt', argv)
            self.assertNotIn(PASSPHRASE, argv)
            self.assertFalse(any(argument.startswith('-pass') and argument != '-pass'
                                 for argument in argv))


class TestArchive(PipelineCase):
    def staged_tree(self) -> Path:
        staged = self.root / 'staged'
        (staged / 'objects' / 'ab').mkdir(parents=True, exist_ok=True)
        (staged / 'database.dump').write_bytes(DUMP_BYTES)
        (staged / 'objects' / 'ab' / 'cdef').write_bytes(ATTACHMENT_BYTES)
        (staged / 'objects.index').write_bytes(
            hashlib.sha256(ATTACHMENT_BYTES).hexdigest().encode('ascii') + b'  ab/cdef\n',
        )
        return staged

    def test_the_same_input_produces_the_same_bytes(self):
        staged = self.staged_tree()
        first = self.root / 'first.tar'
        second = self.root / 'second.tar'
        self.assertEqual(artifact.archive_snapshot(staged, first), artifact.archive_snapshot(staged, second))
        self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_a_changed_metadata_does_not_change_the_digest(self):
        # The digest must be a fact about the data, not about the filesystem the tree
        # happens to sit on: another host, another umask, another mtime would
        # otherwise produce a different archive for the very same bytes.
        staged = self.staged_tree()
        before = artifact.archive_snapshot(staged, self.root / 'before.tar')
        for path in staged.rglob('*'):
            os.utime(path, (1_000_000, 1_000_000))
            path.chmod(0o700 if path.is_dir() else 0o600)
        after = artifact.archive_snapshot(staged, self.root / 'after.tar')
        self.assertEqual(before, after)
        self.assertEqual((self.root / 'before.tar').read_bytes(),
                         (self.root / 'after.tar').read_bytes())

    def test_a_changed_attachment_changes_the_digest(self):
        staged = self.staged_tree()
        before = artifact.archive_snapshot(staged, self.root / 'before.tar')
        (staged / 'objects' / 'ab' / 'cdef').write_bytes(b'a different payload')
        after = artifact.archive_snapshot(staged, self.root / 'after.tar')
        self.assertNotEqual(before, after)

    def test_an_existing_target_is_refused(self):
        staged = self.staged_tree()
        target = self.root / 'taken.tar'
        target.write_bytes(b'existing')
        with self.assertRaises(BackupError):
            artifact.archive_snapshot(staged, target)
        self.assertEqual(target.read_bytes(), b'existing')

    def test_the_archive_holds_the_dump_the_index_and_the_objects(self):
        staged = self.staged_tree()
        archive = self.root / 'artifact.tar'
        artifact.archive_snapshot(staged, archive)
        with tarfile.open(archive) as bundle:
            names = bundle.getnames()
            payloads = {member.name: bundle.extractfile(member).read()
                        for member in bundle.getmembers() if member.isfile()}
        self.assertEqual(sorted(names), ['database.dump', 'objects', 'objects.index',
                                        'objects/ab', 'objects/ab/cdef'])
        self.assertEqual(payloads['database.dump'], DUMP_BYTES)
        self.assertEqual(payloads['objects/ab/cdef'], ATTACHMENT_BYTES)
        # The index travels before any object, so a streaming reader knows what to find.
        self.assertLess(names.index('objects.index'), names.index('objects/ab/cdef'))

    def test_a_tree_one_half_short_is_refused(self):
        staged = self.staged_tree()
        (staged / 'objects.index').unlink()
        with self.assertRaisesRegex(BackupError, 'objects.index'):
            artifact.archive_snapshot(staged, self.root / 'artifact.tar')
        staged = self.staged_tree()
        (staged / 'database.dump').unlink()
        with self.assertRaisesRegex(BackupError, 'database.dump'):
            artifact.archive_snapshot(staged, self.root / 'artifact.tar')

    def test_a_member_outside_the_one_format_is_refused(self):
        staged = self.staged_tree()
        (staged / 'filestore').mkdir()
        (staged / 'filestore' / 'ab').write_bytes(ATTACHMENT_BYTES)
        with self.assertRaisesRegex(BackupError, 'not part of one backup'):
            artifact.archive_snapshot(staged, self.root / 'artifact.tar')

    def test_the_archive_is_pax_so_a_member_of_eight_gib_or_more_fits(self):
        staged = self.staged_tree()
        with mock.patch.object(tarfile, 'open', wraps=tarfile.open) as opened:
            artifact.archive_snapshot(staged, self.root / 'artifact.tar')
        self.assertEqual(opened.call_args.kwargs['format'], tarfile.PAX_FORMAT)
        # A real 8 GiB file is impractical here; the header is where the limit lives.
        huge = tarfile.TarInfo(name='database.dump')
        huge.size = 8 * 1024 ** 3
        with self.assertRaises(ValueError):
            huge.tobuf(tarfile.USTAR_FORMAT, 'utf-8', 'surrogateescape')
        header = huge.tobuf(tarfile.PAX_FORMAT, 'utf-8', 'surrogateescape')
        self.assertIn(b'size=8589934592', header)

    def test_a_path_longer_than_ustar_allows_round_trips(self):
        staged = self.staged_tree()
        deep = staged / 'objects' / '/'.join(['d' * 90] * 3)
        deep.mkdir(parents=True)
        (deep / 'blob').write_bytes(ATTACHMENT_BYTES)
        archive = self.root / 'artifact.tar'
        first = artifact.archive_snapshot(staged, archive)
        with tarfile.open(archive) as bundle:
            name = 'objects/' + '/'.join(['d' * 90] * 3) + '/blob'
            self.assertEqual(bundle.extractfile(name).read(), ATTACHMENT_BYTES)
        self.assertEqual(first, artifact.archive_snapshot(staged, self.root / 'again.tar'))

    def test_a_symlink_is_refused(self):
        staged = self.staged_tree()
        (staged / 'escaping').symlink_to('/etc/hosts')
        with self.assertRaises(BackupError):
            artifact.archive_snapshot(staged, self.root / 'artifact.tar')


class TestManifest(PipelineCase):
    def manifest(self, **overrides) -> BackupManifest:
        fields = {
            'tenant': TENANT,
            'kind': 'hourly',
            'captured_at': datetime(2026, 11, 8, tzinfo=timezone.utc),
            'plaintext_sha256': 'a' * 64,
            'ciphertext_sha256': 'b' * 64,
            'plaintext_bytes': 10,
            'ciphertext_bytes': 32,
            'database_sha256': 'c' * 64,
            'contents_sha256': 'd' * 64,
            'contents_object_count': 2,
            'contents_object_bytes': 20,
            'attachment_count': 3,
            'database_bytes': DATABASE_BYTES,
            'key_id': 'k1',
        }
        fields.update(overrides)
        return BackupManifest(**fields)

    def test_json_round_trip_keeps_every_field(self):
        manifest = self.manifest()
        self.assertEqual(
            BackupManifest.from_json(manifest.to_json(self.keyring), self.keyring),
            manifest,
        )
        self.assertEqual(manifest.consistency, 'SNAPSHOT')
        self.assertEqual(manifest.cipher, 'aes-256-cbc-pbkdf2')
        self.assertEqual(manifest.payload()['format'], 'odoo-pg-bucket-v4')
        self.assertEqual(manifest.payload()['key_id'], 'k1')

    def test_a_manifest_without_one_half_or_with_a_zeroed_one_is_refused(self):
        valid = json.loads(self.manifest().to_json(self.keyring))
        for field_name in ('database_sha256', 'contents_sha256', 'contents_object_count',
                           'contents_object_bytes', 'attachment_count', 'database_bytes'):
            absent = {key: value for key, value in valid.items() if key != field_name}
            with self.subTest(field_name=field_name), self.assertRaises(BackupError):
                BackupManifest.from_json(json.dumps(absent), self.keyring)
        zeroed = dict(valid, contents_sha256='0' * 64)
        with self.assertRaisesRegex(BackupError, 'zeroed'):
            BackupManifest.from_json(json.dumps(zeroed), self.keyring)
        with self.assertRaises(BackupError):
            self.manifest(database_sha256='0' * 64)

    def test_another_format_is_refused_rather_than_upgraded(self):
        payload = json.loads(self.manifest().to_json(self.keyring))
        for other in ('odoo-pg-bucket', 'odoo-pg-bucket-v5'):
            payload['format'] = other
            with self.subTest(format=other), self.assertRaisesRegex(BackupError, 'odoo-pg-bucket-v4'):
                BackupManifest.from_json(json.dumps(payload), self.keyring)
        payload.pop('format')
        with self.assertRaises(BackupError):
            BackupManifest.from_json(json.dumps(payload), self.keyring)

    def test_a_negative_or_mismatched_contents_half_is_refused(self):
        with self.assertRaises(BackupError):
            self.manifest(contents_object_count=-1)
        with self.assertRaises(BackupError):
            self.manifest(contents_object_count=0, contents_object_bytes=4)
        with self.assertRaises(BackupError):
            self.manifest(contents_object_count=True)

    def test_a_contents_half_holding_only_zero_byte_objects_is_accepted(self):
        for count in (1, 3):
            with self.subTest(count=count):
                manifest = self.manifest(contents_object_count=count, contents_object_bytes=0)
                round_tripped = BackupManifest.from_json(
                    manifest.to_json(self.keyring), self.keyring,
                )
                self.assertEqual(round_tripped, manifest)

    def test_consistency_is_one_value_and_no_other_is_read_back(self):
        payload = json.loads(self.manifest().to_json(self.keyring))
        for other in ('CONSISTENT', 'QUIESCED', 'snapshot'):
            payload['consistency'] = other
            with self.subTest(consistency=other), self.assertRaises(BackupError):
                BackupManifest.from_json(json.dumps(payload), self.keyring)

    def test_an_unsigned_or_ambiguously_encoded_manifest_is_refused(self):
        manifest = self.manifest()
        valid = manifest.to_json(self.keyring)
        with self.assertRaisesRegex(BackupError, 'authentication tag'):
            BackupManifest.from_json(json.dumps(manifest.payload()), self.keyring)
        duplicate = valid.replace('"tenant":', '"tenant": "other", "tenant":')
        with self.assertRaisesRegex(BackupError, 'duplicate fields'):
            BackupManifest.from_json(duplicate, self.keyring)

    def test_a_manifest_signed_with_a_different_passphrase_is_refused(self):
        valid = self.manifest().to_json(self.keyring)
        self.write_passphrase('different test-only passphrase', mode=0o400)
        with self.assertRaisesRegex(BackupError, 'manifest authentication failed'):
            BackupManifest.from_json(valid, self.keyring)

    def test_the_key_id_is_inside_the_authenticated_payload(self):
        self.write_passphrase('the second key of the test ring', key_id='k2')
        valid = json.loads(self.manifest().to_json(self.keyring))
        self.assertEqual(valid['key_id'], 'k1')
        valid['key_id'] = 'k2'
        with self.assertRaisesRegex(BackupError, 'manifest authentication failed'):
            BackupManifest.from_json(json.dumps(valid), self.keyring)

    def test_a_manifest_naming_a_key_the_ring_lacks_is_refused_by_that_id(self):
        valid = self.manifest(key_id='k7')
        with self.assertRaisesRegex(BackupError, "'k7'"):
            valid.to_json(self.keyring)
        payload = dict(valid.payload(), authentication_tag='a' * 64)
        with self.assertRaisesRegex(BackupError, "'k7' is not in the keyring"):
            BackupManifest.from_json(json.dumps(payload), self.keyring)

    def test_an_unlabelled_manifest_is_refused_with_a_clear_message(self):
        payload = json.loads(self.manifest().to_json(self.keyring))
        payload.pop('key_id')
        with self.assertRaisesRegex(BackupError, 'names no valid key_id'):
            BackupManifest.from_json(json.dumps(payload), self.keyring)
        for retired in ('odoo-pg-bucket-v2', 'odoo-pg-bucket-v3'):
            payload.update(format=retired)
            with self.subTest(format=retired), self.assertRaisesRegex(
                    BackupFormatError, f'a {retired} manifest is refused.*release that wrote it'):
                BackupManifest.from_json(json.dumps(payload), self.keyring)
        for bad in ('K1', '', 3, None, 'a' * 33):
            payload.update(format='odoo-pg-bucket-v4', key_id=bad)
            with self.subTest(key_id=bad), self.assertRaises(BackupError):
                BackupManifest.from_json(json.dumps(payload), self.keyring)

    def test_a_malformed_manifest_is_refused(self):
        for text in ('', 'not json', '{}', '[]'):
            with self.subTest(text=text), self.assertRaises(BackupError):
                BackupManifest.from_json(text, self.keyring)

    def test_a_non_utc_or_naive_capture_time_is_refused(self):
        naive = datetime(2026, 11, 8)
        with self.assertRaises(BackupError):
            self.manifest(captured_at=naive)
        with self.assertRaises(BackupError):
            self.manifest(captured_at=datetime(2026, 11, 8, tzinfo=timezone(timedelta(hours=3))))

    def test_a_non_sha256_digest_or_zero_size_is_refused(self):
        with self.assertRaises(BackupError):
            self.manifest(plaintext_sha256='not-a-digest')
        with self.assertRaises(BackupError):
            self.manifest(ciphertext_bytes=0)
        with self.assertRaises(BackupError):
            self.manifest(database_sha256='not-a-digest')

    def test_a_tenant_that_could_leave_its_prefix_is_refused(self):
        for tenant in ('../acme', 'Acme', '', 'a/b'):
            with self.subTest(tenant=tenant), self.assertRaises(BackupError):
                self.manifest(tenant=tenant)


class TestCapture(PipelineCase):
    def keys(self, kind: str = 'hourly', stamp: str = STAMP) -> list[str]:
        prefix = artifact.artifact_prefix(TENANT, kind, datetime.fromisoformat(stamp))
        return self.store.list(prefix)

    def test_it_uploads_exactly_the_artifact_the_checksums_and_the_manifest(self):
        manifest = self.capture()
        self.assertEqual(self.keys(), [
            f'{TENANT}/hourly/2026-11-08T000000Z/{artifact.ARTIFACT_CIPHERTEXT_NAME}',
            f'{TENANT}/hourly/2026-11-08T000000Z/{artifact.CHECKSUMS_NAME}',
            f'{TENANT}/hourly/2026-11-08T000000Z/{artifact.MANIFEST_NAME}',
        ])
        self.assertGreater(self.store.head(self.keys()[0]), 0)
        uploaded = BackupManifest.from_json(self.store.get(self.keys()[2]), self.keyring)
        self.assertEqual(uploaded, manifest)
        self.assertEqual(uploaded.consistency, 'SNAPSHOT')

    def test_the_checksums_cover_the_artifact_and_the_manifest(self):
        manifest = self.capture()
        listing = self.store.get(self.keys()[1]).decode('utf-8').splitlines()
        manifest_bytes = self.store.get(self.keys()[2])
        self.assertEqual(listing, [
            f'{manifest.ciphertext_sha256}  {artifact.ARTIFACT_CIPHERTEXT_NAME}',
            f'{hashlib.sha256(manifest_bytes).hexdigest()}  {artifact.MANIFEST_NAME}',
        ])

    def test_the_manifest_is_uploaded_last(self):
        self.capture()
        uploaded = list(self.store.list(f'{TENANT}/'))
        self.assertTrue(uploaded[-1].endswith(artifact.MANIFEST_NAME))
        self.assertTrue(uploaded[-2].endswith(artifact.CHECKSUMS_NAME))

    def test_it_never_uploads_plaintext(self):
        self.capture()
        for key in self.store.list(f'{TENANT}/'):
            payload = self.store.get(key)
            self.assertNotIn(DUMP_BYTES, payload)
            self.assertNotIn(ATTACHMENT_BYTES, payload)

    def test_a_capture_failure_uploads_no_manifest(self):
        failing = Runner(self.postgres(writes=False))
        with self.assertRaises(BackupError):
            self.capture(runner=failing)
        self.assertEqual(self.store.list(f'{TENANT}/'), [])

    def test_a_missing_or_altered_referenced_object_uploads_nothing(self):
        attachment = self.filestore() / 'ab' / 'cdef'
        attachment.parent.mkdir(parents=True)
        attachment.write_bytes(ATTACHMENT_BYTES)
        sha1 = hashlib.sha1(ATTACHMENT_BYTES).hexdigest()
        for label, row in (
            ('missing', (1, 'row', 'cd/lost', 4, hashlib.sha1(b'gone').hexdigest())),
            ('altered', (1, 'row', 'ab/cdef', len(ATTACHMENT_BYTES), sha1[::-1])),
        ):
            with self.subTest(case=label):
                with self.assertRaisesRegex(BackupError, 'refused after 3 attempts'):
                    self.capture(runner=Runner(self.postgres(attachments=lambda row=row: [row])))
                self.assertEqual(self.store.list(f'{TENANT}/'), [])
                self.assertEqual(list(self.work_root.iterdir()), [])

    def test_a_capture_reads_a_store_that_is_still_being_written(self):
        """A file that appears after the dump, and one that vanishes unreferenced, change nothing."""
        attachment = self.filestore() / 'ab' / 'cdef'
        attachment.parent.mkdir(parents=True)
        attachment.write_bytes(ATTACHMENT_BYTES)
        orphan = self.filestore() / 'ab' / 'orphan'
        orphan.write_bytes(b'collected while the capture runs')
        rows = [(1, 'row', 'ab/cdef', len(ATTACHMENT_BYTES), hashlib.sha1(ATTACHMENT_BYTES).hexdigest())]
        clients = self.postgres(attachments=lambda: rows)

        def busy(argv, **kwargs):
            done = clients(argv, **kwargs)
            if '--table=ir_attachment' in argv:
                orphan.unlink()
                (self.filestore() / 'ab' / 'half-written').write_bytes(b'new upload, not yet committed')
            return done

        manifest = self.capture(runner=Runner(busy))
        self.assertEqual((manifest.contents_object_count, manifest.contents_object_bytes),
                         (1, len(ATTACHMENT_BYTES)))

    def test_a_store_failure_after_the_artifact_uploads_no_manifest(self):
        class FailingStore(FilesystemStore):
            def put(self, key, data):
                if key.endswith(artifact.CHECKSUMS_NAME):
                    message = 'the bucket refused the write'
                    raise StorageError(message)
                super().put(key, data)

        failing_store = FailingStore(self.root / 'broken')
        with self.assertRaises(StorageError):
            capture(
                store=failing_store,
                tenant=TENANT,
                source=self.source(),
                kind='hourly',
                work_root=self.work_root,
                keyring=self.keyring,
                now=datetime.fromisoformat(STAMP),
                runner=self.runner,
            )
        self.assertEqual(
            [key for key in failing_store.list(f'{TENANT}/') if key.endswith(artifact.MANIFEST_NAME)],
            [],
        )

    def test_the_staged_snapshot_it_dumps_into_is_refused_when_it_exists(self):
        # The staging directory is created by the snapshot, never reused: a second copy into
        # the same tree could mix two captures' bytes under one manifest.
        with tempfile.TemporaryDirectory() as private:
            existing = Path(private) / 'snapshot'
            existing.mkdir()
            with self.assertRaises(BackupError):
                snapshot.snapshot(self.source(), existing, runner=self.runner)
            self.assertEqual(list(existing.iterdir()), [])

    def test_a_capture_without_a_dump_from_backup_py_is_refused(self):
        empty = Runner(lambda argv, **_kwargs: Completed())
        with self.assertRaises(BackupError):
            self.capture(runner=empty)
        self.assertEqual(self.store.list(f'{TENANT}/'), [])

    def test_a_second_capture_of_the_same_stamp_is_refused(self):
        self.capture()
        with self.assertRaises(BackupError):
            self.capture()

    def test_capture_stages_privately_and_removes_all_temporary_data(self):
        roots = []

        def inspect(argv, **kwargs):
            if Path(argv[0]).name == 'psql':
                return self.postgres()(argv, **kwargs)
            staged = Path(argv[argv.index('-f') + 1]).parent
            roots.append(staged.parent)
            self.assertEqual(staged.parent.stat().st_mode & 0o777, 0o700)
            return self.postgres()(argv, **kwargs)

        self.capture(runner=Runner(inspect))
        self.assertTrue(roots)
        self.assertFalse(roots[0].exists())

    def test_capture_cleans_up_plaintext_on_upload_failure(self):
        class BrokenStore(FilesystemStore):
            def put(self, key, data):
                msg = 'upload failed'
                raise StorageError(msg)

        with self.assertRaises(StorageError):
            capture(
                store=BrokenStore(self.root / 'broken'), tenant=TENANT, source=self.source(),
                kind='hourly', work_root=self.work_root, keyring=self.keyring,
                now=datetime.fromisoformat(STAMP), runner=self.runner,
            )
        self.assertEqual(list(self.work_root.iterdir()), [])

    def test_the_capture_claims_a_snapshot_and_nothing_stronger(self):
        self.assertEqual(self.capture().consistency, 'SNAPSHOT')

    def test_the_dump_is_the_one_pg_dump_argv_and_carries_no_password_flag(self):
        self.capture()
        (argv,) = self.runner.calls_to('pg_dump')
        self.assertEqual(argv[0], str(self.source().pg_dump))
        self.assertEqual(argv[1:4], ['-Fc', '--serializable-deferrable', '--no-password'])
        self.assertEqual(argv[argv.index('-d') + 1], 'liwan_scratch')
        self.assertTrue(Path(argv[argv.index('-f') + 1]).is_absolute())
        self.assertFalse({'--password', '-W'} & set(argv))
        self.assertFalse(any('PGPASSWORD' in argument for argument in argv))


class TestKeyRotation(PipelineCase):
    """A capture names its key; a restore opens the artifact with the key it names."""

    SECOND_PASSPHRASE = 'the second key of the test ring'

    def rotate(self) -> Keyring:
        """Add ``k2`` beside ``k1`` and make it the current key."""
        self.write_passphrase(self.SECOND_PASSPHRASE, key_id='k2')
        return Keyring(self.keyring_dir, 'k2')

    def capture_with(self, keyring: Keyring, captured_at: str) -> BackupManifest:
        return capture(
            store=self.store, tenant=TENANT, source=self.source(), kind='hourly', work_root=self.work_root,
            keyring=keyring, now=datetime.fromisoformat(captured_at), runner=self.runner,
        )

    def fetch(self, keyring: Keyring, ref) -> Path:
        destination = Path(tempfile.mkdtemp(prefix='fetched-', dir=self.root)) / 'artifact'
        return recover.fetch_artifact(self.store, ref, destination, keyring=keyring, runner=self.runner).artifact_dir

    def test_a_capture_writes_its_key_id_inside_the_authenticated_payload(self):
        manifest = self.capture()
        self.assertEqual(manifest.key_id, 'k1')
        stored = json.loads(self.store.get(self.keys_of_store()[-1]))
        self.assertEqual(stored['key_id'], 'k1')
        stored['key_id'] = 'k2'
        self.rotate()
        with self.assertRaisesRegex(BackupError, 'manifest authentication failed'):
            BackupManifest.from_json(json.dumps(stored), self.keyring)

    def keys_of_store(self) -> list[str]:
        return [key for key in self.store.list(f'{TENANT}/') if key.endswith(artifact.MANIFEST_NAME)]

    def test_an_artifact_naming_an_absent_key_fails_by_its_id(self):
        self.capture()
        self.keyring_dir.joinpath('k1').unlink()
        self.write_passphrase(self.SECOND_PASSPHRASE, key_id='k2')
        ref = recover.latest_artifact(self.store, TENANT)
        with self.assertRaisesRegex(BackupError, "backup key 'k1' is not in the keyring"):
            self.fetch(Keyring(self.keyring_dir, 'k2'), ref)

    def test_an_older_artifact_restores_after_rotation_while_both_key_files_stay(self):
        self.capture(captured_at='2026-11-08T10:00:00+00:00')
        rotated = self.rotate()
        newer = self.capture_with(rotated, '2026-11-08T11:00:00+00:00')
        self.assertEqual(newer.key_id, 'k2')
        refs = {ref.captured_at: ref for ref in artifact.footprints(self.store, TENANT)['hourly']}
        for captured_at, ref in refs.items():
            with self.subTest(captured_at=captured_at.isoformat()):
                self.assertTrue((self.fetch(rotated, ref) / artifact.DATABASE_MEMBER).is_file())

    def test_the_new_key_alone_cannot_open_an_artifact_of_the_old_one(self):
        self.capture(captured_at='2026-11-08T10:00:00+00:00')
        rotated = self.rotate()
        self.keyring_dir.joinpath('k1').unlink()
        ref = recover.latest_artifact(self.store, TENANT)
        with self.assertRaisesRegex(BackupError, "'k1'"):
            self.fetch(rotated, ref)

    def test_an_unlabelled_artifact_is_refused_before_anything_is_downloaded(self):
        self.capture()
        key = self.keys_of_store()[-1]
        payload = json.loads(self.store.get(key))
        payload.pop('key_id')
        self.store.delete(key)
        self.store.put(key, json.dumps(payload).encode('utf-8'))
        ref = recover.latest_artifact(self.store, TENANT)
        with self.assertRaisesRegex(BackupError, 'names no valid key_id'):
            self.fetch(self.keyring, ref)

    def test_the_keys_command_counts_artifacts_per_key_id_and_marks_the_ring(self):
        self.capture(captured_at='2026-11-08T10:00:00+00:00')
        rotated = self.rotate()
        self.capture_with(rotated, '2026-11-08T11:00:00+00:00')
        self.capture_with(rotated, '2026-11-08T12:00:00+00:00')
        self.write_passphrase('a third key that nothing used yet', key_id='k3')
        stdout = io.StringIO()
        with _environment(self.key_environment('k2')), contextlib.redirect_stdout(stdout):
            code = main(['keys', '--store-root', str(self.root / 'bucket')])
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(json.loads(stdout.getvalue()), {
            'current': 'k2',
            'keys': {
                'k1': {'artifacts': 1, 'in_ring': True},
                'k2': {'artifacts': 2, 'in_ring': True},
                'k3': {'artifacts': 0, 'in_ring': True},
            },
            'unlabelled_artifacts': 0,
        })

    def test_the_keys_command_reports_a_label_whose_file_left_the_ring(self):
        self.capture()
        self.write_passphrase(self.SECOND_PASSPHRASE, key_id='k2')
        self.keyring_dir.joinpath('k1').unlink()
        stdout = io.StringIO()
        with _environment(self.key_environment('k2')), contextlib.redirect_stdout(stdout):
            main(['keys', '--store-root', str(self.root / 'bucket')])
        report = json.loads(stdout.getvalue())
        self.assertEqual(report['keys']['k1'], {'artifacts': 1, 'in_ring': False})

    def test_read_only_age_and_no_op_prune_do_not_read_a_manifest(self):
        self.capture()
        key = self.keys_of_store()[-1]
        self.store.delete(key)
        self.store.put(key, b'not json at all')
        report = prune(self.store, TENANT, now=datetime(2026, 11, 8, 12, tzinfo=timezone.utc), keyring=self.keyring, work_root=self.work_root)
        self.assertEqual(report.deleted, ())
        age = newest_age(self.store, TENANT, datetime(2026, 11, 8, 12, tzinfo=timezone.utc))
        self.assertEqual(age['age_seconds'], 12 * 3600)


class TestControlPlaneCapture(PipelineCase):
    """The control plane database is one more source of the same pipeline."""

    PREFIX = f'{CONTROL_PLANE_SOURCE}/hourly/2026-11-08T000000Z/'

    def test_it_uploads_the_same_three_objects_under_the_control_plane_prefix(self):
        manifest = self.capture_control_plane()
        self.assertEqual(self.store.list(self.PREFIX), [
            self.PREFIX + artifact.ARTIFACT_CIPHERTEXT_NAME,
            self.PREFIX + artifact.CHECKSUMS_NAME,
            self.PREFIX + artifact.MANIFEST_NAME,
        ])
        uploaded = BackupManifest.from_json(self.store.get(self.PREFIX + artifact.MANIFEST_NAME), self.keyring)
        self.assertEqual((uploaded, uploaded.tenant, uploaded.consistency),
                         (manifest, CONTROL_PLANE_SOURCE, 'SNAPSHOT'))

    def test_the_artifact_decrypts_to_the_dump_and_its_snapshot_manifest(self):
        self.capture_control_plane()
        ciphertext = self.root / 'artifact.enc'
        ciphertext.write_bytes(self.store.get(self.PREFIX + artifact.ARTIFACT_CIPHERTEXT_NAME))
        plain = self.root / 'artifact.tar'
        artifact.decrypt_file(ciphertext, plain, key_file=self.passphrase_file)
        with tarfile.open(plain) as archive:
            self.assertEqual(archive.getnames(), [
                artifact.DATABASE_MEMBER, artifact.MANIFEST_NAME, artifact.OBJECTS_DIRECTORY,
                artifact.CONTENTS_MEMBER,
            ])
            self.assertEqual(archive.extractfile(artifact.DATABASE_MEMBER).read(), DUMP_BYTES)
            manifest = json.loads(archive.extractfile(artifact.MANIFEST_NAME).read())
        self.assertEqual(manifest['contents_object_count'], 0)
        self.assertEqual(manifest['contents_object_bytes'], 0)
        self.assertEqual(manifest['contents_sha256'], hashlib.sha256(b'').hexdigest())
        self.assertEqual(manifest['database_sha256'], hashlib.sha256(DUMP_BYTES).hexdigest())
        self.assertEqual(manifest['consistency'], 'SNAPSHOT')

    def test_it_runs_pg_dump_directly_and_never_backup_py_or_a_password_flag(self):
        runner = Runner(self.postgres())
        self.capture_control_plane(runner=runner)
        dumps = runner.calls_to('pg_dump')
        self.assertEqual(len(dumps), 1)
        argv = dumps[0]
        self.assertIn('-Fc', argv)
        self.assertEqual(argv[argv.index('-d') + 1], 'liwan_control')
        self.assertFalse({'--password', '-W'} & set(argv))
        self.assertEqual(runner.calls_to('backup.py'), [])

    def test_it_never_uploads_plaintext(self):
        self.capture_control_plane()
        for key in self.store.list(f'{CONTROL_PLANE_SOURCE}/'):
            self.assertNotIn(DUMP_BYTES, self.store.get(key))

    def test_a_pg_dump_failure_uploads_nothing_and_leaves_no_staging(self):
        with self.assertRaises(BackupError):
            self.capture_control_plane(runner=Runner(self.postgres(writes=False)))
        self.assertEqual(self.store.list(f'{CONTROL_PLANE_SOURCE}/'), [])
        self.assertEqual(list(self.work_root.iterdir()), [])

    def test_a_dump_that_wrote_no_file_is_refused(self):
        silent = Runner(lambda argv, **_kwargs: Completed())
        with self.assertRaises(BackupError):
            self.capture_control_plane(runner=silent)
        self.assertEqual(self.store.list(f'{CONTROL_PLANE_SOURCE}/'), [])

    def test_a_forbidden_database_name_is_refused_before_any_process_runs(self):
        runner = Runner()
        with self.assertRaises(BackupError):
            self.capture_control_plane(runner=runner, source=self.control_plane_source('odoo19'))
        self.assertEqual(runner.calls, [])

    def test_the_database_only_shape_belongs_to_the_control_plane_alone(self):
        with self.assertRaises(BackupError):
            capture(store=self.store, tenant=TENANT, source=self.control_plane_source(),
                       kind='hourly', work_root=self.work_root, keyring=self.keyring,
                       now=datetime.fromisoformat(STAMP), runner=Runner(self.postgres()))
        with self.assertRaises(BackupError):
            capture(store=self.store, tenant=CONTROL_PLANE_SOURCE, source=self.source(),
                       kind='hourly', work_root=self.work_root, keyring=self.keyring,
                       now=datetime.fromisoformat(STAMP), runner=self.runner)
        self.assertEqual(self.store.list(''), [])

    def test_retention_applies_to_it_and_leaves_tenants_alone(self):
        stamps = {'old': '2026-10-01T000000Z', 'new': '2026-11-08T000000Z'}
        for stamp in stamps.values():
            self.capture_control_plane(captured_at=parse_stamp(stamp).isoformat())
        self.put_artifact('hourly', datetime.fromisoformat(STAMP))
        report = prune(self.store, CONTROL_PLANE_SOURCE, now=datetime.fromisoformat('2026-11-08T01:00:00+00:00'), keyring=self.keyring, work_root=self.work_root)
        self.assertEqual(sorted({action.key.split('/')[2] for action in report.deleted}), [stamps['old']])
        self.assertEqual(len(self.store.list(f'{TENANT}/')), 3)

    def test_the_newest_complete_backup_is_found_for_the_drill(self):
        self.capture_control_plane(captured_at='2026-11-08T00:00:00+00:00')
        self.capture_control_plane(captured_at='2026-11-08T00:30:00+00:00')
        newest = recover.latest_artifact(self.store, CONTROL_PLANE_SOURCE)
        self.assertEqual(newest.captured_at, datetime(2026, 11, 8, 0, 30, tzinfo=timezone.utc))


class TestNewestAge(PipelineCase):
    def test_a_source_with_no_artifact_is_stale_with_no_age(self):
        report = newest_age(self.store, CONTROL_PLANE_SOURCE, datetime.fromisoformat(STAMP))
        self.assertEqual((report['stale'], report['age_seconds']), (True, None))

    def test_the_age_is_stale_one_second_past_the_rpo_and_not_at_it(self):
        self.capture_control_plane()
        base = datetime.fromisoformat(STAMP)
        at_limit = newest_age(self.store, CONTROL_PLANE_SOURCE, base + timedelta(seconds=RPO_SECONDS))
        past = newest_age(self.store, CONTROL_PLANE_SOURCE, base + timedelta(seconds=RPO_SECONDS + 1))
        self.assertEqual((at_limit['stale'], at_limit['age_seconds']), (False, 3600.0))
        self.assertTrue(past['stale'])

    def test_a_capture_without_its_manifest_does_not_count(self):
        self.store.put(f'{CONTROL_PLANE_SOURCE}/hourly/2026-11-08T000000Z/{artifact.ARTIFACT_CIPHERTEXT_NAME}', b'x')
        report = newest_age(self.store, CONTROL_PLANE_SOURCE, datetime.fromisoformat(STAMP))
        self.assertIsNone(report['newest_captured_at'])


class TestPrune(PipelineCase):
    def put_artifact(self, kind: str, captured_at: datetime) -> str:
        self.capture(kind=kind, captured_at=captured_at.isoformat())
        return artifact.artifact_prefix(TENANT, kind, captured_at)

    def now(self) -> datetime:
        return datetime(2026, 11, 8, tzinfo=timezone.utc)

    def test_the_newest_hourly_and_daily_survive_ancient_timestamps(self):
        hourly = self.put_artifact('hourly', self.now() - timedelta(days=200))
        daily = self.put_artifact('daily', self.now() - timedelta(days=400))
        report = prune(self.store, TENANT, self.now(), keyring=self.keyring, work_root=self.work_root)
        self.assertEqual(report.deleted, ())
        self.assertEqual(len(self.store.list(hourly)), 3)
        self.assertEqual(len(self.store.list(daily)), 3)

    def test_only_artifacts_beyond_the_window_are_deleted(self):
        fresh = self.put_artifact('hourly', self.now() - timedelta(days=3))
        stale = self.put_artifact('hourly', self.now() - timedelta(days=8))
        report = prune(self.store, TENANT, self.now(), keyring=self.keyring, work_root=self.work_root)
        self.assertEqual(self.store.list(stale), [])
        self.assertEqual(len(self.store.list(fresh)), 3)
        stale_stamp = (self.now() - timedelta(days=8)).strftime(STAMP_FORMAT)
        self.assertEqual({action.key.split('/')[2] for action in report.deleted}, {stale_stamp})

    def test_an_unhealthy_retention_survivor_never_displaces_a_recoverable_copy(self):
        old = self.now() - timedelta(days=8)
        new = self.now() - timedelta(days=1)
        self.capture(captured_at=old.isoformat())
        self.capture(captured_at=new.isoformat())
        prefix = artifact.artifact_prefix(TENANT, 'hourly', new)
        ciphertext = self.store.get(prefix + artifact.ARTIFACT_CIPHERTEXT_NAME)
        for name, corrupt in (
            (artifact.MANIFEST_NAME, b'not JSON'),
            (artifact.CHECKSUMS_NAME, b'invalid checksum listing'),
            (artifact.ARTIFACT_CIPHERTEXT_NAME, ciphertext[:1]),
            (artifact.ARTIFACT_CIPHERTEXT_NAME, bytes([ciphertext[0] ^ 1]) + ciphertext[1:]),
        ):
            with self.subTest(name=name, length=len(corrupt)):
                key = prefix + name
                good = self.store.get(key)
                self.store.delete(key)
                self.store.put(key, corrupt)
                try:
                    with self.assertRaises((BackupError, StorageError)):
                        prune(self.store, TENANT, self.now(), keyring=self.keyring, work_root=self.work_root)
                    self.assertEqual(len(self.store.list(artifact.artifact_prefix(TENANT, 'hourly', old))), 3)
                finally:
                    self.store.delete(key)
                    self.store.put(key, good)

    def test_read_only_age_using_clock_at_inventory_completion(self):
        captured_at = self.now() - timedelta(seconds=3590)
        self.put_artifact('hourly', captured_at)
        clock = [self.now()]
        listing = self.store.list

        def slow_inventory(prefix):
            clock[0] += timedelta(seconds=30)
            return listing(prefix)

        with mock.patch.object(self.store, 'list', side_effect=slow_inventory), \
             mock.patch('deploy.backup.capture.as_utc', side_effect=lambda _now: clock[0]):
            report = newest_age(self.store, TENANT)
        self.assertTrue(report['stale'])
        self.assertEqual(report['age_seconds'], 3620)
        self.assertEqual(report['measured_at'], clock[0].isoformat())

    def test_an_older_artifact_inside_the_window_is_kept(self):
        newest = self.put_artifact('hourly', self.now() - timedelta(hours=1))
        older = self.put_artifact('hourly', self.now() - timedelta(days=6, hours=23))
        report = prune(self.store, TENANT, self.now(), keyring=self.keyring, work_root=self.work_root)
        self.assertEqual(report.deleted, ())
        self.assertEqual(len(self.store.list(newest)), 3)
        self.assertEqual(len(self.store.list(older)), 3)

    def test_the_daily_window_is_thirty_days(self):
        self.put_artifact('daily', self.now() - timedelta(days=1))
        kept = self.put_artifact('daily', self.now() - timedelta(days=29))
        gone = self.put_artifact('daily', self.now() - timedelta(days=31))
        prune(self.store, TENANT, self.now(), keyring=self.keyring, work_root=self.work_root)
        self.assertEqual(len(self.store.list(kept)), 3)
        self.assertEqual(self.store.list(gone), [])

    def test_every_decision_is_named_in_the_report(self):
        self.put_artifact('hourly', self.now() - timedelta(days=1))
        self.put_artifact('hourly', self.now() - timedelta(days=40))
        report = prune(self.store, TENANT, self.now(), keyring=self.keyring, work_root=self.work_root)
        reasons = {action.key: action.reason for action in report.kept + report.deleted}
        self.assertEqual(len(reasons), 6)
        self.assertEqual(set(reasons.values()),
                         {KEEP_NEWEST, DELETE_BEYOND_WINDOW})
        self.assertEqual(report.as_dict()['tenant'], TENANT)
        self.assertEqual(len(report.as_dict()['deleted']), 3)

    def test_ciphertext_without_a_manifest_does_not_justify_pruning_a_complete_backup(self):
        complete = self.put_artifact('hourly', self.now() - timedelta(days=8))
        partial = artifact.artifact_prefix('acme', 'hourly', self.now() - timedelta(hours=1))
        self.store.put(partial + artifact.ARTIFACT_CIPHERTEXT_NAME, b'ciphertext, manifest upload failed')
        report = prune(self.store, TENANT, self.now(), keyring=self.keyring, work_root=self.work_root)
        self.assertEqual(report.deleted, ())
        self.assertEqual(len(self.store.list(complete)), 3)
        self.assertEqual(self.store.list(partial), [partial + artifact.ARTIFACT_CIPHERTEXT_NAME])
        self.assertEqual({action.reason for action in report.kept if action.key.startswith(partial)},
                         {KEEP_UNRECOGNISED})

    def test_an_unrecognised_object_is_kept_and_named(self):
        self.put_artifact('hourly', self.now() - timedelta(days=400))
        self.store.put(f'{TENANT}/notes/operator.txt', b'do not delete me')
        report = prune(self.store, TENANT, self.now(), keyring=self.keyring, work_root=self.work_root)
        self.assertEqual([action.reason for action in report.kept
                          if action.key.endswith('operator.txt')], [KEEP_UNRECOGNISED])
        self.assertEqual(self.store.get(f'{TENANT}/notes/operator.txt'), b'do not delete me')

    def test_another_tenant_is_untouched(self):
        other = artifact.artifact_prefix('other', 'hourly', self.now() - timedelta(days=400))
        self.store.put(other + artifact.MANIFEST_NAME, b'other tenant')
        prune(self.store, TENANT, self.now(), keyring=self.keyring, work_root=self.work_root)
        self.assertEqual(self.store.get(other + artifact.MANIFEST_NAME), b'other tenant')

    def test_an_empty_tenant_prunes_nothing(self):
        report = prune(self.store, TENANT, self.now(), keyring=self.keyring, work_root=self.work_root)
        self.assertEqual((report.kept, report.deleted), ((), ()))

    def test_retention_uses_one_inventory_and_never_deletes_unknown_keys(self):
        fresh = self.put_artifact('hourly', self.now() - timedelta(days=1))
        stale = self.put_artifact('hourly', self.now() - timedelta(days=8))
        note = stale + 'operator-note.txt'
        self.store.put(note, b'keep')
        with mock.patch.object(self.store, 'list', wraps=self.store.list) as inventory:
            result = prune(self.store, TENANT, self.now(), keyring=self.keyring, work_root=self.work_root)
            inventory.assert_called_once_with(f'{TENANT}/')
        self.assertEqual(sorted(action.key for action in result.deleted), sorted([
            stale + artifact.MANIFEST_NAME, stale + artifact.ARTIFACT_CIPHERTEXT_NAME, stale + artifact.CHECKSUMS_NAME,
        ]))
        self.assertEqual(self.store.list(stale), [note])
        self.assertEqual(len(self.store.list(fresh)), 3)

    def test_a_survivor_disappearing_after_listing_prevents_deletion(self):
        fresh = self.put_artifact('hourly', self.now() - timedelta(days=1))
        stale = self.put_artifact('hourly', self.now() - timedelta(days=8))
        listed = self.store.list(f'{TENANT}/')
        self.store.delete(fresh + artifact.MANIFEST_NAME)
        with mock.patch.object(self.store, 'list', return_value=listed):
            with self.assertRaises((BackupError, StorageError)):
                prune(self.store, TENANT, self.now(), keyring=self.keyring, work_root=self.work_root)
        self.assertEqual(len(self.store.list(stale)), 3)

    def test_duplicate_inventory_keys_prevent_deletion(self):
        self.put_artifact('hourly', self.now() - timedelta(days=1))
        stale = self.put_artifact('hourly', self.now() - timedelta(days=8))
        listed = self.store.list(f'{TENANT}/')
        with mock.patch.object(self.store, 'list', return_value=[*listed, listed[-1]]):
            with self.assertRaises(BackupError):
                prune(self.store, TENANT, self.now(), keyring=self.keyring, work_root=self.work_root)
        self.assertEqual(len(self.store.list(stale)), 3)

    def test_noncanonical_artifact_stamp_cannot_displace_the_last_canonical_survivor(self):
        stale = self.put_artifact('hourly', self.now() - timedelta(days=11))
        alias = f'{TENANT}/hourly/2026-11-1T000000Z/'
        for name in (artifact.ARTIFACT_CIPHERTEXT_NAME, artifact.MANIFEST_NAME, artifact.CHECKSUMS_NAME):
            self.store.put(alias + name, b'cannot be a canonical restore reference')
        with self.assertRaises(BackupError):
            prune(self.store, TENANT, self.now(), keyring=self.keyring, work_root=self.work_root)
        self.assertEqual(len(self.store.list(stale)), 3)

    def test_missing_checksums_never_counts_as_fresh_or_justifies_pruning_complete_backup(self):
        old = self.now() - timedelta(days=31)
        complete = self.put_artifact('daily', old)
        partial = artifact.artifact_prefix(TENANT, 'daily', self.now() - timedelta(minutes=10))
        self.store.put(partial + artifact.ARTIFACT_CIPHERTEXT_NAME, b'dump')
        self.store.put(partial + artifact.MANIFEST_NAME, b'manifest')
        age = newest_age(self.store, TENANT, self.now())
        self.assertEqual(age['newest_daily_captured_at'], old.isoformat())
        self.assertTrue(age['stale'])
        self.assertEqual(prune(self.store, TENANT, self.now(), keyring=self.keyring, work_root=self.work_root).deleted, ())
        self.assertEqual(len(self.store.list(complete)), 3)

    def test_an_invalid_tenant_is_refused(self):
        with self.assertRaises(BackupError):
            prune(self.store, '../escape', self.now(), keyring=self.keyring, work_root=self.work_root)


class TestLatestArtifact(PipelineCase):
    def test_ciphertext_without_a_manifest_is_not_the_latest_artifact(self):
        complete = datetime(2026, 11, 7, tzinfo=timezone.utc)
        self.put_artifact('hourly', complete)
        partial = artifact.artifact_prefix(TENANT, 'hourly', datetime(2026, 11, 8, tzinfo=timezone.utc))
        self.store.put(partial + artifact.ARTIFACT_CIPHERTEXT_NAME, b'ciphertext, manifest upload failed')
        latest = recover.latest_artifact(self.store, TENANT)
        self.assertIsNotNone(latest)
        self.assertEqual(latest.captured_at, complete)

    def test_a_tenant_with_only_a_manifestless_artifact_has_no_latest(self):
        partial = artifact.artifact_prefix(TENANT, 'daily', datetime(2026, 11, 8, tzinfo=timezone.utc))
        self.store.put(partial + artifact.ARTIFACT_CIPHERTEXT_NAME, b'ciphertext, manifest upload failed')
        self.assertIsNone(recover.latest_artifact(self.store, TENANT))


class TestCandidateArtifact(PipelineCase):
    """The operator's one-off copy: encrypted like the scheduled ones, and fetched back to verify it.

    ``fetch --kind candidate`` is the documented way an operator gets their copy back, and
    ``verify`` then proves the plaintext tree. Retention and the drill must never see it.
    """

    def test_a_candidate_capture_fetches_back_and_verifies(self):
        manifest = self.capture(kind='candidate')
        self.assertEqual(manifest.kind, 'candidate')
        # Retention and the drill restore the scheduled stream, never an operator's copy.
        self.assertIsNone(recover.latest_artifact(self.store, TENANT))
        candidate = recover.newest_of_kind(self.store, TENANT, 'candidate')
        self.assertIsNotNone(candidate)
        self.assertEqual(candidate.captured_at, manifest.captured_at)

        destination = self.root / 'fetched'
        stdout, stderr = io.StringIO(), io.StringIO()
        with _environment(self.key_environment()), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(['fetch', '--tenant', TENANT, '--kind', 'candidate',
                         '--store-root', str(self.root / 'bucket'), '--destination', str(destination)],
                        runner=self.runner)
        self.assertEqual((code, stderr.getvalue()), (EXIT_OK, ''))
        self.assertEqual(sorted(path.name for path in destination.iterdir()), sorted(
            (artifact.DATABASE_MEMBER, artifact.CONTENTS_MEMBER, artifact.MANIFEST_NAME,
             artifact.OBJECTS_DIRECTORY)))

        modules = expected_modules()

        def sql(argv, **_kwargs):
            arguments = [str(argument) for argument in argv]
            if Path(arguments[0]).name == 'pg_restore':
                return Completed()
            if SQL_STUCK in arguments or SQL_POWERFUL_ROLES in arguments:
                return Completed(stdout='0\n')
            if SQL_ATTACHMENTS in arguments:
                return Completed(stdout='')
            if SQL_INSTALLED_NAMES in arguments:
                return Completed(stdout='\n'.join(modules) + '\n')
            return Completed()

        tools = {}
        for name in ('pg_restore', 'psql'):
            tools[name] = self.root / name
            tools[name].write_text('', encoding='utf-8')
        target = 'liwan_scratch_candidate_rt'
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(['verify', '--backup-dir', str(destination), '--target-db', target,
                         '--target-filestore', str(self.root / 'restored' / target),
                         '--pg-restore', str(tools['pg_restore']), '--psql', str(tools['psql']),
                         '--pg-user', 'scratch_user'], runner=Runner(sql))
        self.assertEqual((code, stderr.getvalue()), (EXIT_OK, ''))
        record = json.loads((destination / 'restore-verification.json').read_text(encoding='utf-8'))
        self.assertTrue(record['restore_verified'])
        self.assertEqual(record['restored_into'], target)
        # The operator's own checks: the copy names the database it took, and claims no consistency.
        self.assertEqual(record['source_manifest']['db_name'], 'liwan_scratch')
        self.assertEqual(record['source_manifest']['consistency'], 'SNAPSHOT')
        self.assertEqual(record['checks']['backup_integrity_mismatches'], [])

    def test_zero_byte_objects_capture_fetch_and_restore(self):
        """A tenant whose referenced objects are all zero bytes long captures and restores."""
        modules = expected_modules()

        for case_name, keys in (
            ('one-empty', ('ab/marker',)),
            ('several-empty', ('ab/marker1', 'cd/marker2', 'ef/marker3')),
        ):
            with self.subTest(case=case_name):
                store = FilesystemStore(self.root / f'bucket-{case_name}')
                filestore = self.filestore(f'liwan_zero_{case_name.replace("-", "_")}')
                for key in keys:
                    path = filestore / key
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b'')
                source = CaptureSource(
                    db_name=filestore.name, bucket=bucket.DirectoryBucket(filestore), pg_dump=self.pg_dump(),
                )
                manifest = capture(
                    store=store,
                    tenant=TENANT,
                    source=source,
                    kind='hourly',
                    work_root=self.root / f'work-{case_name}',
                    keyring=self.keyring,
                    now=datetime.fromisoformat(STAMP),
                    runner=Runner(self.postgres(filestore=filestore)),
                )
                self.assertEqual((manifest.contents_object_count, manifest.contents_object_bytes),
                                 (len(keys), 0))
                ref = recover.latest_artifact(store, TENANT)
                self.assertIsNotNone(ref)
                fetched = recover.fetch_artifact(
                    store, ref, self.root / f'fetched-{case_name}',
                    keyring=self.keyring, runner=Runner(),
                )
                restored_bucket = self.root / f'populated-{case_name}'
                restored_bucket.mkdir()
                bucket.populate(
                    fetched.artifact_dir, bucket.DirectoryBucket(restored_bucket),
                    manifest.contents_sha256,
                )
                for key in keys:
                    self.assertEqual((restored_bucket / key).read_bytes(), b'')

                def sql(argv, _keys=keys, **_kwargs):
                    arguments = [str(argument) for argument in argv]
                    if Path(arguments[0]).name == 'pg_restore':
                        return Completed()
                    if SQL_STUCK in arguments or SQL_POWERFUL_ROLES in arguments:
                        return Completed(stdout='0\n')
                    if SQL_ATTACHMENTS in arguments:
                        return Completed(stdout='\n'.join(_keys) + '\n')
                    if SQL_INSTALLED_NAMES in arguments:
                        return Completed(stdout='\n'.join(modules) + '\n')
                    return Completed()

                tools = {}
                for name in ('pg_restore', 'psql'):
                    tools[name] = self.root / name
                    tools[name].write_text('', encoding='utf-8')
                target = f'liwan_scratch_{case_name.replace("-", "_")}'
                stdout, stderr = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    code = main(['verify', '--backup-dir', str(fetched.artifact_dir), '--target-db', target,
                                 '--target-filestore', str(self.root / 'restored' / target),
                                 '--pg-restore', str(tools['pg_restore']), '--psql', str(tools['psql']),
                                 '--pg-user', 'scratch_user'], runner=Runner(sql))
                self.assertEqual((code, stderr.getvalue()), (EXIT_OK, ''))
                record = json.loads((fetched.artifact_dir / 'restore-verification.json').read_text(encoding='utf-8'))
                self.assertTrue(record['restore_verified'])
                self.assertEqual(record['checks']['objects_actual'], len(keys))
                self.assertEqual(record['checks']['missing_attachment_files'], [])


class TestRestoreVerified(PipelineCase):
    def record(self, *, finished_at: datetime, verified: bool = True,
               name: str = 'restore-drill.json') -> Path:
        return self.write_record({
            'restore_verified': verified,
            'finished_at': finished_at.isoformat(),
            'started_at': (finished_at - timedelta(seconds=600)).isoformat(),
            'artifact_captured_at': (finished_at - timedelta(seconds=601)).isoformat(),
            'elapsed_seconds': 600,
        }, name=name)

    def now(self) -> datetime:
        return datetime(2026, 11, 8, 12, tzinfo=timezone.utc)

    def test_no_record_is_not_verified(self):
        self.assertFalse(drill_record_verified(self.root / 'absent.json', self.now()))

    def test_a_failed_record_is_not_verified(self):
        path = self.record(finished_at=self.now() - timedelta(minutes=5), verified=False)
        self.assertFalse(drill_record_verified(path, self.now()))

    def test_a_malformed_record_is_not_verified(self):
        for text in ('not json', '[]', '{"restore_verified": "true", "finished_at": "x"}',
                     '{"restore_verified": true}'):
            with self.subTest(text=text):
                path = self.write_record(text, name=f'malformed-{len(text)}.json')
                self.assertFalse(drill_record_verified(path, self.now()))

    def test_a_fresh_successful_record_is_verified(self):
        path = self.record(finished_at=self.now() - timedelta(minutes=5))
        self.assertTrue(drill_record_verified(path, self.now()))

    def test_a_record_older_than_the_rpo_window_flips_back_to_false(self):
        fresh = self.record(finished_at=self.now() - timedelta(seconds=RPO_SECONDS))
        self.assertTrue(drill_record_verified(fresh, self.now()))
        self.assertFalse(drill_record_verified(fresh, self.now() + timedelta(seconds=1)))

    def test_a_record_that_finished_in_the_future_is_not_verified(self):
        path = self.record(finished_at=self.now() + timedelta(minutes=5))
        self.assertFalse(drill_record_verified(path, self.now()))

    def test_the_policy_is_the_one_source_of_the_windows(self):
        # `status` reads the default policy; the override lives in recovery_objectives, which
        # is where the drill and the status share the numbers.
        captured = self.now() - timedelta(seconds=90)
        self.assertEqual(recovery_objectives(captured, self.now(), 60, RetentionPolicy(rpo_seconds=60, rto_seconds=60)),
                         (False, True))
        self.assertEqual(recovery_objectives(captured, self.now(), 60, RetentionPolicy()), (True, True))
        self.assertTrue(drill_record_verified(self.record(finished_at=self.now() - timedelta(seconds=90)), self.now()))
        self.assertEqual(RetentionPolicy().hourly_keep_days, 7)
        self.assertEqual(RetentionPolicy().daily_keep_days, 30)
        self.assertEqual((RPO_SECONDS, RTO_SECONDS), (3600, 4 * 3600))


class TestStatus(PipelineCase):
    def now(self) -> datetime:
        return datetime(2026, 11, 8, 12, tzinfo=timezone.utc)

    def record(self, *, captured_age: int, elapsed_seconds: float, finished_age: int = 30) -> Path:
        now = self.now()
        return self.write_record({
            'restore_verified': True,
            'artifact_captured_at': (now - timedelta(seconds=captured_age + finished_age
                                                                        + elapsed_seconds)).isoformat(),
            'started_at': (now - timedelta(seconds=finished_age + elapsed_seconds)).isoformat(),
            'finished_at': (now - timedelta(seconds=finished_age)).isoformat(),
            'elapsed_seconds': elapsed_seconds,
        })

    def test_rpo_is_ok_at_the_boundary_and_not_one_second_past_it(self):
        at_limit = self.record(captured_age=RPO_SECONDS, elapsed_seconds=60)
        self.assertTrue(status(record=at_limit, now=self.now())['rpo_ok'])
        past_limit = self.record(captured_age=RPO_SECONDS + 1, elapsed_seconds=60)
        self.assertFalse(status(record=past_limit, now=self.now())['rpo_ok'])

    def test_rto_is_ok_at_the_boundary_and_not_one_second_past_it(self):
        at_limit = self.record(captured_age=60, elapsed_seconds=RTO_SECONDS)
        self.assertTrue(status(record=at_limit, now=self.now())['rto_ok'])
        past_limit = self.record(captured_age=60, elapsed_seconds=RTO_SECONDS + 1)
        self.assertFalse(status(record=past_limit, now=self.now())['rto_ok'])

    def test_the_age_is_the_artifacts_age_not_the_drills_age(self):
        path = self.record(captured_age=1730, elapsed_seconds=60, finished_age=10)
        self.assertEqual(status(record=path, now=self.now())['last_backup_age_seconds'], 1800)

    def test_freshly_finished_restore_with_missed_objectives_is_not_verified(self):
        path = self.record(captured_age=6 * 3600, elapsed_seconds=15000)
        report = status(record=path, now=self.now())
        self.assertFalse(report['rpo_ok'])
        self.assertFalse(report['rto_ok'])
        self.assertFalse(report['restore_verified'])

    def test_no_record_reports_no_proof(self):
        report = status(record=self.root / 'absent.json', now=self.now())
        self.assertEqual(report, {
            'record_exists': False,
            'rpo_ok': False,
            'rto_ok': False,
            'restore_verified': False,
            'last_backup_age_seconds': None,
            'artifact_captured_at': None,
            'finished_at': None,
        })

    def test_a_record_past_both_windows_reports_both_false(self):
        path = self.record(captured_age=2 * 24 * 3600, elapsed_seconds=1,
                           finished_age=2 * 24 * 3600)
        report = status(record=path, now=self.now())
        self.assertFalse(report['rpo_ok'])
        self.assertFalse(report['restore_verified'])


class TestCommandLine(PipelineCase):
    def run_main(self, argv) -> tuple[int, str, str]:
        """Run the CLI with the capture runner injected, never a real database."""
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(argv, runner=self.runner)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_status_reports_a_missing_record_as_not_verified(self):
        code, stdout, _stderr = self.run_main(['status', '--record', str(self.root / 'absent.json')])
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        self.assertFalse(json.loads(stdout)['restore_verified'])

    def test_status_reports_a_fresh_record_as_verified(self):
        now = datetime.now(timezone.utc)
        path = self.write_record({
            'restore_verified': True,
            'artifact_captured_at': (now - timedelta(minutes=2)).isoformat(),
            'started_at': (now - timedelta(minutes=1)).isoformat(),
            'finished_at': now.isoformat(),
            'elapsed_seconds': 60,
        })
        code, stdout, _stderr = self.run_main(['status', '--record', str(path)])
        self.assertEqual(code, EXIT_OK)
        self.assertTrue(json.loads(stdout)['restore_verified'])

    def capture_argv(self, *, tenant=TENANT) -> list[str]:
        source = self.source()
        return [
            'capture', '--tenant', tenant, '--kind', 'daily',
            '--work-root', str(self.work_root), '--data-dir', str(self.filestore().parent.parent),
            '--pg-dump', str(source.pg_dump), '--store-root', str(self.root / 'cli-bucket'),
            '--now', STAMP,
        ]

    def registry_environment(self) -> dict[str, str]:
        registry = self.root / 'registry.json'
        registry.write_text(json.dumps({
            'schemaVersion': 1, 'snapshotRevision': 1, 'targets': [
                {'host': 'acme.example', 'tenantId': TENANT, 'database': 'liwan_scratch',
                 'filestore': 'liwan_scratch', 'enabled': True, 'registryRevision': 1},
                {'host': 'other.example', 'tenantId': 'other', 'database': 'liwan_other',
                 'filestore': 'liwan_other', 'enabled': False, 'registryRevision': 1},
                {'host': 'gone.example', 'tenantId': 'gone', 'database': 'liwan_gone',
                 'filestore': 'liwan_gone', 'enabled': False, 'retired': True, 'registryRevision': 2},
                {'host': 'kept.example', 'tenantId': 'kept', 'database': 'liwan_kept',
                 'filestore': 'liwan_kept', 'enabled': False, 'retired': False, 'registryRevision': 2},
            ],
        }), encoding='utf-8')
        return {'LIWAN_TENANT_REGISTRY_PATH': str(registry)}

    def fetch_artifact_dir(self, store: FilesystemStore, tenant: str = TENANT) -> Path:
        """Fetch the newest artifact back and return its extracted tree."""
        ref = recover.latest_artifact(store, tenant)
        self.assertIsNotNone(ref)
        destination = Path(tempfile.mkdtemp(prefix='fetched-', dir=self.root)) / 'artifact'
        fetched = recover.fetch_artifact(
            store, ref, destination, keyring=self.keyring, runner=self.runner,
        )
        return fetched.artifact_dir

    def test_capture_uses_the_database_and_filestore_from_the_trusted_registry(self):
        source = self.source()
        attachment = self.filestore() / 'ab' / 'cdef'
        attachment.parent.mkdir(parents=True)
        attachment.write_bytes(ATTACHMENT_BYTES)
        environ = {**self.key_environment(), **self.registry_environment()}
        with _environment(environ):
            code, stdout, stderr = self.run_main(self.capture_argv())
        self.assertEqual((code, stderr), (EXIT_OK, ''))
        self.assertEqual(json.loads(stdout)['status'], 'captured')
        pg_dump = self.runner.calls_to('pg_dump')[0]
        self.assertEqual(pg_dump[pg_dump.index('-d') + 1], source.db_name)
        store = FilesystemStore(self.root / 'cli-bucket')
        fetched = self.fetch_artifact_dir(store)
        self.assertEqual((fetched / artifact.OBJECTS_DIRECTORY / 'ab' / 'cdef').read_bytes(), ATTACHMENT_BYTES)
        self.assertEqual(len(store.list(f'{TENANT}/daily/')), 3)

    def test_capture_protects_a_disabled_but_still_bound_tenant(self):
        argv = self.capture_argv(tenant='other')
        filestore = self.root / 'data' / 'filestore' / 'liwan_other'
        (filestore / 'ab').mkdir(parents=True)
        (filestore / 'ab' / 'cdef').write_bytes(ATTACHMENT_BYTES)
        self.runner = Runner(self.postgres(filestore=filestore))
        environ = {**self.key_environment(), **self.registry_environment()}
        with _environment(environ):
            code, _stdout, stderr = self.run_main(argv)
        self.assertEqual((code, stderr), (EXIT_OK, ''))
        pg_dump = self.runner.calls_to('pg_dump')[0]
        self.assertEqual(pg_dump[pg_dump.index('-d') + 1], 'liwan_other')
        store = FilesystemStore(self.root / 'cli-bucket')
        self.assertEqual(len(store.list('other/daily/')), 3)
        fetched = self.fetch_artifact_dir(store, tenant='other')
        self.assertEqual((fetched / artifact.OBJECTS_DIRECTORY / 'ab' / 'cdef').read_bytes(), ATTACHMENT_BYTES)

    def test_capture_skips_a_retired_tenant_without_failing_or_touching_anything(self):
        environ = {**self.key_environment(), **self.registry_environment()}
        with _environment(environ):
            code, stdout, stderr = self.run_main(self.capture_argv(tenant='gone'))
        # A retired tenant is an outcome, not a failure: exit 0, a named status, no dump, no upload, no work directory.
        self.assertEqual((code, stderr), (EXIT_OK, ''))
        self.assertEqual(json.loads(stdout), {'status': 'skipped', 'reason': 'retired', 'source': 'gone'})
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(FilesystemStore(self.root / 'cli-bucket').list('gone/'), [])
        self.assertFalse(self.work_root.exists())

    def test_capture_backs_up_a_suspended_tenant_that_is_explicitly_not_retired(self):
        argv = self.capture_argv(tenant='kept')
        (self.root / 'data' / 'filestore' / 'liwan_kept').mkdir()
        environ = {**self.key_environment(), **self.registry_environment()}
        with _environment(environ):
            code, stdout, stderr = self.run_main(argv)
        self.assertEqual((code, stderr), (EXIT_OK, ''))
        self.assertEqual(json.loads(stdout)['status'], 'captured')

    def test_the_freshness_check_does_not_alert_for_a_retired_tenant(self):
        environ = self.registry_environment()
        with _environment(environ):
            code, stdout, _stderr = self.run_main(['age', '--tenant', 'gone', '--store-root', str(self.root / 'cli-bucket'), '--now', STAMP])
            self.assertEqual(code, EXIT_OK)
            self.assertEqual(json.loads(stdout), {'source': 'gone', 'status': 'skipped', 'reason': 'retired', 'stale': False})
            # A tenant that is not retired with no backup is still stale; so is one the registry cannot answer for.
            code, _stdout, _stderr = self.run_main(['age', '--tenant', 'kept', '--store-root', str(self.root / 'cli-bucket'), '--now', STAMP])
            self.assertEqual(code, EXIT_NOT_VERIFIED)
            code, _stdout, _stderr = self.run_main(['age', '--tenant', 'unknown', '--store-root', str(self.root / 'cli-bucket'), '--now', STAMP])
            self.assertEqual(code, EXIT_NOT_VERIFIED)

    def test_capture_refuses_an_unknown_tenant_or_pending_registry(self):
        environ = {**self.key_environment(), **self.registry_environment()}
        with _environment(environ):
            code, _stdout, stderr = self.run_main(self.capture_argv(tenant='unknown'))
            self.assertEqual(code, EXIT_REFUSED)
            self.assertIn('tenant registry', stderr)
            (self.root / 'registry.json.pending').touch()
            code, _stdout, stderr = self.run_main(self.capture_argv())
            self.assertEqual(code, EXIT_REFUSED)
            self.assertIn('tenant registry', stderr)
        self.assertEqual(self.runner.calls, [])
        self.assertFalse(self.work_root.exists())

    def test_capture_refuses_a_filestore_link_to_another_database(self):
        filestore = self.filestore()
        filestore.rmdir()
        other_store = self.root / 'another' / 'filestore' / 'liwan_scratch'
        other_store.mkdir(parents=True)
        filestore.symlink_to(other_store)
        environ = {**self.key_environment(), **self.registry_environment()}
        with _environment(environ):
            code, _stdout, stderr = self.run_main(self.capture_argv())
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('filestore', stderr)
        self.assertEqual(self.runner.calls, [])
        filestore.unlink()

    def test_capture_without_the_keyring_variables_is_a_refusal(self):
        with _environment(self.registry_environment(), clear=(KEYRING_ENVIRONMENT_VARIABLE, KEY_ID_ENVIRONMENT_VARIABLE)):
            code, _stdout, stderr = self.run_main(self.capture_argv())
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn(KEYRING_ENVIRONMENT_VARIABLE, stderr)
        self.assertEqual(FilesystemStore(self.root / 'cli-bucket').list(f'{TENANT}/'), [])
        self.assertFalse(self.work_root.exists())

    def control_plane_argv(self, *extra: str) -> list[str]:
        return [
            'capture', '--control-plane', '--kind', 'hourly', '--work-root', str(self.work_root),
            '--pg-dump', str(self.control_plane_source().pg_dump), '--db-name', 'liwan_control',
            '--store-root', str(self.root / 'cli-bucket'), '--now', STAMP, *extra,
        ]

    def test_capture_control_plane_needs_no_registry_and_no_data_dir(self):
        runner = Runner(self.postgres())
        self.runner = runner
        environ = self.key_environment()
        with _environment(environ, clear=(REGISTRY_ENVIRONMENT_VARIABLE,)):
            code, stdout, stderr = self.run_main(self.control_plane_argv())
        self.assertEqual((code, stderr), (EXIT_OK, ''))
        self.assertEqual(json.loads(stdout)['tenant'], CONTROL_PLANE_SOURCE)
        self.assertEqual(len(FilesystemStore(self.root / 'cli-bucket').list(f'{CONTROL_PLANE_SOURCE}/hourly/')), 3)

    def test_capture_control_plane_refuses_a_data_dir_or_a_missing_db_name(self):
        environ = self.key_environment()
        with _environment(environ):
            code, _stdout, stderr = self.run_main(self.control_plane_argv('--data-dir', str(self.root)))
            self.assertEqual(code, EXIT_REFUSED)
            self.assertIn('--data-dir', stderr)
            argv = self.control_plane_argv()
            del argv[argv.index('--db-name'):argv.index('--db-name') + 2]
            code, _stdout, stderr = self.run_main(argv)
            self.assertEqual(code, EXIT_REFUSED)
            self.assertIn('--db-name', stderr)
        self.assertEqual(self.runner.calls, [])

    def test_a_tenant_capture_refuses_a_db_name(self):
        environ = {**self.key_environment(), **self.registry_environment()}
        with _environment(environ):
            code, _stdout, stderr = self.run_main([*self.capture_argv(), '--db-name', 'liwan_scratch'])
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('--db-name', stderr)

    def test_explicit_db_name_and_filestore_are_refused_for_retention_kinds(self):
        source = self.source()
        other_store = self.root / 'data' / 'filestore' / 'liwan_other'
        other_store.mkdir(parents=True, exist_ok=True)
        environ = {**self.key_environment(), **self.registry_environment()}
        for kind in ('hourly', 'daily'):
            for tenant in (TENANT, 'gone'):
                argv = [
                    'capture', '--tenant', tenant, '--kind', kind,
                    '--work-root', str(self.work_root),
                    '--db-name', 'liwan_other', '--filestore', str(other_store),
                    '--pg-dump', str(source.pg_dump), '--store-root', str(self.root / 'cli-bucket'),
                    '--now', STAMP,
                ]
                with self.subTest(kind=kind, tenant=tenant), _environment(environ):
                    code, _stdout, stderr = self.run_main(argv)
                self.assertEqual(code, EXIT_REFUSED)
                self.assertIn('--kind candidate', stderr)
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(FilesystemStore(self.root / 'cli-bucket').list(f'{TENANT}/'), [])
        self.assertEqual(FilesystemStore(self.root / 'cli-bucket').list('gone/'), [])

    def test_candidate_capture_accepts_explicit_db_name_and_filestore_without_a_registry(self):
        source = self.source()
        argv = [
            'capture', '--tenant', TENANT, '--kind', 'candidate',
            '--work-root', str(self.work_root),
            '--db-name', source.db_name, '--filestore', str(self.filestore()),
            '--pg-dump', str(source.pg_dump), '--store-root', str(self.root / 'cli-bucket'),
            '--now', STAMP,
        ]
        environ = self.key_environment()
        with _environment(environ, clear=(REGISTRY_ENVIRONMENT_VARIABLE,)):
            code, stdout, stderr = self.run_main(argv)
        self.assertEqual((code, stderr), (EXIT_OK, ''))
        self.assertEqual(json.loads(stdout)['kind'], 'candidate')
        store = FilesystemStore(self.root / 'cli-bucket')
        self.assertEqual(len(store.list(f'{TENANT}/candidate/')), 3)
        self.assertIsNone(recover.latest_artifact(store, TENANT))

    def test_candidate_capture_refuses_incomplete_or_conflicting_source_flags(self):
        source = self.source()
        base = [
            'capture', '--tenant', TENANT, '--kind', 'candidate',
            '--work-root', str(self.work_root), '--pg-dump', str(source.pg_dump),
            '--store-root', str(self.root / 'cli-bucket'), '--now', STAMP,
        ]
        cases = (
            (['--filestore', str(self.filestore())], '--db-name'),
            (['--filestore', str(self.filestore()), '--db-name', source.db_name,
              '--data-dir', str(self.filestore().parent.parent)], '--data-dir'),
            (['--db-name', source.db_name], '--db-name'),
        )
        environ = self.key_environment()
        for extra, expected in cases:
            with self.subTest(extra=extra), _environment(environ, clear=(REGISTRY_ENVIRONMENT_VARIABLE,)):
                code, _stdout, stderr = self.run_main([*base, *extra])
            self.assertEqual(code, EXIT_REFUSED)
            self.assertIn(expected, stderr)
        self.assertEqual(self.runner.calls, [])

    def test_a_tenant_named_like_the_control_plane_cannot_write_its_prefix(self):
        source = self.source()
        registry = self.root / 'registry.json'
        registry.write_text(json.dumps({
            'schemaVersion': 1, 'snapshotRevision': 1, 'targets': [
                {'host': 'x.example', 'tenantId': CONTROL_PLANE_SOURCE, 'database': 'liwan_scratch',
                 'filestore': 'liwan_scratch', 'enabled': True, 'registryRevision': 1}]}), encoding='utf-8')
        environ = {**self.key_environment(),
                   REGISTRY_ENVIRONMENT_VARIABLE: str(registry)}
        with _environment(environ):
            code, _stdout, stderr = self.run_main(self.capture_argv(tenant=CONTROL_PLANE_SOURCE))
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('database-only', stderr)
        self.assertEqual(self.runner.calls, [])
        self.assertTrue(self.filestore().is_dir())

    def test_a_source_is_required_and_the_two_are_exclusive(self):
        work = ['--work-root', str(self.work_root)]
        for argv in (['prune', *work], ['prune', *work, '--tenant', TENANT, '--control-plane']):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                main(argv)

    def test_age_exits_three_when_the_control_plane_backup_is_stale(self):
        now = datetime.now(timezone.utc)
        self.capture_control_plane(captured_at=(now - timedelta(minutes=30)).isoformat())
        store_args = ['--store-root', str(self.root / 'bucket'), '--control-plane']
        code, stdout, _stderr = self.run_main(['age', *store_args])
        self.assertEqual((code, json.loads(stdout)['stale']), (EXIT_OK, False))
        later = (now + timedelta(hours=2)).isoformat()
        code, stdout, _stderr = self.run_main(['age', *store_args, '--now', later])
        self.assertEqual((code, json.loads(stdout)['source']), (EXIT_NOT_VERIFIED, CONTROL_PLANE_SOURCE))

    def test_prune_prints_its_report_as_json(self):
        self.put_artifact('hourly', datetime.fromisoformat(STAMP))
        with _environment(self.key_environment()):
            code, stdout, _stderr = self.run_main([
                'prune', '--tenant', TENANT, '--store-root', str(self.root / 'bucket'),
                '--work-root', str(self.work_root), '--now', '2026-11-09T00:00:00+00:00',
            ])
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(json.loads(stdout)['tenant'], TENANT)

    def test_a_refusal_exits_two_without_a_traceback(self):
        code, _stdout, stderr = self.run_main([
            'prune', '--tenant', '../escape', '--store-root', str(self.root / 'bucket'), '--work-root', str(self.work_root),
        ])
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('backup_pipeline:', stderr)


BUCKET_ENVIRON = {
    'LIWAN_BACKUP_S3_ENDPOINT': 'https://objectstorage.example.test',
    'LIWAN_BACKUP_S3_REGION': 'me-jeddah-1',
    'LIWAN_BACKUP_S3_BUCKET': 'liwan-backups',
}
CAPTURE_KEY_ENVIRON = {
    'LIWAN_BACKUP_S3_ACCESS_KEY': 'capture-access-synthetic',
    'LIWAN_BACKUP_S3_SECRET_KEY': 'capture-secret-synthetic',
}
PRUNE_KEY_ENVIRON = {
    'LIWAN_BACKUP_S3_PRUNE_ACCESS_KEY': 'prune-access-synthetic',
    'LIWAN_BACKUP_S3_PRUNE_SECRET_KEY': 'prune-secret-synthetic',
}


class TestBackupKeySplit(unittest.TestCase):
    """The capture key never deletes; the prune key is loaded by prune and purge alone."""

    def test_a_store_built_from_the_capture_key_refuses_delete_without_a_request(self):
        built = store_module.build_store(None, {**BUCKET_ENVIRON, **CAPTURE_KEY_ENVIRON})
        with mock.patch('deploy.s3_client.urlopen_transport') as transport, \
                self.assertRaises(StorageError):
            built.delete('tenant_a/hourly/x.dump.age')
        transport.assert_not_called()

    def test_the_capture_store_does_not_need_the_prune_key(self):
        store_module.build_store(None, {**BUCKET_ENVIRON, **CAPTURE_KEY_ENVIRON})

    def test_a_deleting_store_signs_with_the_prune_key_not_the_capture_key(self):
        sent = []

        def transport(request):
            sent.append(request)
            return 200, {'Content-Length': '1'}, b''

        environ = {**BUCKET_ENVIRON, **CAPTURE_KEY_ENVIRON, **PRUNE_KEY_ENVIRON}
        with mock.patch('deploy.s3_client.urlopen_transport', transport):
            store_module.build_store(None, environ, deleting=True).delete('tenant_a/hourly/x.dump.age')
        self.assertEqual([request.method for request in sent], ['HEAD', 'DELETE'])
        for request in sent:
            authorization = request.headers['authorization']
            self.assertIn('prune-access-synthetic/', authorization)
            self.assertNotIn('capture-access-synthetic', authorization)

    def test_a_deleting_store_has_no_fallback_to_the_capture_key(self):
        with self.assertRaises(StorageError) as caught:
            store_module.build_store(None, {**BUCKET_ENVIRON, **CAPTURE_KEY_ENVIRON}, deleting=True)
        self.assertIn('LIWAN_BACKUP_S3_PRUNE_ACCESS_KEY is required', str(caught.exception))

    def test_prune_and_purge_refuse_to_run_without_the_prune_key(self):
        environ = {**BUCKET_ENVIRON, **CAPTURE_KEY_ENVIRON}
        for argv in (['prune', '--tenant', TENANT, '--work-root', '/work'], ['purge', '--tenant', TENANT, '--settle-seconds', '0']):
            with self.subTest(command=argv[0]), mock.patch.dict(os.environ, environ, clear=True):
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr):
                    code = main(argv)
                self.assertEqual(code, EXIT_REFUSED)
                self.assertIn('LIWAN_BACKUP_S3_PRUNE_ACCESS_KEY is required', stderr.getvalue())

    def test_a_capture_command_does_not_load_the_prune_key(self):
        environ = {**BUCKET_ENVIRON, **PRUNE_KEY_ENVIRON}
        with mock.patch.dict(os.environ, environ, clear=True):
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = main(['age', '--tenant', TENANT])
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn('LIWAN_BACKUP_S3_ACCESS_KEY is required', stderr.getvalue())


class _ScriptedStore(FilesystemStore):
    """A filesystem store with seams: a list hook, a ghost key, a page cap and a delete that may do nothing."""

    def __init__(self, root, *, on_list=None, ghost=None, page=None, delete_is_noop=False, absent_is_success=False) -> None:
        super().__init__(root)
        self.on_list, self.ghost, self.page = on_list, ghost, page
        self.delete_is_noop, self.absent_is_success = delete_is_noop, absent_is_success
        self.list_calls = 0
        self.ghost_listed = False

    def list(self, prefix: str) -> list[str]:
        self.list_calls += 1
        if self.on_list is not None:
            self.on_list(self, self.list_calls)
        keys = super().list(prefix)
        if self.ghost is not None and not self.ghost_listed and keys:
            self.ghost_listed = True
            keys = sorted([*keys, self.ghost])
        return keys if self.page is None else keys[: self.page]

    def delete(self, key: str) -> None:
        if self.delete_is_noop:
            return
        if self.absent_is_success and not (self._root / key).is_file():
            return
        super().delete(key)


class TestPurgeTenant(PipelineCase):
    def put_tenant(self, tenant: str = TENANT, count: int = 2) -> list[str]:
        keys = []
        for index in range(count):
            prefix = artifact.artifact_prefix(tenant, 'hourly' if index % 2 == 0 else 'daily', datetime(2026, 11, 1 + index, tzinfo=timezone.utc))
            for name in (artifact.ARTIFACT_CIPHERTEXT_NAME, artifact.CHECKSUMS_NAME, artifact.MANIFEST_NAME):
                self.store.put(prefix + name, b'x')
                keys.append(prefix + name)
        return keys

    def purge(self, store=None, tenant: str = TENANT, settle: float = 30, sleeps=None) -> PurgeReport:
        sleeps = [] if sleeps is None else sleeps
        return purge_tenant(store or self.store, tenant, settle, sleep=sleeps.append)

    def test_every_object_of_the_tenant_goes_and_other_prefixes_stay(self):
        self.put_tenant()
        self.put_tenant('acme2')
        self.put_tenant('control-plane', 1)
        sleeps: list[float] = []
        report = self.purge(sleeps=sleeps)
        self.assertEqual(self.store.list(f'{TENANT}/'), [])
        self.assertEqual(len(self.store.list('acme2/')), 6)
        self.assertEqual(len(self.store.list('control-plane/')), 3)
        self.assertEqual((report.first_pass_deleted, report.second_pass_deleted, report.delete_errors, report.remaining), (6, 0, 0, 0))
        self.assertEqual(sleeps, [30])
        self.assertEqual(set(report.as_dict()), {'tenant', 'first_pass_deleted', 'second_pass_deleted', 'delete_errors', 'remaining'})

    def test_the_newest_backup_of_each_kind_does_not_survive_a_purge(self):
        self.put_artifact('hourly', datetime(2026, 11, 8, tzinfo=timezone.utc))
        self.put_artifact('daily', datetime(2026, 11, 8, tzinfo=timezone.utc))
        self.purge()
        self.assertEqual(self.store.list(f'{TENANT}/'), [])

    def test_an_empty_tenant_is_already_done(self):
        report = self.purge()
        self.assertEqual((report.first_pass_deleted, report.second_pass_deleted, report.remaining), (0, 0, 0))

    def test_a_second_run_changes_nothing(self):
        self.put_tenant()
        self.purge()
        self.assertEqual(self.purge().first_pass_deleted, 0)

    def test_a_key_removed_by_someone_else_before_its_delete_does_not_fail_the_purge(self):
        # The listing names a key that is already gone; this store raises when asked to delete it.
        self.put_tenant()
        ghost = f'{TENANT}/hourly/2026-11-09T000000Z/{artifact.MANIFEST_NAME}'
        store = _ScriptedStore(self.root / 'bucket', ghost=ghost)
        report = self.purge(store)
        self.assertEqual((report.delete_errors, report.remaining), (1, 0))
        self.assertEqual(store.list(f'{TENANT}/'), [])

    def test_a_store_that_treats_an_absent_key_as_success_is_handled(self):
        self.put_tenant()
        ghost = f'{TENANT}/hourly/2026-11-09T000000Z/{artifact.MANIFEST_NAME}'
        store = _ScriptedStore(self.root / 'bucket', ghost=ghost, absent_is_success=True)
        report = self.purge(store)
        self.assertEqual((report.delete_errors, report.remaining), (0, 0))
        self.assertEqual(report.first_pass_deleted, 7)

    def test_a_capture_that_uploads_during_the_settle_wait_is_removed_by_the_second_pass(self):
        self.put_tenant()
        late = artifact.artifact_prefix(TENANT, 'hourly', datetime(2026, 11, 14, tzinfo=timezone.utc)) + artifact.MANIFEST_NAME

        def upload_while_waiting(_seconds: float) -> None:
            self.store.put(late, b'late capture')

        report = purge_tenant(self.store, TENANT, 30, sleep=upload_while_waiting)
        self.assertEqual((report.first_pass_deleted, report.second_pass_deleted, report.remaining), (6, 1, 0))
        self.assertEqual(self.store.list(f'{TENANT}/'), [])

    def test_a_key_that_appears_after_the_second_pass_fails_the_purge(self):
        self.put_tenant()
        late = f'{TENANT}/hourly/2026-11-14T000000Z/{artifact.MANIFEST_NAME}'

        def upload_before_the_final_listing(store, call: int) -> None:
            # Calls: first pass 2, second pass 1, final listing 4th.
            if call == 4:
                FilesystemStore.put(store, late, b'too late')

        store = _ScriptedStore(self.root / 'bucket', on_list=upload_before_the_final_listing)
        with self.assertRaises(PurgeIncompleteError) as caught:
            self.purge(store)
        self.assertEqual(caught.exception.report.remaining, 1)
        self.assertEqual(store.list(f'{TENANT}/'), [late])

    def test_a_store_that_does_not_delete_fails_instead_of_looping(self):
        self.put_tenant()
        store = _ScriptedStore(self.root / 'bucket', delete_is_noop=True)
        with self.assertRaises(PurgeIncompleteError) as caught:
            self.purge(store)
        self.assertEqual(caught.exception.report.remaining, 6)
        self.assertLess(store.list_calls, 20)

    def test_a_prefix_larger_than_one_listing_page_is_emptied(self):
        self.put_tenant(count=7)
        store = _ScriptedStore(self.root / 'bucket', page=4)
        report = self.purge(store)
        self.assertEqual((report.first_pass_deleted, report.remaining), (21, 0))
        self.assertEqual(FilesystemStore.list(store, f'{TENANT}/'), [])

    def test_a_listing_that_names_a_foreign_key_is_refused_before_any_delete(self):
        class Foreign:
            deleted: list[str] = []

            def list(self, prefix: str) -> list[str]:
                return [f'{prefix}a', 'other/b']

            def delete(self, key: str) -> None:
                self.deleted.append(key)

        store = Foreign()
        with self.assertRaises(BackupError):
            purge_tenant(store, TENANT, 0, sleep=lambda _s: None)
        self.assertEqual(store.deleted, [])

    def test_an_id_the_registry_could_not_have_issued_is_refused_before_the_store_is_touched(self):
        class Untouchable:
            def list(self, prefix: str) -> list[str]:
                message = 'the store must not be listed'
                raise AssertionError(message)

            def delete(self, key: str) -> None:
                message = 'the store must not be written'
                raise AssertionError(message)

        for tenant in ('', 'a/b', 'acme/', '../x', '/acme', 'Acme', '1acme', '-acme', ' acme', 'acme ', 'a' * 64,
                       CONTROL_PLANE_SOURCE, None, 7, 'a b', 'acme\x00'):
            with self.subTest(tenant=tenant), self.assertRaises(BackupError):
                purge_tenant(Untouchable(), tenant, 0, sleep=lambda _s: None)

    def test_a_bad_settle_time_is_refused(self):
        for settle in (-1, float('nan'), float('inf'), 10**9, True, None, '5'):
            with self.subTest(settle=settle), self.assertRaises(BackupError):
                purge_tenant(self.store, TENANT, settle, sleep=lambda _s: None)

    def test_the_command_purges_and_prints_counts_only(self):
        keys = self.put_tenant()
        runner = Runner(self.postgres())
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(['purge', '--tenant', TENANT, '--settle-seconds', '0', '--store-root', str(self.root / 'bucket')], runner=runner)
        self.assertEqual(code, EXIT_OK)
        report = json.loads(stdout.getvalue())
        self.assertEqual((report['status'], report['first_pass_deleted'], report['remaining']), ('purged', len(keys), 0))
        self.assertNotIn(TENANT + '/', stdout.getvalue())

    def test_the_command_refuses_the_control_plane_source_and_a_slash(self):
        self.put_tenant('control-plane', 1)
        for tenant in (CONTROL_PLANE_SOURCE, 'a/b', ''):
            stdout, stderr = io.StringIO(), io.StringIO()
            with self.subTest(tenant=tenant), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = main(['purge', '--tenant', tenant, '--settle-seconds', '0', '--store-root', str(self.root / 'bucket')],
                               runner=Runner(self.postgres()))
            self.assertEqual(code, EXIT_REFUSED)
            self.assertIn('backup_pipeline:', stderr.getvalue())
        self.assertEqual(len(self.store.list('control-plane/')), 3)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            main(['purge', '--control-plane', '--tenant', TENANT])

    def test_the_command_exits_not_verified_when_objects_remain(self):
        self.put_tenant()
        stdout = io.StringIO()
        with mock.patch.object(store_module.s3_client, 'FilesystemStore', lambda root: _ScriptedStore(root, delete_is_noop=True)), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
            code = main(['purge', '--tenant', TENANT, '--settle-seconds', '0', '--store-root', str(self.root / 'bucket')],
                           runner=Runner(self.postgres()))
        self.assertEqual(code, EXIT_NOT_VERIFIED)
        self.assertEqual((json.loads(stdout.getvalue())['status'], json.loads(stdout.getvalue())['remaining']), ('incomplete', 6))


class _environment:
    """Set and clear environment variables for the duration of a test block."""

    def __init__(self, values, clear=()) -> None:
        self._values = dict(values)
        self._clear = tuple(clear)
        self._saved: dict[str, str | None] = {}

    def __enter__(self):
        for name in tuple(self._values) + self._clear:
            self._saved[name] = os.environ.get(name)
        for name in self._clear:
            os.environ.pop(name, None)
        os.environ.update(self._values)
        return self

    def __exit__(self, *_exception):
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        return False


class TestDump(PipelineCase):
    """The one ``pg_dump`` command line and the database names refused before it runs."""

    def test_the_argv_is_a_custom_format_serializable_snapshot_with_no_password(self):
        argv = build_pg_dump_argv(
            pg_dump=str(self.source().pg_dump),
            db_name='liwan_scratch',
            output_file=str(self.root / 'database.dump'),
            pg_host='127.0.0.1',
            pg_port='5432',
            pg_user='odoo',
        )
        self.assertEqual(argv[1:4], ['-Fc', '--serializable-deferrable', '--no-password'])
        self.assertEqual(argv[argv.index('-d') + 1], 'liwan_scratch')
        self.assertEqual(argv[argv.index('-f') + 1], str(self.root / 'database.dump'))
        self.assertEqual(
            (argv[argv.index('-h') + 1], argv[argv.index('-p') + 1], argv[argv.index('-U') + 1]),
            ('127.0.0.1', '5432', 'odoo'),
        )
        self.assertFalse({'--password', '-W'} & set(argv))
        self.assertNotIn('PGPASSWORD', ' '.join(argv))

    def test_a_live_looking_or_unsafe_database_name_is_refused(self):
        for name in ('odoo19', 'production', 'prod', 'postgres', 'template0', 'template1',
                     'acme_production', 'acme_prod_copy', '9acme', 'acme-1', ''):
            with self.subTest(name=name), self.assertRaises(BackupError):
                validate_db_name(name)
        self.assertEqual(validate_db_name('liwan_scratch'), 'liwan_scratch')

    def test_a_missing_pg_dump_binary_is_refused(self):
        with self.assertRaises(BackupError):
            build_pg_dump_argv(
                pg_dump=str(self.root / 'absent'), db_name='liwan_scratch',
                output_file=str(self.root / 'database.dump'),
            )

    def test_the_host_form_requires_an_absolute_output_file(self):
        command = str(self.source().pg_dump)
        with self.assertRaises(BackupError):
            build_pg_dump_argv(pg_dump=command, db_name='liwan_scratch')
        for target in (None, '', '-', 'database.dump'):
            with self.subTest(target=target), self.assertRaises(BackupError):
                build_pg_dump_argv(pg_dump=command, db_name='liwan_scratch', output_file=target)

    def test_the_container_form_names_the_command_without_requiring_it_locally_and_streams_the_archive(self):
        argv = build_pg_dump_argv(
            db_name='liwan_scratch', pg_host='db', pg_user='postgres', container=True,
        )
        self.assertEqual(argv, ['pg_dump', '-Fc', '--serializable-deferrable', '--no-password',
                                '-d', 'liwan_scratch', '-h', 'db', '-U', 'postgres'])
        explicit = build_pg_dump_argv(
            pg_dump='/usr/local/bin/pg_dump', db_name='liwan_scratch', container=True,
        )
        self.assertEqual(explicit[0], '/usr/local/bin/pg_dump')
        self.assertNotIn('-f', explicit)

    def test_the_container_form_refuses_any_output_file(self):
        for target in ('-', '', 'dump', '/tmp/out.dump', '/dev/stdout', '/dev/stderr', '/tmp/x/../y'):
            with self.subTest(target=target), self.assertRaises(BackupError):
                build_pg_dump_argv(db_name='liwan_scratch', output_file=target, container=True)

    def test_the_table_listing_is_one_pg_restore_argv_that_needs_no_database(self):
        self.pg_dump()
        dump, output = str(self.root / 'database.dump'), str(self.root / 'table.sql')
        argv = build_pg_restore_table_argv(
            pg_restore=str(self.root / 'pg_restore'), table='ir_attachment', dump_file=dump, output_file=output,
        )
        self.assertEqual(argv, [str(self.root / 'pg_restore'), '--data-only', '--schema=public',
                                '--table=ir_attachment', '-f', output, dump])
        self.assertEqual(pg_restore_beside(self.root / 'pg_dump'), self.root / 'pg_restore')
        self.assertEqual(
            build_pg_restore_table_argv(table='ir_module_module', container=True),
            ['pg_restore', '--data-only', '--schema=public', '--table=ir_module_module', '-f', '-'],
        )

    def test_the_table_listing_refuses_a_bad_table_a_relative_file_or_a_missing_binary(self):
        self.pg_dump()
        good = {'pg_restore': str(self.root / 'pg_restore'), 'table': 'ir_attachment',
                'dump_file': str(self.root / 'database.dump'), 'output_file': str(self.root / 'table.sql')}
        for change in ({'table': 'ir_attachment; DROP'}, {'table': 'public.ir_attachment'}, {'dump_file': 'database.dump'},
                       {'output_file': None}, {'pg_restore': str(self.root / 'absent')}, {'pg_restore': None}):
            with self.subTest(change=change), self.assertRaises(BackupError):
                build_pg_restore_table_argv(**{**good, **change})
        with self.assertRaises(BackupError):
            build_pg_restore_table_argv(table='ir_attachment', dump_file=good['dump_file'], container=True)
        with self.assertRaises(BackupError):
            build_pg_restore_table_argv(pg_restore='pg restore', table='ir_attachment', container=True)
        (self.root / 'pg_restore').unlink()
        with self.assertRaises(BackupError):
            pg_restore_beside(self.root / 'pg_dump')

    def test_copy_rows_reads_the_named_columns_and_keeps_null_apart_from_text(self):
        script = self.root / 'table.sql'
        script.write_text(copy_script('ir_attachment', ('id', '"name"', 'store_fname', 'checksum'), [
            (1, 'COPY public.ir_attachment (x) FROM stdin;', 'ab/cdef', 'a' * 40),
            (2, 'stored in the database', None, None),
            (3, '\\\\N', '', 'b' * 40),
        ]), encoding='utf-8')
        self.assertEqual(list(copy_rows(script, 'ir_attachment', ('store_fname', 'name'))), [
            ('ab/cdef', 'COPY public.ir_attachment (x) FROM stdin;'),
            (None, 'stored in the database'),
            ('', '\\\\N'),
        ])
        self.assertEqual(list(copy_rows(script, 'ir_attachment', ('checksum',)))[1], (None,))

    def test_copy_rows_refuses_a_missing_column_a_short_row_or_another_table(self):
        script = self.root / 'table.sql'
        script.write_text(copy_script('ir_attachment', ('id', 'store_fname'), [(1, 'ab/cdef')]), encoding='utf-8')
        with self.assertRaisesRegex(BackupError, 'columns'):
            list(copy_rows(script, 'ir_attachment', ('checksum',)))
        with self.assertRaisesRegex(BackupError, 'holds no complete'):
            list(copy_rows(script, 'ir_module_module', ('state',)))
        script.write_text(copy_script('ir_attachment', ('id', 'store_fname'), [(1,)]), encoding='utf-8')
        with self.assertRaisesRegex(BackupError, 'malformed'):
            list(copy_rows(script, 'ir_attachment', ('store_fname',)))

    def test_the_container_form_refuses_a_command_that_could_escape_the_shipped_line(self):
        for command in ('', ' pg_dump', 'pg dump', 'pg_dump; rm -rf /', '../pg_dump', '/usr/../pg_dump', 3):
            with self.subTest(command=command), self.assertRaises(BackupError):
                build_pg_dump_argv(pg_dump=command, db_name='liwan_scratch', container=True)


class TestSnapshot(PipelineCase):
    def attachment(self) -> Path:
        path = self.filestore() / 'ab' / 'cdef'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(ATTACHMENT_BYTES)
        return path

    def test_the_snapshot_manifest_pins_the_dump_and_the_object_half(self):
        self.attachment()
        payload = snapshot.snapshot(self.source(), self.root / 'snapshot', runner=self.runner)
        contents = bucket.tree_manifest(self.root / 'snapshot' / artifact.OBJECTS_DIRECTORY)
        self.assertEqual(payload['database_sha256'], hashlib.sha256(DUMP_BYTES).hexdigest())
        self.assertEqual(payload['contents_sha256'], contents.index_sha256)
        self.assertEqual(payload['contents_object_count'], 1)
        self.assertEqual(payload['contents_object_bytes'], len(ATTACHMENT_BYTES))
        self.assertEqual(
            (self.root / 'snapshot' / artifact.CONTENTS_MEMBER).read_bytes(), contents.index,
        )
        self.assertEqual(payload['consistency'], 'SNAPSHOT')
        self.assertFalse(payload['recovery_ready'])
        self.assertNotIn('quiesce', payload)

    def test_an_empty_bucket_has_the_empty_index_and_a_zero_count(self):
        payload = snapshot.snapshot(self.source(), self.root / 'snapshot', runner=self.runner)
        self.assertEqual(payload['contents_sha256'], hashlib.sha256(b'').hexdigest())
        self.assertEqual((payload['contents_object_count'], payload['contents_object_bytes']), (0, 0))
        self.assertEqual((self.root / 'snapshot' / artifact.CONTENTS_MEMBER).read_bytes(), b'')

    def test_the_index_follows_the_content_and_the_names(self):
        attachment = self.attachment()
        before = bucket.tree_manifest(self.filestore())
        attachment.write_bytes(b'a different payload')
        changed = bucket.tree_manifest(self.filestore())
        self.assertNotEqual(before.index_sha256, changed.index_sha256)
        self.assertEqual((before.object_count, changed.object_count), (1, 1))
        attachment.rename(self.filestore() / 'ab' / 'renamed')
        self.assertNotEqual(changed.index_sha256, bucket.tree_manifest(self.filestore()).index_sha256)

    def test_a_staged_snapshot_directory_that_exists_is_refused(self):
        destination = self.root / 'snapshot'
        destination.mkdir()
        with self.assertRaises(BackupError):
            snapshot.snapshot(self.source(), destination, runner=self.runner)
        self.assertEqual(list(destination.iterdir()), [])
        self.assertEqual(self.runner.calls, [])

    def test_a_dump_that_wrote_no_file_is_refused_and_copies_no_objects(self):
        self.attachment()
        with self.assertRaises(BackupError):
            snapshot.snapshot(
                self.source(), self.root / 'snapshot', runner=Runner(self.postgres(writes=False)),
            )
        self.assertFalse((self.root / 'snapshot' / artifact.MANIFEST_NAME).exists())
        self.assertFalse((self.root / 'snapshot' / artifact.CONTENTS_MEMBER).exists())

    def referencing(self, *rows):
        """Fake clients whose dump holds exactly these ``(store_fname, payload)`` attachment rows."""
        return self.postgres(attachments=lambda: [
            (index, 'row', store_fname, len(payload), hashlib.sha1(payload).hexdigest())
            for index, (store_fname, payload) in enumerate(rows, 1)
        ])

    def refused_snapshot(self, runner, pattern: str = 'refused after 3 attempts') -> BackupError:
        with self.assertRaisesRegex(BackupError, pattern) as refused:
            snapshot.snapshot(self.source(), self.root / 'snapshot', runner=runner)
        self.assertFalse((self.root / 'snapshot' / artifact.MANIFEST_NAME).exists())
        self.assertEqual([path.name for path in self.root.iterdir() if path.name.startswith('references-')], [])
        return refused.exception

    def test_only_what_the_dump_references_is_copied(self):
        self.attachment()
        orphan = self.filestore() / 'zz' / 'orphan'
        orphan.parent.mkdir()
        orphan.write_bytes(b'written after the snapshot, or left by a deleted row')
        runner = Runner(self.referencing(('ab/cdef', ATTACHMENT_BYTES)))
        payload = snapshot.snapshot(self.source(), self.root / 'snapshot', runner=runner)
        self.assertEqual(payload['contents_object_count'], 1)
        self.assertEqual(
            sorted(path.name for path in (self.root / 'snapshot').iterdir()),
            sorted([artifact.DATABASE_MEMBER, artifact.CONTENTS_MEMBER, artifact.OBJECTS_DIRECTORY,
                    artifact.MANIFEST_NAME]),
        )
        self.assertFalse((self.root / 'snapshot' / artifact.OBJECTS_DIRECTORY / 'zz').exists())
        self.assertEqual([path.name for path in self.root.iterdir() if path.name.startswith('references-')], [])

    def test_the_references_come_from_the_dump_through_its_own_pg_restore(self):
        self.attachment()
        snapshot.snapshot(self.source(), self.root / 'snapshot', runner=self.runner)
        dump = str(self.root / 'snapshot' / artifact.DATABASE_MEMBER)
        calls = self.runner.calls_to('pg_restore')
        self.assertEqual([call[0] for call in calls], [str(self.root / 'pg_restore')] * 3)
        self.assertEqual([call[1:4] for call in calls], [
            ['--data-only', '--schema=public', '--table=ir_module_module'],
            ['--data-only', '--schema=public', '--table=ir_attachment'],
            ['--data-only', '--schema=public', '--table=fs_storage'],
        ])
        self.assertTrue(all(call[-1] == dump for call in calls))
        self.assertFalse(any(flag in call for call in calls for flag in ('-d', '-h', '-U')))

    def test_two_rows_that_share_one_object_are_one_object(self):
        self.attachment()
        runner = Runner(self.referencing(('ab/cdef', ATTACHMENT_BYTES), ('ab/cdef', ATTACHMENT_BYTES)))
        payload = snapshot.snapshot(self.source(), self.root / 'snapshot', runner=runner)
        self.assertEqual(payload['contents_object_count'], 1)

    def test_two_rows_that_name_one_object_with_different_bytes_are_refused(self):
        self.attachment()
        runner = Runner(self.referencing(('ab/cdef', ATTACHMENT_BYTES), ('ab/cdef', b'another payload')))
        self.refused_snapshot(runner, 'one object with different bytes')
        self.assertEqual(len(runner.calls_to('pg_dump')), 1)

    def test_a_missing_referenced_object_writes_no_manifest_after_three_dumps(self):
        self.attachment()
        runner = Runner(self.referencing(('ab/cdef', ATTACHMENT_BYTES), ('cd/lost', b'gone')))
        refused = self.refused_snapshot(runner)
        self.assertIn('1 referenced object(s) missing and 0 altered', str(refused))
        self.assertNotIn('cd/lost', str(refused))
        self.assertEqual(len(runner.calls_to('pg_dump')), snapshot.CAPTURE_ATTEMPTS)
        self.assertFalse((self.root / 'snapshot').exists())

    def test_an_altered_referenced_object_writes_no_manifest(self):
        self.attachment()
        for label, recorded in (('bytes', b'ATTACHMENT PAYLOAD'), ('size', b'longer than the file')):
            with self.subTest(changed=label):
                refused = self.refused_snapshot(Runner(self.referencing(('ab/cdef', recorded))))
                self.assertIn('0 referenced object(s) missing and 1 altered', str(refused))

    def test_a_key_lost_after_the_first_dump_succeeds_on_a_new_dump(self):
        """The row was deleted after the snapshot and the store collected the file: the next dump has no such row."""
        self.attachment()
        dumps = []

        def rows():
            lost = [(2, 'deleted', 'cd/collected', 4, hashlib.sha1(b'gone').hexdigest())] if len(dumps) == 1 else []
            return [(1, 'kept', 'ab/cdef', len(ATTACHMENT_BYTES), hashlib.sha1(ATTACHMENT_BYTES).hexdigest()), *lost]

        clients = self.postgres(attachments=rows)

        def numbered(argv, **kwargs):
            if Path(argv[0]).name == 'pg_dump':
                dumps.append(len(dumps) + 1)
                Path(argv[argv.index('-f') + 1]).write_bytes(DUMP_BYTES + str(len(dumps)).encode())
                return Completed()
            return clients(argv, **kwargs)

        payload = snapshot.snapshot(self.source(), self.root / 'snapshot', runner=Runner(numbered))
        self.assertEqual(dumps, [1, 2])
        self.assertEqual(payload['database_sha256'], hashlib.sha256(DUMP_BYTES + b'2').hexdigest())
        self.assertEqual(payload['contents_object_count'], 1)
        self.assertEqual((self.root / 'snapshot' / artifact.DATABASE_MEMBER).read_bytes(), DUMP_BYTES + b'2')

    def test_a_dump_with_a_module_mid_transition_is_refused_at_once(self):
        self.attachment()
        for state in ('to install', 'to upgrade', 'to remove'):
            with self.subTest(state=state):
                runner = Runner(self.postgres(modules=(('base', 'installed'), ('liwan_crm', state))))
                self.refused_snapshot(runner, 'mid-transition')
                self.assertEqual(len(runner.calls_to('pg_dump')), 1)
                self.assertEqual(len(runner.calls_to('pg_restore')), 1)
                self.assertFalse((self.root / 'snapshot' / artifact.OBJECTS_DIRECTORY).exists())
                shutil.rmtree(self.root / 'snapshot')

    def test_a_listing_cut_short_or_without_the_table_is_refused(self):
        self.attachment()
        complete = self.postgres()

        def truncated(argv, **kwargs):
            done = complete(argv, **kwargs)
            if '--table=ir_attachment' in argv:
                target = Path(argv[argv.index('-f') + 1])
                target.write_text(target.read_text(encoding='utf-8').split('\\.')[0], encoding='utf-8')
            return done

        def absent(argv, **kwargs):
            done = complete(argv, **kwargs)
            if Path(argv[0]).name == 'pg_restore':
                Path(argv[argv.index('-f') + 1]).write_text('-- PostgreSQL database dump\n', encoding='utf-8')
            return done

        for handler in (truncated, absent):
            with self.subTest(handler=handler.__name__):
                self.refused_snapshot(Runner(handler), 'holds no complete')
                shutil.rmtree(self.root / 'snapshot')

    def test_a_failed_pg_restore_is_refused(self):
        complete = self.postgres()

        def failing(argv, **kwargs):
            return Completed(returncode=1) if Path(argv[0]).name == 'pg_restore' else complete(argv, **kwargs)

        self.refused_snapshot(Runner(failing), 'pg_restore failed')

    def test_a_stored_attachment_without_a_checksum_or_with_a_bucket_reference_is_refused(self):
        self.attachment()
        sha1 = hashlib.sha1(ATTACHMENT_BYTES).hexdigest()
        for label, row in (
            ('no checksum', (1, 'row', 'ab/cdef', len(ATTACHMENT_BYTES), None)),
            ('no size', (1, 'row', 'ab/cdef', None, sha1)),
            ('not a sha1', (1, 'row', 'ab/cdef', len(ATTACHMENT_BYTES), 'A' * 40)),
            ('bucket shape', (1, 'row', 'tenant_s3://ab/cdef', len(ATTACHMENT_BYTES), sha1)),
            ('leaves the root', (1, 'row', '../liwan_other/ab/cdef', len(ATTACHMENT_BYTES), sha1)),
        ):
            with self.subTest(row=label):
                runner = Runner(self.postgres(attachments=lambda row=row: [row]))
                self.refused_snapshot(runner, '.')
                self.assertEqual(len(runner.calls_to('pg_dump')), 1)
                shutil.rmtree(self.root / 'snapshot')

    def test_a_file_stored_in_a_row_is_never_held_in_memory(self):
        script = self.root / 'ir_attachment.sql'
        with script.open('w') as handle:
            handle.write('COPY public.ir_attachment (id, db_datas, store_fname) FROM stdin;\n1\t')
            for _ in range(64):
                handle.write('f' * 1024 * 1024)
            handle.write('\tab/cdef\n2\t\\N\tab/other\n\\.\n')
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        self.assertEqual(list(copy_rows(script, 'ir_attachment', ('id', 'store_fname'))), [('1', 'ab/cdef'), ('2', 'ab/other')])
        self.assertLess(tracemalloc.get_traced_memory()[1], 16 * 1024 * 1024)

    def test_a_copy_field_the_capture_reads_is_never_silently_truncated(self):
        script = self.root / 'fs_storage.sql'
        wanted = 'x' * 5000
        script.write_text(copy_script('fs_storage', ('id', 'options'), [(1, wanted)]))
        with self.assertRaisesRegex(BackupError, 'oversized'):
            list(copy_rows(script, 'fs_storage', ('options',)))

    def test_large_unused_storage_field_is_streamed_without_holding_the_script(self):
        from deploy.backup.tenant_storage import storage_rows_from_dump

        script = self.root / 'fs_storage.sql'
        with script.open('w') as handle:
            handle.write('COPY public.fs_storage (code, protocol, directory_path, options, eval_options_from_env, name) FROM stdin;\n')
            handle.write('tenant_files\ts3\tliwan-bucket\t{}\tf\t')
            for _ in range(32):
                handle.write('x' * 1024 * 1024)
            handle.write('\n\\.\n')
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        self.assertEqual(storage_rows_from_dump(script), [('tenant_files', 's3', 'liwan-bucket', '{}', 'f')])
        self.assertLess(tracemalloc.get_traced_memory()[1], 16 * 1024 * 1024)

    def test_a_capture_that_waits_on_its_database_is_ended_at_the_ceiling_under_its_own_name(self):
        def hanging(argv, **kwargs):
            if Path(argv[0]).name == 'psql':
                time.sleep(30)
            return self.postgres()(argv, **kwargs)

        stdout = io.StringIO()
        with mock.patch.object(watch, 'CEILING_FLOOR_SECONDS', 0.5), _environment(self.key_environment()), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
            code = main(['capture', '--tenant', TENANT, '--kind', 'candidate', '--db-name', 'liwan_scratch', '--filestore', str(self.filestore()),
                         '--store-root', str(self.root / 'bucket'), '--work-root', str(self.work_root), '--pg-dump', str(self.pg_dump())],
                        runner=Runner(hanging))
        self.assertEqual((code, json.loads(stdout.getvalue())), (EXIT_REFUSED, {'status': 'refused', 'reason': 'stage_ceiling'}))

    def test_a_workspace_on_object_storage_is_refused_under_its_own_name(self):
        sha1 = hashlib.sha1(ATTACHMENT_BYTES).hexdigest()
        row = (1, 'row', 'tenant_s3://ab/cdef', len(ATTACHMENT_BYTES), sha1)
        self.filestore()
        stdout, stderr = io.StringIO(), io.StringIO()
        with _environment(self.key_environment()), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(['capture', '--tenant', TENANT, '--kind', 'candidate', '--db-name', 'liwan_scratch', '--filestore', str(self.filestore()),
                         '--store-root', str(self.root / 'bucket'), '--work-root', str(self.work_root), '--pg-dump', str(self.pg_dump())],
                        runner=Runner(self.postgres(attachments=lambda: [row])))
        self.assertEqual((code, json.loads(stdout.getvalue())), (EXIT_OBJECT_STORAGE, {'status': 'refused', 'reason': 'object_storage_unsupported'}))
        self.assertIn('object storage', stderr.getvalue())

    def test_a_referenced_link_or_special_file_is_not_an_object_and_is_refused(self):
        filestore = self.filestore()
        links = filestore / 'ab'
        links.mkdir()
        (links / 'external').symlink_to('/etc/hosts')
        (links / 'dangling').symlink_to(self.root / 'missing')
        (filestore / 'cd').symlink_to(self.root, target_is_directory=True)
        os.mkfifo(links / 'pipe')
        for key in ('ab/external', 'ab/dangling', 'cd/pg_dump', 'ab/pipe'):
            with self.subTest(key=key):
                refused = self.refused_snapshot(Runner(self.referencing((key, b''))))
                self.assertIn('1 referenced object(s) missing', str(refused))

    def test_an_injected_transport_replaces_the_host_clients(self):
        self.attachment()
        clients = self.postgres()

        class Transport:
            def dump(self, db_name, target):
                clients(['pg_dump', '-d', db_name, '-f', str(target)])

            def database_bytes(self, db_name):
                return DATABASE_BYTES

            def table_data(self, dump, table, target):
                clients(['pg_restore', f'--table={table}', '-f', str(target), str(dump)])

        store = bucket.DirectoryBucket(self.filestore())
        payload = snapshot.snapshot(
            CaptureSource(db_name='liwan_scratch', bucket=store, transport=Transport()),
            self.root / 'snapshot', runner=Runner(),
        )
        self.assertEqual(payload['contents_object_count'], 1)
        for source in (
            CaptureSource(db_name='liwan_scratch', bucket=store),
            CaptureSource(db_name='liwan_scratch', bucket=store, pg_dump=self.pg_dump(), transport=Transport()),
        ):
            with self.assertRaisesRegex(BackupError, 'exactly one'):
                snapshot.snapshot(source, self.root / 'other', runner=Runner())

    def test_a_workspace_the_work_disk_cannot_hold_is_refused_before_the_dump(self):
        runner = Runner(fake_pg_dump(database_bytes=shutil.disk_usage(self.root).free))
        with self.assertRaisesRegex(StorageInsufficientError, '^storage_insufficient$'):
            snapshot.snapshot(self.source(), self.root / 'snapshot', runner=runner)
        self.assertEqual(runner.calls_to('pg_dump'), [])
        with self.assertRaisesRegex(BackupError, 'did not report its size'):
            snapshot.snapshot(self.source(), self.root / 'snapshot', runner=Runner(fake_pg_dump(database_bytes='ERROR')))

    def test_rows_that_state_more_than_the_disk_holds_refuse_the_capture_before_the_first_object(self):
        self.attachment()
        row = (1, 'row', 'ab/cdef', shutil.disk_usage(self.root).free, hashlib.sha1(ATTACHMENT_BYTES).hexdigest())
        with mock.patch.object(bucket.DirectoryBucket, 'get_files', side_effect=AssertionError('copied')), \
                self.assertRaises(StorageInsufficientError):
            snapshot.snapshot(self.source(), self.root / 'snapshot', runner=Runner(fake_pg_dump(attachments=lambda: [row])))

    def test_the_size_is_asked_outside_the_tenant_database(self):
        snapshot.snapshot(self.source(), self.root / 'snapshot', runner=self.runner)
        (argv,) = self.runner.calls_to('psql')
        self.assertEqual(argv[argv.index('-d') + 1], 'postgres')
        self.assertEqual(argv[-1], "SELECT pg_catalog.pg_database_size('liwan_scratch')")

    def test_a_disk_that_cannot_hold_the_artifact_refuses_the_fetch_before_the_download(self):
        self.attachment()
        self.capture()
        ref = recover.latest_artifact(self.store, TENANT)
        usage = shutil.disk_usage(self.root)
        with mock.patch.object(disk_space.shutil, 'disk_usage', return_value=usage._replace(free=disk_space.STORAGE_RESERVE_BYTES)), \
                mock.patch.object(FilesystemStore, 'get_file', side_effect=AssertionError('downloaded')), \
                self.assertRaises(StorageInsufficientError):
            recover.fetch_artifact(self.store, ref, self.root / 'fetched', keyring=self.keyring, runner=self.runner)
        self.assertFalse((self.root / 'fetched').exists())

    def test_a_live_filestore_is_not_walked_before_the_copy(self):
        """Odoo may be writing: a link or a pipe nothing references is not this capture's concern."""
        filestore = self.filestore()
        (filestore / 'ab').mkdir()
        (filestore / 'ab' / 'external').symlink_to('/etc/hosts')
        os.mkfifo(filestore / 'ab' / 'pipe')
        self.assertEqual(validate_filestore(filestore, 'liwan_scratch'), filestore)
        payload = snapshot.snapshot(self.source(), self.root / 'snapshot', runner=self.runner)
        self.assertEqual(payload['contents_object_count'], 0)

    def test_a_symlinked_filestore_root_is_refused(self):
        filestore = self.filestore()
        moved = self.root / 'elsewhere' / 'liwan_scratch'
        moved.parent.mkdir()
        filestore.rename(moved)
        filestore.symlink_to(moved, target_is_directory=True)
        with self.assertRaisesRegex(BackupError, 'must not be a symlink'):
            validate_filestore(filestore, 'liwan_scratch')


class TestLock(PipelineCase):
    """One backup per database: an exclusive lock in a private directory of this test's own."""

    DB = 'customerdb'

    def setUp(self) -> None:
        super().setUp()
        self.locks.mkdir(mode=0o700)

    def lock_path(self) -> Path:
        return self.locks / f'{self.DB}.lock'

    def test_a_second_concurrent_run_for_the_same_database_is_refused(self):
        with database_lock(self.DB):
            with self.assertRaisesRegex(BackupBusyError, f'another backup of database {self.DB} is already running'):
                with database_lock(self.DB):
                    pass

    def test_a_run_is_allowed_again_after_the_lock_was_released(self):
        with database_lock(self.DB):
            pass
        with database_lock(self.DB):
            pass

    def test_the_lock_is_released_when_the_run_fails(self):
        with self.assertRaises(BackupError):
            snapshot.snapshot(
                self.source(), self.root / 'first', runner=Runner(self.postgres(writes=False)),
            )
        self.assertTrue(snapshot.snapshot(self.source(), self.root / 'second', runner=self.runner))

    def test_the_lock_is_released_when_the_run_raises_unexpectedly(self):
        message = 'pg_dump could not start'

        def runner(_argv, **_kwargs):
            raise RuntimeError(message)

        with self.assertRaises(RuntimeError):
            snapshot.snapshot(self.source(), self.root / 'first', runner=runner)
        self.assertTrue(snapshot.snapshot(self.source(), self.root / 'second', runner=self.runner))

    def test_another_database_is_not_blocked(self):
        other = CaptureSource(
            db_name='otherdb', bucket=bucket.DirectoryBucket(self.filestore()), pg_dump=self.source().pg_dump,
        )
        with database_lock(self.DB):
            self.assertTrue(snapshot.snapshot(other, self.root / 'other', runner=self.runner))

    def test_a_lock_held_by_another_process_refuses_the_run(self):
        holder = subprocess.Popen(
            [sys.executable, '-B', '-c',
             'import sys; sys.path.insert(0, sys.argv[1]); '
             'import deploy.backup.lock as lock; '
             'held = lock.database_lock(sys.argv[2]); held.__enter__(); '
             'print("locked", flush=True); sys.stdin.read()',
             str(Path(lock_module.__file__).parents[2]), self.DB],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )
        try:
            self.assertEqual(holder.stdout.readline().strip(), 'locked')
            with self.assertRaisesRegex(BackupError, 'already running'):
                with database_lock(self.DB):
                    pass
        finally:
            holder.communicate()

    def test_the_command_line_yields_to_a_running_capture_with_exit_75_and_its_word(self):
        source = self.source()
        argv = [
            'capture', '--tenant', TENANT, '--kind', 'candidate', '--work-root', str(self.work_root),
            '--db-name', source.db_name, '--filestore', str(self.filestore()),
            '--pg-dump', str(source.pg_dump), '--store-root', str(self.root / 'bucket'),
        ]
        stdout, stderr = io.StringIO(), io.StringIO()
        with database_lock(source.db_name), mock.patch('sys.stdout', stdout), mock.patch('sys.stderr', stderr), \
                _environment(self.key_environment()):
            code = main(argv, runner=self.runner)
        self.assertEqual(code, EXIT_HELD)
        self.assertEqual(json.loads(stdout.getvalue()), {'status': 'refused', 'reason': BackupBusyError.CODE})
        self.assertIn('already running', stderr.getvalue())
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(FilesystemStore(self.root / 'bucket').list(f'{TENANT}/'), [])

    def test_the_lock_file_is_created_0644_whatever_the_umask(self):
        previous = os.umask(0o077)
        try:
            with database_lock(self.DB):
                pass
        finally:
            os.umask(previous)
        self.assertEqual(self.lock_path().stat().st_mode & 0o777, 0o644)

    def test_a_read_only_lock_file_left_behind_is_lockable_again(self):
        with database_lock(self.DB):
            pass
        self.lock_path().chmod(0o444)
        with database_lock(self.DB):
            with self.assertRaisesRegex(BackupError, 'already running'):
                with database_lock(self.DB):
                    pass
        self.assertEqual(self.lock_path().stat().st_mode & 0o777, 0o444)

    def test_a_lock_file_that_cannot_be_opened_is_an_explicit_error(self):
        with mock.patch('deploy.backup.lock.os.open', side_effect=PermissionError(13, 'Permission denied')):
            with self.assertRaisesRegex(BackupError, 'cannot open the backup lock .*Permission denied'):
                with database_lock(self.DB):
                    pass

    def test_a_fifo_in_place_of_the_lock_file_is_refused_without_hanging(self):
        os.mkfifo(self.lock_path())
        with self.assertRaisesRegex(BackupError, 'not a regular file'):
            with database_lock(self.DB):
                pass

    def test_a_symlink_in_place_of_the_lock_file_is_refused(self):
        target = self.root / 'elsewhere'
        target.write_text('x', encoding='utf-8')
        self.lock_path().symlink_to(target)
        with self.assertRaisesRegex(BackupError, 'cannot open the backup lock'):
            with database_lock(self.DB):
                pass


class TestLockDirectory(PipelineCase):
    def test_the_default_is_one_fixed_directory_under_run_and_needs_no_temporary_directory(self):
        self.assertEqual(DEFAULT_LOCK_DIR, Path('/run') / LOCK_DIR_NAME)
        self.assertFalse(hasattr(lock_module, 'tempfile'))

    def test_the_variable_names_the_directory_and_it_is_created_private(self):
        directory = lock_directory({LOCK_DIR_ENV: str(self.locks)})
        self.assertEqual(directory, self.locks)
        self.assertEqual(directory.stat().st_mode & 0o777, 0o700)

    def test_an_unset_variable_uses_the_default_directory(self):
        with mock.patch.object(lock_module, 'DEFAULT_LOCK_DIR', self.root / LOCK_DIR_NAME):
            self.assertEqual(lock_directory({}), self.root / LOCK_DIR_NAME)

    def test_an_unusable_default_is_refused_naming_the_variable_and_nothing_falls_back(self):
        missing = self.root / 'no-parent' / LOCK_DIR_NAME
        with mock.patch.object(lock_module, 'DEFAULT_LOCK_DIR', missing):
            with self.assertRaisesRegex(BackupError, f'cannot use the backup lock directory .*{LOCK_DIR_ENV}'):
                lock_directory({})
        self.assertFalse(missing.parent.exists())

    def test_a_relative_directory_is_refused(self):
        with self.assertRaisesRegex(BackupError, f'{LOCK_DIR_ENV} must be an absolute path'):
            lock_directory({LOCK_DIR_ENV: 'locks'})

    def test_a_directory_that_is_a_symlink_is_refused(self):
        (self.root / 'real').mkdir()
        self.locks.symlink_to(self.root / 'real', target_is_directory=True)
        with self.assertRaisesRegex(BackupError, 'not a directory owned by this user'):
            lock_directory({LOCK_DIR_ENV: str(self.locks)})

    def test_a_directory_that_another_user_could_write_into_is_refused(self):
        self.locks.mkdir()
        for mode in (0o770, 0o707):
            with self.subTest(mode=oct(mode)):
                self.locks.chmod(mode)
                with self.assertRaisesRegex(BackupError, f'without group or other write access.*{LOCK_DIR_ENV}'):
                    lock_directory({LOCK_DIR_ENV: str(self.locks)})

    def test_a_directory_owned_by_someone_else_is_refused(self):
        self.locks.mkdir(mode=0o700)
        with mock.patch('deploy.backup.lock.os.geteuid', return_value=os.geteuid() + 1):
            with self.assertRaisesRegex(BackupError, 'not a directory owned by this user'):
                lock_directory({LOCK_DIR_ENV: str(self.locks)})


class Clock:
    """A monotonic clock a fake sleep advances, so a wait of minutes runs in no time."""

    def __init__(self, on_sleep=None) -> None:
        self.now, self.sleeps, self.on_sleep = 0.0, [], on_sleep

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
        if self.on_sleep:
            self.on_sleep(len(self.sleeps))


class TestReleaseHold(PipelineCase):
    """A release holds every database; a capture yields to it, and it waits (bounded) for a running capture."""

    DB = 'customerdb'

    def setUp(self) -> None:
        super().setUp()
        self.hold = ReleaseHold(lock_directory())
        self.addCleanup(self.hold.release)

    def acquire(self, databases, *, wait: float = 5, clock: Clock | None = None):
        clock = clock or Clock()
        return self.hold.acquire(databases, wait_seconds=wait, clock=clock, sleep=clock.sleep)

    def capture_argv(self, source: CaptureSource) -> list[str]:
        return [
            'capture', '--tenant', TENANT, '--kind', 'candidate', '--work-root', str(self.work_root),
            '--db-name', source.db_name, '--filestore', str(self.filestore()),
            '--pg-dump', str(source.pg_dump), '--store-root', str(self.root / 'bucket'),
        ]

    def test_a_capture_that_meets_the_hold_yields_and_writes_nothing(self):
        self.assertEqual(self.acquire([self.DB]), [])
        with self.assertRaisesRegex(BackupHeldError, f'held by a release: {self.DB}'):
            with database_lock(self.DB):
                self.fail('the capture must not start')

    def test_the_command_line_yields_with_exit_75_one_stderr_line_and_empty_stdout(self):
        source = self.source()
        self.assertEqual(self.acquire([source.db_name]), [])
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch('sys.stdout', stdout), mock.patch('sys.stderr', stderr), \
                _environment(self.key_environment()):
            code = main(self.capture_argv(source), runner=self.runner)
        self.assertEqual(code, EXIT_HELD)
        self.assertEqual(EXIT_HELD, 75)
        self.assertEqual(stderr.getvalue(), f'backup_pipeline: held by a release: {source.db_name}\n')
        self.assertEqual(stdout.getvalue(), '')
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(FilesystemStore(self.root / 'bucket').list(f'{TENANT}/'), [])
        self.assertFalse(self.work_root.exists() and any(self.work_root.iterdir()))

    def test_a_capture_runs_again_once_the_hold_is_released(self):
        self.acquire([self.DB])
        self.hold.release()
        with database_lock(self.DB):
            pass

    def test_a_hold_on_one_database_does_not_stop_another(self):
        self.acquire([self.DB])
        with database_lock('otherdb'):
            pass

    def test_a_release_that_meets_a_running_capture_waits_then_names_the_busy_database(self):
        clock = Clock()
        with database_lock(self.DB):
            busy = self.acquire([self.DB], wait=3, clock=clock)
        self.assertEqual(busy, [self.DB])
        self.assertEqual(sum(clock.sleeps), 3)
        with database_lock(self.DB):  # nothing stayed held
            pass

    def test_a_release_whose_wait_is_bounded_by_the_published_constant(self):
        self.assertEqual(BACKUP_HOLD_WAIT_SECONDS, 600)

    def test_a_refusal_drops_every_database_it_had_taken(self):
        with database_lock('busydb'):
            busy = self.acquire([self.DB, 'busydb'], wait=2)
            self.assertEqual(busy, ['busydb'])
            with database_lock(self.DB):  # the first one was dropped again
                pass
            with self.assertRaises(BackupError):
                self.hold.require(self.DB)

    def test_a_capture_that_ends_inside_the_bound_lets_the_release_take_the_hold(self):
        capture = database_lock(self.DB)
        capture.__enter__()
        clock = Clock(on_sleep=lambda count: capture.__exit__(None, None, None) if count == 2 else None)
        self.assertEqual(self.acquire([self.DB], wait=10, clock=clock), [])
        self.assertEqual(len(clock.sleeps), 2)
        self.hold.require(self.DB)

    def test_a_second_acquire_keeps_what_is_held_and_takes_the_rest(self):
        self.acquire([self.DB])
        self.assertEqual(self.acquire([self.DB, 'otherdb']), [])
        self.hold.require(self.DB)
        self.hold.require('otherdb')

    def test_require_refuses_a_database_that_is_not_held(self):
        with self.assertRaisesRegex(BackupError, f'hold on database {self.DB} is not held'):
            self.hold.require(self.DB)

    def test_a_deleted_hold_file_is_a_lost_hold(self):
        self.acquire([self.DB])
        (self.locks / f'{self.DB}.hold').unlink()
        with self.assertRaisesRegex(BackupError, 'is not held'):
            self.hold.require(self.DB)

    def test_a_replaced_hold_file_is_a_lost_hold(self):
        self.acquire([self.DB])
        path = self.locks / f'{self.DB}.hold'
        path.unlink()
        path.write_text('', encoding='utf-8')
        with self.assertRaisesRegex(BackupError, 'is not held'):
            self.hold.require(self.DB)

    def test_a_lock_file_that_cannot_be_used_drops_every_hold_already_taken(self):
        self.acquire(['firstdb'])
        (self.locks / 'seconddb.hold').symlink_to(self.root / 'elsewhere')  # open_lock_file refuses a link
        with self.assertRaisesRegex(BackupError, 'cannot open the backup lock'):
            self.acquire(['otherdb', 'seconddb'])
        for name in ('firstdb', 'otherdb'):
            with database_lock(name):  # nothing stayed held
                pass
        with self.assertRaisesRegex(BackupError, 'is not held'):
            self.hold.require('firstdb')

    def test_a_descriptor_passed_in_for_a_hold_nobody_holds_makes_the_caller_the_holder(self):
        descriptor = lock_module.open_lock_file(self.locks / f'{self.DB}.hold')
        self.addCleanup(os.close, descriptor)
        with mock.patch.dict(os.environ, {lock_module.RELEASE_HOLD_FD_ENV: str(descriptor)}):
            with database_lock(self.DB):
                other = ReleaseHold(self.locks)
                self.addCleanup(other.release)
                self.assertEqual(other.acquire([self.DB], wait_seconds=0), [self.DB])  # a release cannot take it meanwhile

    def test_a_descriptor_for_a_hold_another_description_holds_is_no_bypass(self):
        self.acquire([self.DB])
        forged = lock_module.open_lock_file(self.locks / f'{self.DB}.hold')
        self.addCleanup(os.close, forged)
        with mock.patch.dict(os.environ, {lock_module.RELEASE_HOLD_FD_ENV: str(forged)}):
            with self.assertRaises(BackupHeldError):
                with database_lock(self.DB):
                    self.fail('the capture must not start')

    def test_a_variable_that_names_no_descriptor_is_no_bypass(self):
        self.acquire([self.DB])
        for value in ('', 'x', '-1', '9999', '3.5'):
            with self.subTest(value=value), mock.patch.dict(os.environ, {lock_module.RELEASE_HOLD_FD_ENV: value}):
                with self.assertRaises(BackupHeldError):
                    with database_lock(self.DB):
                        self.fail('the capture must not start')

    def test_the_inherited_hold_still_takes_the_exclusive_capture_lock(self):
        self.acquire([self.DB])
        descriptor = self.hold.descriptor(self.DB)
        with mock.patch.dict(os.environ, {lock_module.RELEASE_HOLD_FD_ENV: str(descriptor)}):
            with database_lock(self.DB):
                with self.assertRaisesRegex(BackupError, 'already running'):
                    with database_lock(self.DB):
                        pass

    def test_release_frees_every_database_and_may_be_repeated(self):
        self.acquire([self.DB, 'otherdb'])
        self.hold.release()
        self.hold.release()
        for name in (self.DB, 'otherdb'):
            with database_lock(name):
                pass

    def test_the_descriptors_are_not_inheritable(self):
        self.acquire([self.DB])
        self.assertFalse(any(os.get_inheritable(descriptor) for descriptor in self.hold._held.values()))

    def test_a_hold_whose_process_was_killed_is_freed_by_the_system(self):
        holder = subprocess.Popen(
            [sys.executable, '-B', '-c',
             'import sys; sys.path.insert(0, sys.argv[1]); '
             'from deploy.backup.lock import ReleaseHold, lock_directory; '
             'hold = ReleaseHold(lock_directory()); '
             'assert hold.acquire([sys.argv[2]], wait_seconds=0) == []; '
             'print("held", flush=True); sys.stdin.read()',
             str(Path(lock_module.__file__).parents[2]), self.DB],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )
        try:
            self.assertEqual(holder.stdout.readline().strip(), 'held')
            with self.assertRaises(BackupHeldError):
                with database_lock(self.DB):
                    pass
            holder.kill()
            holder.wait()
            with database_lock(self.DB):
                pass
        finally:
            holder.stdout.close()
            holder.stdin.close()
            holder.kill()
            holder.wait()


class TestKeysAndStamps(PipelineCase):
    def test_the_key_layout_is_tenant_then_kind_then_utc_stamp(self):
        self.assertEqual(
            artifact.artifact_prefix(TENANT, 'hourly', datetime(2026, 11, 8, 5, 4, 3,
                                                          tzinfo=timezone.utc)),
            'acme/hourly/2026-11-08T050403Z/',
        )
        with self.assertRaises(BackupError):
            artifact.artifact_prefix(TENANT, 'weekly', datetime.now(timezone.utc))

    def test_a_stamp_must_be_the_written_format(self):
        self.assertEqual(parse_stamp('2026-11-08T000000Z'),
                         datetime(2026, 11, 8, tzinfo=timezone.utc))
        for stamp in ('2026-11-08', '2026-11-08T00:00:00Z', 'nonsense'):
            with self.subTest(stamp=stamp), self.assertRaises(BackupError):
                parse_stamp(stamp)

    def test_a_stamp_without_a_timezone_is_refused_by_the_clock_guard(self):
        with self.assertRaises(BackupError):
            as_utc(datetime(2026, 11, 8))


if __name__ == '__main__':
    unittest.main()
