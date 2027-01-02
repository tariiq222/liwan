"""Synthetic offline preflight checks. No host files, Docker or HTTP transport."""
from __future__ import annotations

import base64
import contextlib
import copy
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from deploy.release import demo_state, proof, web_delivery, web_staging as staging
from deploy.release.source import release_version
from deploy.release.common import ReleaseError
from deploy.ci.lib.web_checkout import load_source


class FakeProbes:
    def __init__(self, layout):
        self.layout = layout
        self.calls = []
        self.busy = False
        self.wrong_host = False
        self.resources = {'windowSeconds': 120, 'cpuPercent': 20, 'totalBytes': 8 * 1024 ** 3,
                          'availableBytes': 4 * 1024 ** 3, 'diskBytes': 40 * 1024 ** 3}

    def identity(self):
        staging._require(not self.wrong_host)

    def writer_ids(self, shared):
        return os.geteuid(), os.getegid(), os.geteuid()

    def key_identity(self, key):
        return staging._public_key_identity(key, web_delivery._run)

    def inventory(self, project, image_pins, bound):
        self.calls.append('inventory')
        staging._require(not self.busy)
        return {'services': {'web': 'synthetic-running-healthy'}, 'memoryBytes': 1024 ** 3, 'imageBytes': 1024 ** 3}

    def verify_disabled_restore(self, project, source):
        self.calls.append(('disabled-restore', project, str(source)))
        return {'syntheticDisabledRestore': True}

    def capacity(self, disk):
        self.calls.append('capacity')
        return self.resources

    def verify_proof(self, raw, payload, key):
        proof.require(raw, tag=payload['tag'], commit=payload['commit'], digest=payload['releaseDocumentDigest'],
                      public_key_files=key, run=web_delivery._run)


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='liwan-staging-unit-')
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name).resolve()
        controller = root / 'opt/liwan/release-engine' / ('e' * 40) / 'deploy/release/web_staging.py'
        self.layout = staging._Layout(root, controller, os.geteuid())
        self.probes = FakeProbes(self.layout)
        self.now = 1800000000
        self.base = load_source()['baseCommit']
        self.write(controller, b'private synthetic controller')
        self.config = {'LIWAN_RELEASE_PROJECT': 'synthetic-staging',
                       'LIWAN_SHARED_ENV_FILE': str(root / 'etc/shared.env'),
                       'LIWAN_RELEASE_CANARY_TENANT': 'synthetic_canary',
                       'LIWAN_RELEASE_DISK_PATH': str(root / 'data')}
        self.write_env(self.layout.path('/etc/liwan-release/staging.env'), self.config)
        self.registry_path = root / 'registry/registry.json'
        self.demo = root / 'control/demo-registry/registry.json'
        self.write_env(root / 'etc/shared.env', {'LIWAN_TENANT_REGISTRY_DIR': str(self.registry_path.parent),
                                               'LIWAN_CONTROL_STATE_DIR': str(root / 'control')})
        self.tenant = {'host': 'stage.stg.liwanos.com', 'tenantId': 'synthetic_canary',
                       'database': 'synthetic_canary_db', 'filestore': 'synthetic_canary_db',
                       'enabled': True, 'registryRevision': 1, 'retired': False}
        self.registry = {'schemaVersion': 1, 'snapshotRevision': 1, 'targets': [self.tenant]}
        self.write_json(self.registry_path, self.registry)
        self.write(self.demo, demo_state.EMPTY_SNAPSHOT.encode('ascii'))
        self.demo.chmod(0o644)
        self.write_json(self.demo.parent.parent / 'restore-registry/registry.json', {'schemaVersion': 1, 'snapshotRevision': 0, 'targets': []})
        self.evidence = {'source': {**load_source(), 'mainCommit': 'c' * 40}, 'checkoutCommit': 'd' * 40,
                         'mainCi': {'runId': 12, 'attempt': 1, 'jobsSha256': '1' * 64},
                         'webCi': {'runId': 11, 'attempt': 1, 'jobsSha256': '2' * 64}}
        self.private = root / 'keys/private.pem'
        self.private.parent.mkdir(mode=0o700, parents=True)
        subprocess.run([web_delivery.OPENSSL, 'genpkey', '-algorithm', 'ED25519', '-out', str(self.private)],
                       check=True, capture_output=True)
        self.key = self.layout.path('/etc/liwan-release/release-proof-signing.pem.pub')
        self.key.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        subprocess.run([web_delivery.OPENSSL, 'pkey', '-in', str(self.private), '-pubout', '-out', str(self.key)],
                       check=True, capture_output=True)
        second = root / 'keys/second.pem'
        subprocess.run([web_delivery.OPENSSL, 'genpkey', '-algorithm', 'ED25519', '-out', str(second)], check=True, capture_output=True)
        second_pub = root / 'keys/second.pub'
        subprocess.run([web_delivery.OPENSSL, 'pkey', '-in', str(second), '-pubout', '-out', str(second_pub)], check=True, capture_output=True)
        self.write(self.layout.operator / 'public.pem', second_pub.read_bytes())
        payload = {'tag': 'release/19.0.1.0.30', 'commit': self.base, 'releaseDocumentDigest': 'a' * 64,
                   'environment': 'staging', 'at': '2027-01-01T00:00:00+00:00'}
        self.proof = proof.sign(payload, self.private, run=web_delivery._run)
        self.proof_path = self.layout.state / 'proof' / (self.base + '.json')
        self.public_proof = self.layout.path('/srv/liwan-staging/release-proof') / (self.base + '.json')
        self.write(self.proof_path, self.proof)
        self.write(self.public_proof, self.proof)
        self.permit = {'environment': 'staging', 'target': 'internal-canary', 'audience': '3' * 64,
                       'expectedEvidence': self.evidence, 'tenant': self.tenant,
                       'registrySha256': hashlib.sha256(self.registry_path.read_bytes()).hexdigest(),
                       'servedProofSha256': hashlib.sha256(self.proof).hexdigest(), 'expiresAt': self.now + 1000}
        self.write_json(self.layout.operator / 'permit.json', self.permit)
        self.write_json(self.layout.state / 'served.json', {'commit': self.base, 'ref': 'refs/tags/release/19.0.1.0.30',
                        'version': list(release_version('release/19.0.1.0.30')), 'odooCommit': 'b' * 40, 'at': '2027-01-01T00:00:00+00:00'})
        self.write_env(self.layout.state / 'release.env', {'LIWAN_IMAGE_TAG': self.base, 'ODOO_COMMIT': 'b' * 40})
        self.write_json(self.layout.path('/var/lib/liwan-release/worker-permit'),
                        {'commit': self.base, 'state': 'committed', 'at': '2027-01-01T00:00:00+00:00'})
        self.write_json(self.layout.state / 'web-staging.json', {'lastRunId': 0})
        catalog_raw = (staging.ROOT / 'deploy/production-images.json').read_bytes()
        manifest = staging.image_catalog.parse_manifest(json.loads(catalog_raw))
        images = []
        for reference in sorted({entry.reference for entry in manifest.entries if not entry.published}):
            images.extend(['ghcr.io/tariiq222/' + reference + '@sha256:' + 'f' * 64, reference + ':' + self.base])
        self.write_json(self.layout.state / 'releases' / (self.base + '.json'), {'images': images})
        current = self.layout.path('/opt/liwan/releases') / self.base
        for name in ('deploy/production-images.json', 'deploy/stack/compose.yml', 'deploy/control-plane/compose.production.yml'):
            self.write(current / name, (staging.ROOT / name).read_bytes())
        self.write_json(self.layout.docker_config / 'config.json', {'auths': {'ghcr.io': {'auth': base64.b64encode(b'synthetic:private-unit-credential').decode()}}})
        for path in (self.layout.path('/var/lib/liwan-release/lock'), self.layout.state / 'lock'):
            self.write(path, b'')
        (self.layout.state / 'maintenance').mkdir(mode=0o700)
        (root / 'data').mkdir(mode=0o700)
        current = self.layout.path('/opt/liwan/releases') / self.base
        current.mkdir(mode=0o700, parents=True, exist_ok=True)
        for path in (self.layout.path('/opt/liwan/current'), self.layout.state.parent / 'current'):
            path.symlink_to(current)

    def write(self, path, value):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_bytes(value)
        path.chmod(0o600)

    def write_json(self, path, value):
        self.write(path, json.dumps(value, sort_keys=True).encode())

    def write_env(self, path, value):
        self.write(path, ''.join(f'{key}={item}\n' for key, item in value.items()).encode())

    def guard(self):
        return staging._guard(self.layout, self.probes, lambda: self.now)

    def refuses(self):
        with self.assertRaises((ReleaseError, OSError, ValueError, demo_state.DemoRegistryError)):
            with self.guard():
                self.fail('untrusted state was admitted')

    def update_permit(self):
        self.write_json(self.layout.operator / 'permit.json', self.permit)

    def test_served_version_uses_actual_release_source_contract(self):
        path = self.layout.state / 'served.json'
        served = json.loads(path.read_bytes())
        served['version'] = list(release_version('release/19.0.1.0.30'))
        self.write_json(path, served)
        with self.guard() as guard:
            self.assertEqual(guard.readiness['baseCommit'], self.base)

    def test_preflight_is_read_only_and_receiver_is_not_imported_or_called(self):
        before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in self.layout.root.rglob('*')
                  if path.is_file() and not path.is_symlink()}
        with self.guard() as guard:
            self.assertEqual(guard.recheck()['baseCommit'], self.base)
            self.assertIsNone(guard.delivery)
        after = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in self.layout.root.rglob('*')
                 if path.is_file() and not path.is_symlink()}
        self.assertEqual(before, after)
        self.assertIn('capacity', self.probes.calls)

    def test_wrong_privilege_or_host_never_queries_docker(self):
        self.probes.wrong_host = True
        self.refuses()
        self.assertEqual(self.probes.calls, [])

    def test_missing_or_stale_permit_is_not_authority(self):
        for mutation in ('expired', 'foreign', 'extra', 'tenant', 'evidence'):
            with self.subTest(mutation=mutation):
                old = copy.deepcopy(self.permit)
                if mutation == 'expired': self.permit['expiresAt'] = self.now
                if mutation == 'foreign': self.permit['environment'] = 'production'
                if mutation == 'extra': self.permit['token'] = 'untrusted'
                if mutation == 'tenant': self.permit['tenant'] = {**self.tenant, 'enabled': False}
                if mutation == 'evidence': self.permit['expectedEvidence'] = {'lab': True}
                self.update_permit()
                self.refuses()
                self.permit = old
        (self.layout.operator / 'permit.json').unlink()
        self.refuses()

    def publish_registry(self):
        self.write_json(self.registry_path, self.registry)
        self.permit['registrySha256'] = hashlib.sha256(self.registry_path.read_bytes()).hexdigest()
        self.update_permit()

    def test_canonical_and_absent_retired_preserve_full_tenant_and_raw_registry_pin(self):
        for present in (True, False):
            with self.subTest(present=present):
                if present:
                    self.tenant['retired'] = False
                else:
                    self.tenant.pop('retired', None)
                self.publish_registry()
                raw = self.registry_path.read_bytes()
                with self.guard() as guard:
                    self.assertEqual(guard.tenant, self.tenant)
                    self.assertEqual('retired' in guard.tenant, present)
                    self.assertEqual(guard._snapshot['permit']['registrySha256'], hashlib.sha256(raw).hexdigest())
                self.assertEqual(self.registry_path.read_bytes(), raw)

    def test_retired_true_malformed_and_extra_fields_refuse_in_every_registry_row(self):
        for selected in (True, False):
            for mutation in ({'retired': True}, {'retired': None}, {'retired': 0}, {'retired': 1},
                             {'retired': 'false'}, {'retired': []}, {'retired': {}}, {'unexpected': False}):
                with self.subTest(selected=selected, mutation=mutation):
                    row = {**self.tenant, **mutation}
                    if not selected:
                        row.update(host='disabled.stg.liwanos.com', tenantId='disabled',
                                   database='disabled_db', filestore='disabled_db', enabled=False)
                    self.registry['targets'] = [row] if selected else [self.tenant, row]
                    self.publish_registry()
                    self.refuses()
        self.registry['targets'] = [self.tenant]

    def test_retired_field_is_not_projected_away_for_tenant_equality_or_digest(self):
        # Registry and permit must have the same row, including an explicit false.
        self.permit['tenant'] = {key: value for key, value in self.tenant.items() if key != 'retired'}
        self.update_permit()
        self.refuses()
        self.permit['tenant'] = self.tenant
        original_digest = self.permit['registrySha256']
        self.registry['targets'] = [{key: value for key, value in self.tenant.items() if key != 'retired'}]
        self.write_json(self.registry_path, self.registry)
        self.permit['tenant'] = self.registry['targets'][0]
        self.update_permit()
        self.assertEqual(self.permit['registrySha256'], original_digest)
        self.refuses()

    def test_registry_pin_or_publication_drift_refuses(self):
        self.write_json(self.registry_path, {**self.registry, 'snapshotRevision': 2})
        self.refuses()
        self.write_json(self.registry_path, self.registry)
        self.write(self.registry_path.with_name('registry.json.pending'), b'pending')
        self.refuses()

    def test_disabled_reserved_wildcard_and_duplicate_identity_refuse(self):
        for mutation in ('disabled', 'app', 'admin', 'restore', 'demo', 'wildcard', 'duplicate', 'non-staging'):
            with self.subTest(mutation=mutation):
                row = copy.deepcopy(self.tenant)
                if mutation == 'disabled': row['enabled'] = False
                elif mutation == 'wildcard': row['host'] = '*.stg.liwanos.com'
                elif mutation == 'non-staging': row['host'] = 'stage.example.invalid'
                elif mutation != 'duplicate': row['host'] = mutation + '.stg.liwanos.com'
                self.registry['targets'] = [row] * (2 if mutation == 'duplicate' else 1)
                self.write_json(self.registry_path, self.registry)
                self.permit['tenant'] = row
                self.permit['registrySha256'] = hashlib.sha256(self.registry_path.read_bytes()).hexdigest()
                self.update_permit()
                self.refuses()

    def test_every_uncertain_release_and_existing_maintenance_gate_refuses(self):
        for name in ('run.json', 'halted.json', 'failed.json', 'web-activation.json', 'maintenance/active'):
            with self.subTest(name=name):
                path = self.layout.state / name
                self.write_json(path, {'phase': 'uncertain'})
                self.refuses()
                self.assertTrue(path.exists())
                path.unlink()

    def test_missing_or_invalid_replay_state_refuses(self):
        path = self.layout.state / 'web-staging.json'
        for value in ({'lastRunId': True}, {'lastRunId': -1}, {}, {'lastRunId': 1, 'other': 0}):
            self.write_json(path, value)
            self.refuses()
        path.unlink()
        self.refuses()

    def test_stale_or_forged_signed_baseline_refuses(self):
        for mutation in ('hash', 'signature', 'environment', 'commit', 'digest'):
            with self.subTest(mutation=mutation):
                document = json.loads(self.proof)
                if mutation == 'signature': document['signature'] = 'A' * 88
                elif mutation == 'environment': document['payload']['environment'] = 'production'
                elif mutation == 'commit': document['payload']['commit'] = 'f' * 40
                elif mutation == 'digest': document['payload']['releaseDocumentDigest'] = 'not-a-digest'
                raw = json.dumps(document).encode()
                self.write(self.proof_path, raw)
                self.write(self.public_proof, raw)
                self.permit['servedProofSha256'] = ('0' * 64 if mutation == 'hash' else hashlib.sha256(raw).hexdigest())
                self.update_permit()
                self.refuses()

    def test_mismatched_proof_copies_refuse(self):
        self.write(self.public_proof, b'{}')
        self.refuses()

    def test_current_symlink_must_point_exactly_to_baseline(self):
        path = self.layout.path('/opt/liwan/current')
        path.unlink()
        path.symlink_to(self.layout.root / 'data')
        self.refuses()

    def test_untrusted_modes_links_and_missing_locks_refuse_without_creation(self):
        path = self.layout.state / 'web-staging.json'
        path.chmod(0o666)
        self.refuses()
        path.chmod(0o600)
        path.unlink()
        path.symlink_to(self.layout.operator / 'permit.json')
        self.refuses()
        for lock in (self.layout.state / 'lock', self.layout.path('/var/lib/liwan-release/lock')):
            lock.unlink()
            self.refuses()
            self.assertFalse(lock.exists())
            self.write(lock, b'')

    def test_shared_environment_is_never_readable_by_other_users(self):
        path = Path(self.config['LIWAN_SHARED_ENV_FILE'])
        path.chmod(0o644)
        self.refuses()
        path.chmod(0o640)
        with self.guard():
            pass

    def test_parent_link_and_hard_link_are_not_trusted_data(self):
        path = self.layout.state / 'web-staging.json'
        os.link(path, self.layout.state / 'second-link')
        self.refuses()
        (self.layout.state / 'second-link').unlink()
        directory = self.registry_path.parent
        moved = directory.with_name('moved')
        directory.rename(moved)
        directory.symlink_to(moved)
        self.refuses()

    def test_overlap_with_either_release_lock_refuses(self):
        for path in (self.layout.state / 'lock', self.layout.path('/var/lib/liwan-release/lock')):
            with self.subTest(path=path), path.open('rb') as handle:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.refuses()

    def test_late_activity_or_permit_change_refuses_recheck(self):
        with self.guard() as guard:
            self.probes.busy = True
            with self.assertRaises(ReleaseError): guard.recheck()
            self.probes.busy = False
            self.permit['audience'] = '4' * 64
            self.update_permit()
            with self.assertRaises(ReleaseError): guard.recheck()

    def test_slow_post_sample_probes_cannot_return_stale_resources_as_ready(self):
        with patch.object(staging.time, 'monotonic', side_effect=[0, 16]):
            self.refuses()

    def test_capacity_cpu_memory_disk_and_short_windows_refuse(self):
        for field, value in (('windowSeconds', 119), ('cpuPercent', 81), ('availableBytes', 100), ('diskBytes', 1)):
            with self.subTest(field=field):
                old = self.probes.resources[field]
                self.probes.resources[field] = value
                self.refuses()
                self.probes.resources[field] = old

    def test_any_demo_or_pending_demo_publication_refuses(self):
        self.write(self.demo.with_name('registry.json.pending'), b'pending')
        self.refuses()
        self.demo.with_name('registry.json.pending').unlink()
        target = {'host': 'demo-123456789abc.example.invalid', 'tenantId': 'demo_123456789abc',
                  'database': 'liwan_demo_123456789abc', 'filestore': 'liwan_demo_123456789abc',
                  'enabled': True, 'registryRevision': 1}
        self.write_json(self.demo, {'schemaVersion': 1, 'snapshotRevision': 1, 'targets': [target]})
        self.refuses()

    def test_noncanonical_controller_path_refuses(self):
        object.__setattr__(self.layout, 'controller', self.layout.root / 'arbitrary.py')
        self.refuses()

    def test_replay_state_change_blocks_even_existing_guard(self):
        with self.guard() as guard:
            self.write_json(self.layout.state / 'web-staging.json', {'lastRunId': 31})
            with self.assertRaises(ReleaseError): guard.recheck()

    def test_activation_identity_is_a_detached_host_pin_and_expires_with_guard(self):
        with self.guard() as guard:
            row = guard.tenant
            self.assertEqual(row, self.tenant)
            row['host'] = 'untrusted.invalid'
            self.assertEqual(guard.tenant, self.tenant)
            self.assertEqual(guard.last_run_id, 0)
        with self.assertRaises(ReleaseError):
            _ = guard.tenant
        with self.assertRaises(ReleaseError):
            _ = guard.last_run_id

    def test_recheck_after_exit_never_yields_authority(self):
        with self.guard() as guard:
            pass
        with self.assertRaises(ReleaseError): guard.recheck()

    def test_replaced_lock_file_invalidates_held_guard(self):
        with self.guard() as guard:
            path = self.layout.state / 'lock'
            path.unlink()
            self.write(path, b'')
            with self.assertRaises(ReleaseError):
                guard.recheck()

    def test_worker_path_trust_is_scoped_and_never_accepts_other_writes(self):
        state = self.demo.parent.parent
        state.chmod(0o3770)
        with self.guard():
            pass
        self.registry_path.parent.chmod(0o775)
        self.refuses()
        self.registry_path.parent.chmod(0o700)
        self.demo.parent.chmod(0o777)
        self.refuses()

    def test_served_version_string_and_bool_components_refuse(self):
        path = self.layout.state / 'served.json'
        served = json.loads(path.read_bytes())
        for version in ('19.0.1.0.30', [True, 0, 30], [1, 0, 31]):
            served['version'] = version
            self.write_json(path, served)
            self.refuses()

    def test_docker_helpers_contexts_extra_auth_or_insecure_config_refuse(self):
        path = self.layout.docker_config / 'config.json'
        for config in ({'auths': {'ghcr.io': {'auth': 'invalid'}}},
                       {'auths': {}, 'credsStore': 'external-helper'},
                       {'auths': {}, 'currentContext': 'remote'}):
            self.write_json(path, config)
            self.refuses()

    def test_real_root_reset_registry_output_is_accepted_but_foreign_root_snapshot_refuses(self):
        demo_state.reset_registry(self.demo.parent)
        with self.guard():
            pass
        self.assertEqual(self.demo.stat().st_mode & 0o777, 0o644)
        self.write_json(self.demo, {'schemaVersion': 1, 'snapshotRevision': 3, 'targets': []})
        self.demo.chmod(0o644)
        self.refuses()

    def test_registry_change_during_inventory_cannot_rebind_registered_database(self):
        original = self.probes.inventory
        def inventory(project, images, bound):
            result = original(project, images, bound)
            self.registry['snapshotRevision'] += 1
            self.write_json(self.registry_path, self.registry)
            return result
        self.probes.inventory = inventory
        self.refuses()

    def test_approved_worker_published_empty_snapshot_is_supported_without_root_blessing(self):
        self.write_json(self.demo, {'schemaVersion': 1, 'snapshotRevision': 8, 'targets': []})
        delegated_inodes = {path.stat().st_ino for path in (self.registry_path.parent, self.registry_path, self.demo, self.demo.parent.parent / 'restore-registry/registry.json')}
        real_fstat = os.fstat
        approved_uid = os.geteuid() + 1234
        def fstat(descriptor):
            info = real_fstat(descriptor)
            if info.st_ino not in delegated_inodes:
                return info
            class PublishedStat:
                st_uid = approved_uid
                def __getattr__(self, key): return getattr(info, key)
            return PublishedStat()
        with patch.object(self.probes, 'writer_ids', return_value=(approved_uid, os.getegid(), os.geteuid())), \
             patch.object(staging.os, 'fstat', side_effect=fstat):
            with self.guard():
                pass
        # The same shape owned by root is not the exact reset_registry snapshot.
        self.refuses()

    def test_runtime_gate_blocks_entry_and_late_recheck_without_removal(self):
        gate = self.demo.parent.parent / 'runtime-gate'
        with self.guard() as guard:
            self.write(gate, b'closed')
            with self.assertRaises(ReleaseError): guard.recheck()
        self.assertEqual(gate.read_bytes(), b'closed')
        self.refuses()

    def test_same_public_key_rewrapped_cannot_cross_operational_domain(self):
        self.write(self.layout.operator / 'public.pem', self.key.read_bytes() + b'\n')
        self.refuses()

    def disabled_restore_layout(self):
        control = self.demo.parent.parent / 'restore-registry'
        (control / 'registry.json').unlink()
        control.chmod(0o775)
        mounted = self.layout.path('/opt/liwan/releases') / self.base / 'deploy/data/restore-registry'
        mounted.mkdir(parents=True, mode=0o755)
        mounted.chmod(0o755)
        shared_path = Path(self.config['LIWAN_SHARED_ENV_FILE'])
        shared = staging._env(shared_path.read_bytes())
        shared['LIWAN_RESTORE_ALLOW'] = ''
        self.write_env(shared_path, shared)
        # Model the real effect-owned registry directories without requiring chown.
        effect = os.geteuid() + 1234
        effect_inodes = {control.stat().st_ino, self.demo.parent.stat().st_ino}
        original = os.fstat
        def fstat(descriptor):
            info = original(descriptor)
            if info.st_ino not in effect_inodes:
                return info
            class EffectStat:
                st_uid = effect
                def __getattr__(self, name): return getattr(info, name)
            return EffectStat()
        owner_patch = patch.object(staging.os, 'fstat', side_effect=fstat)
        ids_patch = patch.object(self.probes, 'writer_ids', return_value=(os.geteuid(), os.getegid(), effect))
        owner_patch.start()
        self.addCleanup(owner_patch.stop)
        ids_patch.start()
        self.addCleanup(ids_patch.stop)
        return control, mounted

    def test_disabled_never_published_restore_is_read_only_and_rechecked(self):
        control, mounted = self.disabled_restore_layout()
        with self.guard() as guard:
            guard.recheck()
        checks = [call for call in self.probes.calls if isinstance(call, tuple)]
        self.assertEqual(len(checks), 4)
        self.assertTrue(all(call == ('disabled-restore', self.config['LIWAN_RELEASE_PROJECT'], str(mounted)) for call in checks))
        self.assertEqual(list(control.iterdir()), [])
        self.assertEqual(list(mounted.iterdir()), [])

    def test_missing_restore_registry_requires_explicit_empty_allow_and_unset_registry_dir(self):
        self.disabled_restore_layout()
        shared_path = Path(self.config['LIWAN_SHARED_ENV_FILE'])
        baseline = staging._env(shared_path.read_bytes())
        for mutation in ('missing-allow', 'nonempty-allow', 'empty-registry-dir', 'explicit-registry-dir'):
            shared = dict(baseline)
            if mutation == 'missing-allow': shared.pop('LIWAN_RESTORE_ALLOW')
            if mutation == 'nonempty-allow': shared['LIWAN_RESTORE_ALLOW'] = '127.0.0.1'
            if mutation == 'empty-registry-dir': shared['LIWAN_RESTORE_REGISTRY_DIR'] = ''
            if mutation == 'explicit-registry-dir': shared['LIWAN_RESTORE_REGISTRY_DIR'] = '/unexpected'
            self.write_env(shared_path, shared)
            with self.subTest(mutation=mutation): self.refuses()

    def test_disabled_restore_requires_both_trusted_empty_directories(self):
        control, mounted = self.disabled_restore_layout()
        for directory in (control, mounted):
            for name in ('registry.json.pending', 'unexpected', 'registry.json'):
                self.write(directory / name, b'{}')
                with self.subTest(directory=directory.name, name=name): self.refuses()
                (directory / name).unlink()
        for directory in (control, mounted):
            mode = directory.stat().st_mode & 0o777
            directory.chmod(0o777)
            with self.subTest(directory=directory.name): self.refuses()
            directory.chmod(mode)

    def test_disabled_restore_missing_linked_and_noncanonical_directories_refuse(self):
        control, mounted = self.disabled_restore_layout()
        for directory in (control, mounted):
            original_mode = directory.stat().st_mode & 0o777
            directory.chmod(0o700)
            with self.subTest(directory=str(directory), change='mode'): self.refuses()
            directory.chmod(original_mode)
            moved = directory.with_name('moved-restore')
            directory.rename(moved)
            with self.subTest(directory=str(directory), change='missing'): self.refuses()
            directory.symlink_to(moved)
            with self.subTest(directory=str(directory), change='symlink'): self.refuses()
            directory.unlink()
            moved.rename(directory)

    def test_disabled_restore_entry_added_during_descriptor_scan_refuses(self):
        _, mounted = self.disabled_restore_layout()
        original = os.listdir
        inode = mounted.stat().st_ino
        def listdir(descriptor):
            entries = original(descriptor)
            if type(descriptor) is int and os.fstat(descriptor).st_ino == inode:
                self.write(mounted / 'registry.json.pending', b'pending')
            return entries
        with patch.object(staging.os, 'listdir', side_effect=listdir):
            self.refuses()
        self.assertTrue((mounted / 'registry.json.pending').exists())

    def test_disabled_restore_directory_replaced_between_descriptors_refuses(self):
        _, mounted = self.disabled_restore_layout()
        original = staging._Layout.open
        scans = 0
        def open_path(layout, path, **kwargs):
            nonlocal scans
            if path == mounted:
                scans += 1
                if scans == 2:
                    mounted.rename(mounted.with_name('old-restore'))
                    mounted.mkdir(mode=0o755)
            return original(layout, path, **kwargs)
        with patch.object(staging._Layout, 'open', autospec=True, side_effect=open_path):
            self.refuses()
        self.assertEqual(scans, 2)

    def test_disabled_restore_publication_during_inventory_refuses_without_deleting_it(self):
        _, mounted = self.disabled_restore_layout()
        original = self.probes.inventory
        def inventory(*args):
            result = original(*args)
            self.write(mounted / 'registry.json.pending', b'pending')
            return result
        self.probes.inventory = inventory
        self.refuses()
        self.assertTrue((mounted / 'registry.json.pending').exists())

    def test_disabled_restore_directory_and_live_state_change_block_recheck(self):
        control, mounted = self.disabled_restore_layout()
        with self.guard() as guard:
            original = self.probes.verify_disabled_restore
            self.probes.verify_disabled_restore = lambda *args: {'syntheticDisabledRestore': False}
            with self.assertRaises(ReleaseError): guard.recheck()
            self.probes.verify_disabled_restore = original
            moved = mounted.with_name('old-restore-registry')
            mounted.rename(moved)
            mounted.mkdir(mode=0o755)
            with self.assertRaises(ReleaseError): guard.recheck()
        self.assertEqual(list(control.iterdir()), [])

    def test_nonempty_restore_registry_blocks_readiness(self):
        path = self.demo.parent.parent / 'restore-registry/registry.json'
        self.write_json(path, {'schemaVersion': 1, 'snapshotRevision': 1, 'targets': [{'active': True}]})
        self.refuses()

    def test_verify_uses_only_independent_host_pins_and_rechecks_after_receive(self):
        calls = []
        delivery = {'runId': 100, 'audience': self.permit['audience'], 'evidence': self.evidence,
                    'expiresAt': self.now + 500}
        receiver = types.ModuleType('deploy.release.web_receiver')
        def receive(**kwargs):
            calls.append(kwargs)
            return delivery
        receiver.receive_delivery = receive
        with patch.dict('sys.modules', {'deploy.release.web_receiver': receiver}), self.guard() as guard:
            self.assertEqual(guard.verify(), delivery)
            self.assertEqual(calls[0]['expected_evidence'], self.evidence)
            self.assertEqual(calls[0]['last_run_id'], 0)
            self.assertEqual(calls[0]['public_key'], self.layout.operator / 'public.pem')
            self.assertEqual(calls[0]['docker_config'], self.layout.docker_config)
            self.assertEqual(self.probes.calls.count('capacity'), 2)
            def late_activity(**kwargs):
                self.probes.busy = True
                return delivery
            receiver.receive_delivery = late_activity
            with self.assertRaises(ReleaseError): guard.verify()

    def test_matching_old_receipt_is_blocked_by_newer_host_state(self):
        self.write_json(self.layout.state / 'web-staging.json', {'lastRunId': 101})
        receiver = types.ModuleType('deploy.release.web_receiver')
        receiver.receive_delivery = lambda **kwargs: {'runId': 100, 'audience': self.permit['audience'],
                'evidence': self.evidence, 'expiresAt': self.now + 500}
        with patch.dict('sys.modules', {'deploy.release.web_receiver': receiver}), self.guard() as guard:
            with self.assertRaises(ReleaseError): guard.verify()


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.probes = staging._HostProbes(staging._Layout())
        self.base = load_source()['baseCommit']
        catalog_raw = (staging.ROOT / 'deploy/production-images.json').read_bytes()
        manifest = staging.image_catalog.parse_manifest(json.loads(catalog_raw))
        images = {entry.reference + ':' + self.base: 'ghcr.io/tariiq222/' + entry.reference + '@sha256:' + 'e' * 64
                  for entry in manifest.entries if not entry.published}
        texts = {name: (staging.ROOT / name).read_text() for name in
                 ('deploy/stack/compose.yml', 'deploy/control-plane/compose.production.yml')}
        self.pins = staging._service_images(catalog_raw, texts, self.base, images)
        self.services = {}
        for index, (service, project) in enumerate(
                [(service, 'synthetic') for service in sorted(staging.MAIN_REQUIRED)]
                + [(service, 'liwan-control') for service in sorted(staging.CONTROL_REQUIRED)], 1):
            identifier = format(index, '064x')
            self.services[identifier] = {'id': identifier, 'service': service, 'project': project,
                'state': 'running', 'health': None if service in staging.NO_HEALTH else 'healthy',
                'exitCode': 0, 'oneoff': 'False', 'memory': 1024 ** 3,
                'image': 'sha256:' + hashlib.sha256(self.pins[service]['digest'].encode()).hexdigest(),
                'configuredImage': self.pins[service]['reference']}
        self.counts = '0|0|0|0|0|0|0\n'
        self.databases = '0\n'
        self.calls = []
        self.probes.run = self.run_command

    def run_command(self, argv, *, stdin=None):
        self.calls.append((argv, stdin))
        if argv[:2] == ['/usr/bin/systemctl', 'is-active']:
            return 'active\n'
        if argv[1] == 'ps':
            wanted = argv[-1].split('=', 2)[-1]
            return '\n'.join(key for key, value in self.services.items() if value['project'] == wanted) + '\n'
        if argv[1] == 'inspect':
            return json.dumps(self.services[argv[-1]])
        if argv[1:3] == ['image', 'inspect']:
            return json.dumps('sha256:' + hashlib.sha256(argv[-1].encode()).hexdigest() if '.Id' in argv[-2] else 1024 ** 3)
        if argv[1] == 'exec':
            self.assertNotIn('sh', argv)
            self.assertIn('BEGIN READ ONLY;', stdin)
            self.assertIn('statement_timeout', stdin)
            self.assertIn('ROLLBACK;', stdin)
            return self.counts if 'demo_sessions' in stdin else self.databases
        self.fail('unexpected command')

    def disabled_restore_probe(self):
        source = '/opt/liwan/releases/' + self.base + '/deploy/data/restore-registry'
        self.restore_allow = 'empty\n'
        self.restore_counts = '0|0\n'
        self.restore_mounts = {service: {'id': row['id'], 'type': 'bind', 'source': source,
                                      'destination': '/etc/liwan-restore', 'rw': False}
                               for row in self.services.values() if (service := row['service']) in ('guard', 'web')}
        def run(argv, *, stdin=None):
            self.calls.append((argv, stdin))
            if argv[1] == 'ps':
                project = argv[-3].split('=', 2)[-1]
                service = argv[-1].split('=', 2)[-1]
                return '\n'.join(identifier for identifier, row in self.services.items()
                                 if row['project'] == project and row['service'] == service) + '\n'
            if argv[1] == 'inspect':
                self.assertNotIn('json .Config.Env', argv[3])
                self.assertNotIn('json .Mounts', argv[3])
                if '.Config.Env' in argv[3]:
                    return self.restore_allow
                return json.dumps(self.restore_mounts[self.services[argv[-1]]['service']])
            if argv[1] == 'exec':
                self.assertEqual(stdin, staging.RESTORE_INVENTORY_SQL)
                self.assertIn('BEGIN READ ONLY;', stdin)
                self.assertIn('lock_timeout', stdin)
                self.assertNotIn('sh', argv)
                return self.restore_counts
            self.fail('unexpected disabled restore command')
        self.probes.run = run
        return source

    def test_disabled_restore_probe_selects_only_allow_marker_mounts_and_bounded_zero_counts(self):
        source = self.disabled_restore_probe()
        result = self.probes.verify_disabled_restore('synthetic', Path(source))
        self.assertEqual(result['mounts'], self.restore_mounts)
        self.assertEqual(set(result['containers']), {'proxy', 'guard', 'web', 'control-db'})
        for argv, _ in self.calls:
            self.assertNotIn(argv[1], ('pull', 'create', 'start', 'stop', 'run', 'rm', 'login'))

    def test_disabled_restore_probe_refuses_missing_nonempty_duplicate_and_malformed_allow(self):
        source = self.disabled_restore_probe()
        for value in ('', '\n', 'nonempty\n', 'emptyempty\n', ' empt y\n', 'empty\nunknown\n'):
            self.restore_allow = value
            with self.subTest(value=value), self.assertRaises(ReleaseError):
                self.probes.verify_disabled_restore('synthetic', Path(source))

    def test_disabled_restore_probe_refuses_active_historical_or_unknown_restore_counts(self):
        source = self.disabled_restore_probe()
        for value in ('1|0\n', '0|1\n', '1|1\n', '0\n', 'unknown', '0|0|0\n', '-1|0\n'):
            self.restore_counts = value
            with self.subTest(value=value), self.assertRaises(ReleaseError):
                self.probes.verify_disabled_restore('synthetic', Path(source))

    def test_disabled_restore_probe_requires_one_fixed_container_per_service(self):
        source = self.disabled_restore_probe()
        for service in ('proxy', 'guard', 'web', 'control-db'):
            row = next(row for row in self.services.values() if row['service'] == service)
            duplicate = {**row, 'id': 'e' * 64}
            self.services[duplicate['id']] = duplicate
            with self.subTest(service=service, change='duplicate'), self.assertRaises(ReleaseError):
                self.probes.verify_disabled_restore('synthetic', Path(source))
            del self.services[duplicate['id']]
            del self.services[row['id']]
            with self.subTest(service=service, change='missing'), self.assertRaises(ReleaseError):
                self.probes.verify_disabled_restore('synthetic', Path(source))
            self.services[row['id']] = row

    def test_disabled_restore_probe_refuses_wrong_writable_nonbind_and_malformed_mounts(self):
        source = self.disabled_restore_probe()
        for service in ('guard', 'web'):
            for key, value in (('source', '/other'), ('destination', '/other'), ('rw', True), ('rw', 0),
                               ('type', 'volume'), ('id', '0' * 64), ('extra', False)):
                original = dict(self.restore_mounts[service])
                self.restore_mounts[service][key] = value
                with self.subTest(service=service, key=key, value=value), self.assertRaises(ReleaseError):
                    self.probes.verify_disabled_restore('synthetic', Path(source))
                self.restore_mounts[service] = original

    def test_inventory_queries_only_fixed_read_only_commands_and_never_runs_a_container(self):
        result = self.probes.inventory('synthetic', self.pins, [])
        self.assertEqual(result['memoryBytes'], 1024 ** 3)
        self.assertEqual(len(result['services']), len(staging.MAIN_REQUIRED | staging.CONTROL_REQUIRED))
        for argv, _ in self.calls:
            self.assertNotIn(argv[1], ('pull', 'create', 'start', 'stop', 'run', 'rm', 'login'))
        queries = '\n'.join(query for _, query in self.calls if query)
        self.assertIn("reference_state='pending' AND purged_at IS NULL", queries)
        self.assertIn('OR registry_published', queries)
        self.assertIn('FROM demo_codes WHERE expires_at>now()', queries)
        self.assertIn('status_expires_at>now()', queries)
        self.assertIn("state IN ('queued','running','needs_intervention')", queries)

    def test_inventory_uses_shared_optional_health_projection(self):
        self.probes.inventory('synthetic', self.pins, [])
        templates = [argv[3] for argv, _ in self.calls if argv[1] == 'inspect']
        self.assertTrue(templates)
        for template in templates:
            self.assertIn(staging.HEALTH_FIELD, template)
            self.assertNotIn('.State.Health', template)

    def test_malformed_projected_health_is_never_absent_health(self):
        egress = self.add_main_service('tenant-storage-egress')
        for health in (False, True, 0, 1, '', [], {}, ['healthy'], {'Status': 'healthy'}):
            egress['health'] = health
            with self.subTest(health=health), self.assertRaises(ReleaseError):
                self.probes.inventory('synthetic', self.pins, [])

    def test_every_active_aggregate_and_unknown_response_blocks(self):
        for index in range(7):
            counts = ['0'] * 7
            counts[index] = '1'
            self.counts = '|'.join(counts)
            with self.subTest(index=index), self.assertRaises(ReleaseError):
                self.probes.inventory('synthetic', self.pins, [])
        self.counts = 'unknown'
        with self.assertRaises(ReleaseError): self.probes.inventory('synthetic', self.pins, [])
        self.counts = '0|0|0|0|0|0|0'
        self.databases = '1'
        with self.assertRaises(ReleaseError): self.probes.inventory('synthetic', self.pins, [])

    def add_main_service(self, service):
        identifier = format(len(self.services) + 1, '064x')
        item = {'id': identifier, 'service': service, 'project': 'synthetic',
                'state': 'running', 'health': None if service in staging.NO_HEALTH else 'healthy',
                'exitCode': 0, 'oneoff': 'False', 'memory': 1024 ** 3,
                'image': 'sha256:' + hashlib.sha256(self.pins[service]['digest'].encode()).hexdigest(),
                'configuredImage': self.pins[service]['reference']}
        self.services[identifier] = item
        return item

    def test_quiescent_storage_egress_without_transient_provisioner_is_accepted(self):
        egress = self.add_main_service('tenant-storage-egress')
        for health in (None, 'healthy'):
            egress['health'] = health
            with self.subTest(health=health):
                services = self.probes.inventory('synthetic', self.pins, [])['services']
                self.assertIn('tenant-storage-egress', services)
                self.assertNotIn('tenant-storage', services)

    def test_any_storage_provisioner_blocks_even_a_running_non_oneoff_with_egress(self):
        self.add_main_service('tenant-storage-egress')
        provisioner = self.add_main_service('tenant-storage')
        for state, oneoff in (('running', 'False'), ('running', 'True'), ('exited', 'True'),
                              ('exited', 'False'), ('created', 'False')):
            provisioner.update(state=state, oneoff=oneoff)
            with self.subTest(state=state, oneoff=oneoff), self.assertRaises(ReleaseError):
                self.probes.inventory('synthetic', self.pins, [])

    def test_storage_egress_keeps_state_identity_and_exact_image_checks(self):
        egress = self.add_main_service('tenant-storage-egress')
        for field, value in (('state', 'exited'), ('state', 'restarting'), ('health', 'unhealthy'),
                             ('health', 'starting'), ('oneoff', 'True'), ('service', 'orphan-storage'),
                             ('configuredImage', 'liwan-ai-egress:old'),
                             ('image', 'sha256:' + 'a' * 64)):
            old = egress[field]
            egress[field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ReleaseError):
                self.probes.inventory('synthetic', self.pins, [])
            egress[field] = old
        original = self.probes.run
        def wrong_project(argv, *, stdin=None):
            if argv[1] == 'inspect' and argv[-1] == egress['id']:
                return json.dumps(dict(egress, project='foreign'))
            return original(argv, stdin=stdin)
        self.probes.run = wrong_project
        with self.assertRaises(ReleaseError): self.probes.inventory('synthetic', self.pins, [])

    def test_storage_egress_does_not_admit_missing_ai_siblings(self):
        self.add_main_service('tenant-storage-egress')
        for service in ('ai', 'ai-egress'):
            item = self.add_main_service(service)
            with self.subTest(service=service), self.assertRaises(ReleaseError):
                self.probes.inventory('synthetic', self.pins, [])
            del self.services[item['id']]

    def test_unhealthy_container_unknown_image_missing_limit_or_unexpected_service_blocks(self):
        web = next(item for item in self.services.values() if item['service'] == 'web')
        for field, value in (('state', 'restarting'), ('health', 'starting'), ('oneoff', 'True'),
                             ('configuredImage', 'liwan-web:unreviewed'), ('memory', 0)):
            old = web[field]
            web[field] = value
            with self.subTest(field=field), self.assertRaises(ReleaseError):
                self.probes.inventory('synthetic', self.pins, [])
            web[field] = old

    def test_terminal_helpers_and_known_no_health_services_are_accepted_only_in_explicit_states(self):
        helper = {'id': 'f' * 64, 'service': 'control-migrate', 'project': 'liwan-control',
                  'state': 'exited', 'health': None, 'exitCode': 0, 'oneoff': 'True',
                  'image': 'sha256:' + hashlib.sha256(self.pins['control-migrate']['digest'].encode()).hexdigest(),
                  'configuredImage': self.pins['control-migrate']['reference']}
        self.services[helper['id']] = helper
        self.assertIn('web', self.probes.inventory('synthetic', self.pins, [])['services'])
        for field, value in (('state', 'running'), ('state', 'created'), ('exitCode', 1), ('health', 'unhealthy')):
            old = helper[field]
            helper[field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ReleaseError):
                self.probes.inventory('synthetic', self.pins, [])
            helper[field] = old
        web = next(item for item in self.services.values() if item['service'] == 'web')
        web['health'] = None
        with self.assertRaises(ReleaseError): self.probes.inventory('synthetic', self.pins, [])

    def test_arbitrary_image_reference_digest_and_cross_service_pin_refuse(self):
        web = next(item for item in self.services.values() if item['service'] == 'web')
        for image in ('foreign/web:latest', 'sha256:' + 'a' * 64, 'ghcr.io/tariiq222/liwan-web:other',
                      'liwan-guard:' + self.base):
            web['configuredImage'] = image
            with self.subTest(image=image), self.assertRaises(ReleaseError):
                self.probes.inventory('synthetic', self.pins, [])

    def test_registered_v30_onboarding_scratch_database_is_not_a_transient_restore(self):
        # v30 onboardingIdentity: liwan_scratch_<request UUID without hyphens>.
        regular = 'liwan_scratch_' + '12345678123412341234123456789abc'
        original = self.probes.run
        def catalogue(argv, *, stdin=None):
            if stdin and 'FROM pg_database' in stdin:
                # Model pg_database with one ordinary onboarding database; the old unconditional
                # scratch count returns one, while the bound-only exclusion returns zero.
                return '0\n' if "'" + regular + "'" in stdin else '1\n'
            return original(argv, stdin=stdin)
        self.probes.run = catalogue
        self.assertIn('web', self.probes.inventory('synthetic', self.pins, [regular])['services'])
        with self.assertRaises(ReleaseError): self.probes.inventory('synthetic', self.pins, [])
        with self.assertRaises(ReleaseError): staging._database_inventory_sql(["bad' OR true --"])
        sql = staging._database_inventory_sql([regular])
        self.assertIn("OR (datname ~ '^liwan_scratch_[a-f0-9]{32}$' AND NOT", sql)
        self.assertIn("datname ~ '^liwan_demo_[a-f0-9]{12}$'", sql)

    def test_aliases_external_pins_and_per_service_image_ids_cannot_be_swapped(self):
        self.assertEqual(self.pins['web-egress'], self.pins['odoo-egress'])
        self.assertEqual(self.pins['tiktok-relay'], self.pins['guard'])
        self.assertEqual(self.pins['tenant-storage'], self.pins['odoo'])
        web = next(item for item in self.services.values() if item['service'] == 'web')
        for reference in (self.pins['guard']['reference'], self.pins['db']['reference']):
            web['configuredImage'] = reference
            with self.assertRaises(ReleaseError): self.probes.inventory('synthetic', self.pins, [])
        web['configuredImage'] = self.pins['web']['reference']
        guard = next(item for item in self.services.values() if item['service'] == 'guard')
        web['image'], guard['image'] = guard['image'], web['image']
        with self.assertRaises(ReleaseError): self.probes.inventory('synthetic', self.pins, [])
        web['image'], guard['image'] = guard['image'], web['image']
        for item in self.services.values():
            old = item['image']
            item['image'] = 'sha256:' + 'b' * 64
            with self.subTest(service=item['service']), self.assertRaises(ReleaseError):
                self.probes.inventory('synthetic', self.pins, [])
            item['image'] = old
        external = next(item for item in self.services.values() if item['service'] == 'control-db')
        external['configuredImage'] = 'postgres:16'
        with self.assertRaises(ReleaseError): self.probes.inventory('synthetic', self.pins, [])

    def test_worker_identity_requires_service_and_explicit_operator_ids(self):
        self.probes.run = lambda argv: 'liwan-worker\n'
        worker = types.SimpleNamespace(pw_uid=1201, pw_gid=1202)
        effect = types.SimpleNamespace(pw_uid=1203, pw_gid=1202)
        with patch.object(staging.pwd, 'getpwnam', side_effect=lambda user: worker if user == 'liwan-worker' else effect):
            self.assertEqual(self.probes.writer_ids({'LIWAN_CONTROL_UID': '1201', 'LIWAN_CONTROL_GID': '1202'}),
                             (1201, 1202, 1203))
            with self.assertRaises(ReleaseError):
                self.probes.writer_ids({'LIWAN_CONTROL_UID': '1204', 'LIWAN_CONTROL_GID': '1202'})

    def test_large_registered_database_query_reaches_child_privately(self):
        original = subprocess.Popen
        calls = []
        def child(argv, **kwargs):
            info = os.fstat(kwargs['stdin'].fileno())
            self.assertTrue(stat.S_ISREG(info.st_mode))
            self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
            self.assertEqual(info.st_nlink, 0)
            calls.append((argv, kwargs['stdin']))
            return original([sys.executable, '-c',
                'import sys;data=sys.stdin.buffer.read();print(len(data))'], **kwargs)
        names = ['liwan_scratch_' + format(index, '032x') for index in range(100)]
        worst = ['a' + format(index, '04x') + 'b' * 58 for index in range(1024)]
        for bound in (names, worst):
            sql = staging._database_inventory_sql(bound)
            with self.subTest(tenants=len(bound)), patch.object(staging.subprocess, 'Popen', side_effect=child):
                result = staging._command(['/usr/bin/docker', 'exec'], stdin=sql)
                self.assertEqual(result, str(len(sql.encode('ascii'))) + '\n')
        self.assertEqual(calls[0][0], ['/usr/bin/docker', 'exec'])
        self.assertTrue(all(stream.closed for _, stream in calls))
        self.assertEqual(len(staging._database_inventory_sql(worst).encode('ascii')), staging.MAX_DATABASE_SQL_BYTES)

    def test_above_query_bound_or_unrelated_large_input_refuses_before_file_or_child(self):
        worst = ['a' + format(index, '04x') + 'b' * 58 for index in range(1024)]
        oversized = staging._database_inventory_sql(worst) + 'x'
        for text in (oversized, 'x' * 4097):
            with self.subTest(length=len(text)), \
                 patch.object(staging.tempfile, 'TemporaryFile') as temporary, \
                 patch.object(staging.subprocess, 'Popen') as popen:
                with self.assertRaises(ReleaseError): staging._command(['/usr/bin/docker', 'exec'], stdin=text)
                temporary.assert_not_called()
                popen.assert_not_called()
        with self.assertRaises(ReleaseError):
            staging._database_inventory_sql(worst + ['z'])

    def test_child_not_reading_large_stdin_cannot_block_deadline_and_private_file_closes(self):
        original = subprocess.Popen
        calls = []
        def child(argv, **kwargs):
            process = original([sys.executable, '-c', 'import time;time.sleep(60)'], **kwargs)
            calls.append((process, kwargs['stdin']))
            return process
        sql = staging._database_inventory_sql(['liwan_scratch_' + format(index, '032x') for index in range(100)])
        with patch.object(staging.subprocess, 'Popen', side_effect=child), \
             patch.object(staging.time, 'monotonic', side_effect=[0, 0, 16]):
            with self.assertRaises(ReleaseError): staging._command(['/usr/bin/docker', 'exec'], stdin=sql)
        self.assertIsNotNone(calls[0][0].poll())
        self.assertTrue(calls[0][1].closed)

    def test_null_nonstring_pinned_image_ids_refuse_without_attribute_error(self):
        original = self.probes.run
        for malformed in (None, False, 7, [], {}, ['sha256:' + 'a' * 64]):
            def response(argv, *, stdin=None):
                if argv[1:3] == ['image', 'inspect'] and '.Id' in argv[-2]:
                    return json.dumps(malformed)
                return original(argv, stdin=stdin)
            self.probes.run = response
            with self.subTest(kind=type(malformed).__name__), self.assertRaises(ReleaseError):
                self.probes.inventory('synthetic', self.pins, [])

    def test_command_output_is_bounded_and_environment_has_no_inherited_tokens(self):
        original = subprocess.Popen
        captured = []
        def child(argv, **kwargs):
            captured.append((argv, kwargs['env']))
            return original([sys.executable, '-c', 'import sys;sys.stdout.write("x"*1048577)'], **kwargs)
        with patch.object(staging.subprocess, 'Popen', side_effect=child), \
             patch.dict(os.environ, {'GITHUB_TOKEN': 'private-test-value', 'DOCKER_HOST': 'untrusted-remote'}):
            with self.assertRaises(ReleaseError):
                staging._command(['/usr/bin/docker', 'ps'])
        self.assertEqual(captured[0][0], ['/usr/bin/docker', 'ps'])
        self.assertNotIn('GITHUB_TOKEN', captured[0][1])
        self.assertNotIn('DOCKER_HOST', captured[0][1])

    def test_cpu_measurement_is_real_interval_and_uses_no_sample_file(self):
        clock = [0]
        def sleep(seconds): clock[0] += seconds
        def read(path):
            if str(path) == '/proc/stat':
                return 'cpu 10 0 10 ' + ('80' if clock[0] == 0 else '180') + ' 0 0 0 0\n'
            self.assertEqual(str(path), '/proc/meminfo')
            return 'MemTotal: 8388608 kB\nMemAvailable: 4194304 kB\n'
        with patch.object(staging.time, 'monotonic', side_effect=lambda: clock[0]), \
             patch.object(staging.time, 'sleep', side_effect=sleep), \
             patch.object(staging.Path, 'read_text', read), \
             patch.object(staging.shutil, 'disk_usage', return_value=types.SimpleNamespace(free=40 * 1024 ** 3)):
            sample = self.probes.capacity(Path('/synthetic'))
        self.assertEqual(sample['windowSeconds'], 120)
        self.assertEqual(sample['cpuPercent'], 0)
        self.assertEqual(sample['availableBytes'], 4 * 1024 ** 3)


class EntryTests(unittest.TestCase):
    def test_preflight_has_no_job_payload_or_http_token_interface(self):
        out = io.StringIO()
        with contextlib.redirect_stderr(out), patch.object(staging, 'staging_guard') as guard:
            self.assertEqual(staging.main(['preflight', '--token', 'private-input']), 2)
            guard.assert_not_called()
        self.assertEqual(out.getvalue(), 'web_staging: refused\n')

    def test_host_probe_checks_fixed_host_root_and_x86(self):
        probes = staging._HostProbes(staging._Layout())
        for euid, hostname, machine in ((501, 'liwanos-staging-x86', 'x86_64'),
                                        (0, 'production', 'x86_64'), (0, 'liwanos-staging-x86', 'aarch64')):
            with patch.object(staging.os, 'geteuid', return_value=euid), \
                 patch.object(staging.socket, 'gethostname', return_value=hostname), \
                 patch.object(staging.platform, 'machine', return_value=machine), \
                 patch.object(staging.platform, 'system', return_value='Linux'):
                with self.assertRaises(ReleaseError): probes.identity()


if __name__ == '__main__':
    unittest.main()
