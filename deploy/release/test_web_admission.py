"""Real disposable-key qualification tests; fixtures never authorize a host."""
from __future__ import annotations

import ast
import base64
import copy
import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

from deploy.release import proof
from deploy.release.common import write_json

STAGES = ('static', 'ai-service', 'control-plane', 'vendor-admin', 'odoo',
          'odoo-app-standalone', 'odoo-bridge', 'upgrade', 'restore-drill', 'image',
          'e2e-mock', 'e2e-odoo', 'rtl-stories', 'contract-fixtures', 'ci-result')


def qualification_fixture(root: Path, *, now_ms: int | None = None) -> dict:
    """Provision a caller-owned private temporary lab with real throwaway keys.

    Returns independent mutable payload/observed copies and fixed role paths.
    The caller owns root cleanup. No product credential or service is consulted.
    """
    root = root.resolve()
    root.chmod(0o700)
    (root / '.web-qualification-lab').write_text('isolated-qualification-only\n')
    private, public = root / 'qualification-private.pem', root / 'qualification-public.pem'
    subprocess.run(['openssl', 'genpkey', '-algorithm', 'ED25519', '-out', str(private)],
                   check=True, capture_output=True, timeout=5)
    subprocess.run(['openssl', 'pkey', '-in', str(private), '-pubout', '-out', str(public)],
                   check=True, capture_output=True, timeout=5)
    private.chmod(0o600)
    public.chmod(0o600)
    now_ms = now_ms if now_ms is not None else time.time_ns() // 1_000_000
    paths = ['apps/web/i18n/locales/ar/common.json']
    source = {'baseCommit': 'a' * 40, 'baseTree': 'b' * 40, 'changeCommit': 'c' * 40,
              'parentCommit': 'd' * 40, 'mainCommit': 'e' * 40, 'candidateTree': 'f' * 40,
              'lockSha256': '1' * 64, 'paths': paths, 'archiveSha256': '2' * 64}
    def manifest(release, commit, web):
        return {'releaseId': release, 'assetsId': release, 'liwanCommit': commit,
                'odooCommit': '0' * 40, 'images': {
                    'odoo': 'ghcr.io/tariiq222/liwan-odoo@sha256:' + 'a' * 64,
                    'guard': 'ghcr.io/tariiq222/liwan-guard@sha256:' + 'b' * 64,
                    'ai': 'ghcr.io/tariiq222/liwan-ai-service@sha256:' + 'c' * 64,
                    'web': 'ghcr.io/tariiq222/liwan-web@sha256:' + web * 64},
                'moduleVersions': {'liwan_core': '19.0.1.0.0'}, 'aiStateVersion': 'ai1',
                'installModules': [], 'upgradeModules': [], 'mode': 'online',
                'affectedServices': ['web'], 'compatibilityEvidence': {
                    'reviewer': 'lab_reviewer', 'reference': 'review_42', 'reviewedPaths': paths[:],
                    'apiCompatible': True, 'sessionCompatible': True, 'concurrentWritesCompatible': True,
                    'jobsCompatible': True, 'aiCompatible': True},
                'rollbackPolicy': {'oldWritesCompatible': True}}
    platforms = {'linux/amd64': 'sha256:' + 'e' * 64, 'linux/arm64': 'sha256:' + 'f' * 64}
    checks = {'candidateTree': source['candidateTree'], 'archiveSha256': source['archiveSha256'],
              'runId': 42, 'attempt': 1, 'platforms': platforms,
              'stages': {stage: 'success' for stage in STAGES}}
    payload = {'kind': 'liwan.web-qualification.lab.v1', 'environment': 'lab',
               'host': 'release-check.liwan.test', 'id': '1' * 32, 'sequence': 1,
               'issuedAtMs': now_ms - 1000, 'expiresAtMs': now_ms + 60_000, 'source': source,
               'tenant': {'tenantId': 'tenant_a', 'host': 'release-check.liwan.test',
                          'database': 'liwan_scratch_a', 'filestore': 'liwan_scratch_a',
                          'enabled': True, 'registryRevision': 1},
               'baseline': manifest('r1', source['baseCommit'], 'd'),
               'candidate': manifest('r2', source['changeCommit'], 'e'),
               'review': {'reviewer': 'lab_reviewer', 'reference': 'review_42',
                          'changeCommit': source['changeCommit'], 'candidateTree': source['candidateTree'],
                          'approvalId': '2' * 32},
               'build': {**{field: checks[field] for field in checks if field != 'stages'},
                         'lockSha256': source['lockSha256'],
                         'checksSha256': hashlib.sha256(proof.canonical(checks)).hexdigest()},
               'controlSchema': 109,
               'controlImage': 'ghcr.io/tariiq222/liwan-control-plane@sha256:' + '3' * 64,
               'baseAssetsSha256': '4' * 64, 'candidateAssetsSha256': '5' * 64,
               'basePin': {'poolId': 'blue', 'releaseId': 'r1', 'routeRevision': 1, 'fence': 1},
               'candidatePool': 'green', 'poolsSha256': '6' * 64}
    observed = {field: copy.deepcopy(payload[field]) for field in (
        'id', 'sequence', 'source', 'tenant', 'baseline', 'candidate', 'build', 'controlSchema',
        'controlImage', 'baseAssetsSha256', 'candidateAssetsSha256', 'basePin', 'candidatePool', 'poolsSha256')}
    observed.update(approvalId=payload['review']['approvalId'], checks=copy.deepcopy(checks))
    for name, value in [('qualification-payload.json', payload), ('qualification-observed.json', observed)]:
        path = root / name
        path.write_bytes(proof.canonical(value))
        path.chmod(0o600)
    return {'payload': payload, 'observed': observed, 'private_key': private,
            'public_key': public, 'now_ms': now_ms}


