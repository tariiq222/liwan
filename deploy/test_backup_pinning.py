"""Authenticated selection remains bound to exactly one source and copy."""
import contextlib
import io
import json
import os
from pathlib import Path
from unittest import mock

from deploy.backup import artifact, cli, disk_space, recover
from deploy.backup.errors import BackupError, BackupFormatError, StorageInsufficientError
from deploy.test_backup import PipelineCase, TENANT


class BackupPinTest(PipelineCase):
    def pin(self):
        manifest = self.capture()
        return recover.select_pinned(self.store, self.keyring, source=TENANT, scope='liwan_scratch',
                                     kind=manifest.kind, captured_at=manifest.payload()['captured_at'])

    def test_newer_backup_never_changes_a_pinned_restore(self):
        pin = self.pin()
        self.capture(captured_at='2026-12-24T12:00:00+00:00')
        restored = recover.fetch_artifact(self.store, pin.ref, self.root / 'fetched', keyring=self.keyring,
                                         expected_manifest_sha256=pin.manifest_sha256, runner=self.runner)
        self.assertEqual(restored.ref.captured_at, pin.ref.captured_at)

    def test_refuses_replaced_manifest_before_decrypting(self):
        pin = self.pin()
        manifest = self.store.get(pin.ref.manifest_key)
        # Same authenticated fields; different bytes violate the operator's recorded digest.
        self.store.delete(pin.ref.manifest_key)
        self.store.put(pin.ref.manifest_key, manifest + b'\n')
        destination = self.root / 'fetched'
        with self.assertRaisesRegex(BackupError, 'pinned manifest digest differs'):
            recover.fetch_artifact(self.store, pin.ref, destination, keyring=self.keyring,
                                   expected_manifest_sha256=pin.manifest_sha256, runner=self.runner)
        self.assertFalse(destination.exists())

    def test_a_matching_pin_cannot_reopen_a_retired_backup_format(self):
        pin = self.pin()
        manifest = json.loads(self.store.get(pin.ref.manifest_key))
        manifest['format'] = 'odoo-pg-bucket-v3'
        retired_manifest = json.dumps(manifest).encode()
        self.store.delete(pin.ref.manifest_key)
        self.store.put(pin.ref.manifest_key, retired_manifest)

        destination = self.root / 'fetched'
        with self.assertRaises(BackupFormatError), mock.patch.object(self.store, 'get_file') as download:
            recover.fetch_artifact(self.store, pin.ref, destination, keyring=self.keyring,
                                   expected_manifest_sha256=artifact.sha256_bytes(retired_manifest), runner=self.runner)
        download.assert_not_called()
        self.assertFalse(destination.exists())

    def test_pinned_fetch_refuses_insufficient_disk_before_downloading(self):
        pin = self.pin()
        destination = self.root / 'fetched'
        with (mock.patch('shutil.disk_usage', return_value=mock.Mock(free=0)),
              mock.patch.object(self.store, 'get_file') as download,
              self.assertRaises(StorageInsufficientError)):
            recover.fetch_artifact(self.store, pin.ref, destination, keyring=self.keyring,
                                   expected_manifest_sha256=pin.manifest_sha256, runner=self.runner)
        download.assert_not_called()
        self.assertFalse(destination.exists())

    def test_retention_survivor_checks_its_disk_reserve_before_downloading(self):
        pin = self.pin()
        available = mock.Mock(free=disk_space.STORAGE_RESERVE_BYTES)
        with (mock.patch('shutil.disk_usage', return_value=available),
              mock.patch.object(self.store, 'get_file', wraps=self.store.get_file) as download,
              self.assertRaises(StorageInsufficientError)):
            recover.require_retention_survivor(self.store, self.keyring, pin.ref, self.root / 'work')
        download.assert_not_called()

    def test_retention_survivor_stages_its_download_under_the_work_root(self):
        pin = self.pin()
        work_root = self.root / 'work'
        staged = []
        download = self.store.get_file

        def get_file(key, destination, **options):
            staged.append(Path(destination))
            return download(key, destination, **options)

        with mock.patch.object(self.store, 'get_file', side_effect=get_file):
            recover.require_retention_survivor(self.store, self.keyring, pin.ref, work_root)
        self.assertEqual(len(staged), 1)
        self.assertEqual(staged[0].parent.parent, work_root)
        self.assertEqual(list(work_root.iterdir()), [])

    def test_retention_survivor_refuses_a_relative_work_root(self):
        pin = self.pin()
        with mock.patch.object(self.store, 'get_file') as download:
            with self.assertRaisesRegex(BackupError, 'the work root must be an absolute path'):
                recover.require_retention_survivor(self.store, self.keyring, pin.ref, Path('work'))
        download.assert_not_called()

    def test_refuses_foreign_scope_candidate_and_missing_artifact(self):
        pin = self.pin()
        for changes in ({'scope': 'another_database'}, {'source': 'other'}, {'source': TENANT + '\n'},
                        {'kind': 'candidate'}, {'captured_at': '2026-11-8T000000Z'}):
            with self.subTest(changes=changes), self.assertRaises(BackupError):
                recover.PinnedArtifact.from_payload({**pin.payload(), **changes}).require_binding(TENANT, 'liwan_scratch')
        self.store.delete(pin.ref.artifact_key)
        with self.assertRaises(BackupError):
            recover.require_pinned(self.store, self.keyring, pin)

    def test_json_approvals_reject_repeated_fields(self):
        pin = self.pin()
        repeated = json.dumps(pin.payload())[:-1] + ', "scope": "liwan_scratch"}'
        with self.assertRaises(BackupError):
            recover.PinnedArtifact.from_json(repeated)

    def test_operator_can_pin_expected_tenant_scope_before_registry_recovery(self):
        self.capture()
        output = io.StringIO()
        with (mock.patch.dict(os.environ, self.key_environment(), clear=True), contextlib.redirect_stdout(output)):
            code = cli.main(['pin', '--tenant', TENANT, '--source-db', 'liwan_scratch',
                             '--store-root', str(self.root / 'bucket')])
        self.assertEqual(code, 0)
        pin = recover.PinnedArtifact.from_json(output.getvalue())
        pin.require_binding(TENANT, 'liwan_scratch')
        self.assertEqual(pin.manifest_sha256, self.pin_from_existing().manifest_sha256)

    def pin_from_existing(self):
        return recover.select_pinned(self.store, self.keyring, source=TENANT, scope='liwan_scratch')
