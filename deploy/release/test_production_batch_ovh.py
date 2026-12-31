"""Synthetic two-target contract with real private files, journal and signatures."""
from __future__ import annotations

import copy
import hashlib
import json
import threading
import unittest

from deploy.release import demo_rollout as demo, production_batch as batch, production_batch_ovh as ovh
from deploy.release import test_production_batch as fixtures

NOW, RUN = fixtures.NOW, fixtures.RUN


class AdapterTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.BatchTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.BatchTests.tearDownClass.__func__)
    write, signed, create = fixtures.BatchTests.write, fixtures.BatchTests.signed, fixtures.BatchTests.create

    def setUp(self):
        fixtures.BatchTests.setUp(self)
        self.site = self.root / 'site'
        self.site.mkdir(mode=0o700)
        self.index = self.write('site/index.html', '<p>isolated synthetic build</p>')
        # HTML bytes, rather than JSON, are the actual pre-staged serving input.
        self.index.write_text('<p>isolated synthetic build</p>')
        self.plan['site']['buildDigest'] = ovh.site_digest(self.site)
        self.site_roots = {self.plan['site']['buildDigest']: self.site}
        self.approval = self.write('approval.json', {'contract': 1, 'scope': 'production-sa-de',
            'batchDigest': batch.sha(self.plan), 'approvedAt': NOW, 'expiresAt': NOW + 3600})
        self.command = batch.commands(self.plan)['germany']
        self.demo_dir, self.adapter_dir = self.root / 'demo', self.root / 'adapter'
        self.demo_dir.mkdir(mode=0o700)
        self.adapter_dir.mkdir(mode=0o700)
        self.journal = demo.Store(self.demo_dir)
        self.journal.initialize(['demo-a', 'demo-b'])
        self.journal.offer(self.identity, self.signed('staging'), [self.keys['staging'][1]],
                           acceptance_receipt=self.acceptance, run=RUN)
        self.inventory = {'contract': 1, 'sequence': 1, 'observedAt': NOW, 'trialTtlSeconds': 86400,
            'admission': None, 'slots': [dict(id=name, release=None, healthy=False, templateClean=False,
                smokePassed=False, active=0, reserved=0, pendingCleanup=0, emptyConfirmed=True, stageReceipt=None)
                for name in ('demo-a', 'demo-b')]}
        stage = self.journal.reconcile(self.inventory, now=NOW)['target']
        slot = next(s for s in self.inventory['slots'] if s['id'] == stage['slot'])
        slot.update(release=self.identity, healthy=True, templateClean=True, smokePassed=True,
                    emptyConfirmed=False, stageReceipt={'operationId': stage['operationId'], 'status': 'ready'})
        self.health_sequence = 0
        self.health = None
        self.write_evidence()
        self.adapter = self.restarted()
        self.adapter.initialize()

    def restarted(self):
        return ovh.FileAdapter(self.adapter_dir, demo_directory=self.demo_dir,
            inventory_file=self.root / 'inventory.json', health_file=self.root / 'health.json',
            site_directories=self.site_roots, clock=lambda: self.now)

    def write_evidence(self, *, serving=None):
        self.inventory['sequence'] += 1
        self.inventory['observedAt'] = self.now
        self.health_sequence += 1
        self.health = {'contract': 1, 'command': self.command, 'sequence': self.health_sequence,
            'observedAt': self.now, 'inventoryDigest': batch.sha(self.inventory),
            'checks': {'tls': True, 'disk': True}, 'serving': copy.deepcopy(serving)}
        self.write('inventory.json', self.inventory)
        self.write('health.json', self.health)

    def execute(self, phase, **changes):
        self.adapter.execute({**self.command, 'phase': phase, 'policy': ovh.POLICIES[phase], **changes})

    def consume(self):
        """Separate synthetic consumer observes real bytes before issuing receipt."""
        publication = self.adapter.publication()
        root = self.site_roots[publication['command']['site']['buildDigest']]
        self.assertIn('isolated synthetic build', (root / 'index.html').read_text())
        self.assertEqual(ovh.site_digest(root), publication['command']['site']['buildDigest'])
        self.inventory['admission'] = publication['admission']
        self.write_evidence(serving={'publicationDigest': batch.sha(publication), **publication})
        return publication

    def test_publication_is_not_runtime_ack_and_restart_is_idempotent(self):
        self.assertEqual(self.adapter.status(self.command)['state'], 'absent')
        self.execute('prepare')
        self.assertEqual(self.adapter.status(self.command)['state'], 'ready')
        self.assertIsNone(self.adapter.publication())
        self.execute('activate')
        first = self.adapter.publication()
        self.assertEqual(self.adapter.status(self.command)['state'], 'activating')
        with self.assertRaises(batch.BatchError):
            self.adapter.new_admission()
        self.adapter = self.restarted()
        self.execute('activate')
        self.assertEqual(self.adapter.publication(), first)
        self.consume()
        self.assertEqual(self.adapter.status(self.command)['state'], 'active')
        binding = self.adapter.new_admission()
        self.assertEqual(binding, first['admission'])
        binding['slot'] = 'caller-owned-copy'
        self.assertEqual(self.adapter.new_admission(), first['admission'])

    def test_coordinator_two_target_completion_requires_real_adapter_consumption(self):
        adapter, consume = self.adapter, self.consume

        class ConsumingEndpoint:
            def status(self, command):
                return adapter.status(command)

            def execute(self, command):
                adapter.execute(command)
                if command['phase'] == 'activate':
                    consume()

        self.hosts['germany'] = ConsumingEndpoint()
        self.create()
        self.assertEqual(self.store.prepare()['phase'], 'ready')
        self.assertEqual(self.store.activate(approval=self.approval)['phase'], 'complete')
        self.assertEqual(self.adapter.new_admission()['release'], self.identity)

    def test_lost_consumption_holds_admissions_until_outside_confirmation(self):
        self.hosts['germany'] = self.adapter
        self.create()
        self.assertEqual(self.store.prepare()['phase'], 'ready')
        result = self.store.activate(approval=self.approval)
        self.assertEqual(result['phase'], 'blocked')
        self.assertEqual(result['admissionClosure'], 'unknown')
        self.assertEqual(self.adapter.publication()['admissions'], 'closed')
        self.consume()
        result = self.store.reconcile()
        self.assertEqual(result['admissionClosure'], 'confirmed')
        self.assertEqual(result['phase'], 'awaiting_reopen')
        with self.assertRaisesRegex(batch.BatchError, 'ovh_admissions_held'):
            self.execute('activate')

    def test_sticky_close_dominates_delayed_activation_and_preserves_previous_binding(self):
        self.adapter.status(self.command)
        self.execute('prepare')
        self.execute('activate')
        self.consume()
        earlier = self.adapter.new_admission()
        started, release = threading.Event(), threading.Event()
        errors = []

        def delayed():
            started.set()
            release.wait(timeout=1)
            try:
                self.restarted().execute({**self.command, 'phase': 'activate', 'policy': ovh.POLICIES['activate']})
            except batch.BatchError as error:
                errors.append(error.reason)

        worker = threading.Thread(target=delayed)
        worker.start()
        self.assertTrue(started.wait(timeout=1))
        self.execute('close_admissions')
        release.set()
        worker.join(timeout=1)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, ['ovh_admissions_held'])
        self.assertEqual(self.restarted().publication()['admissions'], 'closed')
        self.assertEqual(earlier['release'], self.identity)
        self.assertEqual(earlier['slot'], self.adapter.publication()['admission']['slot'])
        with self.assertRaises(batch.BatchError):
            self.restarted().new_admission()

    def test_missing_malicious_stale_or_unbound_evidence_refuses(self):
        valid = copy.deepcopy(self.health)
        for mutate in (
            lambda h: h.update(command={**self.command, 'operationId': 'f' * 32}),
            lambda h: h.update(observedAt=NOW - 121),
            lambda h: h.update(observedAt=NOW + 1),
            lambda h: h.update(inventoryDigest='f' * 64),
            lambda h: h.update(checks={'tls': True, 'disk': True, 'extra': True}),
            lambda h: h.update(serving={'command': self.command, 'admission': {},
                                       'admissions': 'open', 'publicationDigest': 'f' * 64}),
        ):
            health = copy.deepcopy(valid)
            mutate(health)
            self.write('health.json', health)
            with self.subTest(health=health), self.assertRaises((batch.BatchError, demo.RolloutError)):
                self.adapter.status(self.command)
            self.assertIsNone(self.adapter.publication())
        self.write('health.json', valid)
        (self.root / 'health.json').unlink()
        with self.assertRaises((batch.BatchError, demo.RolloutError)):
            self.execute('prepare')

    def test_unknown_unhealthy_occupied_slot_and_site_tampering_refuse(self):
        clean = copy.deepcopy(self.inventory)
        for mutate in (
            lambda i: i['slots'][0].update(id='unknown'),
            lambda i: i['slots'][0].update(healthy=False),
            lambda i: i['slots'][0].update(active=1),
            lambda i: i['slots'][0].update(stageReceipt=None),
        ):
            clean['sequence'] = self.inventory['sequence']
            self.inventory = copy.deepcopy(clean)
            mutate(self.inventory)
            self.write_evidence()
            with self.assertRaises((batch.BatchError, demo.RolloutError)):
                self.execute('prepare')
            self.assertIsNone(self.adapter.publication())
        clean['sequence'] = self.inventory['sequence']
        self.inventory = clean
        self.write_evidence()
        self.index.write_text('changed after pre-stage')
        with self.assertRaisesRegex(batch.BatchError, 'ovh_site_mismatch'):
            self.execute('prepare')

    def test_command_rebinding_and_shared_lock_refuse_other_operations(self):
        self.adapter.status(self.command)
        changed = {**self.command, 'batchDigest': 'e' * 64}
        with self.assertRaisesRegex(batch.BatchError, 'ovh_operation_conflict'):
            self.adapter.status(changed)
        with self.adapter.files.locked():
            with self.assertRaisesRegex(demo.RolloutError, 'state_busy'):
                self.restarted().status({**self.command, 'operationId': 'e' * 32})
            with self.assertRaisesRegex(demo.RolloutError, 'state_busy'):
                self.execute('close_admissions')
        with self.assertRaisesRegex(batch.BatchError, 'ovh_operation_unknown'):
            self.execute('close_admissions', operationId='e' * 32)

    def test_public_static_assets_over_eight_mib_keep_private_evidence_rules(self):
        self.index.chmod(0o644)
        large = self.site / 'static.bin'
        large.write_bytes(b'x' * (9 * 1024 * 1024))
        large.chmod(0o644)
        self.command['site']['buildDigest'] = ovh.site_digest(self.site)
        self.site_roots = {self.command['site']['buildDigest']: self.site}
        self.adapter = self.restarted()
        self.write_evidence()
        self.execute('prepare')
        self.assertEqual(self.adapter.status(self.command)['state'], 'ready')
        large.chmod(0o666)
        with self.assertRaisesRegex(batch.BatchError, 'ovh_site_untrusted'):
            self.adapter.status(self.command)

    def test_private_files_and_site_symlink_are_required(self):
        (self.root / 'health.json').chmod(0o644)
        with self.assertRaisesRegex(demo.RolloutError, 'file_untrusted'):
            self.execute('prepare')
        (self.root / 'health.json').chmod(0o600)
        (self.site / 'linked.html').symlink_to(self.index)
        with self.assertRaisesRegex(batch.BatchError, 'ovh_site_untrusted'):
            self.execute('prepare')

    def test_two_release_slots_keep_old_bindings_and_block_unhealthy_serving(self):
        self.adapter.status(self.command)
        self.execute('prepare')
        self.execute('activate')
        self.consume()
        old = self.adapter.new_admission()
        old_command = copy.deepcopy(self.command)
        self.inventory['slots'][0]['active'] = 1
        self.identity = {**self.identity, 'tag': 'release/19.0.1.0.2', 'commit': 'b' * 40}
        second_site = self.root / 'site-second'
        second_site.mkdir(mode=0o700)
        self.write('site-second/index.html', '<p>isolated synthetic build B</p>')
        second_digest = ovh.site_digest(second_site)
        self.assertNotEqual(second_digest, old_command['site']['buildDigest'])
        self.site_roots[second_digest] = second_site
        self.adapter = self.restarted()
        self.command = {**self.command, 'operationId': '2' * 32, 'batchDigest': '2' * 64,
                        'release': self.identity, 'site': {'commit': 'e' * 40, 'buildDigest': second_digest}}
        acceptance = self.write('acceptance-next.json', {'contract': 1, 'environment': 'staging',
            'release': self.identity, 'smoke': 'passed', 'acceptance': 'passed', 'sourceConfirmed': True})
        self.journal.offer(self.identity, self.signed('staging'), [self.keys['staging'][1]],
                           acceptance_receipt=acceptance, run=RUN)
        previous = self.adapter.publication()
        self.write_evidence(serving={'publicationDigest': batch.sha(previous), **previous})
        # The collector has moved to B before status(B) can register it. Healthy
        # A remains allocatable; allocation must never enroll B as a side effect.
        self.assertEqual(self.adapter.new_admission(), old)
        with self.assertRaisesRegex(batch.BatchError, 'ovh_operation_unknown'):
            self.execute('close_admissions')
        valid_health = copy.deepcopy(self.health)
        for invalid_command in ({**self.command, 'unexpected': True}, {**self.command, 'target': 'saudi'}):
            self.write('health.json', {**valid_health, 'command': invalid_command})
            with self.assertRaisesRegex(batch.BatchError, 'ovh_command_invalid'):
                self.adapter.new_admission()
        self.write('health.json', valid_health)
        self.assertEqual(self.adapter.new_admission(), old)
        stage = self.journal.reconcile(self.inventory, now=self.now)['target']
        self.assertNotEqual(stage['slot'], old['slot'])
        self.assertEqual(self.adapter.status(self.command)['state'], 'absent')
        self.assertEqual(self.adapter.new_admission(), old)
        slot = next(slot for slot in self.inventory['slots'] if slot['id'] == stage['slot'])
        slot.update(release=self.identity, healthy=True, templateClean=True, smokePassed=True,
                    emptyConfirmed=False, stageReceipt={'operationId': stage['operationId'], 'status': 'ready'})
        self.write_evidence(serving={'publicationDigest': batch.sha(previous), **previous})
        self.assertEqual(self.adapter.status(self.command)['served'], old_command)
        self.execute('prepare')
        self.assertEqual(self.adapter.status(self.command)['state'], 'ready')
        self.write_evidence(serving={'publicationDigest': batch.sha(previous), **previous})
        self.assertEqual(self.adapter.new_admission(), old)
        original_site = self.index.read_text()
        self.index.write_text('tampered serving A while B is ready')
        with self.assertRaisesRegex(batch.BatchError, 'ovh_site_mismatch'):
            self.adapter.new_admission()
        self.index.write_text(original_site)
        self.assertEqual(self.adapter.new_admission(), old)
        self.execute('activate')
        self.assertEqual(self.adapter.new_admission(), old)
        pending = self.adapter.status(self.command)
        self.assertEqual(pending['state'], 'activating')
        self.assertEqual(pending['served'], old_command)
        self.consume()
        current = self.adapter.new_admission()
        self.assertNotEqual(current['slot'], old['slot'])
        self.assertEqual(self.inventory['slots'][0]['active'], 1)
        self.assertEqual(old['release']['tag'], 'release/19.0.1.0.1')
        slot['healthy'] = False
        current_pointer = self.adapter.publication()
        self.write_evidence(serving={'publicationDigest': batch.sha(current_pointer), **current_pointer})
        with self.assertRaisesRegex(batch.BatchError, 'ovh_serving_unhealthy'):
            self.adapter.new_admission()
        slot['healthy'] = True
        self.identity = {**self.identity, 'tag': 'release/19.0.1.0.3', 'commit': 'd' * 40}
        self.command = {**self.command, 'operationId': '3' * 32, 'batchDigest': '3' * 64, 'release': self.identity}
        acceptance = self.write('acceptance-third.json', {'contract': 1, 'environment': 'staging',
            'release': self.identity, 'smoke': 'passed', 'acceptance': 'passed', 'sourceConfirmed': True})
        self.journal.offer(self.identity, self.signed('staging'), [self.keys['staging'][1]],
                           acceptance_receipt=acceptance, run=RUN)
        self.write_evidence(serving={'publicationDigest': batch.sha(current_pointer), **current_pointer})
        with self.assertRaisesRegex(batch.BatchError, 'ovh_candidate_unavailable'):
            self.execute('prepare')
        self.assertEqual(self.adapter.publication(), current_pointer)

    def test_consumer_and_allocator_contexts_share_the_operation_lock(self):
        self.adapter.status(self.command)
        self.execute('prepare')
        self.execute('activate')
        self.consume()
        for context in (self.adapter.publication_locked, self.adapter.admission_locked):
            with context() as value:
                self.assertIsNotNone(value)
                with self.assertRaisesRegex(demo.RolloutError, 'state_busy'):
                    self.execute('close_admissions')

    def test_utf8_manifest_definition_and_health_replay(self):
        self.index.rename(self.site / 'واجهة.html')
        manifest = ovh.site_manifest(self.site)
        expected = hashlib.sha256(json.dumps(manifest, ensure_ascii=False, sort_keys=True,
                                            separators=(',', ':')).encode('utf-8')).hexdigest()
        self.assertEqual(ovh.site_digest(self.site), expected)
        self.adapter.status(self.command)
        self.health['observedAt'] -= 1
        self.write('health.json', self.health)
        with self.assertRaisesRegex(batch.BatchError, 'ovh_health_replayed'):
            self.adapter.status(self.command)


if __name__ == '__main__':
    unittest.main()
