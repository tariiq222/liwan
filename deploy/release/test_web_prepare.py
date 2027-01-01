"""Offline signed preparation: real protected files, fake external operations."""
import copy
import hashlib
import importlib
import importlib.util
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from deploy.release.common import ReleaseError
from deploy.release import test_web_switch, web_activate, web_staging


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('deploy.release.web_prepare'), 'signed automatic preparation is missing')
        self.subject = importlib.import_module('deploy.release.web_prepare')
        fixture = test_web_switch.SwitchTests('runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        for name in ('layout', 'guard', 'delivery', 'tenant', 'selector', 'runtime'):
            setattr(self, name, getattr(fixture, name))
        ledger = self.layout.state/'web-preparation.json'
        ledger.write_text(json.dumps({'schemaVersion':1,'lastAttemptedRunId':0,'deliverySha256':'0'*64}))
        ledger.chmod(0o600)
        self.now = fixture.now
        self.guard._verified_delivery = copy.deepcopy(self.delivery)
        self.guard._snapshot['serviceImages'] = {name: {'digest': 'sha256:' + c * 64} for name,c in [('web','1'),('guard','2'),('proxy','3')]}
        self.fixture = fixture
        self.events = []
        self.image_ids = ('sha256:' + '4' * 64, 'sha256:' + '5' * 64)
        self.ids = dict(zip(('proxy','guard','web','recovery'), ('6'*64,'7'*64,'8'*64,'5'*64)))
        self.configs = {role: '9'*64 for role in self.ids}
        self.original = {'asset': {'path': '/_nuxt/a.aaaaaaaa.js','sha256': 'a'*64}, 'generationSha256': 'b'*64}
        self.candidate = {'asset': {'path': '/_nuxt/b.bbbbbbbb.js','sha256': 'c'*64}, 'generationSha256': 'd'*64}
        self.policy = {'schemaVersion': 1, 'host': self.tenant['host'], 'subnet': '172.29.80.0/24', 'gateway': '172.29.80.1/32',
            'caddyFile': str(self.layout.operator / 'Caddyfile'), 'caddySha256': hashlib.sha256(b'approved exact policy').hexdigest(),
            'artifacts': {}, 'originalGenerationSha256': 'b'*64, 'unaffectedSha256':'e'*64}
        (self.layout.operator / 'Caddyfile').write_bytes(b'approved exact policy')
        (self.layout.operator / 'Caddyfile').chmod(0o644)
        source = self.layout.path('/opt/liwan/releases/' + web_staging.load_source()['baseCommit'] + '/deploy/stack/Caddyfile')
        source.parent.mkdir(parents=True)
        source.write_bytes(b'synthetic trusted source')
        renderer = patch.object(self.subject, 'render_caddyfile', side_effect=lambda value: b'approved exact policy' if value == b'synthetic trusted source' else b'refused')
        renderer.start()
        self.addCleanup(renderer.stop)
        self.save_policy()
        self.clock = lambda: self.now
        self.monotonic = lambda: 100
        owner = self
        class Runtime:
            def __init__(self, guard, delivery, root, *, deadline, cleanup_deadline=None):
                owner.events.append('runtime')
                self.root = root
            def images(self):
                owner.events.append('images')
                return owner.image_ids
            def start(self, prepared):
                owner.events.append('start')
                owner.prepared = prepared
                return owner.plan, owner.ids, owner.configs
            def discard(self):
                owner.events.append('discard')
        self.Runtime = Runtime
        self.plan = {'sensitive': 'never persist synthetic credentials'}
        self.projection = {'schemaVersion': 1, 'name': 'liwan-staging-web', 'aiEnabled': False, 'services': {}, 'networks': {}}
        self.report = {'schemaVersion':1, 'originalImageId':self.image_ids[0], 'candidateImage':self.delivery['images']['linux/amd64'],
            'original':{self.original['asset']['path']:'a'*64}, 'candidate':{self.candidate['asset']['path']:'c'*64},
            'available':{self.original['asset']['path']:'a'*64,self.candidate['asset']['path']:'c'*64}}
        def verify():
            self.events.append('verify')
            return self.delivery
        self.guard.verify = verify

    def save_policy(self):
        path = self.layout.operator / 'origin-policy.json'
        path.write_text(json.dumps(self.policy))
        path.chmod(0o600)

    def assets(self, layout, delivery, original, candidate, root, *, deadline):
        self.events.append('assets')
        self.assertEqual((original,candidate), self.image_ids)
        (root / 'retained').mkdir()
        (root / 'retained' / 'test').write_bytes(b'asset')
        return self.report, self.original, self.candidate

    def origin(self, policy):
        self.events.append('origin')

    def activate(self, guard):
        self.events.append('activate')
        return self.fixture.switch()

    def run_prepare(self, **kwargs):
        with patch.object(web_activate, 'slot_projection', return_value=self.projection):
            return self.subject.prepare_and_activate(self.guard, runtime_factory=self.Runtime,
                assets=self.assets, origin_probe=self.origin, activate=self.activate,
                clock=self.clock, monotonic=self.monotonic, deadline=940, **kwargs)

    def _failed_sync_then_higher_run(self, target):
        parent = (self.layout.operator/'prepared' if target == 'bundle' else
                  self.layout.path('/var/lib/liwan-release/staging-web/attempts'))
        failed_fd = []
        real_sync, real_open = os.fsync, os.open
        opened = []
        def open_fd(*args, **kwargs):
            descriptor = real_open(*args, **kwargs)
            opened.append(descriptor)
            return descriptor
        def fsync(descriptor):
            if not failed_fd and parent.exists() and (parent/'31').exists():
                info, wanted = os.fstat(descriptor), parent.stat()
                if (info.st_dev,info.st_ino) == (wanted.st_dev,wanted.st_ino):
                    failed_fd.append(descriptor)
                    raise OSError('injected parent sync failure')
            return real_sync(descriptor)
        with patch.object(self.subject.os,'fsync',fsync), patch.object(self.subject.os,'open',open_fd):
            with self.assertRaisesRegex(OSError,'injected parent sync failure'):
                self.run_prepare()
        self.assertEqual(len(failed_fd),1)
        for descriptor in set(opened):
            with self.assertRaises(OSError):
                os.fstat(descriptor)
        with self.assertRaises(OSError):
            os.fstat(failed_fd[0])
        self.assertEqual(self.selector.readlink(),self.runtime/'original.sock')
        self.assertEqual(json.loads((self.layout.state/'web-preparation.json').read_text())['lastAttemptedRunId'],31)
        for folder in (parent,self.layout.operator/'prepared',self.layout.path('/var/lib/liwan-release/staging-web/attempts')):
            if folder.exists():
                self.assertEqual(list(folder.iterdir()),[])
        # The failed receipt stays consumed, while a genuinely later signed run
        # can complete preparation and switch from the unchanged original.
        self.delivery['runId']=32
        self.guard._verified_delivery=copy.deepcopy(self.delivery)
        count = self.events.count('runtime')
        def activate_higher(guard):
            def probe(phase):
                expected = 'candidate.sock' if phase == 'after' else 'original.sock'
                self.assertEqual(self.selector.readlink(),self.runtime/expected)
            return self.fixture.switch(probe)
        with patch.object(self,'activate',activate_higher):
            receipt = self.run_prepare()
        self.assertEqual(receipt['status'],'activated')
        self.assertEqual(receipt['runId'],32)
        self.assertEqual(self.events.count('runtime'),count+1)
        self.assertEqual(self.selector.readlink(),self.runtime/'candidate.sock')
        self.assertEqual(json.loads((self.layout.state/'web-preparation.json').read_text())['lastAttemptedRunId'],32)

    def test_published_bundle_parent_sync_failure_cleans_exact_attempt_and_closes_fd(self):
        self._failed_sync_then_higher_run('bundle')

    def test_new_run_parent_sync_failure_cleans_exact_attempt_and_closes_fd(self):
        self._failed_sync_then_higher_run('root')

    def _sync_failure_preserves_replacement(self, target):
        parent = (self.layout.operator/'prepared' if target == 'bundle' else
                  self.layout.path('/var/lib/liwan-release/staging-web/attempts'))
        original_sync = os.fsync
        failed_fd = []
        def fsync(descriptor):
            if not failed_fd and parent.exists() and (parent/'31').exists():
                info, wanted = os.fstat(descriptor),parent.stat()
                if (info.st_dev,info.st_ino) == (wanted.st_dev,wanted.st_ino):
                    failed_fd.append(descriptor)
                    (parent/'31').rename(parent/'original-attempt')
                    (parent/'31').mkdir(mode=0o700)
                    (parent/'31'/'owner').write_text('untouched')
                    raise OSError('injected replaced parent sync failure')
            return original_sync(descriptor)
        with patch.object(self.subject.os,'fsync',fsync):
            with self.assertRaisesRegex(OSError,'injected replaced parent sync failure'):
                self.run_prepare()
        self.assertEqual(len(failed_fd),1)
        with self.assertRaises(OSError):
            os.fstat(failed_fd[0])
        self.assertEqual((parent/'31'/'owner').read_text(),'untouched')
        self.assertTrue((parent/'original-attempt').is_dir())
        self.assertEqual(self.selector.readlink(),self.runtime/'original.sock')
        self.delivery['runId']=32
        self.guard._verified_delivery=copy.deepcopy(self.delivery)
        events = list(self.events)
        with self.assertRaises(ReleaseError):
            self.run_prepare()
        self.assertEqual(self.events,events)
        self.assertEqual(json.loads((self.layout.state/'web-preparation.json').read_text())['lastAttemptedRunId'],31)
        self.assertEqual((parent/'31'/'owner').read_text(),'untouched')

    def test_bundle_sync_failure_preserves_replacement_and_refuses_higher_run(self):
        self._sync_failure_preserves_replacement('bundle')

    def test_run_root_sync_failure_preserves_replacement_and_refuses_higher_run(self):
        self._sync_failure_preserves_replacement('root')

    def test_verified_attempt_atomically_publishes_only_nonsecret_matching_evidence(self):
        receipt = self.run_prepare()
        self.assertEqual(receipt['status'], 'activated')
        bundle = self.layout.operator / 'prepared' / '31'
        self.assertEqual({p.name for p in bundle.iterdir()}, {'activation-proof.json','route-proof.json','assets-proof.json','slot-plan.json'})
        attestation = json.loads((bundle/'activation-proof.json').read_text())
        self.assertEqual(attestation['runId'],31)
        self.assertEqual(attestation['imageId'],self.image_ids[1])
        for key,file in [('routeProofSha256','route-proof.json'),('assetsProofSha256','assets-proof.json'),('slotPlanSha256','slot-plan.json')]:
            self.assertEqual(attestation[key],hashlib.sha256((bundle/file).read_bytes()).hexdigest())
        self.assertNotIn('synthetic credentials', ''.join(p.read_text() for p in bundle.iterdir()))
        self.assertEqual(self.events, ['origin','runtime','images','assets','origin','start','verify','origin','activate'])
        self.assertTrue(Path(self.prepared['retainedAssets']).is_dir())
        self.assertNotIn('discard',self.events)

    def test_insufficient_final_admission_budget_refuses_before_preparation(self):
        self.now = self.delivery['expiresAt'] - 300
        with self.assertRaises(ReleaseError):
            self.run_prepare()
        self.assertEqual(self.events,[])

    def test_repinning_owner_hash_cannot_replace_source_derived_caddy_policy(self):
        (self.layout.operator/'Caddyfile').write_bytes(b'unapproved policy')
        self.policy['caddySha256'] = hashlib.sha256(b'unapproved policy').hexdigest()
        self.save_policy()
        with self.assertRaises(ReleaseError):
            self.run_prepare()
        self.assertEqual(self.events,[])

    def test_cleanup_never_deletes_a_replacement_owner_directory(self):
        root = self.layout.operator/'isolated-cleanup'
        root.mkdir(mode=0o700)
        (root/'attempt-asset').write_bytes(b'owned')
        info = root.stat()
        real = self.subject._rename_new
        changed = False
        def replace_before_capture(parent, source, destination):
            nonlocal changed
            if not changed:
                changed = True
                root.rename(self.layout.operator/'moved-attempt')
                root.mkdir(mode=0o700)
                (root/'owner').write_text('preserve')
            return real(parent,source,destination)
        with patch.object(self.subject,'_rename_new',replace_before_capture):
            with self.assertRaises(ReleaseError):
                self.subject._remove_owned(self.layout,root,(info.st_dev,info.st_ino))
        self.assertEqual((root/'owner').read_text(),'preserve')
        self.assertEqual((self.layout.operator/'moved-attempt'/'attempt-asset').read_bytes(),b'owned')

    def test_failed_verified_attempt_cannot_replay_after_exact_cleanup(self):
        self.original['generationSha256']='0'*64
        with self.assertRaises(ReleaseError):
            self.run_prepare()
        first_events = list(self.events)
        self.original['generationSha256']='b'*64
        with self.assertRaises(ReleaseError):
            self.run_prepare()
        self.assertEqual(self.events,first_events)
        marker = self.layout.state/'web-preparation.json'
        record = json.loads(marker.read_text())
        self.assertEqual(set(record),{'schemaVersion','lastAttemptedRunId','deliverySha256'})
        self.assertEqual(record['lastAttemptedRunId'],31)

    def test_missing_ledger_or_older_crash_debris_cannot_reset_admission(self):
        ledger = self.layout.state/'web-preparation.json'
        ledger.unlink()
        with self.assertRaises(ReleaseError):
            self.run_prepare()
        self.assertNotIn('runtime',self.events)
        ledger.write_text(json.dumps({'schemaVersion':1,'lastAttemptedRunId':0,'deliverySha256':'0'*64}))
        ledger.chmod(0o600)
        debris = self.layout.path('/var/lib/liwan-release/staging-web/attempts/.discard-interrupted')
        debris.mkdir(mode=0o700,parents=True)
        self.events.clear()
        with self.assertRaises(ReleaseError):
            self.run_prepare()
        self.assertEqual(self.events,[])
        self.assertTrue(debris.is_dir())

    def test_unverified_delivery_never_reads_or_creates_runtime(self):
        self.guard._verified_delivery = None
        with self.assertRaises(ReleaseError):
            self.run_prepare()
        self.assertEqual(self.events,[])

    def test_policy_cannot_change_approved_host_network_or_caddy_bytes(self):
        for key,value in [('host','other.stg.liwanos.com'),('subnet','100.64.1.0/24'),('gateway','8.8.8.8/32'),('caddySha256','0'*64)]:
            with self.subTest(key=key):
                before = copy.deepcopy(self.policy)
                self.policy[key]=value
                self.save_policy()
                with self.assertRaises(ReleaseError):
                    self.run_prepare()
                self.assertEqual(self.events,[])
                self.policy=before
                self.save_policy()

    def test_preexisting_bundle_or_orphan_attempt_is_never_replaced_or_cleaned(self):
        root = self.layout.operator / 'prepared' / '31'
        root.mkdir(parents=True)
        (root/'owner').write_text('keep')
        with self.assertRaises(ReleaseError):
            self.run_prepare()
        self.assertEqual((root/'owner').read_text(),'keep')
        self.assertEqual(self.events,[])

    def test_original_generation_mismatch_disposes_only_unserved_attempt(self):
        self.original['generationSha256']='0'*64
        with self.assertRaises(ReleaseError):
            self.run_prepare()
        self.assertIn('discard',self.events)
        self.assertEqual(self.selector.readlink(),self.runtime/'original.sock')
        self.assertFalse((self.layout.operator/'prepared'/'31').exists())
        self.assertEqual(list(self.layout.path('/var/lib/liwan-release/staging-web/attempts').iterdir()),[])

    def test_second_signature_verification_failure_cannot_select_candidate(self):
        def expired():
            raise ReleaseError('expired',2)
        self.guard.verify=expired
        with self.assertRaises(ReleaseError):
            self.run_prepare()
        self.assertIn('discard',self.events)
        self.assertNotIn('activate',self.events)
        self.assertEqual(self.selector.readlink(),self.runtime/'original.sock')

    def test_reverified_changed_delivery_cannot_authorize_selection(self):
        def changed():
            self.guard.delivery=copy.deepcopy(self.delivery)
            self.guard.delivery['images']['linux/amd64']='ghcr.io/tariiq222/liwan-web@sha256:'+'0'*64
            self.guard._verified_delivery=copy.deepcopy(self.guard.delivery)
            return self.guard.delivery
        self.guard.verify=changed
        with self.assertRaises(ReleaseError):
            self.run_prepare()
        self.assertNotIn('activate',self.events)
        self.assertIn('discard',self.events)

    def test_expired_shared_envelope_cannot_select_candidate(self):
        def assets(*args, **kwargs):
            result = self.assets(*args, **kwargs)
            self.monotonic=lambda:1001
            return result
        with patch.object(web_activate,'slot_projection',return_value=self.projection):
            with self.assertRaises(ReleaseError):
                self.subject.prepare_and_activate(self.guard,runtime_factory=self.Runtime,assets=assets,
                    origin_probe=self.origin,activate=self.activate,clock=self.clock,monotonic=lambda:self.monotonic(),deadline=940)
        self.assertNotIn('activate',self.events)
        self.assertIn('discard',self.events)

    def test_unknown_or_activated_state_preserves_drain_materials(self):
        def switched(guard):
            self.fixture.switch()
            raise ReleaseError('lost acknowledgement',2)
        with patch.object(web_activate,'slot_projection',return_value=self.projection):
            with self.assertRaises(ReleaseError):
                self.subject.prepare_and_activate(self.guard,runtime_factory=self.Runtime,assets=self.assets,
                    origin_probe=self.origin,activate=switched,clock=self.clock,monotonic=self.monotonic,deadline=940)
        self.assertNotIn('discard',self.events)
        self.assertTrue((self.layout.operator/'prepared'/'31'/'route-proof.json').is_file())
        self.assertEqual(self.selector.readlink(),self.runtime/'candidate.sock')

    def test_consumed_receipt_is_refused_before_runtime(self):
        self.fixture.write('web-staging.json',{'lastRunId':31})
        with self.assertRaises(ReleaseError):
            self.run_prepare()
        self.assertEqual(self.events,[])


if __name__ == '__main__':
    unittest.main()
