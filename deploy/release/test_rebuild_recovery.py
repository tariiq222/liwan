"""Offline release rebuild exercises with one durable journal and fake database commands."""
from __future__ import annotations

import json
import shutil
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from deploy.backup.recover import PinnedArtifact
from deploy.release import rebuild_recovery, release, test_rebuild
from deploy.release.test_rebuild import TAG
from deploy.release.test_release import NEW


class ApprovedRebuildTest(unittest.TestCase):
    def setUp(self):
        self.harness = test_rebuild.RebuildTest()
        self.harness.setUp()
        self.addCleanup(self.harness.doCleanups)
        self.case = self.harness.case
        self.filestore = self.case.root / 'data/filestore/tenant_one'
        shutil.rmtree(self.filestore)
        self.plan_path = self.case.root.resolve() / 'restore-plan.json'
        self.pins = {item.source: item for item in (
            PinnedArtifact('control-plane', 'liwan_control', 'hourly', '2026-11-29T123456Z', 'a' * 64),
            PinnedArtifact('t1', 'tenant_one', 'daily', '2026-11-29T050000Z', 'b' * 64),
        )}
        self.plan = {'version': 1, 'environment': 'staging', 'tag': TAG, 'targets': [
            {'artifact_ref': pin.payload(),
             'approved_until': (datetime.now(timezone.utc) + timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M:%SZ')}
            for pin in self.pins.values()]}
        release.write_json(self.plan_path, self.plan)
        with (self.case.root / 'shared.env').open('a') as stream:
            stream.write(f'LIWAN_TENANT_REGISTRY_DIR={self.case.registry_file.parent.resolve()}\n')
        self.answer_other = self.case.runner.answer
        self.case.runner.answer = self.answer
        self.commands = []
        self.fail_tenant = False
        self.scope_overrides = {}
        pinned = mock.patch.object(rebuild_recovery.Recovery, 'pinned', self.approval())
        runtime = mock.patch.object(rebuild_recovery.Recovery, 'runtime_config', return_value=self.case.root / 'runtime.json')
        pinned.start()
        runtime.start()
        self.addCleanup(pinned.stop)
        self.addCleanup(runtime.stop)

    def approval(self):
        def load(recovery, source, scope):
            pin = PinnedArtifact.from_payload(recovery.targets[source]['artifact_ref'])
            pin.require_binding(source, self.scope_overrides.get(source, scope))
            return pin, {'PYTHONPATH': str(release.ROOT)}
        return load

    def answer(self, argv, stdin):
        if argv[:4] == ['systemctl', 'show', '--property=ActiveState', '--value']:
            return 0, 'inactive\n'
        if argv[:2] == ['docker', 'ps'] and '--format' in argv and '{{.Label' in argv[-1]:
            if 'liwan-control' in argv[3]:
                return 0, 'control-db\n'
            return 0, 'db\n' if 'db' in self.case.runner.reachable else ''
        if len(argv) > 2 and argv[2].endswith('restore_control_plane.py'):
            self.commands.append('control')
            db = 'liwan_control'
            self.assertEqual(argv[argv.index('--expect-existing-oid') + 1], str(self.case.postgres.oid(db)))
            self.case.postgres.oids.pop(db)
            record = self.receipt(self.pins['control-plane'], argv)
            record.update({'target_db': db, 'target_db_oid': self.case.postgres.oid(db),
                           'source': 'control-plane', 'control_role_connect_granted': True})
            scratch = Path(argv[argv.index('--scratch-root') + 1])
            scratch.mkdir()
            release.write_json(scratch / 'control-plane-restore.json', record)
            return 0, ''
        if 'registry-recover' in argv:
            self.commands.append('registry')
            self.case.registry_file.write_text('{"schemaVersion":1,"snapshotRevision":3,"targets":[]}')
            return 0, 'registry_recovered snapshotRevision=3'
        if 'restore-original' in argv:
            self.commands.append('tenant')
            self.case.postgres.databases.add('tenant_one')
            self.case.postgres.restored.add('tenant_one')
            if self.fail_tenant:
                return 2, 'fixture interrupted after create'
            self.filestore.mkdir()
            record = self.receipt(self.pins['t1'], argv)
            record.update({'database': 'tenant_one', 'tenant': 't1', 'record_written': True,
                           'rollback_incomplete': [], 'bucket_references': 1, 'bucket_objects_verified': 1,
                           'bucket_binding_verified': True})
            release.write_json(Path(argv[argv.index('--record') + 1]), record)
            return 0, ''
        return self.answer_other(argv, stdin)

    def receipt(self, pin, argv):
        self.assertEqual(json.loads(argv[argv.index('--artifact-ref') + 1]), pin.payload())
        return {'restore_verified': True, 'artifact_key': pin.ref.artifact_key, 'artifact_kind': pin.kind,
                'artifact_captured_at': pin.ref.captured_at.isoformat(), 'source_manifest_sha256': pin.manifest_sha256}

    def command(self, *extra):
        return self.harness.rebuild(*extra)

    def prepare(self):
        self.assertEqual(self.command('--restore-plan', str(self.plan_path), '--confirm-recovery-keys'), release.EXIT_HALTED,
                         self.case.log_stream.getvalue())

    def restore_control(self):
        self.prepare()
        self.assertEqual(self.command(), release.EXIT_HALTED, self.case.log_stream.getvalue())
        self.assertEqual(self.case.result(), f'waiting {NEW} financial-reconciliation')

    def test_restores_each_target_once_and_keeps_services_off_until_approved(self):
        self.restore_control()
        self.assertEqual(self.commands, ['control'])
        self.assertEqual(self.command('--confirm-financial-reconciliation'), release.EXIT_HALTED,
                         self.case.log_stream.getvalue())
        self.assertEqual(self.case.result(), f'waiting {NEW} start-restored-services')
        self.assertEqual(self.commands, ['control', 'registry', 'tenant'])
        self.assertFalse((self.case.state / 'served.json').exists())
        self.assertEqual(self.command('--start-restored-services'), release.EXIT_OK, self.case.log_stream.getvalue())
        self.assertEqual(self.commands, ['control', 'registry', 'tenant'])

    def test_a_failure_before_the_stop_starts_over_without_the_plan_and_restores_nothing_again(self):
        self.restore_control()
        self.assertEqual(self.command('--confirm-financial-reconciliation'), release.EXIT_HALTED)
        with self.case.the_bound_list_hangs('quiescing'):
            self.assertEqual(self.command('--start-restored-services'), release.EXIT_FAILED)
        self.assertEqual(self.case.result(), 'rolled back tenant_registry_unavailable')
        self.harness.start_over('tenant_one')
        self.harness.committed()
        self.assertEqual(self.commands, ['control', 'registry', 'tenant'])

    def test_a_tenant_listing_that_hangs_is_refused_and_the_same_call_goes_on(self):
        self.restore_control()
        with self.case.hanging(lambda argv: argv[0] == 'node' and '--list' in argv):
            self.assertEqual(self.command('--confirm-financial-reconciliation'), release.EXIT_REFUSED)
        self.assertEqual(self.case.result(), 'refused tenant_registry_unavailable')
        self.assertIn('did not answer within', self.case.last_detail())
        self.assertEqual(self.command('--confirm-financial-reconciliation'), release.EXIT_HALTED)
        self.assertEqual(self.case.result(), f'waiting {NEW} start-restored-services')
        self.assertEqual(self.commands, ['control', 'registry', 'tenant'])

    def test_partial_write_is_never_resumed_or_removed_with_the_same_approval(self):
        self.restore_control()
        self.fail_tenant = True
        self.assertEqual(self.command('--confirm-financial-reconciliation'), release.EXIT_REFUSED)
        self.assertEqual(self.case.phase_record()['recovery']['in_progress'], 't1')
        self.assertEqual(self.command(), release.EXIT_REFUSED)
        self.assertEqual(self.case.result(), 'refused rebuild_restore_uncertain')
        self.assertIn('tenant_one', self.case.postgres.databases)
        self.assertEqual(self.commands, ['control', 'registry', 'tenant'])

    def test_altered_plan_is_rejected_and_does_not_replace_the_pins(self):
        self.prepare()
        self.plan['targets'][0]['artifact_ref']['manifest_sha256'] = 'c' * 64
        release.write_json(self.plan_path, self.plan)
        self.assertEqual(self.command('--restore-plan', str(self.plan_path)), release.EXIT_REFUSED)
        self.assertEqual(self.case.result(), 'refused rebuild_plan_changed')
        self.assertEqual(self.commands, [])
        self.assertEqual(self.case.phase_record()['recovery']['targets']['control-plane']['artifact_ref']['manifest_sha256'],
                         'a' * 64)

    def test_a_pin_with_wrong_original_scope_does_not_run_the_tenant_restore(self):
        self.restore_control()
        self.scope_overrides['t1'] = 'other_scope'
        self.assertEqual(self.command('--confirm-financial-reconciliation'), release.EXIT_REFUSED)
        self.assertEqual(self.commands, ['control', 'registry'])
