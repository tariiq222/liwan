"""Synthetic Docker transport: no daemon, registry, services or credentials."""
import copy
import importlib
import importlib.util
import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace
from pathlib import Path
import unittest
from unittest.mock import patch

from deploy.release import test_web_slot, test_web_switch, web_staging
from deploy.release.common import ReleaseError


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('deploy.release.web_slot_runtime'), 'slot runtime missing')
        self.module = importlib.import_module('deploy.release.web_slot_runtime')
        fixture = test_web_switch.SwitchTests('runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.guard, self.layout = fixture.guard, fixture.layout
        self.guard._verified_delivery = copy.deepcopy(self.guard.delivery)
        self.delivery = self.guard.delivery
        slot = test_web_slot.SlotTests('runTest')
        slot.setUp()
        self.baseline = slot.baseline
        self.baseline['name'] = 'main-stack'
        self.prepared = slot.prepared
        self.prepared['host'] = self.guard.tenant['host']
        self.shared = self.layout.root / 'shared.env'
        self.compose = self.layout.root / 'shared.compose.json'
        self.root = self.layout.root / 'slot-run'
        self.root.mkdir(mode=0o700)
        self.guard._snapshot['bound'] = ['synthetic_db']
        self.guard._observe = lambda: copy.deepcopy(self.guard._snapshot)
        def inventory(*args):
            if self.guard.busy:
                raise ReleaseError('busy', 2)
            return {'memoryBytes': 1024, 'imageBytes': 1024, 'services': {}}
        self.guard._probes = SimpleNamespace(inventory=inventory)
        self.guard._snapshot['project'] = 'main-stack'
        self.guard._snapshot['serviceImages'] = {}
        self.image_ids = {}
        for index, role in enumerate(('proxy', 'guard', 'web'), 1):
            reference = 'ghcr.io/tariiq222/liwan-' + ('caddy' if role == 'proxy' else role)
            digest = reference + '@sha256:' + str(index) * 64
            tag = reference + ':baseline'
            self.guard._snapshot['serviceImages'][role] = {'reference': tag, 'digest': digest}
            self.baseline['services'][role]['image'] = tag
            self.image_ids[tag] = self.image_ids[digest] = 'sha256:' + str(index + 3) * 64
        self.image_ids[self.delivery['images']['linux/amd64']] = 'sha256:' + '9' * 64
        self.write(self.layout.path('/etc/liwan-release/staging.env'), 'LIWAN_RELEASE_PROJECT=main-stack\nLIWAN_SHARED_ENV_FILE=' + str(self.shared) + '\n')
        self.write(self.shared, 'LIWAN_SHARED_COMPOSE_FILE=' + str(self.compose) + '\n')
        self.save_baseline()
        self.calls, self.objects, self.networks = [], {}, {}
        self.image_descriptors = {}
        self.conflict = False
        self.hash_mismatch = False
        self.fail_start = False
        self.fail_create = False
        self.counter = 0
        self.incumbent = {'id': 'e' * 64, 'project': 'main-stack', 'service': 'guard',
            'state': 'running', 'health': 'healthy', 'image': 'sha256:' + '5' * 64,
            'configuredImage': self.guard._snapshot['serviceImages']['guard']['reference'],
            'oneoff': 'False', 'networks': {'baseline_edge': {'Aliases': ['guard']}}}
        self.runtime = self.module.SlotRuntime(self.guard, self.delivery, self.root)
        self.transport = patch.object(self.module, '_run', side_effect=self.docker)
        self.transport.start()
        self.addCleanup(self.transport.stop)
        registry = patch.object(self.module.Registry, 'image_identity', return_value={'platform': 'linux/amd64', 'imageId': 'sha256:' + '9' * 64})
        registry.start()
        self.addCleanup(registry.stop)
        # Registry constructor trusts real private configuration; use the instance seam.
        self.config_patch = patch.object(self.module.Registry, '__init__', return_value=None)
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)

    def write(self, path, text):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o600)

    def save_baseline(self):
        self.write(self.compose, json.dumps(self.baseline))

    def docker(self, layout, arguments, *, stdin=None, deadline=None):
        self.calls.append((copy.deepcopy(arguments), stdin))
        command = arguments
        if command[:2] == ['image', 'inspect']:
            ref = command[-1]
            result = {'id': self.image_ids[ref], 'os': 'linux', 'architecture': 'amd64', 'descriptor': None}
            if ref in self.image_descriptors:
                result['descriptor'] = self.image_descriptors[ref]
            return json.dumps(result)
        if command[0] == 'pull':
            return ''
        if command[:2] == ['ps', '-aq']:
            if any('name=' in value for value in command):
                return 'f' * 64 if self.conflict else ''
            return '\n'.join(self.objects)
        if command[:2] == ['network', 'ls']:
            return '\n'.join(name for name in self.networks if '--filter' not in command or command[-1] == 'name=^' + name + '$')
        if command[:2] == ['network', 'inspect']:
            name = command[-1]
            if name == 'baseline_edge':
                return json.dumps({'id': 'd' * 64, 'name': name, 'internal': False, 'labels': {},
                    'containers': {self.incumbent['id']: {}},
                    'ipam': {'Config': [{'Subnet': '172.29.50.0/24', 'Gateway': '172.29.50.1'}]}})
            if name in self.networks:
                return json.dumps(self.networks[name])
            for row in self.networks.values():
                if row['id'] == name:
                    return json.dumps(row)
            return json.dumps({'id': 'a' * 64, 'name': name, 'internal': True, 'labels': {}, 'containers': {}, 'ipam': {'Config': []}})
        if command[:2] == ['inspect', '--format']:
            if command[-1] == self.incumbent['id']:
                return json.dumps(self.incumbent)
            return json.dumps(self.objects[command[-1]])
        if command[0] == 'compose':
            plan = json.loads(stdin)
            if 'config' in command:
                if '--hash' in command:
                    return '\n'.join(name + ' ' + ('8' * 64) for name in plan['services'])
                return json.dumps(plan)
            if 'create' in command:
                for key, name in self.module.web_slot.NAMES.items():
                    self.counter += 1
                    identifier = str(self.counter) * 64
                    networks = {}
                    for net, attachment in plan['services'][name]['networks'].items():
                        netname = plan['networks'][net].get('name', 'liwan-staging-web_' + net)
                        networks[netname] = {'Aliases': [name, *attachment.get('aliases', [])]}
                    self.objects[identifier] = {'id': identifier, 'state': 'created', 'health': None, 'service': name,
                        'project': 'liwan-staging-web', 'attempt': plan['services'][name]['labels'][self.module.ATTEMPT], 'oneoff': 'False', 'memory': 128 * 1024 ** 2,
                        'image': self.image_ids[plan['services'][name]['image']], 'configuredImage': plan['services'][name]['image'],
                        'ports': {'80/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '18182' if key == 'recovery' else '18181'}]} if key in ('proxy', 'recovery') else {},
                        'networkMode': next(iter(networks)), 'networks': networks, 'configHash': ('7' if self.hash_mismatch else '8') * 64}
                    if self.fail_create:
                        raise ReleaseError('synthetic_partial_create', 2)
                for net in ('ingress', 'ui'):
                    name = 'liwan-staging-web_' + net
                    self.networks[name] = {'id': ('b' if net == 'ingress' else 'c') * 64, 'name': name,
                        'internal': True, 'labels': {'com.docker.compose.project': 'liwan-staging-web', 'com.docker.compose.network': net, self.module.ATTEMPT: plan['networks'][net]['labels'][self.module.ATTEMPT]},
                        'containers': {}, 'ipam': {'Config': [{'Subnet': self.prepared['subnet'], 'Gateway': self.prepared['gateway'].split('/')[0]}] if net == 'ingress' else []}}
                return ''
            if 'start' in command:
                if self.fail_start:
                    raise ReleaseError('synthetic_failure', 2)
                for row in self.objects.values():
                    row.update(state='running', health='healthy')
                return ''
        if command[0] == 'rm':
            self.objects.pop(command[-1])
            return ''
        if command[:2] == ['network', 'rm']:
            self.networks.pop(next(name for name, row in self.networks.items() if row['id'] == command[-1]))
            return ''
        raise AssertionError(command)

    def test_pinned_images_and_ready_isolated_stack_are_returned_without_mutating_baseline(self):
        self.assertEqual(self.runtime.images(), ('sha256:' + '6' * 64, 'sha256:' + '9' * 64))
        plan, ids, hashes = self.runtime.start(self.prepared)
        self.assertEqual(set(ids), {'proxy', 'guard', 'web', 'recovery'})
        self.assertEqual(hashes, {role: '8' * 64 for role in ('proxy', 'guard', 'web', 'recovery')})
        self.assertEqual(plan['services']['internal-web-ui']['image'], self.delivery['images']['linux/amd64'])
        self.assertEqual(json.loads(self.compose.read_text()), self.baseline)
        self.runtime.discard()
        self.assertEqual(self.objects, {})
        self.assertEqual(self.networks, {})

    def test_manifest_backed_docker_images_preserve_exact_pins_and_config_proof(self):
        for role, pin in self.guard._snapshot['serviceImages'].items():
            identifier = pin['digest'].split('@')[1]
            descriptor = {'mediaType': 'application/vnd.docker.distribution.manifest.v2+json',
                          'digest': identifier, 'size': 1024}
            for reference in (pin['reference'], pin['digest']):
                self.image_ids[reference] = identifier
                self.image_descriptors[reference] = descriptor
        reference = self.delivery['images']['linux/amd64']
        candidate = reference.split('@')[1]
        self.image_ids[reference] = candidate
        self.image_descriptors[reference] = {'mediaType': 'application/vnd.docker.distribution.manifest.v2+json',
                                           'digest': candidate, 'size': 1024}
        self.assertEqual(self.runtime.images(), ('sha256:' + '3' * 64, candidate))

    def test_recovery_collision_and_wrong_original_guard_refuse_before_create(self):
        self.runtime.images()
        for changes in ({'project': 'foreign'}, {'image': 'sha256:' + '0' * 64},
                        {'networks': {'baseline_edge': {'Aliases': ['guard', 'internal-web-recovery']}}}):
            with self.subTest(changes=changes):
                saved = copy.deepcopy(self.incumbent)
                self.incumbent.update(changes)
                with self.assertRaises(ReleaseError):
                    self.runtime.start(self.prepared)
                self.assertEqual(self.objects, {})
                self.incumbent = saved

    def test_trusted_baseline_can_be_loaded_without_candidate_admission(self):
        self.guard._held = False
        sources, baseline = self.module.load_baseline(self.layout, 'main-stack')
        self.assertEqual(baseline, self.baseline)
        self.assertEqual(len(sources), 3)
        self.assertEqual(self.calls, [])

    def test_failed_recovery_disposal_retains_ownership_without_removing_shared_edge(self):
        self.runtime.images()
        _, ids, _ = self.runtime.start(self.prepared)
        original = self.docker
        def failing_remove(layout, args, **kwargs):
            if args[0] == 'rm' and args[-1] == ids['recovery']:
                raise ReleaseError('synthetic_remove_failed', 2)
            return original(layout, args, **kwargs)
        with patch.object(self.module, '_run', side_effect=failing_remove):
            with self.assertRaises(ReleaseError) as caught:
                self.runtime.discard()
        self.assertEqual(caught.exception.reason, 'web_slot_cleanup_incomplete')
        self.assertFalse(self.runtime.finished)
        self.assertIn(ids['recovery'], self.runtime.owned)
        self.assertIn(ids['recovery'], self.objects)
        self.assertEqual(len(self.networks), 2)
        self.assertFalse(any(args[:2] == ['network', 'rm'] and args[-1] == 'd' * 64 for args, _ in self.calls))

    def test_recovery_original_gateway_mismatch_refuses_before_create(self):
        self.runtime.images()
        original = self.docker
        def wrong_gateway(layout, args, **kwargs):
            result = original(layout, args, **kwargs)
            if args[:2] == ['network', 'inspect'] and args[-1] == 'baseline_edge':
                row = json.loads(result)
                row['ipam']['Config'][0]['Gateway'] = '172.29.50.2'
                return json.dumps(row)
            return result
        with patch.object(self.module, '_run', side_effect=wrong_gateway):
            with self.assertRaises(ReleaseError):
                self.runtime.start(self.prepared)
        self.assertEqual(self.objects, {})

    def test_recovery_guard_verification_is_independent_of_broken_candidate(self):
        self.assertTrue(hasattr(self.module, 'verify_recovery_guard'))
        self.guard._held = False
        self.module.verify_recovery_guard(lambda args: self.docker(self.layout, args), self.baseline,
                                          'main-stack', 'sha256:' + '5' * 64)
        self.incumbent['health'] = 'unhealthy'
        with self.assertRaises(ReleaseError):
            self.module.verify_recovery_guard(lambda args: self.docker(self.layout, args), self.baseline,
                                              'main-stack', 'sha256:' + '5' * 64)

    def test_preexisting_project_names_refuse_before_pull_or_create(self):
        self.conflict = True
        with self.assertRaises(ReleaseError):
            self.runtime.images()
        self.assertFalse(any(args[0] in ('pull', 'compose') for args, _ in self.calls))

    def test_invalid_remote_identity_refuses_before_pull(self):
        for identity in (
            {'platform': 'linux/arm64', 'imageId': 'sha256:' + '9' * 64},
            {'platform': 'linux/amd64', 'imageId': 'sha256:' + '9' * 64, 'extra': True},
            {'platform': 'linux/amd64', 'imageId': 'arbitrary'},
        ):
            self.calls.clear()
            with self.subTest(identity=identity), patch.object(self.module.Registry, 'image_identity', return_value=identity):
                with self.assertRaises(ReleaseError):
                    self.runtime.images()
                self.assertFalse(any(args[0] == 'pull' for args, _ in self.calls))

    def test_classic_local_candidate_must_match_verified_config(self):
        reference = self.delivery['images']['linux/amd64']
        self.image_ids[reference] = 'sha256:' + '0' * 64
        with self.assertRaises(ReleaseError):
            self.runtime.images()
        self.assertIsNone(self.runtime.identities)
        self.assertEqual(self.objects, {})

    def test_manifest_identity_cannot_hide_a_changed_baseline_tag_descriptor(self):
        pin = self.guard._snapshot['serviceImages']['web']
        for reference in (pin['digest'], pin['reference']):
            self.image_ids[reference] = pin['digest'].split('@')[1]
            self.image_descriptors[reference] = {'mediaType': 'application/vnd.oci.image.manifest.v1+json',
                                               'digest': pin['digest'].split('@')[1]}
        self.image_descriptors[pin['reference']]['digest'] = 'sha256:' + '0' * 64
        with self.assertRaises(ReleaseError):
            self.runtime.images()
        self.assertFalse(any(args[0] == 'pull' for args, _ in self.calls))

    def test_tag_digest_identity_mismatch_refuses_before_candidate_pull(self):
        self.image_ids[self.guard._snapshot['serviceImages']['web']['reference']] = 'sha256:' + '0' * 64
        with self.assertRaises(ReleaseError):
            self.runtime.images()
        self.assertFalse(any(args[0] == 'pull' for args, _ in self.calls))

    def test_authority_mutation_refuses_before_any_docker_operation(self):
        self.delivery['runId'] += 1
        with self.assertRaises(ReleaseError):
            self.runtime.images()
        self.assertEqual(self.calls, [])

    def test_expired_authority_refuses_before_start(self):
        self.runtime.images()
        self.guard._clock = lambda: self.delivery['expiresAt']
        with self.assertRaises(ReleaseError):
            self.runtime.start(self.prepared)
        self.assertFalse(self.objects)

    def test_hash_mismatch_cleans_only_attributable_created_resources(self):
        self.runtime.images()
        self.hash_mismatch = True
        with self.assertRaises(ReleaseError):
            self.runtime.start(self.prepared)
        self.assertTrue(self.objects, "runtime must leave disposal to caller")
        self.runtime.discard()
        self.assertEqual(self.objects, {})
        self.assertEqual(self.networks, {})
        self.assertFalse(any('down' in args or 'prune' in args or '--volumes' in args for args, _ in self.calls))

    def test_partial_start_failure_is_cleaned_without_deleting_shared_networks(self):
        self.runtime.images()
        self.fail_start = True
        with self.assertRaises(ReleaseError):
            self.runtime.start(self.prepared)
        self.assertTrue(self.objects, "runtime must leave disposal to caller")
        self.runtime.discard()
        self.assertEqual(self.objects, {})
        self.assertEqual(self.networks, {})

    def test_changed_baseline_cannot_be_started_after_image_verification(self):
        self.runtime.images()
        self.baseline['services']['web']['environment']['NUXT_ODOO_URL'] = 'http://unsafe'
        self.save_baseline()
        with self.assertRaises(ReleaseError):
            self.runtime.start(self.prepared)
        self.assertEqual(self.objects, {})

    def test_dollars_are_preserved_without_compose_environment_interpolation(self):
        self.baseline['services']['web']['environment']['LIWAN_SHARED_PROXY_TOKEN'] = 'synthetic$$dollar$${VALUE}'
        self.save_baseline()
        self.runtime.images()
        plan, _, _ = self.runtime.start(self.prepared)
        self.assertEqual(plan['services']['internal-web-ui']['environment']['LIWAN_SHARED_PROXY_TOKEN'], 'synthetic$dollar${VALUE}')
        self.assertTrue(all('--env-file' in args and '/dev/null' in args for args, _ in self.calls if args[0] == 'compose'))
        self.assertFalse(any('synthetic' in ' '.join(args) for args, _ in self.calls))

    def test_unsafe_baseline_is_refused_before_candidate_pull(self):
        self.baseline['services']['web']['privileged'] = True
        self.save_baseline()
        with self.assertRaises(ReleaseError):
            self.runtime.images()
        self.assertFalse(any(args[0] == 'pull' for args, _ in self.calls))

    def test_external_network_alias_collision_refuses_before_creation(self):
        self.runtime.images()
        original = self.docker
        def collision(layout, args, **kwargs):
            if args[:2] == ['network', 'inspect'] and args[-1] == 'baseline_guard_odoo':
                return json.dumps({'name': 'baseline_guard_odoo', 'containers': {'f' * 64: {}}})
            if args[:2] == ['inspect', '--format'] and args[-1] == 'f' * 64:
                return json.dumps({'networks': {'baseline_guard_odoo': {'Aliases': ['internal-web-guard']}}})
            return original(layout, args, **kwargs)
        with patch.object(self.module, '_run', side_effect=collision):
            with self.assertRaises(ReleaseError):
                self.runtime.start(self.prepared)
        self.assertEqual(self.objects, {})

    def test_foreign_attempt_container_is_never_removed(self):
        self.runtime.images()
        self.runtime.start(self.prepared)
        foreign = copy.deepcopy(next(iter(self.objects.values())))
        foreign.update(id='f' * 64, attempt='foreign')
        self.objects[foreign['id']] = foreign
        self.runtime.discard()
        self.assertEqual(set(self.objects), {'f' * 64})

    def test_preexisting_private_network_refuses_before_image_pull(self):
        self.networks['liwan-staging-web_ingress'] = {'id': 'f' * 64}
        with self.assertRaises(ReleaseError):
            self.runtime.images()
        self.assertFalse(any(args[0] == 'pull' for args, _ in self.calls))

    def test_runtime_record_must_agree_with_deployed_compose_and_project(self):
        runtime_dir = self.layout.root / 'control-config'
        self.write(self.shared, 'LIWAN_SHARED_COMPOSE_FILE=' + str(self.compose) + '\nLIWAN_CONTROL_CONFIG_DIR=' + str(runtime_dir) + '\n')
        self.write(runtime_dir / 'shared-runtime.json', json.dumps({'schemaVersion': 1, 'projectName': 'wrong-project',
            'composeFile': str(self.compose), 'envFile': str(self.shared)}))
        with self.assertRaises(ReleaseError):
            self.runtime.images()
        self.assertEqual(self.calls, [])

    def test_shared_deadline_expiry_refuses_before_any_docker_operation(self):
        self.runtime.deadline = 0
        with self.assertRaises(ReleaseError):
            self.runtime.images()
        self.assertEqual(self.calls, [])

    def test_compose_must_not_change_sensitive_environment(self):
        self.runtime.images()
        original = self.docker
        def changed(layout, args, **kwargs):
            result = original(layout, args, **kwargs)
            if args[0] == 'compose' and '--no-interpolate' in args:
                model = json.loads(result)
                model['services']['internal-web-ui']['environment']['LIWAN_SHARED_PROXY_TOKEN'] = 'changed'
                return json.dumps(model)
            return result
        with patch.object(self.module, '_run', side_effect=changed):
            with self.assertRaises(ReleaseError):
                self.runtime.start(self.prepared)
        self.assertEqual(self.objects, {})

    def test_partial_create_failure_removes_exact_attempt_container(self):
        self.runtime.images()
        self.fail_create = True
        with self.assertRaises(ReleaseError):
            self.runtime.start(self.prepared)
        self.assertTrue(self.objects, 'caller must establish safe cleanup')
        self.runtime.discard()
        self.assertEqual(self.objects, {})
        self.assertFalse(any('down' in args or 'prune' in args for args, _ in self.calls))

    def test_runtime_checks_activity_without_repeating_full_capacity_sampling(self):
        def capacity_is_not_runtime_work():
            raise AssertionError('full capacity sampling would consume signed lifetime')
        self.guard.recheck = capacity_is_not_runtime_work
        self.runtime.images()
        self.runtime.start(self.prepared)

    def test_busy_inventory_refuses_before_candidate_pull(self):
        self.guard.busy = True
        with self.assertRaises(ReleaseError):
            self.runtime.images()
        self.assertFalse(any(args[0] == 'pull' for args, _ in self.calls))

    def test_mutated_admission_snapshot_cannot_authorize_a_new_host(self):
        self.guard._snapshot['permit']['tenant']['host'] = 'another.stg.liwanos.com'
        with self.assertRaises(ReleaseError):
            self.runtime.images()
        self.assertEqual(self.calls, [])

    def test_discard_refuses_after_the_caller_releases_admission_locks(self):
        self.runtime.images()
        self.runtime.start(self.prepared)
        self.guard._held = False
        with self.assertRaises(ReleaseError):
            self.runtime.discard()
        self.assertEqual(len(self.objects), 4)

    def test_total_discard_budget_stops_after_sixty_seconds_and_is_not_reset(self):
        self.runtime.images()
        self.runtime.start(self.prepared)
        self.runtime.cleanup_deadline = 1000.0
        clock = [10.0]
        original = self.docker
        def elapsed(layout, args, **kwargs):
            result = original(layout, args, **kwargs)
            if args[0] == 'rm':
                clock[0] = 71.0
            return result
        with patch.object(self.module.time, 'monotonic', side_effect=lambda: clock[0]), patch.object(self.module, '_run', side_effect=elapsed):
            with self.assertRaises(ReleaseError):
                self.runtime.discard()
            self.assertEqual(len(self.objects), 3)
            before_retry = len(self.calls)
            with self.assertRaises(ReleaseError):
                self.runtime.discard()
            self.assertEqual(len(self.calls), before_retry)
        self.assertFalse(self.runtime.finished)
        self.assertEqual(len(self.networks), 2)

    def test_shared_service_cleanup_deadline_wins_over_new_sixty_second_window(self):
        self.runtime.images()
        self.runtime.start(self.prepared)
        self.runtime.cleanup_deadline = 25.0
        clock = [10.0]
        deadlines = []
        original = self.docker
        def elapsed(layout, args, **kwargs):
            deadlines.append(kwargs.get('deadline'))
            result = original(layout, args, **kwargs)
            if args[0] == 'rm':
                clock[0] = 25.0
            return result
        with patch.object(self.module.time, 'monotonic', side_effect=lambda: clock[0]), patch.object(self.module, '_run', side_effect=elapsed):
            with self.assertRaises(ReleaseError):
                self.runtime.discard()
        self.assertTrue(deadlines)
        self.assertEqual(set(deadlines), {25.0})
        self.assertEqual(len(self.objects), 3)

    def test_expired_cleanup_deadline_refuses_before_capture_or_removal(self):
        self.runtime.images()
        self.runtime.start(self.prepared)
        self.runtime.cleanup_deadline = time.monotonic() - 1
        before = len(self.calls)
        with self.assertRaises(ReleaseError):
            self.runtime.discard()
        self.assertEqual(len(self.calls), before)
        self.assertEqual(len(self.objects), 4)


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.module = importlib.import_module('deploy.release.web_slot_runtime')
        self.layout = web_staging._Layout(Path('/unused-synthetic'))
        self.popen = subprocess.Popen
        self.observed = None

    def simulate(self, source):
        def spawn(args, **kwargs):
            self.observed = (args, copy.deepcopy(kwargs['env']))
            return self.popen([sys.executable, '-I', '-B', '-c', source], **kwargs)
        return patch.object(self.module.subprocess, 'Popen', side_effect=spawn)

    def test_transport_streams_secret_input_without_disk_argv_or_inherited_environment(self):
        with self.simulate("import sys; raw=sys.stdin.buffer.read(); sys.stdout.write(str(len(raw)))"):
            result = self.module._run(self.layout, ['compose', '--file', '-', 'config'], stdin='private-synthetic' * 1000)
        self.assertEqual(result, '17000')
        argv, env = self.observed
        self.assertEqual(argv[:5], ['/usr/bin/docker', '--config', '/unused-synthetic/run/liwan-release/staging-web/docker-config', '--host', 'unix:///var/run/docker.sock'])
        self.assertNotIn('private-synthetic', ' '.join(argv))
        self.assertEqual(set(env), {'PATH', 'LC_ALL', 'DOCKER_CONFIG', 'HOME'})

    def test_transport_refuses_unbounded_output_without_exposing_content(self):
        with self.simulate("import sys; sys.stdout.write('private-synthetic' * 100000)"):
            with self.assertRaises(ReleaseError) as caught:
                self.module._run(self.layout, ['version'])
        self.assertNotIn('private-synthetic', str(caught.exception))

    def test_expired_transport_deadline_never_starts_a_process(self):
        with self.simulate("raise RuntimeError('must not run')"):
            with self.assertRaises(ReleaseError):
                self.module._run(self.layout, ['version'], deadline=time.monotonic() - 1)
        self.assertIsNone(self.observed)


if __name__ == '__main__':
    unittest.main()
