"""What the recovery key bundle promises, proven offline with the real ``openssl`` binary.

Every rule has a test that fails when the rule is removed: the set is collected by name and refused when an item is
missing or a placeholder, the bundle is authenticated before it is decrypted, ``verify`` needs no host file, a key id
the bundle lacks is refused by its id, and no secret value reaches stdout, stderr, an argv or the record.
"""
from __future__ import annotations

import base64
import contextlib
import gc
import io
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
import warnings
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from deploy import recovery_bundle
from deploy.backup import artifact
from deploy.backup.keyring import Keyring
from deploy.backup.manifest import BackupManifest
from deploy.backup.recover import fetch_artifact
from deploy.release import bringup, common, pools
from deploy.release.release import CONFIG_KEYS, Paths, load_config
from deploy.s3_client import FilesystemStore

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
    'AI_KEY_ENCRYPTION_KEYS': 'i1:ai-key-ring-secret-hhhhhhhhhhhhhhhhhhhhhhhhhhhhhh',
    'AI_TOKEN_KEY': 'ai-token-key-iiiiiiiiiiiiiiiiiiiiiiiiiiiiiiii',
    'oci_naming_key': 'naming-key-jjjjjjjjjjjjjjjjjjjjjjjjjjjjjjjjjjjjjjjj',
    'control-db-password': 'bootstrap-password-eeeeeeeeeeeeeeeeeeeeeeee',
    'control-db-owner-password': 'owner-password-ffffffffffffffffffffffffff',
    'control-db-app-password': 'app-password-gggggggggggggggggggggggggggg',
}
BACKUP_KEYS = {'k1': 'backup-key-one-0123456789abcdef0123', 'k2': 'backup-key-two-fedcba9876543210fedc'}
ENCODED_BACKUP_KEYS = {key_id: base64.b64encode(line.encode()).decode() for key_id, line in BACKUP_KEYS.items()}
ALL_SECRET_VALUES = [*SECRETS.values(), *BACKUP_KEYS.values(), *ENCODED_BACKUP_KEYS.values(), PEM_BODY]


class FakeOwnership:
    """The seam of ``restore-keys``: a test is not root, so the owner each staged file is given is recorded, not set."""

    def __init__(self) -> None:
        self.effective_uid = 0
        self.owners: list[tuple[int, int]] = []
        self.fail_at: int | None = None

    def euid(self) -> int:
        return self.effective_uid

    def fchown(self, descriptor: int, uid: int, gid: int) -> None:
        if self.fail_at is not None and len(self.owners) == self.fail_at:
            raise OSError(1, 'injected fault')
        self.owners.append((uid, gid))


class BundleCase(unittest.TestCase):
    def setUp(self) -> None:
        handlers = {number: signal.getsignal(number) for number in recovery_bundle.INTERRUPTING_SIGNALS}
        self.addCleanup(self.assert_handlers_restored, handlers)
        self.addCleanup(self.assert_no_signal_held)
        patcher = mock.patch.object(recovery_bundle, 'KDF_ITERATIONS', 1000)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = Path(tempfile.mkdtemp(prefix='recovery-test-')).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.paths = Paths(config_root=self.root / 'etc-liwan-release', state_root=self.root / 'state-root')
        self.ownership = FakeOwnership()
        self.record = self.root / 'state' / 'recovery-key-verification.json'
        self.record.parent.mkdir()
        self.output = self.root / 'out' / 'bundle.enc'
        self.output.parent.mkdir()
        # The bundle's own key material goes to a test-private "memory" directory, so a concurrent run cannot disturb us.
        self.memory = self.root / 'memory'
        self.memory.mkdir()
        memory_patcher = mock.patch.object(recovery_bundle, 'MEMORY_BACKED_DIRECTORY', self.memory)
        memory_patcher.start()
        self.addCleanup(memory_patcher.stop)
        self.work_dir = self.root / 'work-dir'
        self.work_dir.mkdir(mode=0o700)
        self.tenant_backup_env = self.root / 'etc-liwan' / 'tenant-backup.env'
        self.effect_env = self.root / 'etc-liwan' / 'effect.env'
        self.build_host()

    def assert_handlers_restored(self, handlers: dict) -> None:
        now = {number: signal.getsignal(number) for number in handlers}
        for number, handler in handlers.items():  # a leak must not reach the next test
            signal.signal(number, handler)
        self.assertEqual(now, handlers)

    def assert_no_signal_held(self) -> None:
        held = list(recovery_bundle._deferred)
        recovery_bundle._deferred.clear()  # a stale signal must not reach the next test
        self.assertEqual(held, [])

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
        self.storage_dir = host / 'tenant-storage'
        self.private_file(self.storage_dir / 'oci_naming_key', SECRETS['oci_naming_key'] + '\n')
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
            'LIWAN_TENANT_STORAGE_FILES_DIR': str(self.storage_dir),
            'AI_KEY_ENCRYPTION_KEYS': SECRETS['AI_KEY_ENCRYPTION_KEYS'], 'AI_KEY_ENCRYPTION_KEY_ID': 'i1',
            'AI_TOKEN_KEY': SECRETS['AI_TOKEN_KEY'],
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
                ring_env_files=[self.tenant_backup_env, self.effect_env], ownership=self.ownership,
            )
        return code, out.getvalue(), err.getvalue()

    def export(self, passphrase: str = PASSPHRASE) -> tuple[int, str, str]:
        return self.run_command(['export', '--environment', 'production', '--output', str(self.output)], passphrase)

    def verify(self, artifact_dir: Path, bundle: Path | None = None, passphrase: str = PASSPHRASE,
               runner=subprocess.run, extra: list[str] | None = None) -> tuple[int, str, str]:
        return self.run_command(
            ['verify', '--bundle', str(bundle or self.output), '--artifact', str(artifact_dir),
             '--work-dir', str(self.work_dir), *(extra or [])], passphrase, runner,
        )

    def exported(self) -> None:
        code, _, err = self.export()
        self.assertEqual((code, err), (0, ''))

    # --- fixture artifact --------------------------------------------------------------------------------

    def make_artifact(self, key_id: str = 'k1', name: str = 'fetched', ring_dir: Path | None = None,
                      tenant: str = 'acme') -> Path:
        """One real encrypted artifact (the same files a fetch leaves), sealed with the named backup key."""
        work = self.root / f'work-{name}'
        snapshot = work / 'snapshot'
        snapshot.mkdir(parents=True)
        (snapshot / 'database.dump').write_bytes(b'fixture database dump')
        (snapshot / 'objects.index').write_bytes(b'fixture objects index')
        half = {
            'database_sha256': artifact.sha256_bytes(b'fixture database dump'),
            'contents_sha256': artifact.sha256_bytes(b'fixture objects index'),
            'contents_object_count': 0, 'contents_object_bytes': 0, 'attachment_count': 0, 'database_bytes': 0,
        }
        (snapshot / 'manifest.json').write_text(json.dumps({**half, 'db_name': 'fixture', 'consistency': 'SNAPSHOT'}))
        archive = work / artifact.ARTIFACT_NAME
        plaintext_sha256 = artifact.archive_snapshot(snapshot, archive)
        directory = self.root / name
        directory.mkdir()
        ring = Keyring(ring_dir or self.ring_dir, key_id)
        ciphertext = directory / artifact.ARTIFACT_CIPHERTEXT_NAME
        ciphertext_sha256 = artifact.encrypt_file(archive, ciphertext, key_file=ring.current_file())
        manifest = BackupManifest(
            tenant=tenant, kind='hourly', captured_at=STAMP, plaintext_sha256=plaintext_sha256,
            ciphertext_sha256=ciphertext_sha256, plaintext_bytes=archive.stat().st_size,
            ciphertext_bytes=ciphertext.stat().st_size, key_id=key_id, **half,
        )
        (directory / artifact.MANIFEST_NAME).write_text(manifest.to_json(ring), encoding='utf-8')
        return directory

    # --- a rebuilt host ----------------------------------------------------------------------------------

    def fresh_host(self) -> None:
        """What bring-up leaves on a rebuilt host: placeholder rings, new generated secrets, empty ring directories."""
        for key_id in BACKUP_KEYS:
            (self.ring_dir / key_id).unlink()
        self.write_env_files(
            shared={'LIWAN_SECRET_KEYS': 'REPLACE_WITH_ring', 'AI_KEY_ENCRYPTION_KEYS': None, 'AI_TOKEN_KEY': ''},
            control={'ADMIN_SECRET_KEYS': 'change-me', 'ADMIN_SECRET_KEY_ID': 'k1', 'PAYMENT_TOKEN_KEYS': ''},
        )
        self.shared_env.chmod(0o640)
        with self.shared_env.open('a', encoding='utf-8') as handle:
            handle.write('# an operator line\nOTHER_SETTING=keep me\n')
        for name in recovery_bundle.PASSWORD_FILES:
            path = self.private_dir / name
            path.chmod(0o600)
            path.write_text(f'generated-{name}-value\n', encoding='utf-8')
            path.chmod(0o400)
        (self.storage_dir / 'oci_naming_key').unlink()
        self.proof_key.write_text(PEM.replace(PEM_BODY, 'MC4CAQAwBQYDK2VwBCIEIgeneratedProofKeyBytes0000000000000'))
        self.private_file(Path(f'{self.proof_key}.pub'), 'generated public key\n').chmod(0o644)

    def tree_state(self) -> dict[str, tuple[bytes, int, int]]:
        """Content, mode and mtime of every file of the fake host and its config, and so every file a run adds or touches."""
        state = {}
        for base in (self.root / 'host', self.root / 'etc-liwan-release', self.root / 'etc-liwan'):
            for path in sorted(base.rglob('*')):
                info = path.lstat()
                if stat.S_ISREG(info.st_mode):
                    state[str(path)] = (path.read_bytes(), stat.S_IMODE(info.st_mode), info.st_mtime_ns)
        return state

    def host_collected(self) -> dict[str, object]:
        return recovery_bundle.collect(
            load_config(self.paths, 'production'), 'production',
            ring_env_files=[self.tenant_backup_env, self.effect_env],
        )

    def restore(self, *extra: str, passphrase: str = PASSPHRASE) -> tuple[int, str, str]:
        return self.run_command(
            ['restore-keys', '--environment', 'production', '--bundle', str(self.output), *extra], passphrase,
        )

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
        self.assertEqual(payload['backup_keyring'], {
            'current_id': 'k1', 'keys': ENCODED_BACKUP_KEYS,
            'sources': [{'name': 'release-config', 'current_id': 'k1', 'key_ids': ['k1', 'k2']}],
        })
        self.assertEqual(payload['environment'], 'production')
        self.assertEqual(payload['items']['AI_KEY_ENCRYPTION_KEYS'], SECRETS['AI_KEY_ENCRYPTION_KEYS'])
        self.assertEqual(payload['items']['AI_TOKEN_KEY'], SECRETS['AI_TOKEN_KEY'])
        self.assertEqual(payload['items']['oci_naming_key'], SECRETS['oci_naming_key'])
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
            'AI_KEY_ENCRYPTION_KEYS': lambda: self.write_env_files(shared={'AI_KEY_ENCRYPTION_KEYS': None}),
            'AI_KEY_ENCRYPTION_KEY_ID': lambda: self.write_env_files(shared={'AI_KEY_ENCRYPTION_KEY_ID': None}),
            'AI_TOKEN_KEY': lambda: self.write_env_files(shared={'AI_TOKEN_KEY': None}),
            'oci_naming_key': lambda: (self.storage_dir / 'oci_naming_key').unlink(),
            'LIWAN_TENANT_STORAGE_FILES_DIR': lambda: self.write_env_files(
                shared={'LIWAN_TENANT_STORAGE_FILES_DIR': None}),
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
            'oci_naming_key': lambda: self.private_file(self.storage_dir / 'oci_naming_key', 'REPLACE_WITH_NAMING\n'),
            'AI_TOKEN_KEY': lambda: self.write_env_files(shared={'AI_TOKEN_KEY': 'REPLACE_WITH_GENERATED_AI_TOKEN_KEY'}),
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
        newer, first = bytearray(original), bytearray(original)
        newer[len(recovery_bundle.MAGIC)] = recovery_bundle.FORMAT_VERSION + 1
        first[len(recovery_bundle.MAGIC)] = 1
        self.assertEqual(recovery_bundle.FORMAT_VERSION, 2)
        for label, content, message in (
            ('truncated', original[:40], 'not a recovery bundle'),
            ('foreign', b'x' * 200, 'not a recovery bundle'),
            ('newer', bytes(newer), 'version 3 is not supported'),
            ('version-one', bytes(first), 'version 1 is not supported'),
        ):
            with self.subTest(label=label):
                path = self.root / f'{label}.enc'
                path.write_bytes(content)
                code, _, err = self.verify(self.make_artifact(name=f'a-{label}'), bundle=path)
                self.assertEqual(code, 2)
                self.assertIn(message, err)
                self.assertEqual(len(err.strip().splitlines()), 1)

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
        self.assertEqual(record['artifacts'], {'tenant': {
            'tenant': 'acme', 'kind': 'hourly', 'captured_at': '2026-12-01T030000Z', 'key_id': 'k1',
            'verified_at': '2026-12-11T09:30:00Z',
        }})
        self.assertEqual(record['bundle_version'], 2)
        self.assertEqual(record['key_ids'], {
            'backup_current': 'k1', 'backup': ['k1', 'k2'], 'LIWAN_SECRET_KEYS': ['k1', 'k0'],
            'ADMIN_SECRET_KEYS': ['a1'], 'PAYMENT_TOKEN_KEYS': ['p1'], 'AI_KEY_ENCRYPTION_KEYS': ['i1'],
        })
        self.assertEqual(record['environment'], 'production')
        self.assertEqual(record['backup_sources'], [{'name': 'release-config', 'current_id': 'k1', 'key_ids': ['k1', 'k2']}])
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

    def test_the_scratch_and_the_work_directory_are_empty_afterwards(self):
        self.exported()
        self.assertEqual(self.verify(self.make_artifact())[0], 0)
        self.assertEqual(list(self.memory.iterdir()), [])
        self.assertEqual(list(self.work_dir.iterdir()), [])


