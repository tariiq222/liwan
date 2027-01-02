"""Offline activation authority/runtime checks; no daemon, registry or network."""
import contextlib
import copy
import hashlib
import importlib
import importlib.util
import io
import json
import os
import unittest
from unittest.mock import patch

from deploy.release.common import ReleaseError
from deploy.release import test_web_switch


class ActivationTests(unittest.TestCase):
    def setUp(self):
        fixture = test_web_switch.SwitchTests('runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        for name in ('subject', 'layout', 'runtime', 'selector', 'now', 'tenant', 'delivery', 'guard', 'phases'):
            setattr(self, name, getattr(fixture, name))
        self.probe, self.switch = fixture.probe, fixture.switch
        self.assertIsNotNone(importlib.util.find_spec('deploy.release.web_activate'), 'activation CLI missing')
        self.activate = importlib.import_module('deploy.release.web_activate')
        self.guard._verified_delivery = copy.deepcopy(self.delivery)
        self.guard._snapshot['project'] = 'main-stack'
        self.guard._snapshot['serviceImages'] = {
            name: {'reference': 'baseline-tag-' + name, 'digest': 'ghcr.io/tariiq222/liwan-' + ('caddy' if name == 'proxy' else name) + '@sha256:' + str(index) * 64}
            for index, name in enumerate(('proxy', 'guard', 'web'), 4)}
        self.image_id = 'sha256:' + 'd' * 64
        self.local_image_id = self.image_id
        self.image_descriptor = None
        self.ids = dict(zip(('proxy', 'guard', 'web'), ('1' * 64, '2' * 64, '3' * 64)))
        self.rows = {}
        for name, identifier in self.ids.items():
            self.rows[identifier] = {'id': identifier, 'service': {'proxy': 'internal-web-proxy', 'guard': 'internal-web-guard', 'web': 'internal-web-ui'}[name], 'project': 'liwan-staging-web',
                'oneoff': 'False', 'state': 'running', 'health': 'healthy', 'memory': 128 * 1024 ** 2,
                'image': self.image_id if name == 'web' else 'sha256:' + ('4' if name == 'proxy' else '5') * 64,
                'configHash': '7' * 64, 'configuredImage': self.delivery['images']['linux/amd64'] if name == 'web' else self.guard._snapshot['serviceImages'][name]['digest'],
                'ports': {'80/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '18181'}]} if name == 'proxy' else {},
                'networkMode': 'liwan-staging-web_default', 'networks': {'liwan-staging-web_default': {}}}
        names = {'proxy': 'internal-web-proxy', 'guard': 'internal-web-guard', 'web': 'internal-web-ui'}
        self.plan = {'schemaVersion': 1, 'aiEnabled': False, 'name': 'liwan-staging-web', 'services': {}, 'networks': {
            'ingress': {'internal': True, 'ipam': {'config': [{'subnet': '172.29.80.0/24', 'gateway': '172.29.80.1'}]}},
            'ui': {'internal': True}, 'guard_odoo': {'external': True, 'name': 'main_guard_odoo'}}}
        for role, attached in [('proxy', {'ingress': {}}), ('guard', {'ingress': {'aliases': ['guard']}, 'ui': {'aliases': ['guard']}, 'guard_odoo': {}}),
                               ('web', {'ui': {'aliases': ['web']}})]:
            self.plan['services'][names[role]] = {'networks': attached, 'environment': {},
                'image': self.rows[self.ids[role]]['configuredImage']}
            actual = {}
            for key, model in attached.items():
                network = 'main_guard_odoo' if key == 'guard_odoo' else 'liwan-staging-web_' + key
                actual[network] = {'Aliases': [names[role], *model.get('aliases', [])]}
            self.rows[self.ids[role]]['networks'] = actual
            self.rows[self.ids[role]]['networkMode'] = next(iter(actual))
        self.plan['services'][names['proxy']]['environment'] = {'DOMAIN': 'http://' + self.tenant['host'], 'LIWAN_TRUSTED_PROXIES': '172.29.80.1/32'}
        self.plan['services'][names['web']]['environment'] = {'NUXT_ODOO_URL': 'http://internal-web-guard:8080'}
        self.plan['services'][names['guard']]['environment'] = {'LIWAN_GUARD_WEB_URL': 'http://internal-web-ui:3000'}
        self.ids['recovery'] = '8' * 64
        self.rows[self.ids['recovery']] = copy.deepcopy(self.rows[self.ids['proxy']])
        self.rows[self.ids['recovery']].update(id=self.ids['recovery'], service='internal-web-recovery',
            ports={'80/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '18182'}]}, networkMode='main_edge',
            networks={'main_edge': {'Aliases': ['internal-web-recovery']}})
        self.plan['networks']['edge'] = {'external': True, 'name': 'main_edge'}
        self.plan['services']['internal-web-recovery'] = copy.deepcopy(self.plan['services'][names['proxy']])
        self.plan['services']['internal-web-recovery']['networks'] = {'edge': {}}
        self.plan['services']['internal-web-recovery']['environment']['LIWAN_TRUSTED_PROXIES'] = '172.28.90.1/32'
        self.recovery_baseline = {'networks': {'edge': {'name': 'main_edge', 'ipam': {'config': [{'subnet': '172.28.90.0/24', 'gateway': '172.28.90.1'}]}}},
            'services': {'proxy': {'environment': {'LIWAN_TRUSTED_PROXIES': '172.28.90.1/32'}}, 'guard': {'image': 'baseline-tag-guard'}}}
        loader = patch.object(self.activate, '_recovery_baseline', return_value=self.recovery_baseline, create=True)
        loader.start()
        self.addCleanup(loader.stop)
        self.bodies = {'/_nuxt/a.abcdefgh.js': b'original', '/_nuxt/b.ijklmnop.js': b'candidate'}
        self.report = {'schemaVersion': 1, 'originalImageId': 'sha256:' + '6' * 64,
            'candidateImage': self.delivery['images']['linux/amd64'],
            'original': {next(iter(self.bodies)): hashlib.sha256(b'original').hexdigest()},
            'candidate': {'/_nuxt/b.ijklmnop.js': hashlib.sha256(b'candidate').hexdigest()},
            'available': {path: hashlib.sha256(body).hexdigest() for path, body in self.bodies.items()}}
        self.route_raw = b'{"operator":"independently approved route bytes"}'
        self.attestation = {'schemaVersion': 1, 'runId': 31, 'host': self.tenant['host'],
            'image': self.delivery['images']['linux/amd64'], 'imageId': self.image_id,
            'containers': self.ids, 'routeProofSha256': hashlib.sha256(self.route_raw).hexdigest(),
            'assetsProofSha256': hashlib.sha256(json.dumps(self.report).encode()).hexdigest(),
            'slotPlanSha256': hashlib.sha256(json.dumps(self.plan).encode()).hexdigest(),
            'configHashes': {name: '7' * 64 for name in self.ids}}
        self.operator_write('slot-plan.json', json.dumps(self.plan).encode())
        self.operator_write('route-proof.json', self.route_raw)
        self.operator_write('assets-proof.json', json.dumps(self.report).encode())
        self.save_attestation()
        self.commands = []
        self.incumbent = copy.deepcopy(self.rows[self.ids['guard']])
        self.incumbent.update(id='9'*64, project='main-stack', service='guard', configuredImage='baseline-tag-guard',
                              networks={'main_edge': {'Aliases': ['guard']}})
        caddy = self.layout.operator / 'Caddyfile'
        caddy.write_bytes(b'approved scoped caddy')
        caddy.chmod(0o644)
        self.policy = {'schemaVersion': 1, 'host': self.tenant['host'], 'subnet': '172.29.80.0/24',
            'gateway': '172.29.80.1/32', 'caddyFile': str(caddy), 'caddySha256': hashlib.sha256(caddy.read_bytes()).hexdigest(),
            'artifacts': {}, 'originalGenerationSha256': 'a'*64, 'unaffectedSha256': 'b'*64}
        policy = self.layout.operator / 'origin-policy.json'
        policy.write_text(json.dumps(self.policy))
        policy.chmod(0o600)
        from deploy.release import web_prepare
        source = self.layout.path('/opt/liwan/releases/' + self.activate.web_staging.load_source()['baseCommit'] + '/deploy/stack/Caddyfile')
        source.parent.mkdir(parents=True)
        source.write_bytes(b'synthetic trusted source')
        renderer = patch.object(web_prepare, 'render_caddyfile', side_effect=lambda value: b'approved scoped caddy' if value == b'synthetic trusted source' else b'refused')
        renderer.start()
        self.addCleanup(renderer.stop)

    def operator_write(self, name, raw):
        folder = self.layout.operator / 'prepared' / str(self.delivery['runId'])
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_bytes(raw)
        path.chmod(0o600)

    def save_attestation(self):
        self.operator_write('activation-proof.json', json.dumps(self.attestation).encode())

    def daemon_run(self, argv, *, stdin=None):
        self.commands.append(argv)
        args = argv[1:]
        if args[:2] == ['ps', '-aq']:
            return '\n'.join(self.rows)
        if args[:2] == ['network', 'inspect']:
            name = args[-1]
            return json.dumps({'name': name, 'internal': True, 'ipam': {'Config': [{'Subnet': '172.28.90.0/24' if name == 'main_edge' else '172.29.80.0/24', 'Gateway': '172.28.90.1' if name == 'main_edge' else '172.29.80.1'}]},
                'containers': {'9'*64: {}, self.ids['recovery']: {}} if name == 'main_edge' else {}})
        if args[0] == 'inspect':
            return json.dumps(self.incumbent if args[-1] == '9'*64 else self.rows[args[-1]])
        if args[:2] == ['image', 'inspect']:
            reference = args[-1]
            if reference == self.delivery['images']['linux/amd64']:
                return json.dumps({'id': self.local_image_id, 'os': 'linux', 'architecture': 'amd64',
                    'descriptor': self.image_descriptor})
            role = next(role for role, pin in self.guard._snapshot['serviceImages'].items() if pin['digest'] == reference)
            return json.dumps({'id': 'sha256:' + {'proxy': '4', 'guard': '5', 'web': '6'}[role] * 64,
                               'os': 'linux', 'architecture': 'amd64', 'descriptor': None})
        raise AssertionError(argv)

    def authority(self):
        return self.activate.Authority(self.guard, registry_identity=lambda reference:
            {'platform': 'linux/amd64', 'imageId': self.image_id}, run=self.daemon_run)

    def recovery_factory(self, layout, record):
        return self.activate.RecoveryAuthority(layout, record, run=self.daemon_run,
            source=lambda layout: (self.guard._snapshot['serviceImages'], 'main-stack'))

    def test_binding_accepts_signed_image_and_complete_retained_assets(self):
        authority = self.authority()
        authority('before')
        authority('after')

    def test_manifest_backed_docker_identity_binds_attestation_and_runtime(self):
        self.local_image_id = self.delivery['images']['linux/amd64'].split('@')[1]
        self.image_descriptor = {'mediaType': 'application/vnd.docker.distribution.manifest.v2+json',
                                 'digest': self.local_image_id, 'size': 1024}
        self.rows[self.ids['web']]['image'] = self.local_image_id
        self.attestation['imageId'] = self.local_image_id
        self.save_attestation()
        authority = self.authority()
        authority('before')
        authority('after')

    def test_descriptor_cannot_authorize_a_third_image_or_a_config_fallback(self):
        manifest = self.delivery['images']['linux/amd64'].split('@')[1]
        for identifier, descriptor in (
            (manifest, None),
            ('sha256:' + '0' * 64, {'mediaType': 'application/vnd.docker.distribution.manifest.v2+json', 'digest': manifest}),
            (self.image_id, {'mediaType': 'application/vnd.docker.distribution.manifest.v2+json', 'digest': 'sha256:' + '0' * 64}),
            (manifest, {'mediaType': 'application/vnd.oci.image.index.v1+json', 'digest': manifest}),
            (manifest, {'mediaType': [], 'digest': manifest}),
            (self.image_id, {'mediaType': 'application/vnd.docker.distribution.manifest.v2+json', 'digest': manifest}),
            (manifest, {}), (manifest, False), (manifest, []),
        ):
            with self.subTest(identifier=identifier, descriptor=descriptor):
                self.local_image_id, self.image_descriptor = identifier, descriptor
                self.rows[self.ids['web']]['image'] = identifier
                self.attestation['imageId'] = identifier
                self.save_attestation()
                with self.assertRaises(ReleaseError):
                    self.authority()('before')

    def test_live_candidate_inspection_cannot_drift_after_authority_construction(self):
        authority = self.authority()
        authority('before')
        self.local_image_id = 'sha256:' + '0' * 64
        with self.assertRaises(ReleaseError):
            authority('after')

    def test_local_image_platform_is_checked_for_every_pinned_role(self):
        original = self.daemon_run
        for role in ('web', 'proxy', 'guard'):
            reference = (self.delivery['images']['linux/amd64'] if role == 'web'
                         else self.guard._snapshot['serviceImages'][role]['digest'])
            for field, value in (('os', 'windows'), ('architecture', 'arm64')):
                def wrong_platform(argv):
                    raw = original(argv)
                    if argv[1:3] == ['image', 'inspect'] and argv[-1] == reference:
                        row = json.loads(raw)
                        row[field] = value
                        return json.dumps(row)
                    return raw
                with self.subTest(role=role, field=field), self.assertRaises(ReleaseError):
                    self.activate.Authority(self.guard, registry_identity=lambda reference:
                        {'platform': 'linux/amd64', 'imageId': self.image_id}, run=wrong_platform)('before')

    def test_candidate_attestation_cannot_substitute_config_for_manifest_identity(self):
        self.local_image_id = self.delivery['images']['linux/amd64'].split('@')[1]
        self.image_descriptor = {'mediaType': 'application/vnd.oci.image.manifest.v1+json',
                                 'digest': self.local_image_id}
        self.rows[self.ids['web']]['image'] = self.local_image_id
        with self.assertRaises(ReleaseError):
            self.authority()('before')

    def test_activation_uses_shared_optional_health_projection(self):
        self.authority()('before')
        templates = [argv[3] for argv in self.commands if argv[1] == 'inspect']
        self.assertTrue(templates)
        for template in templates:
            self.assertIn(self.activate.web_staging.HEALTH_FIELD, template)
            self.assertNotIn('.State.Health', template)

    def test_activation_refuses_missing_and_malformed_projected_health(self):
        row = self.rows[self.ids['web']]
        for health in (None, False, True, 0, 1, '', [], {}, ['healthy'], {'Status': 'healthy'}):
            row['health'] = health
            with self.subTest(health=health), self.assertRaises(ReleaseError):
                self.authority()('before')

    def test_recovery_rejects_candidate_guard_network_and_wrong_proxy_trust(self):
        plan = copy.deepcopy(self.plan)
        recovery = plan['services']['internal-web-recovery']
        recovery['networks'] = {'ingress': {}}
        with self.assertRaises(ReleaseError):
            self.authority()._plan(plan)
        recovery['networks'] = {'edge': {}}
        recovery['environment']['LIWAN_TRUSTED_PROXIES'] = '172.29.80.1/32'
        with self.assertRaises(ReleaseError):
            self.authority()._plan(plan)

    def test_recovery_authority_refuses_original_guard_alias_or_image_drift(self):
        self.switch()
        with self.activate.web_switch._Transaction(self.layout) as transaction:
            record = transaction.records()[0]
        for change in ('alias', 'image'):
            with self.subTest(change=change):
                original = copy.deepcopy(self.incumbent)
                if change == 'alias':
                    self.incumbent['networks']['main_edge']['Aliases'] = []
                else:
                    self.incumbent['image'] = 'sha256:' + '0'*64
                with self.assertRaises(ReleaseError):
                    self.recovery_factory(self.layout, record)('recovery')
                self.incumbent = original

    def test_recovery_authority_never_inspects_failed_candidate_after_expiry(self):
        self.switch()
        with self.activate.web_switch._Transaction(self.layout) as transaction:
            record = transaction.records()[0]
        source = lambda layout: (self.guard._snapshot['serviceImages'], 'main-stack')
        checker = getattr(self.activate, 'RecoveryAuthority', None)
        self.assertIsNotNone(checker, 'independent recovery authority missing')
        recovery = checker(self.layout, record, run=self.daemon_run, source=source)
        for role in ('web', 'guard', 'proxy'):
            self.rows[self.ids[role]]['health'] = 'unhealthy'
        self.now += 5000
        recovery('recovery')
        recovery('restored')
        inspected = [argv[-1] for argv in self.commands if argv[1] == 'inspect']
        self.assertEqual(set(inspected), {self.ids['recovery'], '9'*64})
        self.rows[self.ids['recovery']]['configHash'] = '0' * 64
        with self.assertRaises(ReleaseError):
            recovery('restored')

    def test_attestation_cannot_replace_independent_approved_network(self):
        self.policy['subnet']='172.29.81.0/24'
        self.policy['gateway']='172.29.81.1/32'
        policy = self.layout.operator / 'origin-policy.json'
        policy.write_text(json.dumps(self.policy))
        with self.assertRaises(ReleaseError):
            self.authority()('before')

    def test_changed_scoped_caddy_policy_refuses_before_selection(self):
        (self.layout.operator/'Caddyfile').write_bytes(b'unapproved caddy policy')
        with self.assertRaises(ReleaseError):
            self.authority()('before')

    def test_extra_service_fields_or_environment_are_rejected(self):
        for role, key, value in [('web', 'mem_limit', '128m'), ('guard', 'restart', 'always'),
                                 ('proxy', 'command', ['unapproved'])]:
            with self.subTest(role=role, key=key):
                plan = copy.deepcopy(self.plan)
                plan['services'][self.activate.SERVICES[role]][key] = value
                with self.assertRaises(ReleaseError):
                    self.authority()._plan(plan)
        for role in ('proxy', 'guard', 'web'):
            with self.subTest(role=role):
                plan = copy.deepcopy(self.plan)
                plan['services'][self.activate.SERVICES[role]]['environment']['LIWAN_SHARED_PROXY_TOKEN'] = 'synthetic-private'
                with self.assertRaises(ReleaseError):
                    self.authority()._plan(plan)

    def test_projection_rejects_extra_network_proof_fields(self):
        plan = copy.deepcopy(self.plan)
        plan['networks']['ingress']['ipam']['credential'] = 'synthetic-private'
        with self.assertRaises(ReleaseError):
            self.authority()._plan(plan)

    def test_ai_flag_is_typed_and_controls_only_its_required_attachment(self):
        for value in (True, 0, 'false'):
            with self.subTest(value=value):
                plan = copy.deepcopy(self.plan)
                plan['aiEnabled'] = value
                with self.assertRaises(ReleaseError):
                    self.authority()._plan(plan)
        plan = copy.deepcopy(self.plan)
        plan['aiEnabled'] = True
        plan['networks']['guard_web'] = {'external': True, 'name': 'main_guard_web'}
        plan['services'][self.activate.SERVICES['web']]['networks']['guard_web'] = {}
        self.authority()._plan(plan)

    def test_projection_drops_secrets_without_mutating_the_rendered_plan(self):
        from deploy.release.test_web_slot import SlotTests
        fixture = SlotTests('runTest')
        fixture.setUp()
        full = fixture.render()
        before = copy.deepcopy(full)
        projector = getattr(self.activate, 'slot_projection', None)
        self.assertIsNotNone(projector, 'safe plan projection is missing')
        projected = projector(full)
        self.assertEqual(full, before)
        self.assertNotIn('synthetic-private', json.dumps(projected))
        self.assertEqual(set(projected), {'schemaVersion', 'name', 'aiEnabled', 'services', 'networks'})
        self.assertIs(projected['aiEnabled'], False)
        self.assertEqual(projected['services']['internal-web-ui']['environment'],
                         {'NUXT_ODOO_URL': 'http://internal-web-guard:8080'})
        self.assertEqual(projected['services']['internal-web-guard']['environment'],
                         {'LIWAN_GUARD_WEB_URL': 'http://internal-web-ui:3000'})
        self.assertEqual(projected['services']['internal-web-proxy']['environment'],
                         {'DOMAIN': 'http://internal.stg.liwanos.com', 'LIWAN_TRUSTED_PROXIES': '172.30.77.1/32'})
        with self.assertRaises(ReleaseError):
            self.authority()._plan(full)

    def test_bad_attestation_never_authorizes(self):
        for name, value in [('runId', 32), ('host', 'other.stg.liwanos.com'), ('imageId', 'sha256:' + '0' * 64),
                            ('image', self.delivery['images']['linux/arm64']), ('routeProofSha256', '0' * 64),
                            ('assetsProofSha256', '0' * 64)]:
            with self.subTest(name=name):
                original = copy.deepcopy(self.attestation)
                self.attestation[name] = value
                self.save_attestation()
                with self.assertRaises((ReleaseError, ValueError)):
                    self.authority()('before')
                self.attestation = original
                self.save_attestation()

    def test_runtime_changes_and_unbounded_or_published_services_refuse(self):
        changes = [('health', 'unhealthy'), ('memory', 0), ('oneoff', 'True'), ('image', 'sha256:' + '0' * 64),
                   ('configuredImage', 'untrusted:latest'), ('networkMode', 'host'),
                   ('ports', {'3000/tcp': [{'HostIp': '0.0.0.0', 'HostPort': '9999'}]})]
        for key, value in changes:
            with self.subTest(key=key):
                original = copy.deepcopy(self.rows[self.ids['web']])
                self.rows[self.ids['web']][key] = value
                with self.assertRaises(ReleaseError):
                    self.authority()('before')
                self.rows[self.ids['web']] = original

    def test_missing_retained_asset_refuses(self):
        self.report['available'].pop('/_nuxt/a.abcdefgh.js')
        self.operator_write('assets-proof.json', json.dumps(self.report).encode())
        self.attestation['assetsProofSha256'] = hashlib.sha256(json.dumps(self.report).encode()).hexdigest()
        self.save_attestation()
        with self.assertRaises(ReleaseError):
            self.authority()('before')

    def test_plain_compose_alias_is_rejected(self):
        for service in ('web', 'guard', 'proxy'):
            original = self.rows[self.ids[service]]['service']
            self.rows[self.ids[service]]['service'] = service
            with self.assertRaises(ReleaseError):
                self.authority()('before')
            self.rows[self.ids[service]]['service'] = original

    def test_expiry_during_final_proof_restores_original(self):
        def route(phase):
            self.probe(phase)
            if phase == 'after':
                self.now += 900
        with self.assertRaises(ReleaseError):
            self.activate.activate(self.guard, authority=self.authority(), route=route, clock=lambda: self.now, runtime=lambda: None, recovery_factory=self.recovery_factory)
        self.assertEqual(self.selector.readlink(), self.runtime / 'recovery.sock')
        self.assertEqual(self.phases, ['before', 'recovery', 'after', 'recovery', 'restored'])

    def test_external_plain_alias_or_extra_network_refuses(self):
        row = self.rows[self.ids['guard']]
        row['networks']['main_guard_odoo']['Aliases'].append('guard')
        with self.assertRaises(ReleaseError):
            self.authority()('before')
        row['networks']['main_guard_odoo']['Aliases'].remove('guard')
        row['networks']['unexpected'] = {'Aliases': []}
        with self.assertRaises(ReleaseError):
            self.authority()('before')

    def test_mutated_delivery_after_verification_refuses(self):
        self.delivery['images']['linux/amd64'] = 'ghcr.io/tariiq222/liwan-web@sha256:' + '0' * 64
        with self.assertRaises(ReleaseError):
            self.authority()('before')

    def test_probe_failure_restored_receipt_is_failed_activation(self):
        def route(phase):
            self.probe(phase)
            if phase == 'after':
                raise ReleaseError('synthetic', 2)
        with self.assertRaises(ReleaseError):
            self.activate.activate(self.guard, authority=self.authority(), route=route, clock=lambda: self.now, runtime=lambda: None, recovery_factory=self.recovery_factory)
        self.assertEqual(self.selector.readlink(), self.runtime / 'recovery.sock')
        self.assertEqual(self.phases, ['before', 'recovery', 'after', 'recovery', 'restored'])

    def test_activation_switches_only_with_final_fresh_proofs(self):
        receipt = self.activate.activate(self.guard, authority=self.authority(), route=self.probe, clock=lambda: self.now, runtime=lambda: None, recovery_factory=self.recovery_factory)
        self.assertEqual(receipt['status'], 'activated')
        self.assertEqual(self.phases, ['before', 'recovery', 'after'])

    def test_restore_does_not_inspect_candidate_or_expired_permit(self):
        self.switch()
        self.now += 5000
        with self.activate.web_switch._Transaction(self.layout) as transaction:
            record = transaction.records()[0]
        self.activate.restore(self.layout, route=self.probe, runtime=lambda: None,
                              authority=self.recovery_factory(self.layout, record))
        self.assertEqual(self.selector.readlink(), self.runtime / 'recovery.sock')

    def test_restore_failed_original_runtime_keeps_journal_and_candidate(self):
        self.switch()
        def unavailable():
            raise ReleaseError('original unavailable', 2)
        with self.assertRaises(ReleaseError):
            self.activate.restore(self.layout, route=self.probe, runtime=unavailable)
        self.assertEqual(self.selector.readlink(), self.runtime / 'candidate.sock')
        self.assertTrue((self.layout.state / 'web-activation.json').exists())

    def test_failed_rollback_runtime_never_claims_success(self):
        def failed_candidate(phase):
            if phase == 'after':
                raise ReleaseError('candidate unavailable', 2)
            self.probe(phase)
        def failed_original():
            raise ReleaseError('original unavailable', 2)
        with self.assertRaises(ReleaseError):
            self.activate.activate(self.guard, authority=self.authority(), route=failed_candidate,
                clock=lambda: self.now, runtime=failed_original)
        self.assertTrue((self.layout.state / 'web-activation.json').exists())
        self.assertFalse((self.layout.state / 'web-activation-result.json').exists())

    def test_dedicated_activation_job_rejects_an_unrelated_process(self):
        with patch.object(self.activate.web_staging._HostProbes, 'run', return_value=str(os.getpid() + 1)):
            with self.assertRaises(ReleaseError):
                self.activate._activation_job(self.layout)
        with patch.object(self.activate.web_staging._HostProbes, 'run', return_value=str(os.getpid())):
            self.activate._activation_job(self.layout)

    def test_cli_verifies_then_prepares_and_selects_under_held_guard(self):
        from deploy.release import web_prepare
        events = []
        @contextlib.contextmanager
        def held():
            events.append('lock')
            yield self.guard
            events.append('unlock')
        def verify():
            events.append('verify')
            return self.delivery
        def prepare(guard, *, deadline):
            self.assertIs(guard,self.guard)
            self.assertEqual(events,['lock','verify'])
            events.append('prepare')
            return self.switch()
        output = io.StringIO()
        with patch.object(self.activate, '_installed_controller'), patch.object(self.activate, '_activation_job'), \
                patch.object(self.activate.web_staging,'staging_guard',held), patch.object(self.guard,'verify',verify), \
                patch.object(web_prepare,'prepare_and_activate',prepare), patch('sys.stdout',output):
            self.assertEqual(self.activate.main(['activate']),0)
        self.assertEqual(events,['lock','verify','prepare','unlock'])
        self.assertEqual(self.selector.readlink(),self.runtime/'candidate.sock')
        self.assertEqual(output.getvalue(),'web_activate: activated\n')

    def test_cli_activation_outside_its_systemd_job_never_touches_selector(self):
        output = io.StringIO()
        with patch.object(self.activate, '_installed_controller'), \
                patch.object(self.activate.web_staging._HostProbes, 'run', return_value=str(os.getpid() + 1)), \
                patch('sys.stderr', output):
            self.assertEqual(self.activate.main(['activate']), 2)
        self.assertEqual(self.selector.readlink(), self.runtime / 'original.sock')
        self.assertFalse((self.layout.state / 'web-activation.json').exists())
        self.assertEqual(output.getvalue(), 'web_activate: refused\n')

    def test_cli_rejects_hook_data_and_does_not_print_private_identity(self):
        for argv in ([], ['activate', '{}'], ['restore', '/tmp/anything'], ['verify'], ['activate', '--image=x']):
            output = io.StringIO()
            with patch('sys.stderr', output):
                self.assertEqual(self.activate.main(argv), 2)
            self.assertNotIn(self.tenant['host'], output.getvalue())


class OriginalRuntimeTests(unittest.TestCase):
    def test_restore_runtime_uses_served_pins_and_accepts_recreated_original(self):
        from deploy.release import test_web_staging
        from deploy.release import web_activate
        fixture = test_web_staging.PreflightTests('runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        baseline = web_activate.web_staging._served_baseline(fixture.layout)
        services = baseline['serviceImages']
        changed = {'wrongImage': False}
        def daemon(_probes, argv, *, stdin=None):
            if argv[1:3] == ['ps', '-aq']:
                role = argv[-1].split('=')[-1]
                return {'proxy': '1', 'guard': '2', 'web': '3'}[role] * 64
            if argv[1:3] == ['image', 'inspect']:
                return json.dumps({'id': 'sha256:' + 'a' * 64, 'os': 'linux', 'architecture': 'amd64', 'descriptor': None})
            role = {'1': 'proxy', '2': 'guard', '3': 'web'}[argv[-1][0]]
            return json.dumps({'id': argv[-1], 'project': fixture.config['LIWAN_RELEASE_PROJECT'], 'service': role,
                'oneoff': 'False', 'state': 'running', 'health': 'healthy', 'memory': 1024,
                'configuredImage': services[role]['reference'], 'image': 'sha256:' + ('b' if changed['wrongImage'] else 'a') * 64})
        with patch.object(web_activate.web_staging._HostProbes, 'run', daemon), \
                patch.object(web_activate.web_staging._HostProbes, 'verify_proof', lambda _self, *args: fixture.probes.verify_proof(*args)):
            observed = web_activate._original_runtime(fixture.layout)
            self.assertEqual(set(observed), {'proxy', 'guard', 'web'})
            changed['wrongImage'] = True
            with self.assertRaises(ReleaseError):
                web_activate._original_runtime(fixture.layout)
