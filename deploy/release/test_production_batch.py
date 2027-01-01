"""Private local batch contract; real signatures/files and injected in-memory hosts."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from deploy.ci.lib.release_manifest import release_document
from deploy.release import production_batch as batch, proof
from deploy.release.common import Runner

NOW = 1800000000
RUN = Runner(lambda _: None)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


class Host:
    """The test executor models durable operation status, never real hosts."""
    def __init__(self, target, clock):
        self.target, self.clock = target, clock
        self.state, self.served, self.admissions = 'absent', None, 'open'
        self.calls, self.before, self.fail, self.lost_ack = [], {}, set(), set()
        self.ready_changes, self.status_changes = {}, {}
        self.gate = True

    def local_gate(self, command):
        self.calls.append('local_gate')
        return self.gate

    def status(self, command):
        if 'status' in self.fail:
            raise ConnectionError('private diagnostic must never be persisted')
        result = {**command, 'state': self.state, 'observedAt': self.clock(), 'served': self.served,
                  'admissions': self.admissions, 'oldSessionsPreserved': True, 'readiness': None}
        if self.state == 'ready':
            checks = {'inventory': True, 'template': True, 'tls': True, 'disk': True}
            if self.target == 'germany':
                checks['site'] = True
            result['readiness'] = {'checks': checks, 'publicCandidate': False, 'liveDataChanged': False,
                                   'lastSafePoint': 'before_live_migration', **self.ready_changes}
        result.update(self.status_changes)
        return copy.deepcopy(result)

    def execute(self, command):
        phase = command['phase']
        self.calls.append(phase)
        if phase in self.before:
            self.before[phase](command)
        if phase in self.fail:
            raise ConnectionError('private diagnostic must never be persisted')
        if phase == 'prepare':
            self.state = 'ready'
        elif phase == 'activate':
            self.state, self.served = 'active', {k: v for k, v in command.items() if k not in ('phase', 'policy')}
        elif phase == 'close_admissions':
            self.admissions = 'closed'
        if phase in self.lost_ack:
            raise TimeoutError('ack lost')


class BatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key_temp = tempfile.TemporaryDirectory()
        cls.key_root = Path(cls.key_temp.name).resolve()
        cls.keys = {}
        for role in ('staging', 'company'):
            private, public = cls.key_root / (role + '.key'), cls.key_root / (role + '.pub')
            subprocess.run(['openssl', 'genpkey', '-algorithm', 'ED25519', '-out', str(private)],
                           check=True, capture_output=True)
            subprocess.run(['openssl', 'pkey', '-in', str(private), '-pubout', '-out', str(public)],
                           check=True, capture_output=True)
            cls.keys[role] = private, public

    @classmethod
    def tearDownClass(cls):
        cls.key_temp.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.now = NOW
        self.hosts = {name: Host(name, lambda: self.now) for name in ('saudi', 'germany')}
        refs = ('liwan-odoo', 'liwan-web', 'liwan-guard', 'liwan-ai-service', 'liwan-caddy',
                'liwan-ai-egress', 'liwan-odoo-mail')
        images = {ref: f'ghcr.io/tariiq222/{ref}@sha256:{i:064x}' for i, ref in enumerate(refs, 1)}
        platforms = {ref: {'linux/amd64': value.split('@')[1]} for ref, value in images.items()}
        document = release_document('a' * 40, '1', images, platforms, 'b' * 40, {'liwan_core': '19.0.1.0'})
        self.document = json.dumps(document).encode()
        self.identity = {'tag': 'release/19.0.1.0.1', 'commit': 'a' * 40,
                         'releaseDocumentDigest': hashlib.sha256(self.document).hexdigest()}
        self.plan = {'contract': 1, 'operationId': '1' * 32, 'release': self.identity,
                     'targets': {name: {'platform': 'linux/amd64', 'images': images} for name in self.hosts},
                     'site': {'commit': 'c' * 40, 'buildDigest': 'd' * 64}, 'demoContract': 1}
        self.acceptance = self.write('acceptance.json', {'contract': 1, 'environment': 'staging',
                                 'release': self.identity, 'smoke': 'passed', 'acceptance': 'passed',
                                 'sourceConfirmed': True})
        self.approval = self.write('approval.json', {'contract': 1, 'scope': 'production-sa-de',
                                  'batchDigest': digest(self.plan), 'approvedAt': NOW, 'expiresAt': NOW + 3600})
        self.store_dir = self.root / 'journal'
        self.store_dir.mkdir(mode=0o700)
        self.store = batch.Coordinator(self.store_dir, self.hosts, clock=lambda: self.now, timeout=0.3)

    def write(self, name, value):
        path = self.root / name
        path.write_text(json.dumps(value))
        path.chmod(0o600)
        os.utime(path, (NOW, NOW))
        return path

    def signed(self, role, **changes):
        payload = {**self.identity, 'environment': 'staging' if role == 'staging' else 'liwan-company',
                   'at': datetime.fromtimestamp(NOW, timezone.utc).isoformat(), **changes}
        return proof.sign(payload, self.keys[role][0], run=RUN)

    def create(self, **changes):
        args = {'release_document': self.document, 'staging_proof': self.signed('staging'),
                'company_proof': self.signed('company'), 'staging_keys': [self.keys['staging'][1]],
                'company_keys': [self.keys['company'][1]], 'company_environment': 'liwan-company',
                'acceptance_receipt': self.acceptance, 'approval': self.approval, 'run': RUN, **changes}
        return self.store.create(self.plan, **args)

    def prepared(self):
        self.create()
        result = self.store.prepare()
        self.assertEqual(result['phase'], 'ready')
        return result

    def assert_no_activation(self):
        self.assertTrue(all('activate' not in h.calls and h.served is None for h in self.hosts.values()))

    def test_prepare_and_activation_are_separate_parallel_bounded_steps(self):
        self.create()
        for phase in ('prepare', 'activate'):
            barrier = threading.Barrier(2)
            for h in self.hosts.values():
                h.before[phase] = lambda command: barrier.wait(timeout=0.2)
            result = self.store.prepare() if phase == 'prepare' else self.store.activate(approval=self.approval)
            self.assertEqual(result['phase'], 'ready' if phase == 'prepare' else 'complete')
            if phase == 'prepare':
                self.assert_no_activation()
        self.assertTrue(all(h.calls.count('activate') == 1 for h in self.hosts.values()))
        self.assertEqual(self.hosts['saudi'].calls.count('local_gate'), 2)

    def test_duplicate_create_and_restart_do_not_repeat_prepare_or_activate(self):
        self.prepared()
        self.create()
        self.store = batch.Coordinator(self.store_dir, self.hosts, clock=lambda: self.now)
        self.store.prepare()
        self.store.activate(approval=self.approval)
        self.store.activate(approval=self.approval)
        self.assertTrue(all(h.calls.count('prepare') == h.calls.count('activate') == 1 for h in self.hosts.values()))

    def test_missing_wrong_stale_or_untrusted_proofs_refuse_before_either_host(self):
        old = datetime.fromtimestamp(NOW - 90000, timezone.utc).isoformat()
        for changes in ({'staging_proof': b''}, {'company_proof': b''},
                        {'staging_proof': self.signed('staging', commit='f' * 40)},
                        {'company_proof': self.signed('company', releaseDocumentDigest='f' * 64)},
                        {'staging_proof': self.signed('staging', at=old)},
                        {'company_proof': self.signed('company', at=old)},
                        {'company_proof': self.signed('company', environment='staging')},
                        {'company_keys': [self.keys['staging'][1]]}):
            with self.subTest(changes=list(changes)):
                with self.assertRaises((batch.BatchError, proof.ProofError)):
                    self.create(**changes)
                self.assert_no_activation()
                self.assertTrue(all(not h.calls for h in self.hosts.values()))

    def test_same_key_in_different_files_cannot_supply_independent_roles(self):
        duplicate = self.root / 'duplicate.pub'
        duplicate.write_bytes(self.keys['staging'][1].read_bytes() + b'\n')
        duplicate.chmod(0o600)
        with self.assertRaises(batch.BatchError):
            self.create(company_keys=[duplicate], company_proof=self.signed('staging', environment='liwan-company'))

    def test_acceptance_missing_stale_or_wrong_identity_refuses(self):
        for kind in ('missing', 'old', 'mismatch'):
            with self.subTest(kind=kind):
                path = self.write(kind + '.json', {'contract': 1, 'environment': 'staging',
                                  'release': self.identity, 'smoke': 'passed', 'acceptance': 'passed',
                                  'sourceConfirmed': kind != 'mismatch'})
                if kind == 'missing':
                    path.unlink()
                if kind == 'old':
                    os.utime(path, (NOW - 90000, NOW - 90000))
                with self.assertRaises((batch.BatchError, batch.RolloutError)):
                    self.create(acceptance_receipt=path)
                self.assert_no_activation()

    def test_approval_requires_exact_batch_private_file_and_current_window(self):
        base = json.loads(self.approval.read_text())
        for change in ({'batchDigest': '0' * 64}, {'expiresAt': NOW - 1}, {'approvedAt': NOW + 1},
                       {'scope': 'staging'}, {'extra': True}):
            path = self.write('bad.json', {**base, **change})
            with self.subTest(change=change), self.assertRaises(batch.BatchError):
                self.create(approval=path)
        self.approval.chmod(0o644)
        with self.assertRaises((batch.BatchError, batch.RolloutError)):
            self.create()
        self.assert_no_activation()

    def test_release_document_digest_and_platform_images_bind_plan(self):
        for mutate in ('bytes', 'image', 'vendor', 'site'):
            old = copy.deepcopy(self.plan)
            kwargs = {}
            if mutate == 'bytes':
                kwargs['release_document'] = self.document + b'\n'
            elif mutate == 'image':
                self.plan['targets']['germany']['images']['liwan-web'] = 'ghcr.io/tariiq222/liwan-web@sha256:' + 'e' * 64
            elif mutate == 'vendor':
                self.plan['targets']['germany']['images']['liwan-web-vendor'] = 'ghcr.io/tariiq222/liwan-web-vendor@sha256:' + 'e' * 64
            else:
                self.plan['site']['commit'] = 'not-a-commit'
            with self.subTest(mutate=mutate), self.assertRaises(batch.BatchError):
                self.create(**kwargs)
            self.plan = old

    def test_german_callback_receives_only_approved_public_target_no_private_material(self):
        self.prepared()
        command = self.store.commands()['germany']
        self.assertEqual(set(command), {'target', 'operationId', 'batchDigest', 'release', 'images', 'platform', 'site', 'demoContract'})
        self.assertEqual(command['site'], {'commit': 'c' * 40, 'buildDigest': 'd' * 64})
        raw = json.dumps(command)
        self.assertNotIn('vendor', raw)
        self.assertNotIn('approval', raw)
        self.assertNotIn('proof', raw)
        self.assertNotIn('site', self.store.commands()['saudi'])

    def test_each_unready_destination_keeps_both_public_versions_unchanged(self):
        for target in self.hosts:
            for check in ('template', 'tls', 'disk', 'inventory'):
                with self.subTest(target=target, check=check):
                    # One fresh operation per independent failure.
                    with tempfile.TemporaryDirectory(dir=self.root) as directory:
                        Path(directory).chmod(0o700)
                        hosts = {name: Host(name, lambda: NOW) for name in self.hosts}
                        checks = {'inventory': True, 'template': True, 'tls': True, 'disk': True}
                        if target == 'germany':
                            checks['site'] = True
                        checks[check] = False
                        hosts[target].ready_changes['checks'] = checks
                        original = self.store
                        self.store = batch.Coordinator(directory, hosts, clock=lambda: NOW)
                        self.create()
                        self.assertNotEqual(self.store.prepare()['phase'], 'ready')
                        with self.assertRaises(batch.BatchError):
                            self.store.activate(approval=self.approval)
                        self.assertTrue(all(h.served is None for h in hosts.values()))
                        self.store = original

    def test_site_test_failure_or_changed_digest_blocks_both(self):
        self.prepared()
        self.hosts['germany'].status_changes['site'] = {'commit': 'c' * 40, 'buildDigest': 'e' * 64}
        with self.assertRaises(batch.BatchError):
            self.store.activate(approval=self.approval)
        self.assert_no_activation()

    def test_stale_readiness_or_live_data_mutation_or_public_candidate_blocks_both(self):
        self.prepared()
        for change in ({'observedAt': NOW - 121}, {'readiness': {'checks': {}, 'publicCandidate': True,
                     'liveDataChanged': False, 'lastSafePoint': 'before_live_migration'}},
                     {'readiness': {'checks': {}, 'publicCandidate': False, 'liveDataChanged': True,
                     'lastSafePoint': 'after_migration'}}):
            self.hosts['germany'].status_changes = change
            with self.subTest(change=change), self.assertRaises(batch.BatchError):
                self.store.activate(approval=self.approval)
            self.assert_no_activation()

    def test_saudi_gate_is_mandatory_even_with_both_proofs(self):
        self.prepared()
        self.hosts['saudi'].gate = False
        with self.assertRaises(batch.BatchError):
            self.store.activate(approval=self.approval)
        self.assert_no_activation()

    def test_wrong_operation_or_release_status_blocks_switch(self):
        self.prepared()
        for change in ({'operationId': '2' * 32}, {'release': {**self.identity, 'commit': 'e' * 40}}):
            self.hosts['germany'].status_changes = change
            with self.subTest(change=change), self.assertRaises(batch.BatchError):
                self.store.activate(approval=self.approval)
            self.assert_no_activation()

    def test_lost_ack_reconciles_served_identity_without_repeating_dispatch(self):
        self.prepared()
        for h in self.hosts.values():
            h.lost_ack.add('activate')
        result = self.store.activate(approval=self.approval)
        self.assertEqual(result['phase'], 'complete')
        restarted = batch.Coordinator(self.store_dir, self.hosts, clock=lambda: self.now)
        self.assertEqual(restarted.activate(approval=self.approval)['phase'], 'complete')
        self.assertTrue(all(h.calls.count('activate') == 1 for h in self.hosts.values()))

    def test_partial_failure_either_side_closes_admission_and_preserves_sessions_without_retry(self):
        for failed in self.hosts:
            with self.subTest(failed=failed), tempfile.TemporaryDirectory(dir=self.root) as directory:
                Path(directory).chmod(0o700)
                self.hosts = {name: Host(name, lambda: NOW) for name in ('saudi', 'germany')}
                self.store = batch.Coordinator(directory, self.hosts, clock=lambda: NOW)
                self.prepared()
                self.hosts[failed].fail.add('activate')
                result = self.store.activate(approval=self.approval)
                self.assertEqual(result['phase'], 'blocked')
                self.assertEqual(self.hosts['germany'].admissions, 'closed')
                self.assertEqual(self.hosts['saudi'].admissions, 'open')
                self.store = batch.Coordinator(directory, self.hosts, clock=lambda: NOW)
                self.assertEqual(self.store.activate(approval=self.approval)['phase'], 'blocked')
                self.assertTrue(all(h.calls.count('activate') == 1 for h in self.hosts.values()))
                self.assertEqual(self.hosts['germany'].calls.count('close_admissions'), 1)
                self.assertNotIn('close_admissions', self.hosts['saudi'].calls)

    def test_disconnect_after_one_success_fences_other_and_reconciles_on_restart(self):
        self.prepared()
        self.hosts['saudi'].before['activate'] = lambda command: self.hosts['germany'].fail.add('status')
        result = self.store.activate(approval=self.approval)
        self.assertEqual(result['phase'], 'blocked')
        self.hosts['germany'].fail.clear()
        self.store = batch.Coordinator(self.store_dir, self.hosts, clock=lambda: NOW)
        self.assertEqual(self.store.reconcile()['phase'], 'awaiting_reopen')
        self.assertTrue(all(h.calls.count('activate') == 1 for h in self.hosts.values()))
        self.assertEqual(self.hosts['germany'].admissions, 'closed')
        self.assertEqual(self.hosts['saudi'].admissions, 'open')

    def test_hung_dispatch_has_deadline_and_is_never_retried_after_restart(self):
        self.create()
        release = threading.Event()
        self.addCleanup(release.set)
        self.hosts['germany'].before['prepare'] = lambda command: release.wait(2)
        start = time.monotonic()
        result = self.store.prepare()
        self.assertLess(time.monotonic() - start, 0.8)
        self.assertNotEqual(result['phase'], 'ready')
        self.store = batch.Coordinator(self.store_dir, self.hosts, clock=lambda: NOW, timeout=0.1)
        self.store.prepare()
        self.assertEqual(self.hosts['germany'].calls.count('prepare'), 1)

    def test_two_operators_cannot_dispatch_same_operation(self):
        self.create()
        entered, leave = threading.Event(), threading.Event()
        self.addCleanup(leave.set)
        self.hosts['saudi'].before['prepare'] = lambda command: (entered.set(), leave.wait(1))
        result = []
        worker = threading.Thread(target=lambda: result.append(self.store.prepare()))
        worker.start()
        self.assertTrue(entered.wait(1))
        try:
            rival = batch.Coordinator(self.store_dir, self.hosts, clock=lambda: NOW)
            with self.assertRaises((batch.BatchError, batch.RolloutError)):
                rival.prepare()
        finally:
            leave.set()
            worker.join(2)
        self.assertEqual(len(result), 1)
        self.assertTrue(all(h.calls.count('prepare') == 1 for h in self.hosts.values()))

    def test_truthy_gate_values_are_not_authorization(self):
        self.prepared()
        for value in (1, 'passed', {'passed': True}):
            self.hosts['saudi'].gate = value
            with self.subTest(value=value), self.assertRaises(batch.BatchError):
                self.store.activate(approval=self.approval)
            self.assert_no_activation()

    def test_missing_state_after_initialization_cannot_reset_dispatch(self):
        self.prepared()
        (self.store_dir / 'state.json').unlink()
        with self.assertRaises((batch.BatchError, batch.RolloutError)):
            self.create()
        self.assertTrue(all(h.calls.count('prepare') == 1 for h in self.hosts.values()))

    def test_unvalidated_served_baseline_is_rejected_without_persisting_diagnostics(self):
        self.create()
        self.hosts['saudi'].served = {'password': 'sensitive diagnostic'}
        with self.assertRaises(batch.BatchError):
            self.store.prepare()
        self.assertNotIn('sensitive diagnostic', (self.store_dir / 'state.json').read_text())
        self.assertTrue(all('activate' not in h.calls for h in self.hosts.values()))

    def test_gate_delay_cannot_outlive_approval_or_proof_deadline(self):
        self.prepared()
        original = self.hosts['saudi'].local_gate
        def delayed(command):
            self.now += 3601
            return original(command)
        self.hosts['saudi'].local_gate = delayed
        with self.assertRaises(batch.BatchError):
            self.store.activate(approval=self.approval)
        self.assert_no_activation()

    def test_unconfirmed_german_admission_closure_is_reported_and_never_retried(self):
        self.prepared()
        self.hosts['saudi'].fail.add('activate')
        self.hosts['germany'].fail.add('close_admissions')
        result = self.store.activate(approval=self.approval)
        self.assertEqual(result['phase'], 'blocked')
        self.assertEqual(result['admissionClosure'], 'unknown')
        self.assertNotIn('close_admissions', self.hosts['saudi'].calls)
        self.store.reconcile()
        self.assertEqual(self.hosts['germany'].calls.count('close_admissions'), 1)

    def test_late_pair_reconciles_but_observed_reopen_cannot_authorize_completion(self):
        self.prepared()
        self.hosts['saudi'].fail.add('activate')
        self.store.activate(approval=self.approval)
        self.hosts['saudi'].state = 'active'
        self.hosts['saudi'].served = self.store.commands()['saudi']
        result = self.store.reconcile()
        self.assertEqual(result['phase'], 'awaiting_reopen')
        self.assertEqual(result['admissionClosure'], 'confirmed')
        self.assertTrue(all(h.calls.count('activate') == 1 for h in self.hosts.values()))
        # An open observation carries no independent recovery authorization.
        self.hosts['germany'].admissions = 'open'
        result = self.store.reconcile()
        self.assertEqual(result['phase'], 'blocked')
        self.assertEqual(result['admissionClosure'], 'lost')
        self.store = batch.Coordinator(self.store_dir, self.hosts, clock=lambda: NOW)
        result = self.store.activate(approval=self.approval)
        self.assertEqual(result['phase'], 'blocked')
        self.assertEqual(result['admissionClosure'], 'lost')
        self.assertEqual(self.hosts['germany'].calls.count('close_admissions'), 1)
        self.assertTrue(all(h.calls.count('activate') == 1 for h in self.hosts.values()))
        self.assertNotIn('close_admissions', self.hosts['saudi'].calls)

    def test_late_open_after_confirmed_hold_with_failed_saudi_reports_lost_after_restart(self):
        self.prepared()
        self.hosts['saudi'].fail.add('activate')
        result = self.store.activate(approval=self.approval)
        self.assertEqual(result['admissionClosure'], 'confirmed')
        self.hosts['germany'].admissions = 'open'
        for restart in (False, True):
            if restart:
                self.store = batch.Coordinator(self.store_dir, self.hosts, clock=lambda: NOW)
            result = self.store.reconcile()
            self.assertEqual(result['phase'], 'blocked')
            self.assertEqual(result['admissionClosure'], 'lost')
        self.assertEqual(self.hosts['germany'].calls.count('close_admissions'), 1)
        self.assertTrue(all(h.calls.count('activate') == 1 for h in self.hosts.values()))
        self.assertNotIn('close_admissions', self.hosts['saudi'].calls)

    def test_missing_german_status_after_confirmed_hold_reports_unknown_after_restart(self):
        self.prepared()
        self.hosts['saudi'].fail.add('activate')
        result = self.store.activate(approval=self.approval)
        self.assertEqual(result['admissionClosure'], 'confirmed')
        self.hosts['germany'].fail.add('status')
        for restart in (False, True):
            if restart:
                self.store = batch.Coordinator(self.store_dir, self.hosts, clock=lambda: NOW)
            result = self.store.reconcile()
            self.assertEqual(result['phase'], 'blocked')
            self.assertEqual(result['admissionClosure'], 'unknown')
        self.assertEqual(self.hosts['germany'].calls.count('close_admissions'), 1)
        self.assertTrue(all(h.calls.count('activate') == 1 for h in self.hosts.values()))
        self.assertNotIn('close_admissions', self.hosts['saudi'].calls)

    def test_proof_expiry_during_local_gate_blocks_switch_even_with_current_approval(self):
        at = datetime.fromtimestamp(NOW - 85000, timezone.utc).isoformat()
        self.create(staging_proof=self.signed('staging', at=at))
        self.store.prepare()
        def delayed(command):
            self.now += 1401
            return True
        self.hosts['saudi'].local_gate = delayed
        with self.assertRaises(batch.BatchError):
            self.store.activate(approval=self.approval)
        self.assert_no_activation()

    def test_pending_close_cannot_be_mistaken_for_confirmed_authorized_reopen(self):
        self.prepared()
        self.hosts['saudi'].fail.add('activate')
        self.hosts['germany'].fail.add('close_admissions')
        self.store.activate(approval=self.approval)
        self.hosts['saudi'].state = 'active'
        self.hosts['saudi'].served = self.store.commands()['saudi']
        result = self.store.reconcile()
        self.assertEqual(result['phase'], 'blocked')
        self.assertEqual(result['admissionClosure'], 'unknown')

    def test_preflight_site_failure_and_rejected_public_or_live_changes_do_not_activate(self):
        self.create()
        self.hosts['germany'].ready_changes['checks'] = {
            'inventory': True, 'template': True, 'tls': True, 'disk': True, 'site': False}
        self.assertEqual(self.store.prepare()['phase'], 'preparing')
        with self.assertRaises(batch.BatchError):
            self.store.activate(approval=self.approval)
        self.assert_no_activation()

    def test_readiness_missing_then_stale_cannot_restore_switch_permission(self):
        self.prepared()
        self.hosts['germany'].fail.add('status')
        self.assertNotEqual(self.store.reconcile()['phase'], 'ready')
        self.hosts['germany'].fail.clear()
        self.hosts['germany'].status_changes['observedAt'] = NOW - 121
        with self.assertRaises(batch.BatchError):
            self.store.activate(approval=self.approval)
        self.assert_no_activation()

    def test_mixed_document_never_forwards_private_or_unknown_images(self):
        document = json.loads(self.document)
        for name in ('liwan-control-plane', 'liwan-vendor-admin', 'liwan-web-vendor', 'liwan-unknown-service'):
            document['images'][name] = 'ghcr.io/tariiq222/' + name + '@sha256:' + 'e' * 64
            document['platforms'][name] = {'linux/amd64': 'sha256:' + 'e' * 64}
        self.document = json.dumps(document).encode()
        self.identity['releaseDocumentDigest'] = hashlib.sha256(self.document).hexdigest()
        acceptance = json.loads(self.acceptance.read_text())
        acceptance['release'] = self.identity
        self.write('acceptance.json', acceptance)
        approval = json.loads(self.approval.read_text())
        approval['batchDigest'] = digest(self.plan)
        self.write('approval.json', approval)
        self.prepared()
        for command in self.store.commands().values():
            self.assertEqual(set(command['images']), {'liwan-odoo', 'liwan-web', 'liwan-guard',
                'liwan-ai-service', 'liwan-caddy', 'liwan-ai-egress', 'liwan-odoo-mail'})
        self.assertNotIn('liwan-control-plane', (self.store_dir / 'state.json').read_text())
        self.assertNotIn('liwan-vendor-admin', (self.store_dir / 'state.json').read_text())

    def test_private_or_unknown_plan_and_status_images_are_rejected(self):
        for name in ('liwan-control-plane', 'liwan-vendor-admin', 'liwan-unknown-service'):
            original = copy.deepcopy(self.plan)
            self.plan['targets']['germany']['images'][name] = 'ghcr.io/tariiq222/' + name + '@sha256:' + 'e' * 64
            with self.subTest(name=name), self.assertRaises(batch.BatchError):
                self.create()
            self.plan = original
        self.prepared()
        served = copy.deepcopy(self.store.commands()['saudi'])
        served['operationId'] = '2' * 32
        served['images']['liwan-control-plane'] = 'ghcr.io/tariiq222/liwan-control-plane@sha256:' + 'e' * 64
        self.hosts['saudi'].served = served
        with self.assertRaises(batch.BatchError):
            self.store.activate(approval=self.approval)
        self.assertTrue(all('activate' not in h.calls for h in self.hosts.values()))

    def test_reconcile_cannot_restore_ready_after_proof_expiry(self):
        self.prepared()
        self.now += 86401
        self.assertNotEqual(self.store.reconcile()['phase'], 'ready')
        with self.assertRaises(batch.BatchError):
            self.store.activate(approval=self.approval)
        self.assert_no_activation()

    def test_semantically_corrupt_journal_cannot_restore_permissions_or_leak_baseline(self):
        self.prepared()
        state_path = self.store_dir / 'state.json'
        original = state_path.read_bytes()
        for kind in ('baseline', 'mixed_dispatch', 'saudi_closure'):
            state = json.loads(original)
            if kind == 'baseline':
                state['targets']['saudi']['baseline'] = {'password': 'sensitive diagnostic'}
            elif kind == 'mixed_dispatch':
                state['targets']['saudi']['activate'] = 'dispatched'
            else:
                state['targets']['saudi']['close'] = 'confirmed'
            state_path.write_text(json.dumps(state))
            with self.subTest(kind=kind), self.assertRaises(batch.BatchError):
                self.store.commands()
        state_path.write_bytes(original)
        self.assert_no_activation()

    def test_corrupt_or_public_or_symlink_journal_fails_closed(self):
        self.create()
        state = self.store_dir / 'state.json'
        for kind in ('public', 'corrupt', 'symlink'):
            original = state.read_bytes()
            if kind == 'public':
                state.chmod(0o644)
            elif kind == 'corrupt':
                state.write_bytes(b'{"contract":1,"contract":2}')
            else:
                state.unlink()
                state.symlink_to(self.approval)
            with self.subTest(kind=kind), self.assertRaises((batch.BatchError, batch.RolloutError)):
                self.store.prepare()
            if state.is_symlink():
                state.unlink()
            state.write_bytes(original)
            state.chmod(0o600)
        self.assert_no_activation()


if __name__ == '__main__':
    unittest.main()