class TestBackupKeyringSources(BundleCase):
    """Tenant and console backups may seal with a keyring other than the release config's."""

    def second_ring(self, files: dict[str, str]) -> Path:
        directory = self.root / 'host' / 'tenant-backup-keys'
        directory.mkdir(parents=True)
        directory.chmod(0o700)
        for key_id, line in files.items():
            self.private_file(directory / key_id, line + '\n')
        return directory

    def name_ring(self, env_file: Path, directory: Path, current_id: str) -> None:
        self.private_file(env_file, f'LIWAN_BACKUP_KEYRING_DIR={directory}\nLIWAN_BACKUP_KEY_ID={current_id}\n')

    def test_a_ring_in_the_tenant_backup_env_joins_the_bundle_and_opens_its_artifact(self):
        other = self.second_ring({'k5': 'backup-key-five-0123456789abcdef012'})
        self.name_ring(self.tenant_backup_env, other, 'k5')
        self.exported()
        payload = recovery_bundle.open_bundle(self.output, PASSPHRASE.encode())
        self.assertEqual(sorted(payload['backup_keyring']['keys']), ['k1', 'k2', 'k5'])
        self.assertEqual(payload['backup_keyring']['current_id'], 'k1')
        self.assertEqual(
            payload['backup_keyring']['sources'],
            [{'name': 'release-config', 'current_id': 'k1', 'key_ids': ['k1', 'k2']},
             {'name': 'tenant-backup.env', 'current_id': 'k5', 'key_ids': ['k5']}],
        )
        fetched = self.make_artifact(key_id='k5', ring_dir=other)
        shutil.rmtree(self.root / 'host')
        code, _, err = self.verify(fetched)
        self.assertEqual((code, err), (0, ''))
        record = json.loads(self.record.read_text())
        self.assertEqual(record['key_ids']['backup'], ['k1', 'k2', 'k5'])
        self.assertEqual([source['name'] for source in record['backup_sources']],
                         ['release-config', 'tenant-backup.env'])

    def test_the_effect_env_ring_is_read_and_a_file_that_names_none_is_skipped(self):
        other = self.second_ring({'k7': 'backup-key-seven-0123456789abcdef01'})
        self.name_ring(self.effect_env, other, 'k7')
        self.private_file(self.tenant_backup_env, 'LIWAN_BACKUP_S3_REGION=me-jeddah-1\n')
        self.exported()
        payload = recovery_bundle.open_bundle(self.output, PASSPHRASE.encode())
        self.assertEqual([source['name'] for source in payload['backup_keyring']['sources']],
                         ['release-config', 'effect.env'])

    def test_a_key_id_with_different_content_in_two_rings_is_refused_without_the_content(self):
        other = self.second_ring({'k1': 'a-different-key-one-0123456789abcd'})
        self.name_ring(self.tenant_backup_env, other, 'k1')
        code, out, err = self.export()
        self.assertEqual(code, 2)
        self.assertIn("backup key 'k1' has different content in release-config and in tenant-backup.env", err)
        self.assertFalse(self.output.exists())
        self.assert_no_secret(out, err)
        self.assertNotIn('a-different-key-one', err)

    def test_the_same_key_in_two_rings_is_one_key(self):
        other = self.second_ring({'k1': BACKUP_KEYS['k1']})
        self.name_ring(self.effect_env, other, 'k1')
        self.exported()
        payload = recovery_bundle.open_bundle(self.output, PASSPHRASE.encode())
        self.assertEqual(payload['backup_keyring']['keys'], ENCODED_BACKUP_KEYS)

    def test_a_ring_file_that_names_a_bad_ring_is_refused(self):
        other = self.second_ring({'k5': 'backup-key-five-0123456789abcdef012'})
        other.chmod(0o755)
        self.name_ring(self.tenant_backup_env, other, 'k5')
        code, _, err = self.export()
        self.assertEqual(code, 2)
        self.assertIn('mode 0700', err)


    # The control-plane backup scheduler has no fixed env file; ``--ring-env-file`` names it.
    def scheduler_env(self, current_id: str = 'k5') -> tuple[Path, Path]:
        other = self.second_ring({'k5': 'backup-key-five-0123456789abcdef012'})
        env = self.root / 'scheduler' / 'backup-scheduler.env'
        env.parent.mkdir()
        self.name_ring(env, other, current_id)
        return env, other

    def export_naming(self, *files: Path) -> tuple[int, str, str]:
        argv = ['export', '--environment', 'production', '--output', str(self.output)]
        for file in files:
            argv += ['--ring-env-file', str(file)]
        return self.run_command(argv)

    def test_a_named_scheduler_ring_joins_the_bundle_and_opens_a_control_plane_artifact(self):
        env, other = self.scheduler_env()
        code, _, err = self.export_naming(env)
        self.assertEqual((code, err), (0, ''))
        payload = recovery_bundle.open_bundle(self.output, PASSPHRASE.encode())
        self.assertEqual(sorted(payload['backup_keyring']['keys']), ['k1', 'k2', 'k5'])
        self.assertEqual([source['name'] for source in payload['backup_keyring']['sources']],
                         ['release-config', 'backup-scheduler.env'])
        fetched = self.make_artifact(key_id='k5', ring_dir=other, tenant='control-plane')
        shutil.rmtree(self.root / 'host')
        code, _, err = self.verify(fetched)
        self.assertEqual((code, err), (0, ''))

    def test_without_the_option_the_scheduler_ring_is_missing_from_the_bundle(self):
        env, other = self.scheduler_env()
        self.exported()
        code, _, err = self.verify(self.make_artifact(key_id='k5', ring_dir=other, tenant='control-plane'))
        self.assertEqual(code, 2)
        self.assertIn("'k5'", err)

    def test_a_named_file_must_exist_name_a_ring_and_be_absolute(self):
        missing = self.root / 'scheduler' / 'absent.env'
        code, _, err = self.export_naming(missing)
        self.assertEqual(code, 2)
        self.assertIn('cannot be read', err)
        self.assertFalse(self.output.exists())
        no_ring = self.private_file(self.root / 'scheduler' / 'plain.env', 'LIWAN_BACKUP_S3_REGION=me-jeddah-1\n')
        code, _, err = self.export_naming(no_ring)
        self.assertEqual(code, 2)
        self.assertIn('names no backup keyring', err)
        code, _, err = self.run_command(
            ['export', '--environment', 'production', '--output', str(self.output), '--ring-env-file', 'relative.env'])
        self.assertEqual(code, 2)
        self.assertIn('must be an absolute path', err)
        self.assertFalse(self.output.exists())

    def test_a_file_named_twice_or_also_in_the_built_in_list_is_one_source(self):
        env, other = self.scheduler_env()
        self.name_ring(self.tenant_backup_env, other, 'k5')
        code, _, err = self.export_naming(env, env, self.tenant_backup_env)
        self.assertEqual((code, err), (0, ''))
        payload = recovery_bundle.open_bundle(self.output, PASSPHRASE.encode())
        self.assertEqual([source['name'] for source in payload['backup_keyring']['sources']],
                         ['release-config', 'tenant-backup.env', 'backup-scheduler.env'])

    def test_a_named_ring_that_contradicts_another_is_refused(self):
        other = self.second_ring({'k1': 'a-different-key-one-0123456789abcd'})
        env = self.root / 'scheduler.env'
        self.name_ring(env, other, 'k1')
        code, _, err = self.export_naming(env)
        self.assertEqual(code, 2)
        self.assertIn("backup key 'k1' has different content in release-config and in scheduler.env", err)


