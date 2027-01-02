"""Offline selector transactions using real private files and Unix sockets."""
from __future__ import annotations

import copy
import fcntl
import importlib
import importlib.util
import json
import os
from pathlib import Path
import socket
import tempfile
import time
import unittest
from unittest.mock import patch

from deploy.ci.lib.web_checkout import load_source
from deploy.release import web_staging as staging
from deploy.release.common import ReleaseError


class HeldGuard(staging.StagingGuard):
    """Admission boundary only; the selector's file operations remain real."""
    def recheck(self):
        staging._require(self._held and not self.busy)
        staging._require(json.loads((self._layout.state / 'web-staging.json').read_text()) == self._snapshot['replay'])
        self.checks += 1


class SwitchTests(unittest.TestCase):
    def setUp(self):
        # Removing the implementation or omitting the durable transaction must fail.
        self.assertIsNotNone(importlib.util.find_spec('deploy.release.web_switch'), 'selector transaction is missing')
        self.subject = importlib.import_module('deploy.release.web_switch')
        temporary = tempfile.TemporaryDirectory(prefix='ws-', dir='/tmp')
        self.addCleanup(temporary.cleanup)
        self.layout = staging._Layout(Path(temporary.name), owner=os.geteuid())
        self.layout.operator.mkdir(mode=0o700, parents=True)
        self.layout.state.mkdir(mode=0o700, parents=True)
        self.runtime = self.layout.path('/run/liwan-staging-web')
        self.runtime.mkdir(mode=0o700, parents=True)
        self.sockets = []
        for name in ('original.sock', 'candidate.sock', 'recovery.sock'):
            endpoint = socket.socket(socket.AF_UNIX)
            endpoint.bind(str(self.runtime / name))
            (self.runtime / name).chmod(0o600)
            endpoint.listen()
            self.sockets.append(endpoint)
            self.addCleanup(endpoint.close)
        self.selector = self.layout.operator / 'selected.sock'
        self.selector.symlink_to(self.runtime / 'original.sock')
        self.write('web-staging.json', {'lastRunId': 0})
        self.lockfds = []
        for path in (self.layout.path('/var/lib/liwan-release/lock'), self.layout.state / 'lock'):
            path.write_bytes(b'')
            path.chmod(0o600)
            descriptor = os.open(path, os.O_RDONLY)
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.lockfds.append((path, descriptor))
            self.addCleanup(os.close, descriptor)
        self.now = 1800000000
        self.tenant = {'host': 'internal.stg.liwanos.com', 'tenantId': 'internal', 'database': 'internal_db',
                       'filestore': 'internal_db', 'enabled': True, 'registryRevision': 1, 'retired': False}
        evidence = {'source': {**load_source(), 'mainCommit': 'c' * 40}, 'checkoutCommit': 'd' * 40,
                    'mainCi': {'runId': 12, 'attempt': 1, 'jobsSha256': '1' * 64},
                    'webCi': {'runId': 11, 'attempt': 1, 'jobsSha256': '2' * 64}}
        self.delivery = {'kind': 'liwan.staging-web.v1', 'environment': 'staging', 'target': 'internal-canary',
                         'audience': '3' * 64, 'runId': 31, 'issuedAt': self.now, 'expiresAt': self.now + 900,
                         'evidence': evidence, 'images': {
                             'linux/amd64': 'ghcr.io/tariiq222/liwan-web@sha256:' + 'a' * 64,
                             'linux/arm64': 'ghcr.io/tariiq222/liwan-web@sha256:' + 'b' * 64}}
        self.guard = HeldGuard(self.layout, None, lambda: self.now)
        self.guard._snapshot = {'permit': {'tenant': copy.deepcopy(self.tenant), 'expectedEvidence': evidence,
                                           'audience': '3' * 64, 'expiresAt': self.now + 1000},
                                 'replay': {'lastRunId': 0}}
        self.guard._held = True
        self.guard._locks = [(path, (os.fstat(fd).st_dev, os.fstat(fd).st_ino, 1)) for path, fd in self.lockfds]
        self.guard.delivery = self.delivery
        self.guard.busy, self.guard.checks = False, 0
        self.phases = []

    def write(self, name, value):
        path = self.layout.state / name
        path.write_text(json.dumps(value))
        path.chmod(0o600)

    def probe(self, phase):
        self.phases.append(phase)
        if phase not in ('recovery', 'original'):
            target = 'candidate.sock' if phase == 'after' else 'recovery.sock' if phase == 'restored' else 'original.sock'
            self.assertEqual(self.selector.readlink(), self.runtime / target)
        if phase == 'after':
            self.assertEqual(json.loads((self.layout.state / 'web-staging.json').read_text()), {'lastRunId': 31})
            self.assertTrue((self.layout.state / 'web-activation.json').is_file())

    def switch(self, probe=None):
        return self.subject.switch(self.guard, self.delivery, probe or self.probe, clock=lambda: self.now)

    def test_candidate_page_rollback_then_new_candidate_only_chunk_remains_available(self):
        bodies = {'original.sock': {'page': b'old page'},
                  'candidate.sock': {'page': b'candidate page', 'candidate-only.js': b'candidate chunk'},
                  'recovery.sock': {'page': b'old page', 'candidate-only.js': b'candidate chunk'}}
        def fresh_request(path):
            # Every request connects afresh through the current selector; no old stream reuse.
            with socket.socket(socket.AF_UNIX) as client:
                client.connect(str(self.selector))
                return bodies[self.selector.readlink().name].get(path)
        self.switch()
        self.assertEqual(fresh_request('page'), b'candidate page')
        self.subject.restore(self.layout, self.probe)
        self.assertEqual(fresh_request('candidate-only.js'), b'candidate chunk')
        self.assertEqual(fresh_request('page'), b'old page')

    def test_canonical_retired_false_is_preserved_in_persisted_activation(self):
        self.switch()
        journal = json.loads((self.layout.state / 'web-activation.json').read_text())
        self.assertEqual(journal['tenant'], self.tenant)
        self.assertIs(journal['tenant']['retired'], False)
        self.assertEqual(self.subject.restore(self.layout, self.probe)['status'], 'restored')

    def test_absent_retired_is_accepted_without_normalizing_persisted_tenant(self):
        self.tenant.pop('retired')
        self.guard._snapshot['permit']['tenant'] = copy.deepcopy(self.tenant)
        self.switch()
        journal = json.loads((self.layout.state / 'web-activation.json').read_text())
        self.assertEqual(journal['tenant'], self.tenant)
        self.assertNotIn('retired', journal['tenant'])
        self.assertEqual(self.subject.restore(self.layout, self.probe)['status'], 'restored')

    def test_persisted_tenant_rejects_retired_true_malformed_and_extra_fields(self):
        self.switch()
        path = self.layout.state / 'web-activation.json'
        original = json.loads(path.read_text())
        for mutation in ({'retired': True}, {'retired': None}, {'retired': 0}, {'retired': 1},
                         {'retired': 'false'}, {'retired': []}, {'retired': {}}, {'unexpected': False}):
            journal = copy.deepcopy(original)
            journal['tenant'].update(mutation)
            self.write('web-activation.json', journal)
            with self.subTest(mutation=mutation), self.assertRaises(ReleaseError):
                self.subject.restore(self.layout, self.probe)
            self.assertEqual(json.loads(path.read_text()), journal)
            self.assertEqual(self.selector.readlink(), self.runtime / 'candidate.sock')

    def test_failed_recovery_never_reports_success_and_preserves_intent(self):
        self.switch()
        def probe(phase):
            if phase == 'recovery':
                raise RuntimeError('independent recovery unavailable')
            return self.probe(phase)
        with self.assertRaises(ReleaseError):
            self.subject.restore(self.layout, probe)
        self.assertEqual(self.selector.readlink(), self.runtime / 'original.sock')
        self.assertTrue(json.loads((self.layout.state / 'web-activation.json').read_text())['exposed'])
        self.assertEqual(self.subject.restore(self.layout, self.probe)['selector'], 'recovery')

    def test_failed_idempotent_recovery_recreates_durable_uncertainty(self):
        self.switch()
        self.subject.restore(self.layout, self.probe)
        def probe(phase):
            if phase == 'recovery':
                raise RuntimeError('recovery failed later')
            return self.probe(phase)
        with self.assertRaises(ReleaseError):
            self.subject.restore(self.layout, probe)
        self.assertTrue((self.layout.state / 'web-activation.json').is_file())
        self.assertEqual(self.selector.readlink(), self.runtime / 'original.sock')

    def test_recovery_failure_before_exposure_preserves_direct_original(self):
        def probe(phase):
            if phase == 'recovery':
                raise RuntimeError('recovery not ready')
            return self.probe(phase)
        receipt = self.switch(probe)
        self.assertEqual(receipt['selector'], 'original')
        self.assertEqual(self.selector.readlink(), self.runtime / 'original.sock')
        self.assertFalse(json.loads((self.layout.state / 'web-activation-result.json').read_text())['exposed'])

    def test_expiry_during_final_recovery_probe_cannot_expose_candidate(self):
        def probe(phase):
            self.probe(phase)
            if phase == 'recovery':
                self.now += 900
        receipt = self.switch(probe)
        self.assertEqual(receipt['selector'], 'original')
        self.assertFalse(json.loads((self.layout.state / 'web-activation-result.json').read_text())['exposed'])

    def test_expiry_during_exposure_journal_sync_never_selects_candidate(self):
        original = self.subject._Transaction.write
        expired = False
        def write(transaction, name, value, expected):
            nonlocal expired
            result = original(transaction, name, value, expected)
            if name == 'web-activation.json' and value['exposed'] and not expired:
                expired = True
                self.now += 900
            return result
        with patch.object(self.subject._Transaction, 'write', write):
            receipt = self.switch()
        self.assertEqual(receipt['selector'], 'recovery')
        self.assertNotIn('after', self.phases)

    def test_forward_selection_is_durable_and_consumes_run_before_probe(self):
        receipt = self.switch()
        self.assertEqual(receipt['status'], 'activated')
        self.assertEqual(receipt['image'], 'ghcr.io/tariiq222/liwan-web@sha256:' + 'a' * 64)
        self.assertEqual(receipt['runId'], 31)
        self.assertEqual(self.phases, ['before', 'recovery', 'after'])
        self.assertEqual(self.guard.checks, 1)
        self.assertEqual(self.selector.readlink(), self.runtime / 'candidate.sock')
        self.assertEqual(json.loads((self.layout.state / 'web-activation.json').read_text())['phase'], 'activated')
        self.assertEqual({p.name for p in self.runtime.iterdir()}, {'original.sock', 'candidate.sock', 'recovery.sock'})

    def test_copied_delivery_never_authorizes_a_switch(self):
        with self.assertRaises(ReleaseError):
            self.subject.switch(self.guard, copy.deepcopy(self.delivery), self.probe, clock=lambda: self.now)
        self.assertEqual(self.selector.readlink(), self.runtime / 'original.sock')
        self.assertFalse((self.layout.state / 'web-activation.json').exists())

    def test_after_probe_failure_restores_original_and_keeps_consumed_run(self):
        def probe(phase):
            self.probe(phase)
            if phase == 'after':
                raise RuntimeError('synthetic candidate failure')
        receipt = self.switch(probe)
        self.assertEqual(receipt['status'], 'restored')
        self.assertEqual(self.phases, ['before', 'recovery', 'after', 'recovery', 'restored'])
        self.assertEqual(self.selector.readlink(), self.runtime / 'recovery.sock')
        self.assertEqual(json.loads((self.layout.state / 'web-staging.json').read_text()), {'lastRunId': 31})
        self.assertFalse((self.layout.state / 'web-activation.json').exists())
        self.assertEqual(json.loads((self.layout.state / 'web-activation-result.json').read_text())['phase'], 'restored')

    def test_restore_works_after_expiry_and_is_idempotent(self):
        self.switch()
        self.now += 5000
        self.guard._held = False
        receipt = self.subject.restore(self.layout, self.probe)
        self.assertEqual(receipt['status'], 'restored')
        self.assertEqual(self.subject.restore(self.layout, self.probe), receipt)
        self.assertEqual(self.phases, ['before', 'recovery', 'after', 'recovery', 'restored', 'recovery', 'restored'])

    def test_failed_restoration_proof_keeps_journal_for_recovery(self):
        self.switch()
        def fail(phase):
            if phase != 'original':
                raise RuntimeError('synthetic recovery failure')
        with self.assertRaises(ReleaseError):
            self.subject.restore(self.layout, fail)
        self.assertTrue((self.layout.state / 'web-activation.json').is_file())
        self.assertFalse((self.layout.state / 'web-activation-result.json').exists())
        self.assertEqual(self.selector.readlink(), self.runtime / 'original.sock')
        self.assertEqual(self.subject.restore(self.layout, self.probe)['status'], 'restored')

    def test_activated_journal_blocks_replay_without_promoting(self):
        self.switch()
        with self.assertRaises(ReleaseError):
            self.switch()
        self.assertEqual(self.phases, ['before', 'recovery', 'after'])

    def test_malformed_journal_is_rejected_before_replay_or_restore(self):
        self.write('web-activation.json', {'phase': 'activated'})
        for operation in (self.switch, lambda: self.subject.restore(self.layout, self.probe)):
            with self.assertRaises(ReleaseError):
                operation()
        self.assertEqual(self.phases, [])
        self.assertEqual(self.selector.readlink(), self.runtime / 'original.sock')

    def test_expiry_during_admission_prevents_selection(self):
        def probe(phase):
            self.probe(phase)
            self.now += 900
        with self.assertRaises(ReleaseError):
            self.switch(probe)
        self.assertEqual(self.selector.readlink(), self.runtime / 'original.sock')
        self.assertFalse((self.layout.state / 'web-activation.json').exists())

    def test_candidate_socket_replaced_during_probe_refuses_selection(self):
        def probe(phase):
            self.probe(phase)
            (self.runtime / 'candidate.sock').unlink()
            (self.runtime / 'candidate.sock').write_text('not a socket')
        with self.assertRaises(ReleaseError):
            self.switch(probe)
        self.assertEqual(self.selector.readlink(), self.runtime / 'original.sock')

    def test_selector_must_start_at_original(self):
        self.selector.unlink()
        self.selector.symlink_to(self.runtime / 'candidate.sock')
        with self.assertRaises(ReleaseError):
            self.switch()
        self.assertFalse((self.layout.state / 'web-activation.json').exists())

    def test_crash_after_selection_restores_without_promoting_on_reentry(self):
        class Crash(BaseException):
            pass
        def crash(phase):
            self.probe(phase)
            if phase == 'after':
                raise Crash()
        with self.assertRaises(Crash):
            self.switch(crash)
        self.assertEqual(self.subject.restore(self.layout, self.probe)['status'], 'restored')
        self.assertEqual(self.selector.readlink(), self.runtime / 'recovery.sock')

    def test_unheld_guard_and_replaced_lock_are_rejected(self):
        self.guard._held = False
        with self.assertRaises(ReleaseError):
            self.switch()
        self.guard._held = True
        path = self.lockfds[0][0]
        path.unlink()
        path.write_bytes(b'')
        path.chmod(0o600)
        with self.assertRaises(ReleaseError):
            self.switch()

    def test_route_change_during_recheck_is_probed_before_committing(self):
        state = {'route': 'verified'}
        original = self.guard.recheck
        def recheck():
            original()
            state['route'] = 'changed'
        self.guard.recheck = recheck
        def probe(phase):
            self.phases.append(phase)
            if phase == 'before' and state['route'] != 'verified':
                raise RuntimeError('route changed during admission')
        with self.assertRaises(ReleaseError):
            self.switch(probe)
        self.assertEqual(self.guard.checks, 1)
        self.assertEqual(self.phases, ['before'])
        self.assertEqual(self.selector.readlink(), self.runtime / 'original.sock')
        self.assertFalse((self.layout.state / 'web-activation.json').exists())

    def test_changed_intent_is_not_overwritten_after_candidate_proof(self):
        def probe(phase):
            self.probe(phase)
            if phase == 'after':
                self.write('web-activation.json', {'phase': 'uncertain'})
        with self.assertRaises(ReleaseError):
            self.switch(probe)
        self.assertEqual(json.loads((self.layout.state / 'web-activation.json').read_text()), {'phase': 'uncertain'})

    def test_any_restoration_probe_exception_preserves_intent(self):
        class ProbeFailure(Exception):
            pass
        self.switch()
        def fail(phase):
            raise ProbeFailure()
        with self.assertRaises(ReleaseError):
            self.subject.restore(self.layout, fail)
        self.assertTrue((self.layout.state / 'web-activation.json').is_file())

    def test_selector_directory_sync_failure_restores_and_proves_original(self):
        original = self.subject.os.fsync
        failed = False
        def fsync(descriptor):
            nonlocal failed
            info = os.fstat(descriptor)
            operator = self.layout.operator.stat()
            if not failed and (info.st_dev, info.st_ino) == (operator.st_dev, operator.st_ino):
                failed = True
                raise OSError('synthetic selector durability failure')
            return original(descriptor)
        with patch.object(self.subject.os, 'fsync', fsync):
            receipt = self.switch()
        self.assertTrue(failed)
        self.assertEqual(receipt['status'], 'restored')
        self.assertEqual(self.phases, ['before', 'recovery', 'recovery', 'restored'])
        self.assertEqual(self.selector.readlink(), self.runtime / 'recovery.sock')
        self.assertEqual(json.loads((self.layout.state / 'web-staging.json').read_text()), {'lastRunId': 31})

    def test_result_write_failure_retains_intent_and_retry_reproves_original(self):
        self.switch()
        original = self.subject._Transaction.write
        def fail(transaction, name, value, expected):
            if name == 'web-activation-result.json':
                raise OSError('synthetic result write failure')
            return original(transaction, name, value, expected)
        with patch.object(self.subject._Transaction, 'write', fail):
            with self.assertRaises(ReleaseError):
                self.subject.restore(self.layout, self.probe)
        self.assertTrue((self.layout.state / 'web-activation.json').exists())
        self.assertEqual(self.subject.restore(self.layout, self.probe)['status'], 'restored')

    def test_default_clock_accepts_a_current_valid_delivery(self):
        self.now = int(time.time())
        self.delivery['issuedAt'] = self.now
        self.delivery['expiresAt'] = self.now + 900
        self.guard._snapshot['permit']['expiresAt'] = self.now + 1000
        receipt = self.subject.switch(self.guard, self.delivery, self.probe)
        self.assertEqual(receipt['status'], 'activated')

    def test_non_none_restoration_proof_retains_intent(self):
        self.switch()
        with self.assertRaises(ReleaseError):
            self.subject.restore(self.layout, lambda phase: False)
        self.assertTrue((self.layout.state / 'web-activation.json').is_file())
        self.assertFalse((self.layout.state / 'web-activation-result.json').exists())

    def test_crash_after_intent_consumes_run_during_recovery(self):
        class Crash(BaseException):
            pass
        original = self.subject._Transaction.write
        def crash(transaction, name, value, expected):
            if name == 'web-staging.json':
                raise Crash()
            return original(transaction, name, value, expected)
        with patch.object(self.subject._Transaction, 'write', crash):
            with self.assertRaises(Crash):
                self.switch()
        self.assertEqual(json.loads((self.layout.state / 'web-staging.json').read_text()), {'lastRunId': 0})
        self.assertEqual(self.selector.readlink(), self.runtime / 'original.sock')
        self.assertEqual(self.subject.restore(self.layout, self.probe)['status'], 'restored')
        self.assertEqual(json.loads((self.layout.state / 'web-staging.json').read_text()), {'lastRunId': 31})

    def test_crash_after_replay_consumption_can_only_restore(self):
        class Crash(BaseException):
            pass
        original = self.subject._Transaction.select
        def crash(transaction, index, expected, endpoints):
            if index == 1:
                raise Crash()
            return original(transaction, index, expected, endpoints)
        with patch.object(self.subject._Transaction, 'select', crash):
            with self.assertRaises(Crash):
                self.switch()
        with self.assertRaises(ReleaseError):
            self.switch()
        self.assertEqual(self.selector.readlink(), self.runtime / 'original.sock')
        self.assertEqual(self.subject.restore(self.layout, self.probe)['status'], 'restored')

    def test_new_delivery_cannot_discard_recovery_before_authorized_drain(self):
        self.switch()
        self.subject.restore(self.layout, self.probe)
        self.guard._snapshot['replay'] = {'lastRunId': 31}
        self.delivery['runId'] = 32
        with self.assertRaises(ReleaseError):
            self.switch()
        self.assertEqual(self.selector.readlink(), self.runtime / 'recovery.sock')

    def test_corrupt_completed_evidence_blocks_replay(self):
        self.switch()
        self.subject.restore(self.layout, self.probe)
        self.write('web-activation-result.json', {'phase': 'restored'})
        for operation in (self.switch, lambda: self.subject.restore(self.layout, self.probe)):
            with self.assertRaises(ReleaseError):
                operation()
        self.assertEqual(self.selector.readlink(), self.runtime / 'recovery.sock')

    def test_candidate_probe_cannot_change_the_verified_delivery(self):
        def change(phase):
            self.probe(phase)
            self.delivery['images']['linux/amd64'] = 'ghcr.io/tariiq222/liwan-web@sha256:' + 'c' * 64
        with self.assertRaises(ReleaseError):
            self.switch(change)
        self.assertFalse((self.layout.state / 'web-activation.json').exists())

    def test_symlinked_journal_and_untrusted_selector_directory_are_rejected(self):
        journal = self.layout.state / 'web-activation.json'
        journal.symlink_to(self.layout.state / 'web-staging.json')
        with self.assertRaises(ReleaseError):
            self.switch()
        journal.unlink()
        self.layout.operator.chmod(0o777)
        with self.assertRaises(ReleaseError):
            self.switch()


if __name__ == '__main__':
    unittest.main()
