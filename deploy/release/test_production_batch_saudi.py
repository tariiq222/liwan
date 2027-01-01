"""Real Saudi/OVH adapters with signed local fixtures; no host commands run."""
from __future__ import annotations

import copy
import os
import unittest
from unittest.mock import patch

from deploy.release import demo_rollout as demo
from deploy.release import production_batch as batch
from deploy.release import production_batch_saudi as saudi
from deploy.release import proof, release
from deploy.release import test_production_batch as fixtures
from deploy.release import test_production_batch_ovh as ovh_fixtures


class SaudiTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.BatchTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.BatchTests.tearDownClass.__func__)
    write, signed, create = fixtures.BatchTests.write, fixtures.BatchTests.signed, fixtures.BatchTests.create
    restarted = ovh_fixtures.AdapterTests.restarted
    write_evidence = ovh_fixtures.AdapterTests.write_evidence
    consume = ovh_fixtures.AdapterTests.consume

    def setUp(self):
        ovh_fixtures.AdapterTests.setUp(self)
        self.saudi_command = batch.commands(self.plan)['saudi']
        self.saudi_directory = self.root / 'saudi'
        self.saudi_directory.mkdir(mode=0o700)
        self.document_file = self.root / 'release.json'
        self.document_file.write_bytes(self.document)
        self.document_file.chmod(0o600)
        self.staging_file, self.company_file = self.root / 'staging.proof', self.root / 'company.proof'
        for role, path in (('staging', self.staging_file), ('company', self.company_file)):
            path.write_bytes(self.signed(role))
            path.chmod(0o600)
        self.saudi_receipt = {'contract': 1, 'command': self.saudi_command, 'observedAt': fixtures.NOW,
            'sequence': 1, 'served': None, 'candidate': None, 'admissions': 'open', 'oldSessionsPreserved': True}
        self.write('saudi-health.json', self.saudi_receipt)
        self.local_checks = dict.fromkeys(saudi.LOCAL_CHECKS, True)
        self.calls = []
        self.fail_prepare, self.lost_activation_reply, self.consume_activation = False, False, True
        self.operations = saudi.ReleaseOperations(observe=self.observe, gate=self.gate,
            prepare=self.prepare_local, invoke=self.invoke_release)
        self.saudi = self.restart_saudi()
        self.saudi.initialize()

    def restart_saudi(self):
        return saudi.LocalAdapter(self.saudi_directory, operations=self.operations,
            release_document_file=self.document_file, staging_proof_file=self.staging_file,
            company_proof_file=self.company_file, staging_keys=[self.keys['staging'][1]],
            company_keys=[self.keys['company'][1]], company_environment='liwan-company',
            acceptance_receipt=self.acceptance, clock=lambda: self.now, run=fixtures.RUN)

    def observe(self, command):
        self.assertEqual(command, self.saudi_command)
        return demo.parse_json(demo.read_input(self.root / 'saudi-health.json'))

    def gate(self, command):
        self.assertEqual(command, self.saudi_command)
        return {'contract': 1, 'command': command, 'observedAt': self.now, 'checks': self.local_checks}

    def update_local(self, **changes):
        self.saudi_receipt.update(changes)
        self.saudi_receipt['observedAt'] = self.now
        self.saudi_receipt['sequence'] += 1
        self.write('saudi-health.json', self.saudi_receipt)

    def prepare_local(self, command):
        self.calls.append('prepare')
        if self.fail_prepare:
            reason = 'private diagnostics'
            raise TimeoutError(reason)
        self.update_local(candidate={'command': command, 'checks': dict.fromkeys(saudi.READINESS_CHECKS, True),
            'publicCandidate': False, 'liveDataChanged': False, 'lastSafePoint': 'before_live_migration'})
        return True

    def invoke_release(self, argv):
        self.calls.append('activate')
        args = release.parse_args(argv[3:])
        self.assertEqual((args.command, args.environment, args.tag),
                         ('run', 'production', [self.identity['tag']]))
        if self.consume_activation:
            self.update_local(served=copy.deepcopy(self.saudi_command), candidate=None)
        if self.lost_activation_reply:
            reason = 'private diagnostics'
            raise TimeoutError(reason)
        return 0, 'ignored private diagnostics'

    def execute_saudi(self, phase, **changes):
        self.saudi.execute({**self.saudi_command, 'phase': phase, 'policy': saudi.POLICIES[phase], **changes})

    def use_both_adapters(self, *, consume=True):
        adapter, fixture = self.adapter, self

        class GermanEndpoint:
            def status(self, command):
                return adapter.status(command)

            def execute(self, command):
                adapter.execute(command)
                if consume and command['phase'] in ('activate', 'close_admissions'):
                    fixture.consume()

        self.hosts.update(saudi=self.saudi, germany=GermanEndpoint())

    def test_real_adapters_coordinate_separate_preparation_and_tagged_activation(self):
        self.use_both_adapters()
        self.create()
        self.assertEqual(self.store.prepare()['phase'], 'ready')
        self.assertEqual(self.calls, ['prepare'])
        self.assertIsNone(self.observe(self.saudi_command)['served'])
        self.assertEqual(self.store.activate(approval=self.approval)['phase'], 'complete')
        self.saudi = self.restart_saudi()
        self.execute_saudi('activate')
        self.assertEqual(self.calls, ['prepare', 'activate'])
        self.assertEqual(self.saudi.status(self.saudi_command)['served'], self.saudi_command)

    def test_both_local_proofs_required_even_after_coordinator_created(self):
        self.use_both_adapters()
        self.create()
        originals = {path: path.read_bytes() for path in (self.staging_file, self.company_file)}
        for path, raw in originals.items():
            path.write_bytes(b'{}')
            with self.subTest(path=path), self.assertRaises((batch.BatchError, demo.RolloutError, proof.ProofError)):
                self.saudi.local_gate(self.saudi_command)
            self.assertEqual(self.calls, [])
            path.write_bytes(raw)
        self.assertEqual(self.store.prepare()['phase'], 'ready')
        self.company_file.write_bytes(b'{}')
        with self.assertRaisesRegex(batch.BatchError, 'saudi_local_gate_failed'):
            self.store.activate(approval=self.approval)
        self.assertEqual(self.calls, ['prepare'])

    def test_interrupted_prepare_is_durable_and_never_reissued(self):
        self.saudi.status(self.saudi_command)
        self.fail_prepare = True
        with self.assertRaisesRegex(demo.RolloutError, 'file_unavailable'):
            self.execute_saudi('prepare')
        self.saudi = self.restart_saudi()
        self.fail_prepare = False
        self.execute_saudi('prepare')
        self.assertEqual(self.calls, ['prepare'])
        self.assertEqual(self.saudi.status(self.saudi_command)['state'], 'preparing')
        with self.assertRaises(batch.BatchError):
            self.execute_saudi('activate')

    def test_lost_activation_reply_observes_actual_result_without_migration_retry(self):
        self.saudi.status(self.saudi_command)
        self.execute_saudi('prepare')
        self.lost_activation_reply = True
        with self.assertRaisesRegex(demo.RolloutError, 'file_unavailable'):
            self.execute_saudi('activate')
        self.saudi = self.restart_saudi()
        self.execute_saudi('activate')
        self.assertEqual(self.saudi.status(self.saudi_command)['state'], 'active')
        self.assertEqual(self.calls.count('activate'), 1)

    def test_unknown_or_stale_runtime_and_replayed_receipts_fail_closed(self):
        self.saudi.status(self.saudi_command)
        good = copy.deepcopy(self.saudi_receipt)
        bad = [dict(good, observedAt=self.now - 121), dict(good, observedAt=self.now + 1),
               dict(good, command={**self.saudi_command, 'batchDigest': 'e' * 64}),
               dict(good, served=self.saudi_command), dict(good, admissions='closed'),
               dict(good, oldSessionsPreserved=False), dict(good, sequence=1, candidate={})]
        for receipt in bad:
            self.write('saudi-health.json', receipt)
            with self.subTest(receipt=receipt), self.assertRaises(batch.BatchError):
                self.saudi.status(self.saudi_command)
        self.assertEqual(self.calls, [])

    def test_identity_gate_checks_and_lock_prevent_unsafe_dispatch(self):
        self.saudi.status(self.saudi_command)
        with self.assertRaisesRegex(batch.BatchError, 'saudi_operation_conflict'):
            self.saudi.status({**self.saudi_command, 'batchDigest': 'e' * 64})
        with self.saudi.files.locked():
            with self.assertRaisesRegex(demo.RolloutError, 'state_busy'):
                self.execute_saudi('prepare')
        for name in saudi.LOCAL_CHECKS:
            self.local_checks[name] = False
            with self.subTest(check=name), self.assertRaises(batch.BatchError):
                self.execute_saudi('prepare')
            self.local_checks[name] = True
        self.assertEqual(self.calls, [])
        self.document_file.chmod(0o644)
        with self.assertRaises(demo.RolloutError):
            self.execute_saudi('prepare')

    def test_prepare_readiness_must_precede_activation_and_later_gate_failure_refuses(self):
        self.saudi.status(self.saudi_command)
        with self.assertRaises(batch.BatchError):
            self.execute_saudi('activate')
        self.execute_saudi('prepare')
        self.local_checks['restore'] = False
        with self.assertRaises(batch.BatchError):
            self.execute_saudi('activate')
        self.assertEqual(self.calls, ['prepare'])

    def test_missing_saudi_observation_after_activation_holds_real_ovh_admissions(self):
        self.use_both_adapters()
        self.create()
        self.assertEqual(self.store.prepare()['phase'], 'ready')
        self.consume_activation = False
        result = self.store.activate(approval=self.approval)
        self.assertEqual((result['phase'], result['admissionClosure']), ('blocked', 'confirmed'))
        self.assertEqual(self.adapter.publication()['admissions'], 'closed')
        self.store.reconcile()
        self.assertEqual(self.calls.count('activate'), 1)

    def test_journal_loss_does_not_reinitialize_or_reexecute(self):
        self.saudi.status(self.saudi_command)
        self.execute_saudi('prepare')
        (self.saudi_directory / 'state.json').unlink()
        with self.assertRaises(demo.RolloutError):
            self.execute_saudi('prepare')
        with self.assertRaises(batch.BatchError):
            self.saudi.initialize()
        self.assertEqual(self.calls, ['prepare'])

    def test_expired_acceptance_and_same_signing_role_cannot_pass_local_gate(self):
        self.saudi.status(self.saudi_command)
        os.utime(self.acceptance, (self.now - 86401, self.now - 86401))
        with self.assertRaises(batch.BatchError):
            self.saudi.local_gate(self.saudi_command)
        os.utime(self.acceptance, (self.now, self.now))
        self.saudi.company_keys = self.saudi.staging_keys
        with self.assertRaisesRegex(batch.BatchError, 'proof_roles_not_independent'):
            self.saudi.local_gate(self.saudi_command)

    def test_constructed_activation_is_supported_and_never_executes_itself(self):
        with patch('subprocess.run', side_effect=AssertionError('must only build argv')):
            argv = saudi.activation_argv(self.saudi_command)
        args = release.parse_args(argv[3:])
        self.assertEqual((args.command, args.environment, args.tag),
                         ('run', 'production', [self.identity['tag']]))
        self.assertNotIn('--prepare', argv)
        with self.assertRaises(batch.BatchError):
            saudi.ReleaseOperations(observe=self.observe, gate=self.gate, prepare=self.prepare_local, invoke=None)

    def test_slow_local_gate_cannot_age_release_evidence_before_dispatch(self):
        self.saudi.status(self.saudi_command)
        gate = self.operations.gate

        def slow(command):
            self.now += batch.MAX_EVIDENCE_AGE + 1
            self.update_local()
            return gate(command)

        self.operations.gate = slow
        with self.assertRaisesRegex(batch.BatchError, 'evidence_expired'):
            self.execute_saudi('prepare')
        self.assertEqual(self.calls, [])

    def test_uncertain_activation_fences_second_operation(self):
        self.saudi.status(self.saudi_command)
        self.execute_saudi('prepare')
        self.consume_activation = False
        self.execute_saudi('activate')
        self.saudi_command = {**self.saudi_command, 'operationId': 'e' * 32, 'batchDigest': 'e' * 64}
        self.update_local(command=self.saudi_command, candidate=None)
        with self.assertRaisesRegex(batch.BatchError, 'saudi_operation_in_flight'):
            self.execute_saudi('prepare')
        self.assertEqual(self.calls, ['prepare', 'activate'])


if __name__ == '__main__':
    unittest.main()