class TestVerifyOptions(BundleCase):
    def spy(self):
        calls: list[list[str]] = []

        def runner(argv, **kwargs):
            calls.append(list(argv))
            return subprocess.run(argv, **kwargs)

        return calls, runner

    def test_the_artifact_is_unpacked_in_the_work_dir_and_never_in_memory(self):
        self.exported()
        calls, runner = self.spy()
        self.assertEqual(self.verify(self.make_artifact(), runner=runner)[0], 0)
        outputs = [Path(argv[argv.index('-out') + 1]) for argv in calls if '-d' in argv]
        archive = [path for path in outputs if path.name == artifact.ARTIFACT_NAME]
        self.assertEqual(len(archive), 1)
        self.assertIn(self.work_dir, archive[0].parents)
        for path in outputs:
            if path not in archive:
                self.assertEqual(path.parent.parent, self.memory)

    def test_a_missing_work_dir_option_is_a_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            recovery_bundle.main(['verify', '--bundle', str(self.output), '--artifact', str(self.root)])

    def test_the_work_dir_must_exist_be_owner_only_and_be_empty(self):
        self.exported()
        fetched = self.make_artifact()
        self.work_dir.chmod(0o755)
        code, _, err = self.verify(fetched)
        self.assertEqual(code, 2)
        self.assertIn('mode 0700', err)
        self.work_dir.chmod(0o700)
        (self.work_dir / 'leftover').write_text('x')
        code, _, err = self.verify(fetched)
        self.assertEqual(code, 2)
        self.assertIn('must be empty', err)
        self.assertEqual((self.work_dir / 'leftover').read_text(), 'x')
        (self.work_dir / 'leftover').unlink()
        self.work_dir.rmdir()
        code, _, err = self.verify(fetched)
        self.assertEqual(code, 2)
        self.assertIn('existing directory', err)
        self.assertFalse(self.record.exists())

    def test_no_record_writes_nothing_and_needs_no_record_directory(self):
        self.exported()
        fetched = self.make_artifact()
        shutil.rmtree(self.record.parent)
        code, out, err = self.verify(fetched, extra=['--no-record'])
        self.assertEqual((code, err), (0, ''))
        self.assertIn('no record written', out)
        self.assertFalse(self.record.parent.exists())

    def test_no_record_and_replace_record_exclude_each_other(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            recovery_bundle.main(['verify', '--bundle', 'b', '--artifact', 'a', '--work-dir', 'w',
                                  '--no-record', '--replace-record'])

    def export_at(self, created: datetime, name: str) -> Path:
        output = self.root / 'out' / name
        recovery_bundle.export_bundle(
            load_config(self.paths, 'production'), 'production', output, PASSPHRASE.encode(),
            ring_env_files=[], now=created,
        )
        return output

    def test_an_older_bundle_never_silently_replaces_a_newer_record(self):
        older = self.export_at(datetime(2026, 12, 1, tzinfo=timezone.utc), 'older.enc')
        newer = self.export_at(datetime(2026, 12, 10, tzinfo=timezone.utc), 'newer.enc')
        fetched = self.make_artifact()
        self.assertEqual(self.verify(fetched, bundle=newer)[0], 0)
        before = self.record.read_text()
        code, _, err = self.verify(fetched, bundle=older)
        self.assertEqual(code, 2)
        self.assertIn('comes from a newer bundle', err)
        self.assertIn('--replace-record', err)
        self.assertEqual(self.record.read_text(), before)
        self.assertEqual(self.verify(fetched, bundle=newer)[0], 0)
        self.assertEqual(self.verify(fetched, bundle=older, extra=['--replace-record'])[0], 0)
        self.assertEqual(json.loads(self.record.read_text())['bundle_created_at'], '2026-12-01T00:00:00Z')

    def test_the_record_holds_one_verified_artifact_per_source_of_one_bundle(self):
        first = self.export_at(datetime(2026, 12, 1, tzinfo=timezone.utc), 'first.enc')
        second = self.export_at(datetime(2026, 12, 10, tzinfo=timezone.utc), 'second.enc')
        tenant = self.make_artifact(name='tenant-artifact')
        control = self.make_artifact(name='control-artifact', tenant='control-plane')

        def sources() -> dict[str, str]:
            return {key: entry['tenant'] for key, entry in json.loads(self.record.read_text())['artifacts'].items()}

        self.assertEqual(self.verify(tenant, bundle=first)[0], 0)
        self.assertEqual(sources(), {'tenant': 'acme'})
        code, out, _ = self.verify(control, bundle=first)
        self.assertEqual(code, 0)
        self.assertEqual(sources(), {'tenant': 'acme', 'control-plane': 'control-plane'})
        self.assertIn('holding control-plane, tenant', out)
        # A newer bundle starts a fresh map; the next run of it adds to that one.
        self.assertEqual(self.verify(control, bundle=second)[0], 0)
        self.assertEqual(sources(), {'control-plane': 'control-plane'})
        self.assertEqual(self.verify(tenant, bundle=second)[0], 0)
        self.assertEqual(sources(), {'tenant': 'acme', 'control-plane': 'control-plane'})
        # Replacing the record on purpose starts it again, and a run with no record leaves it alone.
        before = self.record.read_text()
        self.assertEqual(self.verify(control, bundle=second, extra=['--no-record'])[0], 0)
        self.assertEqual(self.record.read_text(), before)
        self.assertEqual(self.verify(control, bundle=second, extra=['--replace-record'])[0], 0)
        self.assertEqual(sources(), {'control-plane': 'control-plane'})
        self.assertEqual(self.verify(tenant, bundle=first)[0], 2)

    def test_a_record_without_the_artifact_map_of_the_same_bundle_needs_replace_record(self):
        bundle = self.export_at(datetime(2026, 12, 1, tzinfo=timezone.utc), 'only.enc')
        fetched = self.make_artifact()
        self.record.write_text(json.dumps({'bundle_created_at': '2026-12-01T00:00:00Z', 'environment': 'production'}))
        code, _, err = self.verify(fetched, bundle=bundle)
        self.assertEqual(code, 2)
        self.assertIn('--replace-record', err)

    def test_an_unreadable_existing_record_needs_replace_record(self):
        self.exported()
        fetched = self.make_artifact()
        self.record.write_text('not json')
        code, _, err = self.verify(fetched)
        self.assertEqual(code, 2)
        self.assertIn('--replace-record', err)
        self.assertEqual(self.verify(fetched, extra=['--replace-record'])[0], 0)
        self.assertEqual(json.loads(self.record.read_text())['environment'], 'production')


class TestRecordFingerprints(BundleCase):
    def test_every_item_and_backup_key_has_a_short_fingerprint_and_no_value_appears(self):
        self.exported()
        self.assertEqual(self.verify(self.make_artifact())[0], 0)
        record = json.loads(self.record.read_text())
        expected = {*recovery_bundle.ITEM_NAMES, *(f'backup-key:{key_id}' for key_id in BACKUP_KEYS)}
        self.assertEqual(set(record['fingerprints']), expected)
        for value in record['fingerprints'].values():
            self.assertRegex(value, r'^[0-9a-f]{%d}$' % recovery_bundle.FINGERPRINT_HEX_CHARS)
        self.assertEqual(record['environment'], 'production')
        self.assert_no_secret(self.record.read_text())

    def test_the_host_check_can_compare_a_stale_bundle_with_the_current_values(self):
        self.exported()
        self.assertEqual(self.verify(self.make_artifact())[0], 0)
        record = json.loads(self.record.read_text())
        recorded, salt = record['fingerprints'], record['fingerprint_salt']
        config = load_config(self.paths, 'production')

        def host_now() -> dict[str, str]:
            return recovery_bundle.fingerprints(
                recovery_bundle.collect(config, 'production', ring_env_files=[]), salt,
            )

        self.assertEqual(host_now(), recorded)
        self.write_env_files(control={'ADMIN_SECRET_KEYS': 'a1:rotated-admin-ring-secret-kkkkkkkkkkkkkkkkkkkk'})
        changed = {name for name, value in host_now().items() if recorded[name] != value}
        self.assertEqual(changed, {'ADMIN_SECRET_KEYS'})


class TestFailuresAreOneLine(BundleCase):
    def assert_refused_cleanly(self, result: tuple[int, str, str], message: str) -> None:
        code, out, err = result
        self.assertEqual(code, 2)
        self.assertEqual(out, '')
        self.assertIn(message, err)
        self.assertEqual(len(err.strip().splitlines()), 1)
        self.assertNotIn('Traceback', err)

    def test_a_record_that_cannot_be_written_is_a_refusal(self):
        self.exported()
        fetched = self.make_artifact()
        with mock.patch.object(recovery_bundle.common, 'write_json', side_effect=PermissionError(13, 'Permission denied')):
            self.assert_refused_cleanly(self.verify(fetched), 'the verification record cannot be written')

    def test_a_volume_that_cannot_link_gets_an_exclusive_copy(self):
        with mock.patch.object(recovery_bundle.os, 'link', side_effect=PermissionError(1, 'Operation not permitted')):
            self.exported()
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o600)
        self.assertEqual(recovery_bundle.open_bundle(self.output, PASSPHRASE.encode())['environment'], 'production')
        self.assertEqual([path.name for path in self.output.parent.iterdir()], ['bundle.enc'])

    def test_an_output_that_appears_during_the_write_is_never_overwritten(self):
        self.output.write_bytes(b'precious')

        def appears(source, target):
            raise FileExistsError(17, 'File exists')

        with mock.patch.object(recovery_bundle, '_require_new_output', side_effect=lambda path: path), \
                mock.patch.object(recovery_bundle.os, 'link', side_effect=appears):
            result = self.export()
        self.assert_refused_cleanly(result, 'refusing to overwrite')
        self.assertEqual(self.output.read_bytes(), b'precious')

    def test_an_output_directory_that_cannot_be_written_is_a_refusal(self):
        with mock.patch.object(recovery_bundle.tempfile, 'mkstemp', side_effect=PermissionError(13, 'Permission denied')):
            self.assert_refused_cleanly(self.export(), 'the output cannot be written')
        self.assertFalse(self.output.exists())

    def test_a_closed_passphrase_descriptor_is_a_refusal(self):
        read_end, write_end = os.pipe()
        os.close(read_end)
        os.close(write_end)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = recovery_bundle.main(
                ['export', '--environment', 'production', '--output', str(self.output), '--passphrase-fd', str(read_end)],
                paths=self.paths, ring_env_files=[],
            )
        self.assertEqual(code, 2)
        self.assertIn('cannot be read from file descriptor', err.getvalue())
        self.assertNotIn('Traceback', err.getvalue())

    def test_end_of_input_at_the_prompt_is_a_refusal(self):
        err = io.StringIO()
        with mock.patch.object(recovery_bundle.getpass, 'getpass', side_effect=EOFError), \
                contextlib.redirect_stderr(err):
            code = recovery_bundle.main(
                ['export', '--environment', 'production', '--output', str(self.output)],
                paths=self.paths, ring_env_files=[],
            )
        self.assertEqual(code, 2)
        self.assertIn('no passphrase was entered', err.getvalue())

    def test_an_env_file_of_tens_of_kilobytes_is_read_and_a_huge_one_is_refused(self):
        padding = ''.join(f'# padding line {number} {"x" * 60}\n' for number in range(600))
        self.assertGreater(len(padding), 40 * 1024)
        self.shared_env.write_text(self.shared_env.read_text() + padding)
        self.exported()
        self.output.unlink()
        self.shared_env.write_text(self.shared_env.read_text() + padding * 3)
        code, _, err = self.export()
        self.assertEqual(code, 2)
        self.assertIn('is larger than', err)


