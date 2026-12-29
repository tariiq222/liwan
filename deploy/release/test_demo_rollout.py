"""Local rollout state machine, real private files and Ed25519 proofs; no host activation."""
from __future__ import annotations

import copy
import io
import json
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from deploy.release import demo_rollout, proof
from deploy.release.common import Runner

NOW = 1800000000
SLOTS = ('demo-a', 'demo-b')
RUN = Runner(lambda _: None)


def candidate(number):
    return {'tag': f'release/19.0.0.0.{number}', 'commit': f'{number:040x}',
            'releaseDocumentDigest': f'{number:064x}'}


def empty_slot(slot):
    return {'id': slot, 'release': None, 'healthy': False, 'templateClean': False,
            'smokePassed': False, 'active': 0, 'reserved': 0, 'pendingCleanup': 0,
            'emptyConfirmed': True, 'stageReceipt': None}


class RolloutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.keys = tempfile.TemporaryDirectory()
        cls.key_root = Path(cls.keys.name).resolve()
        cls.private = cls.key_root / 'staging.key'
        cls.public = cls.key_root / 'staging.pub'
        subprocess.run(['openssl', 'genpkey', '-algorithm', 'ED25519', '-out', str(cls.private)], check=True,
                       capture_output=True)
        subprocess.run(['openssl', 'pkey', '-in', str(cls.private), '-pubout', '-out', str(cls.public)], check=True,
                       capture_output=True)

    @classmethod
    def tearDownClass(cls):
        cls.keys.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.store = demo_rollout.Store(self.root)
        self.store.initialize(SLOTS)
        self.inventory = {'contract': 1, 'sequence': 1, 'observedAt': NOW, 'trialTtlSeconds': 86400,
                          'admission': None, 'slots': [empty_slot(slot) for slot in SLOTS]}

    def offer(self, number, *, environment='staging', signed=None):
        identity = candidate(number)
        body = proof.sign({**(signed or identity), 'environment': environment,
                           'at': '2027-01-15T08:00:00+00:00'}, self.private, run=RUN)
        return self.store.offer(identity, body, [self.public],
                                acceptance_receipt=self.acceptance_receipt(identity), run=RUN)

    def reconcile(self):
        result = self.store.reconcile(self.inventory, now=NOW)
        self.inventory['sequence'] += 1
        return result

    def ready(self, stage):
        slot = next(slot for slot in self.inventory['slots'] if slot['id'] == stage['target']['slot'])
        slot.update(release=stage['target']['release'], healthy=True, templateClean=True,
                    smokePassed=True, emptyConfirmed=False,
                    stageReceipt={'operationId': stage['target']['operationId'], 'status': 'ready'})
        return slot

    def activate(self, number):
        self.offer(number)
        stage = self.reconcile()
        self.assertEqual(stage['action'], 'stage_empty_slot')
        slot = self.ready(stage)
        switch = self.reconcile()
        self.assertEqual(switch['action'], 'switch_new_admissions')
        self.inventory['admission'] = switch['target']
        self.reconcile()
        return slot

    def test_first_release_requires_stage_and_switch_receipts_before_recording_admission(self):
        self.offer(1)
        stage = self.reconcile()
        self.assertEqual(stage['action'], 'stage_empty_slot')
        self.assertIsNone(stage['admission'])
        self.assertEqual(self.reconcile()['target'], stage['target'])
        self.ready(stage)
        switch = self.reconcile()
        self.assertEqual(switch['action'], 'switch_new_admissions')
        self.assertIsNone(switch['admission'])
        self.assertEqual(self.reconcile()['target'], switch['target'])
        self.inventory['admission'] = switch['target']
        settled = self.reconcile()
        self.assertEqual(settled['admission'], switch['target'])
        self.assertIsNone(settled['queued'])

    def test_occupied_two_versions_keep_only_newest_of_three_waiting_releases(self):
        old = self.activate(1)
        old['active'] = 3
        current = self.activate(2)
        current['reserved'] = 1
        for number in (3, 4, 5):
            self.offer(number)
            decision = self.reconcile()
            self.assertEqual(decision['action'], 'keep_old_until_confirmed_idle')
            self.assertEqual(decision['queued'], candidate(number))
        old['active'] = 0
        old['pendingCleanup'] = 1
        self.assertEqual(self.reconcile()['action'], 'keep_old_until_confirmed_idle')
        old['pendingCleanup'] = 0
        self.assertEqual(self.reconcile()['action'], 'keep_old_until_confirmed_idle')
        old.update(empty_slot('demo-a'))
        next_stage = self.reconcile()
        self.assertEqual(next_stage['target']['release'], candidate(5))
        self.assertEqual(next_stage['target']['slot'], 'demo-a')

    def test_lower_numeric_version_and_conflicting_release_identity_are_refused(self):
        self.offer(10)
        self.offer(10)
        for number in (2, 9):
            with self.assertRaisesRegex(demo_rollout.RolloutError, 'release_rollback'):
                self.offer(number)
        alternate = candidate(10) | {'commit': 'f' * 40}
        body = proof.sign({**alternate, 'environment': 'staging', 'at': 'now'}, self.private, run=RUN)
        with self.assertRaisesRegex(demo_rollout.RolloutError, 'release_identity_conflict'):
            self.store.offer(alternate, body, [self.public],
                             acceptance_receipt=self.acceptance_receipt(alternate), run=RUN)
        self.assertEqual(self.reconcile()['queued'], candidate(10))

    def test_signed_wrong_environment_and_wrong_tag_commit_or_digest_never_queue(self):
        for environment in ('production', 'demo', ''):
            with self.subTest(environment=environment), self.assertRaisesRegex(demo_rollout.RolloutError,
                                                                                 'proof_environment_invalid'):
                self.offer(1, environment=environment)
        for field, value in [('tag', 'release/19.0.0.0.2'), ('commit', 'f' * 40),
                             ('releaseDocumentDigest', 'f' * 64)]:
            with self.subTest(field=field), self.assertRaises(proof.ProofError):
                self.offer(1, signed=candidate(1) | {field: value})
        self.assertIsNone(self.reconcile()['queued'])

    def test_smoke_failure_or_missing_template_never_switches_last_good_admission(self):
        self.activate(1)
        self.offer(2)
        stage = self.reconcile()
        slot = self.ready(stage)
        for field in ('healthy', 'templateClean', 'smokePassed'):
            slot[field] = False
            result = self.reconcile()
            self.assertEqual(result['action'], 'wait')
            self.assertEqual(result['admission']['release'], candidate(1))
            slot[field] = True
        self.assertEqual(self.reconcile()['action'], 'switch_new_admissions')

    def test_failed_clean_stage_can_be_replaced_by_latest_without_erasing_current_trials(self):
        old = self.activate(1)
        old['active'] = 2
        self.offer(2)
        stage = self.reconcile()
        self.offer(3)
        slot = self.inventory['slots'][1]
        slot['stageReceipt'] = {'operationId': stage['target']['operationId'], 'status': 'failed_clean'}
        retry = self.reconcile()
        self.assertEqual(retry['action'], 'stage_empty_slot')
        self.assertEqual(retry['target']['release'], candidate(3))
        self.assertEqual(old['active'], 2)
        self.assertEqual(retry['admission']['release'], candidate(1))

    def test_missing_ambiguous_stale_or_unbound_inventory_cannot_free_any_slot(self):
        self.activate(1)
        self.offer(2)
        before = (self.root / 'state.json').read_bytes()
        for mutate in (
            lambda i: i['slots'].pop(),
            lambda i: i['slots'].append(empty_slot('demo-c')),
            lambda i: i['slots'].__setitem__(1, copy.deepcopy(i['slots'][0])),
            lambda i: i['slots'][0].__setitem__('active', False),
            lambda i: i['slots'][0].__setitem__('reserved', -1),
            lambda i: i['slots'][0].__setitem__('release', candidate(9)),
            lambda i: i.__setitem__('observedAt', NOW - 121),
            lambda i: i.__setitem__('observedAt', NOW + 1),
            lambda i: i.__setitem__('trialTtlSeconds', 3600),
            lambda i: i.__setitem__('admission', None),
        ):
            damaged = copy.deepcopy(self.inventory)
            mutate(damaged)
            with self.subTest(inventory=damaged), self.assertRaises(demo_rollout.RolloutError):
                self.store.reconcile(damaged, now=NOW)
            self.assertEqual((self.root / 'state.json').read_bytes(), before)

    def test_repeat_is_idempotent_and_changed_or_older_observation_refused(self):
        self.offer(1)
        first = self.store.reconcile(self.inventory, now=NOW)
        before = (self.root / 'state.json').read_bytes()
        self.assertEqual(self.store.reconcile(copy.deepcopy(self.inventory), now=NOW), first)
        self.assertEqual((self.root / 'state.json').read_bytes(), before)
        changed = copy.deepcopy(self.inventory)
        changed['slots'][0]['healthy'] = True
        with self.assertRaisesRegex(demo_rollout.RolloutError, 'inventory_replay'):
            self.store.reconcile(changed, now=NOW)
        changed['sequence'] = 0
        with self.assertRaises(demo_rollout.RolloutError):
            self.store.reconcile(changed, now=NOW)

    def test_lost_or_corrupt_receipts_and_symlinks_refuse_reinitialization_and_writes(self):
        self.activate(1)
        with self.assertRaises(demo_rollout.RolloutError):
            self.store.initialize(SLOTS)
        state = self.root / 'state.json'
        state.unlink()
        with self.assertRaisesRegex(demo_rollout.RolloutError, 'state_missing'):
            self.offer(2)
        with self.assertRaisesRegex(demo_rollout.RolloutError, 'state_missing'):
            self.reconcile()
        with self.assertRaises(demo_rollout.RolloutError):
            self.store.initialize(SLOTS)
        state.write_text('{}')
        state.chmod(0o600)
        with self.assertRaises(demo_rollout.RolloutError):
            self.reconcile()
        state.unlink()
        outside = self.root / 'outside'
        outside.write_text('preserve')
        state.symlink_to(outside)
        with self.assertRaises(demo_rollout.RolloutError):
            self.offer(2)
        self.assertEqual(outside.read_text(), 'preserve')

    def test_concurrent_offers_are_serialized_without_losing_newest(self):
        def attempt(number):
            try:
                self.offer(number)
                return number, 'accepted'
            except demo_rollout.RolloutError as error:
                return number, error.reason
        with ThreadPoolExecutor(max_workers=4) as executor:
            outcomes = list(executor.map(attempt, (2, 5, 3, 4)))
        self.assertTrue(all(outcome in ('accepted', 'state_busy', 'release_rollback') for _, outcome in outcomes))
        newest_accepted = max(number for number, outcome in outcomes if outcome == 'accepted')
        self.assertEqual(self.reconcile()['queued'], candidate(newest_accepted))
        self.offer(6)
        self.assertEqual(self.reconcile()['queued'], candidate(6))

    def test_restart_retains_stage_and_switch_operation_ids_and_requires_exact_receipt(self):
        self.offer(1)
        stage = self.reconcile()
        self.store = demo_rollout.Store(self.root)
        self.assertEqual(self.reconcile()['target'], stage['target'])
        slot = self.ready(stage)
        slot['stageReceipt']['operationId'] = 'a' * 32
        self.assertEqual(self.reconcile()['action'], 'wait')
        slot['stageReceipt']['operationId'] = stage['target']['operationId']
        switch = self.reconcile()
        self.store = demo_rollout.Store(self.root)
        self.assertEqual(self.reconcile()['target'], switch['target'])
        self.inventory['admission'] = switch['target'] | {'operationId': 'b' * 32}
        with self.assertRaisesRegex(demo_rollout.RolloutError, 'admission_receipt_conflict'):
            self.reconcile()

    def test_new_offer_during_stage_does_not_replace_occupied_slot_or_forget_latest_queue(self):
        self.activate(1)
        self.offer(2)
        stage = self.reconcile()
        self.offer(3)
        self.offer(4)
        self.assertEqual(self.reconcile()['target'], stage['target'])
        self.ready(stage)
        switch = self.reconcile()
        self.inventory['admission'] = switch['target']
        retained = self.reconcile()
        self.assertEqual(retained['admission']['release'], candidate(2))
        self.assertEqual(retained['queued'], candidate(4))
        self.assertEqual(retained['action'], 'keep_old_until_confirmed_idle')

    def test_unknown_installed_release_and_current_outage_never_trigger_fallback(self):
        self.inventory['slots'][0].update(release=candidate(1), emptyConfirmed=False)
        with self.assertRaisesRegex(demo_rollout.RolloutError, 'slot_unbound'):
            self.reconcile()
        self.inventory['slots'][0] = empty_slot('demo-a')
        old = self.activate(1)
        self.offer(2)
        old['healthy'] = False
        result = self.reconcile()
        self.assertEqual(result['action'], 'wait')
        self.assertEqual(result['reason'], 'current_admission_unhealthy')
        self.assertEqual(result['admission']['release'], candidate(1))
        self.assertIsNone(result['target'])

    def test_bad_signature_and_unpinned_key_do_not_change_approved_queue(self):
        self.offer(1)
        body = proof.sign({**candidate(2), 'environment': 'staging', 'at': 'now'}, self.private, run=RUN)
        changed = json.loads(body)
        changed['payload']['commit'] = 'f' * 40
        with self.assertRaises(proof.ProofError):
            self.store.offer(candidate(2), json.dumps(changed).encode(), [self.public], run=RUN)
        foreign = self.root / 'foreign.key'
        subprocess.run(['openssl', 'genpkey', '-algorithm', 'ED25519', '-out', str(foreign)],
                       check=True, capture_output=True)
        body = proof.sign({**candidate(2), 'environment': 'staging', 'at': 'now'}, foreign, run=RUN)
        with self.assertRaises(proof.ProofError):
            self.store.offer(candidate(2), body, [self.public], run=RUN)
        self.assertEqual(self.reconcile()['queued'], candidate(1))

    def test_invalid_identity_and_private_journal_permissions_are_refused(self):
        for bad in (candidate(1) | {'tag': 'release/19.0.00.0.1'},
                    candidate(1) | {'tag': 'release/19.0.' + '9' * 5000 + '.0.1'},
                    candidate(1) | {'commit': 'a' * 40 + '\n'},
                    candidate(1) | {'releaseDocumentDigest': 'f' * 63}):
            with self.subTest(identity=bad), self.assertRaises(demo_rollout.RolloutError):
                self.store.offer(bad, b'{}', [self.public], run=RUN)
        (self.root / 'state.json').chmod(0o644)
        with self.assertRaisesRegex(demo_rollout.RolloutError, 'file_untrusted'):
            self.reconcile()
        (self.root / 'state.json').chmod(0o600)
        self.root.chmod(0o755)
        with self.assertRaisesRegex(demo_rollout.RolloutError, 'state_directory_not_private'):
            self.reconcile()
        self.root.chmod(0o700)

    def test_durable_stage_fsync_failure_never_emits_an_unrecorded_action(self):
        self.offer(1)
        with mock.patch.object(demo_rollout.os, 'fsync', side_effect=OSError('local write failed')):
            with self.assertRaises(demo_rollout.RolloutError):
                self.reconcile()
        self.assertEqual(list(self.root.glob('state-*.tmp')), [])
        result = self.reconcile()
        self.assertEqual(result['action'], 'stage_empty_slot')
        self.assertEqual(self.reconcile()['target'], result['target'])

    def test_cli_offer_and_init_use_the_documented_private_file_contract(self):
        second_root = self.root / 'journal'
        second_root.mkdir(mode=0o700)
        candidate_path, proof_path = self.root / 'candidate.json', self.root / 'proof.json'
        candidate_path.write_text(json.dumps(candidate(1)))
        proof_path.write_bytes(proof.sign({**candidate(1), 'environment': 'staging', 'at': 'now'}, self.private, run=RUN))
        candidate_path.chmod(0o600)
        proof_path.chmod(0o600)
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(demo_rollout.main(['init', '--state-dir', str(second_root),
                                               '--slot', 'demo-a', '--slot', 'demo-b']), 0)
        output = io.StringIO()
        with redirect_stdout(output):
            result = demo_rollout.main(['offer', '--state-dir', str(second_root), '--candidate', str(candidate_path),
                                        '--proof', str(proof_path), '--public-key', str(self.public),
                                        '--staging-acceptance', str(self.acceptance_receipt(candidate(1)))])
        self.assertEqual(result, 0)
        self.assertEqual(json.loads(output.getvalue())['queued'], candidate(1))

    def test_candidate_with_trial_reservations_cannot_be_promoted_before_idle_confirmation(self):
        self.activate(1)
        self.offer(2)
        stage = self.reconcile()
        slot = self.ready(stage)
        for field in ('active', 'reserved', 'pendingCleanup'):
            slot[field] = 1
            result = self.reconcile()
            self.assertEqual(result['action'], 'wait')
            self.assertEqual(result['admission']['release'], candidate(1))
            slot[field] = 0
        self.assertEqual(self.reconcile()['action'], 'switch_new_admissions')

    def test_corrupt_cached_decision_is_never_emitted_as_an_operator_action(self):
        self.offer(1)
        self.reconcile()
        path = self.root / 'state.json'
        state = json.loads(path.read_text())
        state['decision'] = {'action': 'execute_arbitrary_command'}
        path.write_text(json.dumps(state))
        with self.assertRaisesRegex(demo_rollout.RolloutError, 'state_invalid'):
            self.reconcile()

    def test_json_duplicates_and_deep_proof_are_refused_without_mutating_state(self):
        with self.assertRaisesRegex(demo_rollout.RolloutError, 'json_duplicate_key'):
            demo_rollout.parse_json(b'{"active":2,"active":0}')
        before = (self.root / 'state.json').read_bytes()
        raw = proof.sign({**candidate(1), 'environment': 'staging', 'at': 'now'}, self.private, run=RUN)
        ambiguous = raw.replace(b'"contract":1', b'"contract":1,"contract":1')
        with self.assertRaisesRegex(demo_rollout.RolloutError, 'json_duplicate_key'):
            self.store.offer(candidate(1), ambiguous, [self.public], run=RUN)
        with self.assertRaises((demo_rollout.RolloutError, proof.ProofError)):
            self.store.offer(candidate(1), b'[' * 5000 + b']' * 5000, [self.public], run=RUN)
        self.assertEqual((self.root / 'state.json').read_bytes(), before)

    def test_switch_confirmation_with_lost_stage_receipt_does_not_erase_last_admission(self):
        self.activate(1)
        self.offer(2)
        stage = self.reconcile()
        slot = self.ready(stage)
        switch = self.reconcile()
        self.inventory['admission'] = switch['target']
        slot['stageReceipt'] = None
        before = (self.root / 'state.json').read_bytes()
        with self.assertRaisesRegex(demo_rollout.RolloutError, 'admission_not_ready'):
            self.reconcile()
        self.assertEqual((self.root / 'state.json').read_bytes(), before)
        slot['stageReceipt'] = {'operationId': stage['target']['operationId'], 'status': 'ready'}
        result = self.reconcile()
        self.assertEqual(result['admission'], switch['target'])

    def test_contradictory_empty_slot_with_ready_stage_receipt_cannot_be_reused(self):
        old = self.activate(1)
        self.activate(2)
        self.offer(3)
        receipt = old['stageReceipt']
        old.update(empty_slot('demo-a'))
        old['stageReceipt'] = receipt
        with self.assertRaisesRegex(demo_rollout.RolloutError, 'inventory_invalid'):
            self.reconcile()

    def test_confirmed_switch_and_completed_old_cleanup_in_one_snapshot_do_not_deadlock(self):
        old = self.activate(1)
        self.offer(2)
        stage = self.reconcile()
        self.ready(stage)
        switch = self.reconcile()
        self.inventory['admission'] = switch['target']
        old.update(empty_slot('demo-a'))
        result = self.reconcile()
        self.assertEqual(result['admission'], switch['target'])
        self.assertIsNone(result['queued'])
        self.offer(3)
        self.assertEqual(self.reconcile()['target']['slot'], 'demo-a')

    def test_failed_directory_sync_cannot_be_bypassed_by_replaying_a_cached_decision(self):
        self.offer(1)
        replaced = False
        real_replace = demo_rollout.os.replace
        real_sync = demo_rollout.os.fsync

        def replace(*args, **kwargs):
            nonlocal replaced
            real_replace(*args, **kwargs)
            replaced = True

        def sync(descriptor):
            if replaced:
                message = 'directory sync failed'
                raise OSError(message)
            real_sync(descriptor)

        with mock.patch.object(demo_rollout.os, 'replace', side_effect=replace), \
                mock.patch.object(demo_rollout.os, 'fsync', side_effect=sync):
            with self.assertRaises(demo_rollout.RolloutError):
                self.store.reconcile(self.inventory, now=NOW)
        self.assertTrue(replaced)
        with mock.patch.object(demo_rollout.os, 'fsync', side_effect=OSError('still unavailable')):
            with self.assertRaises(demo_rollout.RolloutError):
                self.store.reconcile(self.inventory, now=NOW)
        result = self.store.reconcile(self.inventory, now=NOW)
        self.assertEqual(result['action'], 'stage_empty_slot')

    def test_failed_clean_retry_repeats_after_restart_with_previous_failure_receipt(self):
        self.activate(1)
        self.offer(2)
        stage = self.reconcile()
        self.offer(3)
        slot = self.inventory['slots'][1]
        slot['stageReceipt'] = {'operationId': stage['target']['operationId'], 'status': 'failed_clean'}
        retry = self.reconcile()
        self.store = demo_rollout.Store(self.root)
        for _ in range(3):
            self.assertEqual(self.reconcile()['target'], retry['target'])
        self.ready(retry)
        self.assertEqual(self.reconcile()['action'], 'switch_new_admissions')

    def test_clean_failure_after_switch_proposal_retires_switch_and_retries_latest(self):
        self.activate(1)
        self.offer(2)
        stage = self.reconcile()
        slot = self.ready(stage)
        obsolete = self.reconcile()['target']
        self.offer(3)
        slot.update(empty_slot('demo-b'))
        slot['stageReceipt'] = {'operationId': stage['target']['operationId'], 'status': 'failed_clean'}
        retry = self.reconcile()
        self.assertEqual(retry['action'], 'stage_empty_slot')
        self.assertEqual(retry['target']['release'], candidate(3))
        self.assertEqual(retry['admission']['release'], candidate(1))
        self.assertEqual(self.reconcile()['target'], retry['target'])
        self.inventory['admission'] = obsolete
        with self.assertRaisesRegex(demo_rollout.RolloutError, 'admission_receipt_conflict'):
            self.reconcile()

    def test_actual_active_switch_receipt_prevents_treating_failure_as_not_applied(self):
        self.activate(1)
        self.offer(2)
        stage = self.reconcile()
        slot = self.ready(stage)
        switched = self.reconcile()['target']
        self.inventory['admission'] = switched
        slot['active'] = 1
        self.assertEqual(self.reconcile()['admission'], switched)
        slot.update(empty_slot('demo-b'))
        slot['stageReceipt'] = {'operationId': stage['target']['operationId'], 'status': 'failed_clean'}
        before = (self.root / 'state.json').read_bytes()
        with self.assertRaisesRegex(demo_rollout.RolloutError, 'admission_slot_missing'):
            self.reconcile()
        self.assertEqual((self.root / 'state.json').read_bytes(), before)

    def acceptance_receipt(self, release):
        path = self.root / ('acceptance-' + release['commit'] + '.json')
        path.write_text(json.dumps({'contract': 1, 'environment': 'staging', 'release': release,
                                    'smoke': 'passed', 'acceptance': 'passed', 'sourceConfirmed': True}))
        path.chmod(0o600)
        return path

    def test_serving_proof_without_successful_local_staging_acceptance_cannot_offer(self):
        body = proof.sign({**candidate(1), 'environment': 'staging', 'at': 'now'}, self.private, run=RUN)
        before = (self.root / 'state.json').read_bytes()
        with self.assertRaisesRegex(demo_rollout.RolloutError, 'staging_acceptance_missing'):
            self.store.offer(candidate(1), body, [self.public], run=RUN)
        with self.assertRaisesRegex(demo_rollout.RolloutError, 'staging_acceptance_missing'):
            self.store.offer(candidate(1), body, [self.public],
                             acceptance_receipt=self.root / 'missing.json', run=RUN)
        self.assertEqual((self.root / 'state.json').read_bytes(), before)

    def test_staging_acceptance_requires_exact_release_passed_checks_and_confirmed_source(self):
        body = proof.sign({**candidate(1), 'environment': 'staging', 'at': 'now'}, self.private, run=RUN)
        path = self.acceptance_receipt(candidate(1))
        valid = json.loads(path.read_text())
        invalid = [valid | {'release': candidate(1) | {field: candidate(2)[field]}}
                   for field in ('tag', 'commit', 'releaseDocumentDigest')]
        invalid += [valid | {'release': candidate(2)}, valid | {'environment': 'production'},
                   valid | {'smoke': 'failed'}, valid | {'acceptance': 'failed'},
                   valid | {'sourceConfirmed': False}, valid | {'sourceConfirmed': 1},
                   valid | {'contract': True}, valid | {'extra': 'unchecked'},
                   {key: value for key, value in valid.items() if key != 'acceptance'}]
        for damaged in invalid:
            path.write_text(json.dumps(damaged))
            with self.subTest(receipt=damaged), self.assertRaisesRegex(demo_rollout.RolloutError,
                                                                       'staging_acceptance_invalid'):
                self.store.offer(candidate(1), body, [self.public], acceptance_receipt=path, run=RUN)
        path.write_text(json.dumps(valid))
        path.chmod(0o644)
        with self.assertRaisesRegex(demo_rollout.RolloutError, 'file_untrusted'):
            self.store.offer(candidate(1), body, [self.public], acceptance_receipt=path, run=RUN)
        path.chmod(0o600)
        accepted = self.store.offer(candidate(1), body, [self.public], acceptance_receipt=path, run=RUN)
        self.assertEqual(accepted['queued'], candidate(1))

    def test_missing_failure_receipt_after_switch_proposal_cannot_restage_or_clear_switch(self):
        self.activate(1)
        self.offer(2)
        stage = self.reconcile()
        slot = self.ready(stage)
        self.reconcile()
        slot.update(empty_slot('demo-b'))
        before = (self.root / 'state.json').read_bytes()
        with self.assertRaisesRegex(demo_rollout.RolloutError, 'switch_slot_missing'):
            self.reconcile()
        self.assertEqual((self.root / 'state.json').read_bytes(), before)

    def test_cli_refuses_invalid_staging_acceptance_before_queueing(self):
        candidate_path, proof_path = self.root / 'candidate.json', self.root / 'proof.json'
        candidate_path.write_text(json.dumps(candidate(1)))
        proof_path.write_bytes(proof.sign({**candidate(1), 'environment': 'staging', 'at': 'now'}, self.private, run=RUN))
        candidate_path.chmod(0o600)
        proof_path.chmod(0o600)
        receipt = self.acceptance_receipt(candidate(1))
        args = ['offer', '--state-dir', str(self.root), '--candidate', str(candidate_path),
                '--proof', str(proof_path), '--public-key', str(self.public), '--staging-acceptance', str(receipt)]
        valid = json.loads(receipt.read_text())
        for bad in (valid | {'release': candidate(2)}, valid | {'smoke': 'failed'},
                    valid | {'environment': 'production'}):
            receipt.write_text(json.dumps(bad))
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(demo_rollout.main(args), 2)
            self.assertEqual(json.loads(output.getvalue())['reason'], 'staging_acceptance_invalid')
        receipt.unlink()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(demo_rollout.main(args), 2)
        self.assertIsNone(self.reconcile()['queued'])

    def test_cli_uses_local_files_and_outputs_machine_readable_refusal_without_secret_content(self):
        inventory = self.root / 'inventory.json'
        inventory.write_text(json.dumps(self.inventory))
        inventory.chmod(0o600)
        output = io.StringIO()
        with redirect_stdout(output):
            code = demo_rollout.main(['reconcile', '--state-dir', str(self.root), '--inventory', str(inventory)], now=NOW)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())['action'], 'wait')
        inventory.write_text('{"secret":"never print this"')
        output = io.StringIO()
        with redirect_stdout(output):
            code = demo_rollout.main(['reconcile', '--state-dir', str(self.root), '--inventory', str(inventory)], now=NOW)
        self.assertEqual(code, 2)
        self.assertNotIn('never print this', output.getvalue())
        self.assertEqual(json.loads(output.getvalue())['action'], 'refused')


if __name__ == '__main__':
    unittest.main()