class WebAdmission(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix='liwan-web-qualification-')
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name).resolve()
        self.fixture = qualification_fixture(self.root)

    def api(self):
        try:
            return (importlib.import_module('deploy.release.web_admission'),
                    importlib.import_module('deploy.ci.lib.web_qualification'))
        except ModuleNotFoundError:
            self.fail('isolated signed qualification gate is missing')

    def issue(self, fixture=None):
        fixture = fixture or self.fixture
        return self.api()[1].issue_qualification(fixture['payload'], private_key=fixture['private_key'],
            observed=fixture['observed'], now_ms=fixture['now_ms'])

    def verify(self, raw, fixture=None):
        fixture = fixture or self.fixture
        return self.api()[0].verify_qualification(raw, public_key=fixture['public_key'],
            observed=fixture['observed'], now_ms=fixture['now_ms'])

    def test_real_key_round_trip_and_separate_public_only_host(self):
        admission, _ = self.api()
        raw = self.issue()
        self.assertEqual(self.verify(raw), self.fixture['payload'])
        self.assertEqual(raw, proof.canonical(json.loads(raw)))
        with tempfile.TemporaryDirectory(prefix='liwan-qualification-host-') as directory:
            host = Path(directory).resolve()
            host.chmod(0o700)
            (host / '.web-qualification-lab').write_text('isolated-qualification-only\n')
            key = host / 'qualification-public.pem'
            key.write_bytes(self.fixture['public_key'].read_bytes())
            key.chmod(0o600)
            self.assertEqual(admission.verify_qualification(raw, public_key=key,
                observed=self.fixture['observed'], now_ms=self.fixture['now_ms'])['id'], '1' * 32)

    def test_all_identity_fields_bound_to_independent_observation(self):
        self.api()
        raw = self.issue()
        for field in self.fixture['observed']:
            with self.subTest(field=field):
                fixture = copy.deepcopy(self.fixture)
                value = fixture['observed'][field]
                fixture['observed'][field] = value + 1 if type(value) is int else 'changed'
                with self.assertRaisesRegex(ValueError, '^web_qualification_[a-z_]+$'):
                    self.verify(raw, fixture)

    def test_invalid_cross_bindings_cannot_be_signed_even_when_observation_agrees(self):
        self.api()
        mutations = [
            ('kind', 'liwan.release.v1'), ('host', 'staging.liwan.test'), ('environment', 'production'),
            ('sequence', True), ('controlSchema', 110), ('controlImage', 'lab/control@sha256:' + '1' * 64),
            ('id', 'A' * 32), ('candidatePool', 'blue'), ('baseAssetsSha256', '5' * 64),
            ('expiresAtMs', self.fixture['now_ms'] + 900_001),
        ]
        nested = [
            ('source', 'candidateTree', 'b' * 40), ('review', 'candidateTree', 'b' * 40),
            ('review', 'reviewer', 'unreviewed-ci'), ('review', 'reference', 'unknown'),
            ('tenant', 'database', 'liwan_demo'), ('tenant', 'host', 'demo.liwan.test'),
            ('tenant', 'enabled', False), ('tenant', 'filestore', 'liwan_scratch_other'),
            ('build', 'archiveSha256', 'a' * 64), ('build', 'lockSha256', 'a' * 64),
            ('build', 'checksSha256', 'a' * 64), ('build', 'runId', True),
            ('build', 'attempt', 1.0), ('basePin', 'releaseId', 'r2'),
        ]
        for field, value in mutations:
            with self.subTest(field=field):
                fixture = copy.deepcopy(self.fixture)
                fixture['payload'][field] = value
                if field in fixture['observed']:
                    fixture['observed'][field] = copy.deepcopy(value)
                with self.assertRaises(ValueError):
                    self.issue(fixture)
        for section, field, value in nested:
            with self.subTest(section=section, field=field):
                fixture = copy.deepcopy(self.fixture)
                fixture['payload'][section][field] = value
                if section in fixture['observed']:
                    fixture['observed'][section] = copy.deepcopy(fixture['payload'][section])
                with self.assertRaises(ValueError):
                    self.issue(fixture)

    def test_manifest_changes_refused_despite_matching_observation(self):
        self.api()
        changes = [('images', 'odoo', 'ghcr.io/tariiq222/liwan-odoo@sha256:' + '0' * 64),
                   ('images', 'web', 'ghcr.io/tariiq222/liwan-web@sha256:' + 'd' * 64),
                   ('images', 'guard', 'ghcr.io/tariiq222/liwan-vendor-admin@sha256:' + 'b' * 64),
                   ('compatibilityEvidence', 'aiCompatible', False),
                   ('compatibilityEvidence', 'reviewedPaths', []),
                   ('compatibilityEvidence', 'reference', 'other_review'),
                   ('rollbackPolicy', 'oldWritesCompatible', False),
                   ('moduleVersions', 'liwan_core', '19.0.2.0.0')]
        for section, field, value in changes:
            with self.subTest(section=section, field=field):
                fixture = copy.deepcopy(self.fixture)
                fixture['payload']['candidate'][section][field] = value
                fixture['observed']['candidate'] = copy.deepcopy(fixture['payload']['candidate'])
                with self.assertRaises(ValueError):
                    self.issue(fixture)
        for field, value in [('assetsId', 'r1'), ('releaseId', 'r1'), ('liwanCommit', 'a' * 40),
                             ('odooCommit', '1' * 40), ('aiStateVersion', 'ai2'),
                             ('installModules', ['liwan_core']), ('upgradeModules', ['liwan_core']),
                             ('affectedServices', ['web', 'odoo']), ('mode', 'service_maintenance')]:
            with self.subTest(field=field):
                fixture = copy.deepcopy(self.fixture)
                fixture['payload']['candidate'][field] = value
                fixture['observed']['candidate'] = copy.deepcopy(fixture['payload']['candidate'])
                with self.assertRaises(ValueError):
                    self.issue(fixture)

    def test_full_checks_and_platforms_are_required_for_exact_tree(self):
        self.api()
        for field, value in [('candidateTree', '0' * 40), ('archiveSha256', '0' * 64),
                             ('runId', 43), ('attempt', 2), ('platforms', {'linux/amd64': 'sha256:' + 'e' * 64})]:
            with self.subTest(field=field):
                fixture = copy.deepcopy(self.fixture)
                fixture['observed']['checks'][field] = value
                fixture['payload']['build']['checksSha256'] = hashlib.sha256(proof.canonical(fixture['observed']['checks'])).hexdigest()
                fixture['observed']['build'] = copy.deepcopy(fixture['payload']['build'])
                with self.assertRaises(ValueError):
                    self.issue(fixture)
        for stage in STAGES:
            fixture = copy.deepcopy(self.fixture)
            fixture['observed']['checks']['stages'][stage] = 'skipped'
            fixture['payload']['build']['checksSha256'] = hashlib.sha256(proof.canonical(fixture['observed']['checks'])).hexdigest()
            fixture['observed']['build'] = copy.deepcopy(fixture['payload']['build'])
            with self.subTest(stage=stage), self.assertRaises(ValueError):
                self.issue(fixture)

    def test_expiry_start_and_safe_integer_boundaries(self):
        self.api()
        raw = self.issue()
        for now in [self.fixture['payload']['issuedAtMs'] - 1, self.fixture['payload']['expiresAtMs'],
                    True, 0, 1.5, 2 ** 53]:
            fixture = copy.deepcopy(self.fixture)
            fixture['now_ms'] = now
            with self.subTest(now=now), self.assertRaises(ValueError):
                self.verify(raw, fixture)

    def test_wrong_key_signature_and_canonical_envelope_rejected(self):
        self.api()
        raw = self.issue()
        with tempfile.TemporaryDirectory(prefix='liwan-other-key-') as directory:
            other = qualification_fixture(Path(directory))
            with self.assertRaises(ValueError):
                self.verify(raw, other)
        document = json.loads(raw)
        invalid = [raw + b'\n', b' ' + raw, b'{', b'\xff', raw.replace(b'"contract":1', b'"contract":true'),
                   raw.replace(b'"contract":1', b'"contract":1,"contract":1'), b'x' * 131073]
        altered = copy.deepcopy(document)
        altered['payload']['id'] = '3' * 32
        invalid += [proof.canonical(altered)]
        for signature in [base64.b64encode(b'x' * 63).decode(), '!', document['signature'][:-1] + 'A']:
            altered = copy.deepcopy(document)
            altered['signature'] = signature
            invalid.append(proof.canonical(altered))
        for data in invalid:
            with self.subTest(size=len(data)), self.assertRaises(ValueError):
                self.verify(data)

    def test_unknown_fields_rejected_at_every_signed_object(self):
        self.api()
        for path in [(), ('source',), ('tenant',), ('review',), ('build',), ('basePin',),
                     ('baseline',), ('candidate',), ('candidate', 'compatibilityEvidence'),
                     ('candidate', 'rollbackPolicy'), ('candidate', 'images'), ('build', 'platforms')]:
            fixture = copy.deepcopy(self.fixture)
            target = fixture['payload']
            for part in path:
                target = target[part]
            target['unknown'] = True
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.issue(fixture)

    def test_key_scope_roles_modes_algorithm_and_symlinks(self):
        self.api()
        raw = self.issue()
        private = self.fixture['private_key']
        public = self.fixture['public_key']
        for mode in [0o644, 0o660]:
            private.chmod(mode)
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                self.issue()
        private.chmod(0o600)
        moved = self.root / 'arbitrary.pem'
        moved.write_bytes(private.read_bytes())
        moved.chmod(0o600)
        fixture = {**self.fixture, 'private_key': moved}
        with self.assertRaises(ValueError):
            self.issue(fixture)
        public.unlink()
        public.symlink_to(moved)
        with self.assertRaises(ValueError):
            self.verify(raw)
        public.unlink()
        subprocess.run(['openssl', 'genpkey', '-algorithm', 'EC', '-pkeyopt', 'ec_paramgen_curve:P-256',
                        '-out', str(private)], check=True, capture_output=True)
        subprocess.run(['openssl', 'pkey', '-in', str(private), '-pubout', '-out', str(public)],
                       check=True, capture_output=True)
        public.chmod(0o600)
        with self.assertRaises(ValueError):
            self.issue()
        (self.root / '.web-qualification-lab').unlink()
        with self.assertRaises(ValueError):
            self.verify(raw)

    def test_safe_issuer_cli_uses_only_fixed_fixture_roles(self):
        self.api()
        result = subprocess.run(['python3', '-B', '-m', 'deploy.ci.lib.web_qualification',
                                 '--root', str(self.root)], capture_output=True, timeout=8)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.verify(result.stdout)['id'], '1' * 32)
        for arguments in [['--private-key', str(self.fixture['private_key'])], ['--root', '/etc'],
                          ['--root', str(self.root), '--now-ms', str(self.fixture['now_ms'])],
                          ['--root', str(self.root), '--root', str(self.root)]]:
            result = subprocess.run(['python3', '-B', '-m', 'deploy.ci.lib.web_qualification', *arguments],
                                    capture_output=True, timeout=8)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, b'')
            self.assertLess(len(result.stderr), 100)
            self.assertNotIn(str(self.root).encode(), result.stderr)
        path = self.root / 'qualification-observed.json'
        path.write_bytes(b'x' * 131073)
        result = subprocess.run(['python3', '-B', '-m', 'deploy.ci.lib.web_qualification',
                                 '--root', str(self.root)], capture_output=True, timeout=8)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn(b'PRIVATE KEY', result.stderr + result.stdout)

    def test_tenant_host_must_be_the_single_qualification_host(self):
        self.api()
        fixture = copy.deepcopy(self.fixture)
        fixture['payload']['tenant']['host'] = 'other.example.test'
        fixture['observed']['tenant'] = copy.deepcopy(fixture['payload']['tenant'])
        with self.assertRaises(ValueError):
            self.issue(fixture)

    def test_protected_role_readers_refuse_ambiguous_or_untrusted_files(self):
        admission, _ = self.api()
        for filename in ['qualification-readiness.json', 'qualification-probes.json', 'qualification-state.json']:
            path = self.root / filename
            path.write_bytes(b'{"counter":1}')
            path.chmod(0o600)
            self.assertEqual(admission.read_lab_json(self.root, filename), {'counter': 1})
            path.write_bytes(b'{"counter":1,"counter":2}')
            with self.assertRaises(ValueError):
                admission.read_lab_json(self.root, filename)
        envelope = self.root / 'qualification-envelope.json'
        raw = self.issue()
        envelope.write_bytes(raw)
        envelope.chmod(0o600)
        self.assertEqual(admission.read_lab_bytes(self.root, envelope.name), raw)
        for filename in ['../qualification-public.pem', 'qualification-private.pem', 'arbitrary.json', '/etc/passwd']:
            with self.subTest(filename=filename), self.assertRaises(ValueError):
                admission.read_lab_bytes(self.root, filename)
        envelope.chmod(0o644)
        with self.assertRaises(ValueError):
            admission.read_lab_bytes(self.root, envelope.name)
        envelope.unlink()
        envelope.symlink_to(self.fixture['private_key'])
        with self.assertRaises(ValueError):
            admission.read_lab_bytes(self.root, envelope.name)
        envelope.unlink()
        os.mkfifo(envelope, 0o600)
        with self.assertRaises(ValueError):
            admission.read_lab_bytes(self.root, envelope.name)
        alias = self.root / 'alias'
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            admission.qualification_root(alias)
        self.root.chmod(0o750)
        with self.assertRaises(ValueError):
            admission.qualification_root(self.root)

    def test_nonjson_values_unknown_observations_and_nested_float_are_refused(self):
        admission, _ = self.api()
        for value in [None, [], {'x': float('nan')}, {'x': 1.0}, {'x': 2 ** 53}, {'x': None}]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                admission.parse_lab_json(json.dumps(value).encode())
        for raw in [b'{"x":1}\n', b'{"x":1e0}', b'{"x":NaN}', b'{"x":Infinity}',
                    b'{"x":' + b'[' * 1000 + b'1' + b']' * 1000 + b'}']:
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):
                admission.parse_lab_json(raw)
        for path in [(), ('checks',), ('checks', 'stages')]:
            fixture = copy.deepcopy(self.fixture)
            target = fixture['observed']
            for part in path:
                target = target[part]
            target['unknown'] = True
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.issue(fixture)

    def test_signed_qualification_is_not_an_operational_proof(self):
        self.api()
        with self.assertRaises(proof.ProofError):
            proof.require(self.issue(), tag='release/19.0.1.0.0', commit='c' * 40,
                          digest='0' * 64, public_key_files=[self.fixture['public_key']],
                          run=lambda *args, **kwargs: self.fail('operational verifier reached'))

    def test_public_role_must_match_disposable_private_key(self):
        self.api()
        with tempfile.TemporaryDirectory(prefix='liwan-mismatched-key-') as directory:
            other = qualification_fixture(Path(directory))
            self.fixture['public_key'].write_bytes(other['public_key'].read_bytes())
            with self.assertRaises(ValueError):
                self.issue()

    def test_safe_metadata_rejects_unicode_module_versions(self):
        self.api()
        fixture = copy.deepcopy(self.fixture)
        for field in ['baseline', 'candidate']:
            fixture['payload'][field]['moduleVersions']['liwan_core'] = '19.0.١.0.0'
            fixture['observed'][field] = copy.deepcopy(fixture['payload'][field])
        with self.assertRaises(ValueError):
            self.issue(fixture)

    def test_numeric_ai_state_version_matches_existing_manifest_contract(self):
        self.api()
        fixture = copy.deepcopy(self.fixture)
        for field in ['baseline', 'candidate']:
            fixture['payload'][field]['aiStateVersion'] = '1'
            fixture['observed'][field] = copy.deepcopy(fixture['payload'][field])
        self.assertEqual(self.verify(self.issue(fixture), fixture)['candidate']['aiStateVersion'], '1')
        fixture['payload']['candidate']['aiStateVersion'] = '2'
        fixture['observed']['candidate'] = copy.deepcopy(fixture['payload']['candidate'])
        with self.assertRaises(ValueError):
            self.issue(fixture)

    def test_pinned_platform_digest_and_complete_checks_cannot_be_reclassified(self):
        self.api()
        for alteration in ['same_platform', 'missing_stage', 'extra_stage', 'different_web']:
            fixture = copy.deepcopy(self.fixture)
            payload, observed = fixture['payload'], fixture['observed']
            if alteration == 'same_platform':
                payload['build']['platforms']['linux/arm64'] = payload['build']['platforms']['linux/amd64']
                observed['checks']['platforms'] = copy.deepcopy(payload['build']['platforms'])
            elif alteration == 'missing_stage':
                del observed['checks']['stages']['contract-fixtures']
            elif alteration == 'extra_stage':
                observed['checks']['stages']['synthetic-green'] = 'success'
            else:
                payload['candidate']['images']['web'] = 'ghcr.io/tariiq222/liwan-web@sha256:' + '7' * 64
                observed['candidate'] = copy.deepcopy(payload['candidate'])
            payload['build']['checksSha256'] = hashlib.sha256(proof.canonical(observed['checks'])).hexdigest()
            observed['build'] = copy.deepcopy(payload['build'])
            with self.subTest(alteration=alteration), self.assertRaises(ValueError):
                self.issue(fixture)

    def test_issuer_ignores_inherited_openssl_configuration(self):
        self.api()
        config = self.root / 'hostile.cnf'
        config.write_text('openssl_conf = invalid_provider\n[invalid_provider]\nproviders = missing\n')
        environment = {**os.environ, 'OPENSSL_CONF': str(config), 'OPENSSL_MODULES': str(self.root / 'missing')}
        result = subprocess.run(['python3', '-B', '-m', 'deploy.ci.lib.web_qualification',
                                 '--root', str(self.root)], env=environment, capture_output=True, timeout=8)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.verify(result.stdout)['candidate']['releaseId'], 'r2')
        # The real CLI clock, rather than a request value, rejects an expired fixture.
        payload = copy.deepcopy(self.fixture['payload'])
        payload['expiresAtMs'] = self.fixture['now_ms'] - 1
        (self.root / 'qualification-payload.json').write_bytes(proof.canonical(payload))
        result = subprocess.run(['python3', '-B', '-m', 'deploy.ci.lib.web_qualification',
                                 '--root', str(self.root)], env=environment, capture_output=True, timeout=8)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b'')
        self.assertEqual(result.stderr, b'web_qualification_refused\n')

    def test_independent_local_roles_accept_existing_atomic_json_writer(self):
        admission, _ = self.api()
        value = {'completed': {'sequence': 1, 'id': '1' * 32}}
        write_json(self.root / 'qualification-state.json', value)
        self.assertEqual(admission.read_lab_json(self.root, 'qualification-state.json'), value)
        write_json(self.root / 'qualification-payload.json', self.fixture['payload'])
        write_json(self.root / 'qualification-observed.json', self.fixture['observed'])
        result = subprocess.run(['python3', '-B', '-m', 'deploy.ci.lib.web_qualification',
                                 '--root', str(self.root)], capture_output=True, timeout=8)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.verify(result.stdout)['id'], '1' * 32)

    def test_stage_evidence_tracks_authoritative_full_stage_list(self):
        admission, _ = self.api()
        tree = ast.parse((Path(__file__).resolve().parents[2] / 'tools/ci_scope.py').read_text())
        stages = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == 'STAGES' for target in node.targets))
        self.assertEqual(set(admission.CHECK_STAGES), set(stages) | {'contract-fixtures', 'ci-result'})
        inventory = json.loads((Path(__file__).resolve().parents[2] / 'deploy/production-images.json').read_bytes())
        repositories = {image['service']: image['reference'] for image in inventory['images']}
        self.assertEqual(admission.REPOSITORIES, {key: repositories[key] for key in ['odoo', 'web', 'guard', 'ai']})
        self.assertEqual(repositories['control-api'], 'liwan-control-plane')


if __name__ == '__main__':
    unittest.main()