class TestFirstReviewFixes(BundleCase):
    """The second critical review: more ring sources, raw key bytes, signals, record identity, salted fingerprints."""

    def named_ring_file(self, name: str, directory: Path, current_id: str) -> Path:
        return self.private_file(
            self.root / 'etc-liwan' / name,
            f'LIWAN_BACKUP_KEYRING_DIR={directory}\nLIWAN_BACKUP_KEY_ID={current_id}\n',
        )

    def ring_with(self, files: dict[str, bytes]) -> Path:
        directory = self.root / 'host' / 'other-keys'
        directory.mkdir(parents=True)
        directory.chmod(0o700)
        for key_id, content in files.items():
            (directory / key_id).write_bytes(content + b'\n')
            (directory / key_id).chmod(0o600)
        return directory

    def run_with_ring_files(self, files: list[Path], argv: list[str] | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = recovery_bundle.main(
                [*(argv or ['export', '--environment', 'production', '--output', str(self.output)]),
                 '--passphrase-fd', str(self.passphrase_fd())],
                paths=self.paths, record_path=self.record, ring_env_files=files,
            )
        return code, out.getvalue(), err.getvalue()

    # item 2: every file that may carry the ring
    def test_the_default_sources_name_every_file_the_rotation_steps_list(self):
        self.assertEqual(
            [path.name for path in recovery_bundle.BACKUP_RING_ENV_FILES],
            ['tenant-backup.env', 'effect.env', 'shared-worker.env', 'control-backup.env'],
        )

    def test_the_shared_worker_and_control_backup_rings_join_the_bundle(self):
        worker = self.ring_with({'k8': b'backup-key-eight-0123456789abcdef0'})
        control = self.root / 'host' / 'control-keys'
        control.mkdir()
        control.chmod(0o700)
        (control / 'k9').write_bytes(b'backup-key-nine-0123456789abcdef01\n')
        (control / 'k9').chmod(0o600)
        files = [self.named_ring_file('shared-worker.env', worker, 'k8'),
                 self.named_ring_file('control-backup.env', control, 'k9')]
        self.assertEqual(self.run_with_ring_files(files)[0], 0)
        payload = recovery_bundle.open_bundle(self.output, PASSPHRASE.encode())
        self.assertEqual([source['name'] for source in payload['backup_keyring']['sources']],
                         ['release-config', 'shared-worker.env', 'control-backup.env'])
        self.assertEqual(sorted(payload['backup_keyring']['keys']), ['k1', 'k2', 'k8', 'k9'])

    # item 3: key material is bytes
    def test_a_key_file_that_is_not_utf8_round_trips_and_leaks_no_byte(self):
        binary = b'binary-\xff\xfe-key-0123456789ab'
        other = self.ring_with({'k6': binary})
        files = [self.named_ring_file('tenant-backup.env', other, 'k6')]
        code, out, err = self.run_with_ring_files(files)
        self.assertEqual((code, err), (0, ''))
        payload = recovery_bundle.open_bundle(self.output, PASSPHRASE.encode())
        self.assertEqual(base64.b64decode(payload['backup_keyring']['keys']['k6']), binary)
        fetched = self.make_artifact(key_id='k6', ring_dir=other)
        shutil.rmtree(self.root / 'host')
        code, _, err = self.verify(fetched)
        self.assertEqual((code, err), (0, ''))

    def test_a_bundle_whose_key_is_not_base64_is_refused_naming_the_id_only(self):
        keyring_part = {'current_id': 'k1', 'keys': {'k1': 'not base64 !!'}}
        with self.assertRaisesRegex(recovery_bundle.BackupError, "backup key 'k1' in the bundle is not valid"):
            recovery_bundle._decode_key('k1', keyring_part['keys']['k1'])

    # item 4: only a missing file is skipped
    def test_a_symlinked_ring_file_is_refused_not_skipped(self):
        other = self.ring_with({'k5': b'backup-key-five-0123456789abcdef012'})
        real = self.named_ring_file('real.env', other, 'k5')
        link = self.root / 'etc-liwan' / 'effect.env'
        link.symlink_to(real)
        code, _, err = self.run_with_ring_files([link])
        self.assertEqual(code, 2)
        self.assertIn('regular file', err)

    @unittest.skipIf(os.geteuid() == 0, 'root can read a file whatever its mode')
    def test_an_unreadable_ring_file_or_parent_is_refused_not_skipped(self):
        other = self.ring_with({'k5': b'backup-key-five-0123456789abcdef012'})
        unreadable = self.named_ring_file('tenant-backup.env', other, 'k5')
        unreadable.chmod(0)
        self.addCleanup(unreadable.chmod, 0o600)
        code, _, err = self.run_with_ring_files([unreadable])
        self.assertEqual(code, 2)
        self.assertIn('cannot be read', err)
        unreadable.chmod(0o600)
        unreadable.parent.chmod(0)
        self.addCleanup(unreadable.parent.chmod, 0o700)
        code, _, err = self.run_with_ring_files([unreadable])
        self.assertEqual(code, 2)
        self.assertIn('cannot be inspected', err)

    # item 5: signals
    def make_ready(self) -> Path:
        self.assertEqual(self.run_with_ring_files([])[0], 0)
        return self.make_artifact()

    def interrupting_runner(self, action):
        def runner(argv, **kwargs):
            done = subprocess.run(argv, **kwargs)
            if '-d' in argv and Path(argv[argv.index('-out') + 1]).name == artifact.ARTIFACT_NAME:
                action()  # the decrypted archive is now in --work-dir
            return done

        return runner

    def verify_with(self, fetched: Path, runner) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = recovery_bundle.main(
                ['verify', '--bundle', str(self.output), '--artifact', str(fetched), '--work-dir', str(self.work_dir),
                 '--passphrase-fd', str(self.passphrase_fd())],
                paths=self.paths, record_path=self.record, ring_env_files=[], runner=runner,
            )
        return code, out.getvalue(), err.getvalue()

    def assert_one_refusal(self, code: int, out: str, err: str, names: str = 'TERM|HUP|INT') -> None:
        self.assertEqual(code, 2)
        self.assertEqual(out, '')
        self.assertRegex(err, rf'^recovery_bundle: interrupted by SIG({names})\n$')
        self.assertEqual(list(self.work_dir.iterdir()), [])
        self.assertEqual(list(self.memory.iterdir()), [])
        self.assertFalse(self.record.exists())

    def test_each_interrupting_signal_cleans_up_the_work_directory_and_exits_two(self):
        fetched = self.make_ready()
        for number in recovery_bundle.INTERRUPTING_SIGNALS:
            with self.subTest(signal=signal.Signals(number).name):
                code, out, err = self.verify_with(fetched, self.interrupting_runner(
                    lambda number=number: os.kill(os.getpid(), number)))
                self.assert_one_refusal(code, out, err, signal.Signals(number).name[3:])

    def signal_at_entry_of(self, function, number: int):
        """Arm a one-shot: send ``number`` as ``function`` is entered, when Python runs the pending handler.

        Returns ``(arm, fired)``; the signal is sent at the first entry after ``arm()`` was called.
        """
        target, fired = function.__code__, []

        def probe(frame, event, _argument):
            if event == 'call' and frame.f_code is target and not fired:
                fired.append(number)
                sys.setprofile(None)
                os.kill(os.getpid(), number)

        self.addCleanup(sys.setprofile, None)
        return (lambda: sys.setprofile(probe)), fired

    @contextlib.contextmanager
    def path_based_rmtree(self):
        """``shutil.rmtree`` removing by path, as where it has no descriptor-based removal; records that it did."""
        real, ran = shutil._rmtree_unsafe, []

        def by_path(*args, **kwargs):
            ran.append(True)
            return real(*args, **kwargs)

        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(shutil, '_rmtree_unsafe', by_path))
            if hasattr(shutil, '_rmtree_impl'):  # newer Pythons pick the implementation once, at import
                stack.enter_context(mock.patch.object(shutil, '_rmtree_impl', by_path))
            else:
                stack.enter_context(mock.patch.object(shutil, '_use_fd_functions', False))
            yield ran

    def second_signal_during_cleanup(self, fetched: Path, entry=None):
        """Terminate the run with the extracted tree in --work-dir, then send more signals while it is removed.

        ``entry`` is a function whose first instruction receives one more signal, before the removal starts.
        """
        state = {'first': False, 'second': False}
        real_fetch, real_unlink = recovery_bundle.fetch_artifact, os.unlink
        arm, fired = self.signal_at_entry_of(entry, signal.SIGINT) if entry else (lambda: None, [True])

        def fetch_then_terminate(*args, **kwargs):
            result = real_fetch(*args, **kwargs)  # the extracted tree is now in --work-dir
            state['first'] = True
            try:
                os.kill(os.getpid(), signal.SIGTERM)
            finally:
                arm()  # armed once the first signal is raised: the handler would otherwise run inside the probe
            return result

        def unlink_with_a_second_signal(*args, **kwargs):
            if state['first'] and not state['second']:  # the first unlink after the first signal is the tree's own
                state['second'] = True
                os.kill(os.getpid(), signal.SIGHUP)  # lands inside the removal of the extracted tree
            return real_unlink(*args, **kwargs)

        with mock.patch.object(recovery_bundle, 'fetch_artifact', fetch_then_terminate), \
                mock.patch.object(os, 'unlink', unlink_with_a_second_signal):
            code, out, err = self.verify_with(fetched, runner=subprocess.run)
        self.assertTrue(state['second'])
        self.assertTrue(fired, 'the signal at the entry of the function was never sent')
        self.assert_one_refusal(code, out, err)

    def test_a_second_signal_during_cleanup_leaves_no_decrypted_file(self):
        self.second_signal_during_cleanup(self.make_ready())

    def test_a_second_signal_during_cleanup_is_held_while_another_thread_is_alive(self):
        """A signal mask covers one thread; with a second one alive the kernel hands the signal to that thread."""
        stop = threading.Event()
        bystander = threading.Thread(target=stop.wait)
        bystander.start()
        self.addCleanup(bystander.join)
        self.addCleanup(stop.set)
        self.second_signal_during_cleanup(self.make_ready())

    def test_a_second_signal_during_cleanup_is_held_on_the_path_without_directory_descriptors(self):
        with self.path_based_rmtree() as ran:
            self.second_signal_during_cleanup(self.make_ready())
        self.assertTrue(ran, 'the path-based removal never ran')

    def removal_entry_points(self):
        """Every function the removal of a directory enters, outermost first."""
        return {
            'our __exit__': recovery_bundle._UninterruptedTemporaryDirectory.__exit__,
            'tempfile __exit__': tempfile.TemporaryDirectory.__exit__,
            'tempfile cleanup': tempfile.TemporaryDirectory.cleanup,
            'shutil.rmtree': shutil.rmtree,
        }

    def test_a_signal_at_the_entry_of_each_function_of_the_removal_is_held(self):
        """The handler runs at a function's first instruction, before any code there could hold it."""
        fetched = self.make_ready()
        for name, function in self.removal_entry_points().items():
            with self.subTest(entry=name):
                self.second_signal_during_cleanup(fetched, entry=function)

    def test_a_signal_at_the_entry_of_the_removal_of_a_finished_run_is_reported_afterwards(self):
        fetched = self.make_ready()
        for name, function in self.removal_entry_points().items():
            with self.subTest(entry=name):
                arm, fired = self.signal_at_entry_of(function, signal.SIGINT)
                arm()
                code, out, err = self.verify_with(fetched, runner=subprocess.run)
                self.assertTrue(fired)
                self.assert_one_refusal(code, out, err, 'INT')

    def test_a_signal_in_each_window_of_the_handlers_loses_none_of_them(self):
        """Whenever a signal lands while the handlers are swapped, all three are back and the exit is clean."""
        fetched = self.make_ready()
        real_signal, real_getsignal = signal.signal, signal.getsignal
        ours = recovery_bundle._interrupt
        # name: (when it is sent, the signal sent, what the run ends with)
        windows = {
            'before the first handler is installed': ('first read', signal.SIGINT, 'refused'),
            'while they are installed': (lambda n, h: n == signal.SIGTERM and h is ours, signal.SIGINT, 'refused'),
            'while they are put back, SIGINT still ours': (
                lambda n, h: n == signal.SIGHUP and h is not ours, signal.SIGINT, 'dropped'),
            'while they are put back, SIGTERM still ours': (
                lambda n, h: n == signal.SIGHUP and h is not ours, signal.SIGTERM, 'dropped'),
            'right after SIGINT itself is put back': (
                lambda n, h: n == signal.SIGINT and h is not ours, signal.SIGINT, 'ctrl-c'),
        }
        for window, (when, sent_signal, ending) in windows.items():
            with self.subTest(window=window):
                sent = []

                def send_once():
                    if not sent:
                        sent.append(sent_signal)
                        os.kill(os.getpid(), sent_signal)

                def spy_signal(number, handler):
                    previous = real_signal(number, handler)
                    if callable(when) and when(number, handler):
                        send_once()
                    return previous

                def spy_getsignal(number):
                    handler = real_getsignal(number)
                    if when == 'first read':
                        send_once()
                    return handler

                with mock.patch.object(signal, 'signal', spy_signal), \
                        mock.patch.object(signal, 'getsignal', spy_getsignal):
                    code, out, err = self.verify_with(fetched, runner=subprocess.run)
                self.assertTrue(sent)
                if ending == 'refused':  # before the command started: nothing was done
                    self.assert_one_refusal(code, out, err, 'INT')
                elif ending == 'dropped':  # the command was done: its result stands, the late signal is dropped
                    self.assertEqual((code, err), (0, ''))
                    self.assertTrue(self.record.exists())
                else:  # a Ctrl-C that meets the original handler: the same one line
                    self.assertEqual((code, err), (2, 'recovery_bundle: interrupted by SIGINT\n'))
                self.assertEqual(list(self.work_dir.iterdir()), [])
                self.record.unlink(missing_ok=True)

    def test_a_failed_removal_leaves_no_held_signal_behind(self):
        def failing_cleanup(_directory):
            os.kill(os.getpid(), signal.SIGHUP)  # held: the frame chain holds our __exit__
            raise PermissionError(1, 'Operation not permitted')

        directory = recovery_bundle._UninterruptedTemporaryDirectory(prefix='unpack-', dir=self.work_dir)
        with recovery_bundle._signals_raise():
            with mock.patch.object(tempfile.TemporaryDirectory, 'cleanup', failing_cleanup):
                with self.assertRaises(PermissionError), directory:
                    pass
            self.assertEqual(recovery_bundle._deferred, [])
        directory.cleanup()

    def test_the_finalizer_of_a_directory_nobody_closed_removes_it_under_the_same_protection(self):
        sent, unraisable, real_unlink = [], [], os.unlink

        def unlink_with_a_signal(*args, **kwargs):
            if not sent:
                sent.append(signal.SIGHUP)
                os.kill(os.getpid(), signal.SIGHUP)
            return real_unlink(*args, **kwargs)

        with mock.patch.object(sys, 'unraisablehook', unraisable.append), warnings.catch_warnings():
            warnings.simplefilter('ignore', ResourceWarning)
            with self.assertRaises(recovery_bundle.InterruptedBySignal):  # held in the finalizer, reported at the end
                with recovery_bundle._signals_raise():
                    leaked = recovery_bundle._UninterruptedTemporaryDirectory(prefix='unpack-', dir=self.work_dir)
                    for index in range(3):
                        Path(leaked.name, f'secret{index}').write_text('decrypted', encoding='utf-8')
                    with mock.patch.object(os, 'unlink', unlink_with_a_signal):
                        del leaked
                        gc.collect()
        self.assertTrue(sent)
        self.assertEqual(unraisable, [])
        self.assertEqual(list(self.work_dir.iterdir()), [])

    def test_a_signal_during_a_clean_exit_cleanup_is_reported_afterwards(self):
        """A signal that arrives while a finished run removes its directories still ends it with exit code 2."""
        fetched = self.make_ready()
        state = {'sent': False}
        real_unlink = os.unlink

        def unlink_with_a_signal(*args, **kwargs):
            if not state['sent']:
                state['sent'] = True
                os.kill(os.getpid(), signal.SIGTERM)
            return real_unlink(*args, **kwargs)

        with mock.patch.object(os, 'unlink', unlink_with_a_signal):
            code, out, err = self.verify_with(fetched, runner=subprocess.run)
        self.assertTrue(state['sent'])
        self.assert_one_refusal(code, out, err, 'TERM')

    def test_a_signal_held_after_the_last_clear_of_the_removal_is_reported(self):
        """A SIGTERM noted after the final ``_deferred.clear()`` of ``__exit__`` is raised when the command ends."""
        fetched = self.make_ready()
        exit_code = recovery_bundle._UninterruptedTemporaryDirectory.__exit__.__code__
        clears = []

        class SendAfterTheLastRemoval(list):
            def clear(self) -> None:
                super().clear()
                if sys._getframe(1).f_code is exit_code:
                    clears.append(True)
                    if len(clears) == 3:  # verify removes three directories (bundle, unpack, scratch); this is the last
                        os.kill(os.getpid(), signal.SIGTERM)  # lands while the __exit__ frame is on the chain

        held = SendAfterTheLastRemoval()
        with mock.patch.object(recovery_bundle, '_deferred', held):
            code, out, err = self.verify_with(fetched, runner=subprocess.run)
            self.assertEqual(list(held), [])
        self.assertEqual(len(clears), 3)
        self.assertEqual((code, err), (2, 'recovery_bundle: interrupted by SIGTERM\n'))
        self.assertIn('recovery_bundle: verified the artifact', out)  # the command was done: its record stays valid
        self.assertTrue(self.record.exists())
        self.assertEqual(list(self.work_dir.iterdir()), [])
        self.assertEqual(list(self.memory.iterdir()), [])
        for number in recovery_bundle.INTERRUPTING_SIGNALS:
            self.assertNotEqual(signal.getsignal(number), recovery_bundle._interrupt)

    def test_a_signal_that_was_ignored_at_the_start_stays_ignored(self):
        fetched = self.make_ready()
        original = signal.signal(signal.SIGHUP, signal.SIG_IGN)
        self.addCleanup(signal.signal, signal.SIGHUP, original)
        seen: list[object] = []

        def hang_up() -> None:
            seen.append(signal.getsignal(signal.SIGHUP))
            os.kill(os.getpid(), signal.SIGHUP)

        code, _, err = self.verify_with(fetched, self.interrupting_runner(hang_up))
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(seen, [signal.SIG_IGN])
        self.assertEqual(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)
        self.assertEqual(list(self.work_dir.iterdir()), [])

    def test_ctrl_c_is_a_one_line_refusal_and_cleans_up(self):
        fetched = self.make_ready()
        code, out, err = self.verify_with(fetched, self.interrupting_runner(
            lambda: os.kill(os.getpid(), signal.SIGINT)))
        self.assert_one_refusal(code, out, err, 'INT')

    # item 6: no partial file on any exit
    def test_an_interrupt_while_copying_to_a_volume_that_cannot_link_leaves_no_file(self):
        fsyncs = []

        def interrupt_the_second_fsync(_descriptor):
            fsyncs.append(True)
            if len(fsyncs) == 2:
                os.kill(os.getpid(), signal.SIGINT)

        with mock.patch.object(recovery_bundle.os, 'link', side_effect=PermissionError(1, 'Operation not permitted')), \
                mock.patch.object(recovery_bundle.os, 'fsync', interrupt_the_second_fsync):
            code, _, err = self.export()
        self.assertEqual((code, err), (2, 'recovery_bundle: interrupted by SIGINT\n'))
        self.assertEqual(list(self.output.parent.iterdir()), [])

    # item 7: the record belongs to one environment
    def test_a_bundle_of_another_environment_never_replaces_the_record(self):
        config = load_config(self.paths, 'production')
        staging = self.root / 'out' / 'staging.enc'
        recovery_bundle.export_bundle(config, 'staging', staging, PASSPHRASE.encode(), ring_env_files=[],
                                      now=datetime(2026, 12, 11, tzinfo=timezone.utc))
        fetched = self.make_ready()
        self.assertEqual(self.verify(fetched)[0], 0)
        before = self.record.read_text()
        code, _, err = self.verify(fetched, bundle=staging)
        self.assertEqual(code, 2)
        self.assertIn("is for environment 'production' and this bundle for 'staging'", err)
        self.assertEqual(self.record.read_text(), before)
        self.assertEqual(self.verify(fetched, bundle=staging, extra=['--replace-record'])[0], 0)
        self.assertEqual(json.loads(self.record.read_text())['environment'], 'staging')

    # item 8: salted fingerprints
    def test_the_fingerprints_are_salted_per_record(self):
        fetched = self.make_ready()
        self.assertEqual(self.verify(fetched)[0], 0)
        first = json.loads(self.record.read_text())
        self.assertRegex(first['fingerprint_salt'], r'^[0-9a-f]{32}$')
        self.assertEqual(self.verify(fetched, extra=['--replace-record'])[0], 0)
        second = json.loads(self.record.read_text())
        self.assertNotEqual(first['fingerprint_salt'], second['fingerprint_salt'])
        self.assertEqual(set(first['fingerprints']), set(second['fingerprints']))
        for name, value in first['fingerprints'].items():
            self.assertNotEqual(value, second['fingerprints'][name])
        self.assert_no_secret(self.record.read_text())


