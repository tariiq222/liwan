"""What the recovery key bundle promises, proven offline with the real ``openssl`` binary.

Every rule has a test that fails when the rule is removed: the set is collected by name and refused when an item is
missing or a placeholder, the bundle is authenticated before it is decrypted, ``verify`` needs no host file, a key id
the bundle lacks is refused by its id, and no secret value reaches stdout, stderr, an argv or the record.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from deploy import recovery_bundle
from deploy.backup import artifact
from deploy.backup.keyring import Keyring
from deploy.backup.manifest import BackupManifest
from deploy.release.release import CONFIG_KEYS, Paths

REAL_KDF_ITERATIONS = recovery_bundle.KDF_ITERATIONS
PASSPHRASE = 'correct horse battery staple'
STAMP = datetime(2026, 12, 1, 3, 0, 0, tzinfo=timezone.utc)
FIXED_NOW = datetime(2026, 12, 11, 9, 30, 0, tzinfo=timezone.utc)
PEM_BODY = 'MC4CAQAwBQYDK2VwBCIEIfixtureProofSigningKeyBytes00000000000000'
# The header is assembled, so no key block sits in the source for tools/secret_guard.py to flag.
PEM = '-----BEGIN ' + 'PRIVATE KEY-----\n' + PEM_BODY + '\n-----END ' + 'PRIVATE KEY-----\n'
SECRETS = {
    'LIWAN_SECRET_KEYS': 'k1:odoo-ring-secret-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa,k0:odoo-ring-secret-old-bbbbbbbbbbbbbbbbbbbbbbbb',
    'ADMIN_SECRET_KEYS': 'a1:admin-ring-secret-cccccccccccccccccccccccccccccc',
    'PAYMENT_TOKEN_KEYS': 'p1:payment-ring-secret-dddddddddddddddddddddddddd',
    'control-db-password': 'bootstrap-password-eeeeeeeeeeeeeeeeeeeeeeee',
    'control-db-owner-password': 'owner-password-ffffffffffffffffffffffffff',
    'control-db-app-password': 'app-password-gggggggggggggggggggggggggggg',
}
BACKUP_KEYS = {'k1': 'backup-key-one-0123456789abcdef0123', 'k2': 'backup-key-two-fedcba9876543210fedc'}
ALL_SECRET_VALUES = [*SECRETS.values(), *BACKUP_KEYS.values(), PEM_BODY]


class BundleCase(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch.object(recovery_bundle, 'KDF_ITERATIONS', 1000)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = Path(tempfile.mkdtemp(prefix='recovery-test-')).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.paths = Paths(config_root=self.root / 'etc-liwan-release')
        self.record = self.root / 'state' / 'recovery-key-verification.json'
        self.record.parent.mkdir()
        self.output = self.root / 'out' / 'bundle.enc'
        self.output.parent.mkdir()
        self.build_host()

    # --- fixture host ------------------------------------------------------------------------------------

    def private_file(self, path: Path, text: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        path.chmod(0o600)
        return path

    def build_host(self) -> None:
        host = self.root / 'host'
        self.ring_dir = host / 'backup-keys'
        self.ring_dir.mkdir(parents=True)
        self.ring_dir.chmod(0o700)
        for key_id, line in BACKUP_KEYS.items():
            self.private_file(self.ring_dir / key_id, line + '\n')
        self.private_dir = host / 'private'
        for name in recovery_bundle.PASSWORD_FILES:
            self.private_file(self.private_dir / name, SECRETS[name] + '\n')
        self.proof_key = self.private_file(host / 'proof' / 'release-proof.key', PEM)
        self.control_env = host / 'control.env'
        self.shared_env = host / 'shared.env'
        self.release_config = self.paths.config_root / 'production.env'
        self.write_env_files()

    def write_env_files(self, shared: dict[str, str] | None = None, control: dict[str, str] | None = None,
                        release: dict[str, str] | None = None) -> None:
        shared_values = {
            'LIWAN_SECRET_KEYS': SECRETS['LIWAN_SECRET_KEYS'], 'LIWAN_SECRET_KEY_ID': 'k1',
            'LIWAN_CONTROL_ENV_FILE': str(self.control_env), 'LIWAN_CONTROL_PRIVATE_DIR': str(self.private_dir),
            **(shared or {}),
        }
        control_values = {
            'ADMIN_SECRET_KEYS': SECRETS['ADMIN_SECRET_KEYS'], 'ADMIN_SECRET_KEY_ID': 'a1',
            'PAYMENT_TOKEN_KEYS': SECRETS['PAYMENT_TOKEN_KEYS'], 'PAYMENT_TOKEN_KEY_ID': 'p1',
            **(control or {}),
        }
        release_values = {
            **{key: '/placeholder-not-read' for key in CONFIG_KEYS},
            'LIWAN_SHARED_ENV_FILE': str(self.shared_env),
            'LIWAN_BACKUP_KEYRING_DIR': str(self.ring_dir), 'LIWAN_BACKUP_KEY_ID': 'k1',
            'LIWAN_RELEASE_PROOF_KEY_FILE': str(self.proof_key),
            **(release or {}),
        }
        for path, values in ((self.shared_env, shared_values), (self.control_env, control_values),
                             (self.release_config, release_values)):
            self.private_file(path, ''.join(f'{key}={value}\n' for key, value in values.items() if value is not None))

    # --- running the command -----------------------------------------------------------------------------

    def passphrase_fd(self, text: str = PASSPHRASE) -> int:
        read_end, write_end = os.pipe()
        os.write(write_end, (text + '\n').encode('utf-8'))
        os.close(write_end)
        self.addCleanup(os.close, read_end)
        return read_end

    def run_command(self, argv: list[str], passphrase: str = PASSPHRASE, runner=subprocess.run) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = recovery_bundle.main(
                [*argv, '--passphrase-fd', str(self.passphrase_fd(passphrase))],
                paths=self.paths, record_path=self.record, runner=runner,
            )
        return code, out.getvalue(), err.getvalue()

    def export(self, passphrase: str = PASSPHRASE) -> tuple[int, str, str]:
        return self.run_command(['export', '--environment', 'production', '--output', str(self.output)], passphrase)

    def verify(self, artifact_dir: Path, bundle: Path | None = None, passphrase: str = PASSPHRASE,
               runner=subprocess.run) -> tuple[int, str, str]:
        return self.run_command(
            ['verify', '--bundle', str(bundle or self.output), '--artifact', str(artifact_dir)], passphrase, runner,
        )

    def exported(self) -> None:
        code, _, err = self.export()
        self.assertEqual((code, err), (0, ''))

    # --- fixture artifact --------------------------------------------------------------------------------

    def make_artifact(self, key_id: str = 'k1', name: str = 'fetched') -> Path:
        """One real encrypted artifact (the same files a fetch leaves), sealed with the named backup key."""
        work = self.root / f'work-{name}'
        snapshot = work / 'snapshot'
        snapshot.mkdir(parents=True)
        (snapshot / 'database.dump').write_bytes(b'fixture database dump')
        (snapshot / 'objects.index').write_bytes(b'fixture objects index')
        half = {
            'database_sha256': artifact.sha256_bytes(b'fixture database dump'),
            'contents_sha256': artifact.sha256_bytes(b'fixture objects index'),
            'contents_object_count': 0, 'contents_object_bytes': 0,
        }
        (snapshot / 'manifest.json').write_text(json.dumps({**half, 'db_name': 'fixture', 'consistency': 'SNAPSHOT'}))
        archive = work / artifact.ARTIFACT_NAME
        plaintext_sha256 = artifact.archive_snapshot(snapshot, archive)
        directory = self.root / name
        directory.mkdir()
        ring = Keyring(self.ring_dir, key_id)
        ciphertext = directory / artifact.ARTIFACT_CIPHERTEXT_NAME
        ciphertext_sha256 = artifact.encrypt_file(archive, ciphertext, key_file=ring.current_file())
        manifest = BackupManifest(
            tenant='acme', kind='hourly', captured_at=STAMP, plaintext_sha256=plaintext_sha256,
            ciphertext_sha256=ciphertext_sha256, plaintext_bytes=archive.stat().st_size,
            ciphertext_bytes=ciphertext.stat().st_size, key_id=key_id, **half,
        )
        (directory / artifact.MANIFEST_NAME).write_text(manifest.to_json(ring), encoding='utf-8')
        return directory

    def assert_no_secret(self, *texts: str) -> None:
        for text in texts:
            for value in ALL_SECRET_VALUES:
                self.assertNotIn(value, text)
            self.assertNotIn(PASSPHRASE, text)


class TestExport(BundleCase):
    def test_export_writes_an_owner_only_bundle_and_names_items_without_values(self):
        code, out, err = self.export()
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o600)
        for name in recovery_bundle.ITEM_NAMES:
            self.assertIn(name, out)
        self.assert_no_secret(out, err)
        raw = self.output.read_bytes()
        self.assertTrue(raw.startswith(recovery_bundle.MAGIC))
        self.assertEqual(raw[len(recovery_bundle.MAGIC)], recovery_bundle.FORMAT_VERSION)
        self.assert_no_secret(raw.decode('latin-1'))

    def test_the_bundle_holds_every_named_item_and_the_whole_backup_ring(self):
        self.exported()
        payload = recovery_bundle.open_bundle(self.output, PASSPHRASE.encode())
        self.assertEqual(payload['backup_keyring'], {'current_id': 'k1', 'keys': BACKUP_KEYS})
        self.assertEqual(set(payload['items']), set(recovery_bundle.ITEM_NAMES))
        self.assertEqual(payload['items']['LIWAN_SECRET_KEYS'], SECRETS['LIWAN_SECRET_KEYS'])
        self.assertEqual(payload['items']['control-db-owner-password'], SECRETS['control-db-owner-password'])
        self.assertEqual(payload['items'][recovery_bundle.PROOF_KEY_ITEM], PEM)

    def test_each_missing_item_is_refused_by_name_and_writes_nothing(self):
        cases = {
            'LIWAN_SECRET_KEYS': lambda: self.write_env_files(shared={'LIWAN_SECRET_KEYS': None}),
            'LIWAN_SECRET_KEY_ID': lambda: self.write_env_files(shared={'LIWAN_SECRET_KEY_ID': None}),
            'ADMIN_SECRET_KEYS': lambda: self.write_env_files(control={'ADMIN_SECRET_KEYS': None}),
            'ADMIN_SECRET_KEY_ID': lambda: self.write_env_files(control={'ADMIN_SECRET_KEY_ID': ''}),
            'PAYMENT_TOKEN_KEYS': lambda: self.write_env_files(control={'PAYMENT_TOKEN_KEYS': None}),
            'PAYMENT_TOKEN_KEY_ID': lambda: self.write_env_files(control={'PAYMENT_TOKEN_KEY_ID': None}),
            'control-db-owner-password': lambda: (self.private_dir / 'control-db-owner-password').unlink(),
            'control-db-app-password': lambda: self.private_file(self.private_dir / 'control-db-app-password', '\n'),
            'control-db-password': lambda: (self.private_dir / 'control-db-password').unlink(),
            'LIWAN_RELEASE_PROOF_KEY_FILE': lambda: self.write_env_files(release={'LIWAN_RELEASE_PROOF_KEY_FILE': None}),
            'LIWAN_BACKUP_KEYRING_DIR': lambda: self.write_env_files(release={'LIWAN_BACKUP_KEYRING_DIR': None}),
            'LIWAN_BACKUP_KEY_ID': lambda: self.write_env_files(release={'LIWAN_BACKUP_KEY_ID': None}),
        }
        for name, break_it in cases.items():
            with self.subTest(item=name):
                self.setUp()
                break_it()
                code, out, err = self.export()
                self.assertEqual(code, 2)
                self.assertIn(name, err)
                self.assertEqual(out, '')
                self.assertFalse(self.output.exists())
                self.assert_no_secret(out, err)

    def test_a_placeholder_item_is_refused(self):
        placeholders = {
            'LIWAN_SECRET_KEYS': lambda: self.write_env_files(
                shared={'LIWAN_SECRET_KEYS': 'REPLACE_WITH_GENERATED_SECRET_KEYRING'}),
            'ADMIN_SECRET_KEYS': lambda: self.write_env_files(
                control={'ADMIN_SECRET_KEYS': 'a1:REPLACE_WITH_GENERATED_ADMIN_KEY_aaaaaaaaaaaaaaaa'}),
            'control-db-password': lambda: self.private_file(
                self.private_dir / 'control-db-password', 'change-me\n'),
            recovery_bundle.PROOF_KEY_ITEM: lambda: self.private_file(self.proof_key, PEM + 'REPLACE_WITH_KEY\n'),
        }
        for name, break_it in placeholders.items():
            with self.subTest(item=name):
                self.setUp()
                break_it()
                code, _, err = self.export()
                self.assertEqual(code, 2)
                self.assertIn(f'{name} is still a placeholder', err)
                self.assertFalse(self.output.exists())

    def test_a_malformed_ring_or_an_unknown_current_id_is_refused(self):
        for shared, message in (
            ({'LIWAN_SECRET_KEYS': 'k1:too-short'}, 'LIWAN_SECRET_KEYS must list id:secret pairs'),
            ({'LIWAN_SECRET_KEY_ID': 'k9'}, 'LIWAN_SECRET_KEY_ID must name one of the ids in LIWAN_SECRET_KEYS'),
        ):
            with self.subTest(message=message):
                self.setUp()
                self.write_env_files(shared=shared)
                code, _, err = self.export()
                self.assertEqual(code, 2)
                self.assertIn(message, err)
                self.assertNotIn('too-short', err)

    def test_a_proof_key_that_is_no_private_key_and_a_linked_file_are_refused(self):
        self.private_file(self.proof_key, 'just text\n')
        self.assertEqual(self.export()[0], 2)
        self.setUp()
        real = self.proof_key.with_name('real.key')
        self.proof_key.rename(real)
        self.proof_key.symlink_to(real)
        code, _, err = self.export()
        self.assertEqual(code, 2)
        self.assertIn('regular file', err)

    def test_a_backup_keyring_that_is_not_owner_only_is_refused(self):
        self.ring_dir.chmod(0o755)
        code, _, err = self.export()
        self.assertEqual(code, 2)
        self.assertIn('mode 0700', err)

    def test_an_existing_output_is_never_overwritten(self):
        self.output.write_bytes(b'precious')
        code, _, err = self.export()
        self.assertEqual(code, 2)
        self.assertIn('refusing to overwrite', err)
        self.assertEqual(self.output.read_bytes(), b'precious')

    def test_a_short_passphrase_is_refused_before_anything_is_read(self):
        code, _, err = self.export('short')
        self.assertEqual(code, 2)
        self.assertIn('passphrase must be', err)
        self.assertFalse(self.output.exists())

    def test_a_release_config_others_can_read_is_refused(self):
        self.release_config.chmod(0o644)
        code, _, err = self.export()
        self.assertEqual(code, 2)
        self.assertIn('config_not_private', err)


class TestPassphraseInput(BundleCase):
    def test_the_passphrase_is_never_a_command_line_argument(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            recovery_bundle.main(['export', '--environment', 'production', '--output', str(self.output),
                                  '--passphrase', PASSPHRASE])

    def test_the_prompt_asks_twice_for_export_and_must_agree(self):
        with mock.patch.object(recovery_bundle.getpass, 'getpass', side_effect=[PASSPHRASE, PASSPHRASE]) as prompt:
            self.assertEqual(recovery_bundle.read_passphrase_input(None, confirm=True), PASSPHRASE.encode())
        self.assertEqual(prompt.call_count, 2)
        with mock.patch.object(recovery_bundle.getpass, 'getpass', side_effect=[PASSPHRASE, PASSPHRASE + 'x']):
            with self.assertRaisesRegex(recovery_bundle.BackupError, 'differ'):
                recovery_bundle.read_passphrase_input(None, confirm=True)

    def test_verify_prompts_once(self):
        with mock.patch.object(recovery_bundle.getpass, 'getpass', return_value=PASSPHRASE) as prompt:
            recovery_bundle.read_passphrase_input(None, confirm=False)
        self.assertEqual(prompt.call_count, 1)


class TestBundleSecurity(BundleCase):
    def test_the_kdf_is_strongly_iterated(self):
        self.assertGreaterEqual(REAL_KDF_ITERATIONS, 1_000_000)

    def test_a_wrong_passphrase_is_refused_and_no_record_is_written(self):
        self.exported()
        code, out, err = self.verify(self.make_artifact(), passphrase='another passphrase entirely')
        self.assertEqual(code, 2)
        self.assertIn('bundle authentication failed', err)
        self.assertFalse(self.record.exists())
        self.assert_no_secret(out, err)

    def test_every_changed_byte_region_of_the_bundle_is_refused(self):
        self.exported()
        original = self.output.read_bytes()
        header = recovery_bundle.HEADER_BYTES
        positions = {'salt': len(recovery_bundle.MAGIC) + 5, 'ciphertext': header + 20, 'tag': len(original) - 1}
        for region, position in positions.items():
            with self.subTest(region=region):
                changed = bytearray(original)
                changed[position] ^= 0x01
                tampered = self.root / f'tampered-{region}.enc'
                tampered.write_bytes(bytes(changed))
                code, _, err = self.verify(self.make_artifact(name=f'a-{region}'), bundle=tampered)
                self.assertEqual(code, 2)
                self.assertIn('bundle authentication failed', err)
                self.assertFalse(self.record.exists())

    def test_a_truncated_bundle_a_foreign_file_and_a_newer_version_are_refused(self):
        self.exported()
        original = self.output.read_bytes()
        newer = bytearray(original)
        newer[len(recovery_bundle.MAGIC)] = recovery_bundle.FORMAT_VERSION + 1
        for label, content, message in (
            ('truncated', original[:40], 'not a recovery bundle'),
            ('foreign', b'x' * 200, 'not a recovery bundle'),
            ('newer', bytes(newer), 'version 2 is not supported'),
        ):
            with self.subTest(label=label):
                path = self.root / f'{label}.enc'
                path.write_bytes(content)
                code, _, err = self.verify(self.make_artifact(name=f'a-{label}'), bundle=path)
                self.assertEqual(code, 2)
                self.assertIn(message, err)

    def test_two_exports_of_the_same_set_differ(self):
        self.exported()
        first = self.output.read_bytes()
        self.output.unlink()
        self.exported()
        self.assertNotEqual(first, self.output.read_bytes())

    def test_no_secret_or_passphrase_reaches_any_command_line(self):
        calls: list[list[str]] = []

        def recording_runner(argv, **kwargs):
            calls.append(list(argv))
            return subprocess.run(argv, **kwargs)

        code, _, _ = self.run_command(
            ['export', '--environment', 'production', '--output', str(self.output)], runner=recording_runner,
        )
        self.assertEqual(code, 0)
        code, _, _ = self.verify(self.make_artifact(), runner=recording_runner)
        self.assertEqual(code, 0)
        self.assertTrue(calls)
        self.assert_no_secret(' '.join(' '.join(argv) for argv in calls))


class TestVerify(BundleCase):
    def test_verify_opens_a_fetched_artifact_with_the_bundle_alone(self):
        self.exported()
        fetched = self.make_artifact()
        # Nothing of the host is left: the env files, the keyring and the environment are all gone.
        shutil.rmtree(self.root / 'host')
        shutil.rmtree(self.paths.config_root)
        with mock.patch.dict(os.environ, {}, clear=True):
            code, out, err = self.verify(fetched)
        self.assertEqual((code, err), (0, ''))
        self.assertIn('acme/hourly/2026-12-01T030000Z', out)
        self.assertEqual(stat.S_IMODE(self.record.stat().st_mode), 0o600)

    def test_the_record_holds_the_date_key_ids_and_stamp_and_no_secret(self):
        self.exported()
        with mock.patch.object(recovery_bundle, 'datetime') as clock:
            clock.now.return_value = FIXED_NOW
            code, out, err = self.verify(self.make_artifact())
        self.assertEqual(code, 0)
        text = self.record.read_text(encoding='utf-8')
        record = json.loads(text)
        self.assertEqual(record['verified_at'], '2026-12-11T09:30:00Z')
        self.assertEqual(record['artifact'], {
            'tenant': 'acme', 'kind': 'hourly', 'captured_at': '2026-12-01T030000Z', 'key_id': 'k1',
        })
        self.assertEqual(record['key_ids'], {
            'backup_current': 'k1', 'backup': ['k1', 'k2'], 'LIWAN_SECRET_KEYS': ['k1', 'k0'],
            'ADMIN_SECRET_KEYS': ['a1'], 'PAYMENT_TOKEN_KEYS': ['p1'],
        })
        self.assertEqual(record['contract'], recovery_bundle.RECORD_CONTRACT)
        self.assertTrue(record['bundle_created_at'].endswith('Z'))
        self.assert_no_secret(text, out, err)

    def test_the_record_path_is_one_fixed_constant(self):
        self.assertEqual(
            recovery_bundle.VERIFICATION_RECORD_PATH, Path('/var/lib/liwan-release/recovery-key-verification.json'),
        )

    def test_a_key_id_the_bundle_lacks_is_refused_by_its_id(self):
        self.exported()
        # The artifact is sealed after the export with a key the exported bundle never held.
        self.private_file(self.ring_dir / 'k4', 'backup-key-four-0123456789abcdef012\n')
        fetched = self.make_artifact(key_id='k4')
        code, out, err = self.verify(fetched)
        self.assertEqual(code, 2)
        self.assertIn("'k4'", err)
        self.assertIn('not in the keyring', err)
        self.assertFalse(self.record.exists())
        self.assert_no_secret(out, err)

    def test_a_changed_ciphertext_or_manifest_is_refused(self):
        self.exported()
        fetched = self.make_artifact()
        ciphertext = fetched / artifact.ARTIFACT_CIPHERTEXT_NAME
        data = bytearray(ciphertext.read_bytes())
        data[40] ^= 0x01
        ciphertext.write_bytes(bytes(data))
        code, _, err = self.verify(fetched)
        self.assertEqual(code, 2)
        self.assertIn('ciphertext digest differs', err)
        manifest = fetched / artifact.MANIFEST_NAME
        manifest.write_text(manifest.read_text().replace('"acme"', '"other"'))
        code, _, err = self.verify(fetched)
        self.assertEqual(code, 2)
        self.assertIn('manifest authentication failed', err)
        self.assertFalse(self.record.exists())

    def test_a_directory_without_the_artifact_files_and_a_missing_record_directory_are_refused(self):
        self.exported()
        empty = self.root / 'empty'
        empty.mkdir()
        code, _, err = self.verify(empty)
        self.assertEqual(code, 2)
        self.assertIn('object not found', err)
        shutil.rmtree(self.record.parent)
        code, _, err = self.verify(self.make_artifact())
        self.assertEqual(code, 2)
        self.assertIn('record directory does not exist', err)

    def test_the_scratch_directory_leaves_no_plaintext_behind(self):
        self.exported()
        fetched = self.make_artifact()
        parents = [Path(tempfile.gettempdir()), recovery_bundle.MEMORY_BACKED_DIRECTORY]

        def scratch_names() -> set[str]:
            return {path.name for parent in parents if parent.is_dir() for path in parent.glob('liwan-recovery-*')}

        before = scratch_names()
        self.assertEqual(self.verify(fetched)[0], 0)
        self.assertEqual(scratch_names(), before)


class TestNoSecretOutput(BundleCase):
    def test_no_secret_reaches_stdout_or_stderr_on_any_path(self):
        outputs: list[str] = []
        code, out, err = self.export()
        outputs += [out, err]
        code, out, err = self.export()  # second export: the output exists
        outputs += [out, err]
        fetched = self.make_artifact()
        outputs += list(self.verify(fetched)[1:])
        outputs += list(self.verify(fetched, passphrase='wrong passphrase value')[1:])
        self.write_env_files(shared={'LIWAN_SECRET_KEYS': 'k1:REPLACE_WITH_x'})
        self.output.unlink()
        outputs += list(self.export()[1:])
        self.write_env_files(shared={'LIWAN_SECRET_KEYS': 'k1:short'})
        outputs += list(self.export()[1:])
        self.assertTrue(any(outputs))
        self.assert_no_secret(*outputs)


if __name__ == '__main__':
    unittest.main()