class TestRestoreKeys(BundleCase):
    """``restore-keys`` puts a bundle's keys back on a rebuilt host, refuses before writing, and never prints a value."""

    MANAGED = {name for ring, current, _ in recovery_bundle.RINGS for name in (ring, current)} | {'AI_TOKEN_KEY'}

    def rebuilt(self) -> Path:
        """Export from the working host, make one real artifact, then turn the host into a freshly brought-up one."""
        self.exported()
        fetched = self.make_artifact()
        self.original = self.host_collected()
        self.fresh_host()
        return fetched

    def restored(self) -> str:
        code, out, err = self.restore()
        self.assertEqual((code, err), (0, ''), out)
        return out

    def assert_refused(self, message: str, *args: str, passphrase: str = PASSPHRASE) -> str:
        """A refusal: exit 2, one stderr line holding ``message``, nothing on stdout, every file as it was."""
        before = self.tree_state()
        code, out, err = self.restore(*args, passphrase=passphrase)
        self.assertEqual(code, 2, out)
        self.assertEqual(out, '')
        self.assertIn(message, err)
        self.assertEqual(err.count('\n'), 1)
        self.assertEqual(self.tree_state(), before)
        self.assertEqual(self.staged_leftovers(), [])
        self.assert_no_secret(err)
        return err

    def unmanaged(self, lines: list[str]) -> list[str]:
        """The lines of an env file that no key of the bundle owns."""
        return [line for line in lines if line.split('=')[0] not in self.MANAGED]

    def mode_of(self, path: Path) -> int:
        return stat.S_IMODE(path.stat().st_mode)

    def staged_leftovers(self) -> list[Path]:
        return sorted(path for base in (self.root / 'host', self.root / 'etc-liwan-release')
                      for path in base.rglob(f'{recovery_bundle.STAGED_FILE_PREFIX}*'))

    def second_ring(self, directory_name: str, files: dict[str, str]) -> Path:
        directory = self.root / 'host' / directory_name
        directory.mkdir(parents=True)
        directory.chmod(0o700)
        for key_id, line in files.items():
            self.private_file(directory / key_id, line + '\n')
        return directory

    def name_ring(self, env_file: Path, directory: Path, current_id: str) -> None:
        self.private_file(env_file, f'LIWAN_BACKUP_KEYRING_DIR={directory}\nLIWAN_BACKUP_KEY_ID={current_id}\n')

    def with_tenant_ring(self) -> Path:
        """A second source: the tenant backups seal with their own ring, named in ``tenant-backup.env``."""
        other = self.second_ring('tenant-backup-keys', {'k5': 'backup-key-five-0123456789abcdef012'})
        self.name_ring(self.tenant_backup_env, other, 'k5')
        return other

    def save_trees(self) -> Path:
        saved = self.root / 'saved'
        for name in ('host', 'etc-liwan-release', 'etc-liwan'):
            if (self.root / name).exists():
                shutil.copytree(self.root / name, saved / name)
        return saved

    def reset_trees(self, saved: Path) -> None:
        for tree in saved.iterdir():
            shutil.rmtree(self.root / tree.name)
            shutil.copytree(tree, self.root / tree.name)

    # --- the restore itself ------------------------------------------------------------------------------

    def test_a_fresh_host_gets_every_item_back_and_the_restored_ring_opens_the_artifact(self):
        fetched = self.rebuilt()
        out = self.restored()
        collected = self.host_collected()
        self.assertEqual(collected['items'], self.original['items'])
        self.assertEqual(collected['backup_keyring'], self.original['backup_keyring'])
        store = FilesystemStore(fetched)
        with tempfile.TemporaryDirectory(dir=self.root) as unpack:
            opened = fetch_artifact(
                store, recovery_bundle._artifact_ref(store), Path(unpack) / 'artifact', keyring=Keyring(self.ring_dir, 'k1'),
            )
        self.assertEqual(opened.manifest.tenant, 'acme')
        code, _, err = self.verify(fetched, extra=['--no-record'])
        self.assertEqual((code, err), (0, ''))
        self.assert_no_secret(out)

    def test_the_report_names_each_item_and_what_happened_to_it(self):
        self.rebuilt()
        lines = self.restored().splitlines()
        self.assertEqual(lines[-1], 'recovery_bundle: restore-keys: 5 written, 11 replaced, 0 unchanged')
        self.assertEqual(len(lines), 17)
        for line in (
            f'replaced LIWAN_SECRET_KEYS {self.shared_env}', f'written AI_KEY_ENCRYPTION_KEYS {self.shared_env}',
            f'replaced AI_TOKEN_KEY {self.shared_env}', f'replaced ADMIN_SECRET_KEY_ID {self.control_env}',
            f'replaced control-db-password {self.private_dir / "control-db-password"}',
            f'written oci_naming_key {self.storage_dir / "oci_naming_key"}',
            f'replaced release-proof-signing-key {self.proof_key}',
            f'written backup-key:k1 {self.ring_dir / "k1"}', f'written backup-key:k2 {self.ring_dir / "k2"}',
        ):
            self.assertIn(line, lines)

    def test_the_env_files_keep_their_other_lines_their_mode_and_their_owner(self):
        self.rebuilt()
        before = self.shared_env.read_text().splitlines()
        info = self.shared_env.stat()
        self.restored()
        after = self.shared_env.read_text().splitlines()
        after_info = self.shared_env.stat()
        self.assertEqual((stat.S_IMODE(after_info.st_mode), after_info.st_uid, after_info.st_gid),
                         (0o640, info.st_uid, info.st_gid))
        self.assertEqual(self.unmanaged(after), self.unmanaged(before))
        self.assertIn('OTHER_SETTING=keep me', after)
        self.assertEqual(before.index('LIWAN_SECRET_KEYS=REPLACE_WITH_ring'),
                         after.index(f'LIWAN_SECRET_KEYS={SECRETS["LIWAN_SECRET_KEYS"]}'))
        self.assertEqual(common.parse_env_text(self.shared_env.read_text())['AI_KEY_ENCRYPTION_KEY_ID'], 'i1')

    def test_a_ring_that_was_absent_is_appended_with_its_id(self):
        self.exported()
        self.write_env_files(control={'PAYMENT_TOKEN_KEYS': None, 'PAYMENT_TOKEN_KEY_ID': None})
        out = self.restored()
        self.assertIn(f'written PAYMENT_TOKEN_KEYS {self.control_env}', out)
        self.assertEqual(common.parse_env_text(self.control_env.read_text())['PAYMENT_TOKEN_KEY_ID'], 'p1')

    def test_files_get_the_modes_and_owners_bring_up_gives_them(self):
        self.rebuilt()
        self.restored()
        for name in recovery_bundle.PASSWORD_FILES:
            self.assertEqual(self.mode_of(self.private_dir / name), 0o400)
        self.assertEqual(self.mode_of(self.storage_dir / 'oci_naming_key'), bringup.TENANT_STORAGE_FILE_MODE)
        self.assertEqual(self.mode_of(self.ring_dir), 0o700)
        for key_id in BACKUP_KEYS:
            self.assertEqual(self.mode_of(self.ring_dir / key_id), 0o600)
        self.assertEqual(len(self.ownership.owners), 9)
        self.assertEqual(self.ownership.owners.count((bringup.TENANT_STORAGE_FILE_UID, bringup.TENANT_STORAGE_FILE_UID)), 1)
        ring = self.ring_dir.stat()
        self.assertGreaterEqual(self.ownership.owners.count((ring.st_uid, ring.st_gid)), 2)

    def test_the_proof_key_replaces_the_generated_one_and_its_stale_public_key_is_removed(self):
        self.rebuilt()
        public = Path(f'{self.proof_key}.pub')
        self.assertTrue(public.exists())
        self.restored()
        self.assertEqual(self.proof_key.read_text(), PEM)
        self.assertEqual(stat.S_IMODE(self.proof_key.stat().st_mode), 0o600)
        self.assertFalse(public.exists())

    def test_an_absent_proof_key_is_written_as_root_with_mode_0600(self):
        self.rebuilt()
        self.proof_key.unlink()
        Path(f'{self.proof_key}.pub').unlink()
        self.restored()
        self.assertEqual(stat.S_IMODE(self.proof_key.stat().st_mode), bringup.PROOF_KEY_MODE)
        self.assertIn((bringup.ROOT_UID, bringup.ROOT_UID), self.ownership.owners)

    def test_a_second_run_changes_nothing(self):
        self.rebuilt()
        self.restored()
        before = self.tree_state()
        self.ownership.owners.clear()
        out = self.restored()
        self.assertEqual(self.tree_state(), before)
        self.assertEqual(self.ownership.owners, [])
        self.assertEqual(out.splitlines()[-1], 'recovery_bundle: restore-keys: 0 written, 0 replaced, 16 unchanged')
        self.assertNotRegex(out, r'(?m)^(written|replaced) ')

    def test_a_host_that_already_holds_the_bundles_keys_is_left_alone(self):
        self.exported()
        before = self.tree_state()
        out = self.restored()
        self.assertEqual(self.tree_state(), before)
        self.assertNotRegex(out, r'(?m)^(written|replaced) ')

    def test_a_dry_run_prints_the_plan_and_writes_nothing(self):
        self.rebuilt()
        before = self.tree_state()
        self.ownership.effective_uid = 1000  # a dry run needs no root
        code, out, err = self.restore('--dry-run')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(self.tree_state(), before)
        self.assertIn(f'written oci_naming_key {self.storage_dir / "oci_naming_key"}', out)
        self.assertEqual(out.splitlines()[-1],
                         'recovery_bundle: restore-keys: 5 written, 11 replaced, 0 unchanged (dry run, nothing written)')
        self.assertEqual(self.ownership.owners, [])

    def test_each_source_ring_gets_the_keys_its_source_named(self):
        other = self.with_tenant_ring()
        self.exported()
        original = self.host_collected()
        (other / 'k5').unlink()
        for key_id in BACKUP_KEYS:
            (self.ring_dir / key_id).unlink()
        self.restored()
        self.assertEqual(self.host_collected()['backup_keyring'], original['backup_keyring'])
        self.assertEqual(sorted(path.name for path in other.iterdir()), ['k5'])
        self.assertEqual(sorted(path.name for path in self.ring_dir.iterdir()), ['k1', 'k2'])

    def test_a_ring_env_file_is_never_edited(self):
        other = self.with_tenant_ring()
        self.exported()
        self.fresh_host()
        (other / 'k5').unlink()
        before = self.tenant_backup_env.read_bytes()
        self.restored()
        self.assertEqual(self.tenant_backup_env.read_bytes(), before)

    # --- the refusals: a, the bundle -----------------------------------------------------------------------

    def test_a_wrong_passphrase_or_a_changed_bundle_is_refused(self):
        self.rebuilt()
        self.assert_refused('bundle authentication failed', passphrase='another long passphrase here')
        raw = bytearray(self.output.read_bytes())
        raw[-40] ^= 1
        self.output.write_bytes(bytes(raw))
        self.assert_refused('bundle authentication failed')

    def test_a_bundle_exported_for_another_environment_is_refused(self):
        shutil.copy(self.release_config, self.release_config.with_name('staging.env'))
        code, _, err = self.run_command(['export', '--environment', 'staging', '--output', str(self.output)])
        self.assertEqual((code, err), (0, ''))
        self.assert_refused("exported for environment 'staging', not 'production'")

    # --- b, a host that served a release -------------------------------------------------------------------

    def test_a_host_that_served_a_release_is_refused(self):
        self.rebuilt()
        served = pools.plan(load_config(self.paths, 'production'), 'production',
                            self.paths.state_root).owner_paths.state / 'served.json'
        served.parent.mkdir(parents=True)
        served.write_text('{}')
        self.assert_refused('has served a release')

    def test_a_pre_pool_served_record_is_refused_too(self):
        self.rebuilt()
        served = self.paths.state_root / 'production' / 'served.json'
        served.parent.mkdir(parents=True)
        served.write_text('{}')
        self.assert_refused('has served a release')

    def test_a_host_whose_release_state_cannot_be_judged_is_refused(self):
        self.rebuilt()
        self.private_file(self.release_config, self.release_config.read_text() + 'LIWAN_RELEASE_OWNER_POOL=elsewhere\n')
        self.assert_refused('cannot be judged')

    def test_a_run_that_is_not_root_is_refused(self):
        self.rebuilt()
        self.ownership.effective_uid = 1000
        self.assert_refused('must run as root')

    # --- c, the chain and links ----------------------------------------------------------------------------

    def test_a_missing_chain_file_or_setting_is_refused(self):
        self.rebuilt()
        moved = self.control_env.with_name('control.moved')
        self.control_env.rename(moved)
        self.assert_refused('the control env file cannot be read')
        moved.rename(self.control_env)
        self.write_env_files(shared={'LIWAN_CONTROL_PRIVATE_DIR': None})
        self.assert_refused('LIWAN_CONTROL_PRIVATE_DIR is missing or empty')

    def test_a_password_file_that_is_a_link_is_refused(self):
        self.rebuilt()
        path = self.private_dir / 'control-db-owner-password'
        real = self.private_dir / 'real-password'
        path.chmod(0o600)
        path.rename(real)
        path.symlink_to(real)
        self.assert_refused('must be a regular file that is not a link')

    def test_a_directory_that_is_a_link_is_refused(self):
        self.rebuilt()
        moved = self.root / 'host' / 'private-real'
        self.private_dir.rename(moved)
        self.private_dir.symlink_to(moved)
        self.assert_refused('must be a directory that is not a link')

    def test_a_ring_env_file_that_is_a_link_is_refused(self):
        self.with_tenant_ring()
        self.exported()
        self.fresh_host()
        real = self.tenant_backup_env.with_name('real.env')
        self.tenant_backup_env.rename(real)
        self.tenant_backup_env.symlink_to(real)
        self.assert_refused('must be a regular file that is not a link')

    # --- d, a directory or a file that bring-up should have made -------------------------------------------

    def test_a_missing_directory_is_refused_and_never_created(self):
        self.rebuilt()
        moved = self.private_dir.with_name('private-moved')
        self.private_dir.rename(moved)
        self.assert_refused('does not exist; restore-keys never creates a directory')
        self.assertFalse(self.private_dir.exists())
        moved.rename(self.private_dir)
        shutil.rmtree(self.storage_dir)
        self.assert_refused('does not exist; restore-keys never creates a directory')
        self.assertFalse(self.storage_dir.exists())

    def test_a_missing_proof_key_directory_is_refused(self):
        self.rebuilt()
        shutil.rmtree(self.proof_key.parent)
        self.assert_refused('does not exist; restore-keys never creates a directory')

    def test_a_missing_password_file_asks_for_init_host(self):
        self.rebuilt()
        (self.private_dir / 'control-db-app-password').unlink()
        self.assert_refused('run init-host.sh first')

    def test_a_ring_directory_that_is_not_0700_or_is_missing_is_refused(self):
        self.rebuilt()
        self.ring_dir.chmod(0o755)
        self.assert_refused('mode 0700')
        self.ring_dir.chmod(0o700)
        self.ring_dir.rmdir()
        self.assert_refused('does not exist; restore-keys never creates a directory')

    # --- e, a key the host already holds -------------------------------------------------------------------

    def test_a_ring_or_token_an_operator_set_that_differs_is_refused_by_name_only(self):
        self.rebuilt()
        other = 'k1:another-value-0123456789abcdef0123456789abcdef'
        for name, source in (('LIWAN_SECRET_KEYS', 'shared'), ('ADMIN_SECRET_KEYS', 'control'),
                             ('PAYMENT_TOKEN_KEYS', 'control'), ('AI_KEY_ENCRYPTION_KEYS', 'shared'),
                             ('AI_TOKEN_KEY', 'shared')):
            with self.subTest(item=name):
                self.write_env_files(**{source: {name: other}})
                err = self.assert_refused(f'{name} in ')
                self.assertNotIn('another-value', err)

    def test_a_ring_whose_id_differs_from_the_bundle_is_refused(self):
        self.rebuilt()
        self.write_env_files(shared={'LIWAN_SECRET_KEY_ID': 'k0'})
        self.assert_refused('LIWAN_SECRET_KEYS in ')

    def test_a_backup_key_file_that_differs_is_refused(self):
        self.rebuilt()
        self.private_file(self.ring_dir / 'k2', 'a-different-backup-key-0123456789ab\n')
        err = self.assert_refused("backup key 'k2' in ")
        self.assertNotIn('a-different-backup-key', err)

    def test_a_ring_holding_a_key_the_bundle_lacks_is_refused(self):
        self.rebuilt()
        self.private_file(self.ring_dir / 'k9', 'an-extra-backup-key-0123456789abcd\n')
        self.assert_refused('holds key ids the bundle does not: k9')

    def test_a_variable_assigned_twice_is_refused(self):
        self.rebuilt()
        with self.shared_env.open('a', encoding='utf-8') as handle:
            handle.write('AI_TOKEN_KEY=\n')
        self.assert_refused('AI_TOKEN_KEY is assigned on more than one line')

    def test_a_value_the_env_file_cannot_hold_unquoted_is_refused_by_name(self):
        self.write_env_files(shared={'AI_TOKEN_KEY': 'token-with-a-dollar-$-0123456789abcdef'})
        self.exported()
        self.fresh_host()
        err = self.assert_refused('AI_TOKEN_KEY holds a character restore-keys does not write')
        self.assertNotIn('token-with-a-dollar', err)

    # --- f, the backup key sources -------------------------------------------------------------------------

    def test_backup_sources_that_do_not_match_the_bundle_are_refused(self):
        other = self.with_tenant_ring()
        self.exported()
        self.fresh_host()
        (other / 'k5').unlink()
        self.tenant_backup_env.unlink()
        self.assert_refused('the bundle names release-config, tenant-backup.env; this host names release-config')
        self.name_ring(self.tenant_backup_env, other, 'k5')
        self.name_ring(self.effect_env, other, 'k5')
        self.assert_refused('this host names effect.env, release-config, tenant-backup.env')
        self.effect_env.unlink()
        self.name_ring(self.tenant_backup_env, other, 'k1')
        self.assert_refused("LIWAN_BACKUP_KEY_ID in the backup key environment tenant-backup.env is 'k1'")

    # --- the env file rewrite -----------------------------------------------------------------------------

    def test_a_crlf_file_stays_crlf_including_the_lines_appended(self):
        self.rebuilt()
        self.shared_env.write_bytes(self.shared_env.read_text().replace('\n', '\r\n').encode())
        self.restored()
        raw = self.shared_env.read_bytes()
        self.assertNotIn(b'\n', raw.replace(b'\r\n', b''))
        self.assertIn(b'AI_KEY_ENCRYPTION_KEYS=' + SECRETS['AI_KEY_ENCRYPTION_KEYS'].encode() + b'\r\n', raw)
        self.assertEqual(common.parse_env_text(raw.decode())['LIWAN_SECRET_KEYS'], SECRETS['LIWAN_SECRET_KEYS'])

    def test_a_separator_that_only_splitlines_knows_is_not_taken_as_the_files_line_ending(self):
        self.rebuilt()
        self.shared_env.write_text('FIRST=1\u2028' + self.shared_env.read_text(), encoding='utf-8')
        self.restored()
        compose_lines = self.shared_env.read_text(encoding='utf-8').split('\n')
        self.assertIn(f'AI_KEY_ENCRYPTION_KEYS={SECRETS["AI_KEY_ENCRYPTION_KEYS"]}', compose_lines)
        self.assertEqual(sum('\u2028' in line for line in compose_lines), 1)

    def test_a_file_without_a_final_newline_gets_its_appended_lines_on_their_own_lines(self):
        self.rebuilt()
        self.shared_env.write_text(self.shared_env.read_text().rstrip('\n'))
        self.restored()
        lines = self.shared_env.read_text().splitlines()
        self.assertIn('OTHER_SETTING=keep me', lines)
        self.assertIn(f'AI_KEY_ENCRYPTION_KEYS={SECRETS["AI_KEY_ENCRYPTION_KEYS"]}', lines)

    def test_a_variable_on_the_last_line_without_a_newline_is_replaced_in_place(self):
        self.rebuilt()
        kept = [line for line in self.shared_env.read_text().splitlines() if not line.startswith('AI_TOKEN_KEY=')]
        self.shared_env.write_text('\n'.join([*kept, 'AI_TOKEN_KEY=']))
        self.restored()
        self.assertEqual(self.shared_env.read_text().splitlines().count(f'AI_TOKEN_KEY={SECRETS["AI_TOKEN_KEY"]}'), 1)
        self.assertEqual(common.parse_env_text(self.shared_env.read_text())['AI_TOKEN_KEY'], SECRETS['AI_TOKEN_KEY'])

    def test_a_commented_out_assignment_is_left_alone_and_the_real_line_is_appended(self):
        self.exported()
        self.write_env_files(control={'PAYMENT_TOKEN_KEYS': None, 'PAYMENT_TOKEN_KEY_ID': None})
        with self.control_env.open('a', encoding='utf-8') as handle:
            handle.write('#PAYMENT_TOKEN_KEYS=p0:commented-out\n  # PAYMENT_TOKEN_KEY_ID=p0\n')
        self.restored()
        lines = self.control_env.read_text().splitlines()
        self.assertIn('#PAYMENT_TOKEN_KEYS=p0:commented-out', lines)
        self.assertIn('  # PAYMENT_TOKEN_KEY_ID=p0', lines)
        self.assertIn(f'PAYMENT_TOKEN_KEYS={SECRETS["PAYMENT_TOKEN_KEYS"]}', lines)

    def test_an_export_prefix_on_a_managed_variable_is_refused_by_name(self):
        self.rebuilt()
        with self.shared_env.open('a', encoding='utf-8') as handle:
            handle.write('export AI_TOKEN_KEY=\n')
        self.assert_refused('AI_TOKEN_KEY is assigned with an export prefix')
        self.private_file(self.shared_env, self.shared_env.read_text().replace('export AI_TOKEN_KEY=\n', 'export OTHER=1\n'))
        self.restored()
        self.assertIn('export OTHER=1', self.shared_env.read_text().splitlines())

    def test_a_value_with_any_character_outside_the_safe_set_is_refused_by_name(self):
        self.exported()
        self.output.unlink()
        for character in ' "\'$#\\;&|<>()`!*%@^{}[]?\u00e9\t':
            with self.subTest(character=character):
                self.write_env_files(shared={'AI_TOKEN_KEY': f'token{character}0123456789abcdef0123456789'})
                self.exported()
                self.write_env_files(shared={'AI_TOKEN_KEY': ''})
                self.assert_refused('AI_TOKEN_KEY holds a character restore-keys does not write')
                self.output.unlink()

    # --- reading what a less privileged account can swap ---------------------------------------------------

    def test_a_link_or_a_fifo_in_place_of_a_file_is_refused_at_once(self):
        target = self.root / 'host' / 'target'
        target.write_text('x')
        link, fifo = self.root / 'host' / 'link', self.root / 'host' / 'fifo'
        link.symlink_to(target)
        os.mkfifo(fifo)
        for path in (link, fifo):
            with self.subTest(path=path.name), self.assertRaisesRegex(
                recovery_bundle.BackupError, 'must be a regular file that is not a link',
            ):
                recovery_bundle._read_file_and_info(path, 'the file', 100)

    def test_a_file_that_grows_past_the_limit_while_it_is_read_is_refused(self):
        big = self.root / 'host' / 'big'
        big.write_bytes(b'x' * 101)
        with self.assertRaisesRegex(recovery_bundle.BackupError, 'larger than 100 bytes'):
            recovery_bundle._read_file_and_info(big, 'the file', 100)

    def test_the_commit_does_not_open_a_staged_file_again_by_path(self):
        self.rebuilt()
        with mock.patch.object(common, 'sync_path', side_effect=AssertionError('reopened by path')), \
                mock.patch.object(common, 'replace_synced', side_effect=AssertionError('reopened by path')):
            self.restored()
        self.assertEqual(self.host_collected()['items'], self.original['items'])

    # --- a failure part way, a signal, a result that does not read back --------------------------------------

    def test_a_failure_while_staging_leaves_every_file_as_it_was_at_each_step(self):
        self.rebuilt()
        before = self.tree_state()
        step = 0
        while True:
            self.ownership.owners.clear()
            self.ownership.fail_at = step
            code, out, _ = self.restore()
            if code == 0:
                break
            self.assertEqual((code, out), (2, ''))
            self.assertEqual(self.tree_state(), before, f'step {step}')
            self.assertEqual(self.staged_leftovers(), [])
            step += 1
        self.assertEqual(step, 9)

    def test_a_failure_during_the_renames_leaves_each_file_old_or_new_and_a_second_run_finishes(self):
        self.rebuilt()
        saved = self.save_trees()
        real_replace = os.replace
        renames = 0
        while True:
            before, done = self.tree_state(), []

            def failing(source, target, done=done, limit=renames):
                if len(done) == limit:
                    raise OSError(5, 'injected fault')
                done.append(str(target))
                return real_replace(source, target)

            with mock.patch('os.replace', failing):
                code, out, _ = self.restore()
            if code == 0:
                break
            self.assertEqual((code, out), (2, ''))
            self.assertEqual(self.staged_leftovers(), [])
            after = self.tree_state()
            self.assertEqual({path for path in after if after[path][:2] != before.get(path, ())[:2]}, set(done))
            self.restored()
            self.assertEqual(self.host_collected()['items'], self.original['items'])
            self.reset_trees(saved)
            renames += 1
        self.assertEqual(renames, 9)

    @contextlib.contextmanager
    def failing_nth(self, owner: object, name: str, n: int):
        """Make the n-th call (from 0) of ``owner.name`` raise; the write of the passphrase pipe is not counted."""
        real, calls = getattr(owner, name), []

        def wrapper(*args, **kwargs):
            if args[1:2] != ((PASSPHRASE + '\n').encode(),):
                if len(calls) == n:
                    raise OSError(5, 'injected fault')
                calls.append(args)
            return real(*args, **kwargs)

        with mock.patch.object(owner, name, wrapper):
            yield

    def sweep_faults(self, owner: object, name: str) -> int:
        """Fail ``owner.name`` at each of its calls in turn: every file ends wholly old or wholly new, none is staged."""
        self.rebuilt()
        saved = self.save_trees()
        before = self.tree_state()
        self.restored()
        final = self.tree_state()
        self.reset_trees(saved)
        failures = 0
        while True:
            with self.failing_nth(owner, name, failures):
                code, out, _ = self.restore()
            if code == 0:
                return failures
            self.assertEqual((code, out), (2, ''))
            self.assertEqual(self.staged_leftovers(), [])
            for path, state in self.tree_state().items():
                self.assertIn(state[:2], (before.get(path, ())[:2], final.get(path, ())[:2]), f'{name} #{failures}')
            self.restored()
            self.assertEqual(self.host_collected()['items'], self.original['items'])
            self.reset_trees(saved)
            failures += 1

    def test_a_failure_of_mkstemp_leaves_each_file_old_or_new(self):
        self.assertGreaterEqual(self.sweep_faults(tempfile, 'mkstemp'), 9)

    def test_a_failure_of_write_leaves_each_file_old_or_new(self):
        self.assertGreaterEqual(self.sweep_faults(os, 'write'), 9)

    def test_a_failure_of_fchmod_leaves_each_file_old_or_new(self):
        self.assertGreaterEqual(self.sweep_faults(os, 'fchmod'), 9)

    def test_a_failure_of_fsync_of_a_file_or_a_directory_leaves_each_file_old_or_new(self):
        self.assertGreaterEqual(self.sweep_faults(os, 'fsync'), 18)

    def test_a_termination_signal_while_a_file_is_being_staged_is_held_until_the_end(self):
        self.rebuilt()
        real_mkstemp, sent = tempfile.mkstemp, []

        def mkstemp(*args, **kwargs):
            created = real_mkstemp(*args, **kwargs)
            if not sent:
                sent.append(created[1])
                os.kill(os.getpid(), signal.SIGTERM)  # lands between the creation and the caller's bookkeeping
            return created

        with mock.patch('tempfile.mkstemp', mkstemp):
            code, _, err = self.restore()
        self.assertEqual((code, err), (2, 'recovery_bundle: interrupted by SIGTERM\n'))
        self.assertEqual(self.host_collected()['items'], self.original['items'])
        self.assertEqual(self.staged_leftovers(), [])
        self.assertTrue(sent)
        restored_again = self.restore()
        self.assertEqual(restored_again[0], 0)
        self.assertEqual(restored_again[1].splitlines()[-1], 'recovery_bundle: restore-keys: 0 written, 0 replaced, 16 unchanged')

    def test_a_termination_signal_during_the_renames_is_held_until_they_are_done(self):
        self.rebuilt()
        real_replace = os.replace
        sent = []

        def replacing(source, target):
            if not sent:
                sent.append(target)
                os.kill(os.getpid(), signal.SIGTERM)
            return real_replace(source, target)

        with mock.patch('os.replace', replacing):
            code, _, err = self.restore()
        self.assertEqual((code, err), (2, 'recovery_bundle: interrupted by SIGTERM\n'))
        self.assertEqual(self.host_collected()['items'], self.original['items'])
        self.assertEqual(self.staged_leftovers(), [])

    def test_a_host_that_differs_from_the_bundle_after_the_restore_is_refused_by_item_name(self):
        self.rebuilt()
        real_collect = recovery_bundle.collect

        def drifting(*args, **kwargs):
            payload = real_collect(*args, **kwargs)
            payload['items']['AI_TOKEN_KEY'] = 'something-else'
            payload['backup_keyring']['keys']['k2'] = 'c29tZXRoaW5nLWVsc2U='
            return payload

        with mock.patch.object(recovery_bundle, 'collect', drifting):
            code, out, err = self.restore()
        self.assertEqual(code, 2)
        self.assertIn('still differs from the bundle in: AI_TOKEN_KEY, backup-key:k2', err)
        self.assert_no_secret(out, err)
        self.assertNotIn('something-else', err)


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
        outputs += list(self.restore()[1:])  # the working host already holds every key
        self.fresh_host()
        outputs += list(self.restore('--dry-run')[1:])
        outputs += list(self.restore(passphrase='wrong passphrase value')[1:])
        outputs += list(self.restore()[1:])  # the rebuilt host gets every key
        self.write_env_files(shared={'LIWAN_SECRET_KEYS': 'k1:REPLACE_WITH_x'})
        self.output.unlink()
        outputs += list(self.export()[1:])
        self.write_env_files(shared={'LIWAN_SECRET_KEYS': 'k1:short'})
        outputs += list(self.export()[1:])
        self.assertTrue(any(outputs))
        self.assert_no_secret(*outputs)


if __name__ == '__main__':
    unittest.main()
