"""Receiver tests have no network/daemon access; keys/config are disposable."""
from __future__ import annotations

import base64
import copy
from datetime import datetime, timezone
import importlib
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from deploy.ci.lib.web_checkout import load_source
from deploy.release import proof, web_delivery


class Receiver(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scratch = tempfile.TemporaryDirectory(prefix='liwan-receiver-test-')
        cls.root = Path(cls.scratch.name).resolve()
        cls.root.chmod(0o700)
        cls.private, cls.public = cls.root / 'private.pem', cls.root / 'public.pem'
        for args in [('genpkey', '-algorithm', 'ED25519', '-out', str(cls.private)),
                     ('pkey', '-in', str(cls.private), '-pubout', '-out', str(cls.public))]:
            subprocess.run(['openssl', *args], capture_output=True, timeout=5, check=True)
        cls.private.chmod(0o600)
        cls.config = cls.root / 'docker'
        cls.config.mkdir(mode=0o700)
        (cls.config / 'config.json').write_text('{"auths":{"ghcr.io":{"auth":"dGVzdDp0ZXN0"}}}')
        (cls.config / 'config.json').chmod(0o600)

    @classmethod
    def tearDownClass(cls):
        cls.scratch.cleanup()

    def setUp(self):
        self.module = self.api()
        self.at = 1_800_000_000
        self.evidence = {'source': {**load_source(), 'mainCommit': 'a' * 40},
                         'checkoutCommit': 'b' * 40,
                         'mainCi': {'runId': 102, 'attempt': 1, 'jobsSha256': 'c' * 64},
                         'webCi': {'runId': 101, 'attempt': 1, 'jobsSha256': 'd' * 64}}
        self.images = {'linux/amd64': 'ghcr.io/tariiq222/liwan-web@sha256:' + '1' * 64,
                       'linux/arm64': 'ghcr.io/tariiq222/liwan-web@sha256:' + '2' * 64}
        self.audience, self.run_id = 'e' * 64, 103
        self.repo = {'full_name': 'tariiq222/liwan', 'private': False}
        stamp = datetime.fromtimestamp(self.at - 60, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        self.row = {'id': 103, 'run_attempt': 1, 'workflow_id': 7,
                    'path': '.github/workflows/staging-web-publish.yml',
                    'head_sha': 'a' * 40, 'head_branch': 'main', 'event': 'workflow_dispatch',
                    'status': 'in_progress', 'conclusion': None, 'created_at': stamp,
                    'run_started_at': stamp, 'repository': self.repo, 'head_repository': self.repo}
        self.main = {'ref': 'refs/heads/main', 'object': {'type': 'commit', 'sha': 'a' * 40}}
        self.workflow = {'id': 7, 'path': self.row['path'], 'state': 'active'}
        self.listing = {'total_count': 1, 'workflow_runs': [self.row]}
        self.calls = []
        self.raw = self.issue()

    def api(self):
        try:
            return importlib.import_module('deploy.release.web_receiver')
        except ModuleNotFoundError:
            self.fail('server-side staging-web receiver is missing')

    def issue(self, **changes):
        args = dict(evidence=self.evidence, images=self.images, audience=self.audience,
                    run_id=self.run_id, issued_at=self.at, private_key=self.private)
        args.update(changes)
        return web_delivery.issue_delivery(**args)

    def transport(self, endpoint):
        self.calls.append(endpoint)
        if endpoint == 'git/ref/heads/main':
            return copy.deepcopy(self.main)
        if endpoint == 'actions/workflows/staging-web-publish.yml':
            return copy.deepcopy(self.workflow)
        if endpoint.startswith('actions/workflows/staging-web-publish.yml/runs?'):
            return copy.deepcopy(self.listing)
        if endpoint in ('actions/runs/103/attempts/1', 'actions/runs/104/attempts/1'):
            return {**copy.deepcopy(self.row), 'id': int(endpoint.split('/')[2])}
        raise AssertionError(endpoint)

    def receive(self, *, transport=None, **changes):
        args = dict(expected_evidence=self.evidence, audience=self.audience,
                    public_key=self.public, docker_config=self.config, now=lambda: self.at,
                    last_run_id=102)
        args.update(changes)
        with patch.object(self.module, 'Api', return_value=transport or self.transport), \
             patch.object(self.module, 'Registry') as registry:
            registry.return_value.delivery.return_value = self.raw
            registry.return_value.images.return_value = copy.deepcopy(self.images)
            return self.module.receive_delivery(**args)

    def refuse(self, **changes):
        with self.assertRaisesRegex(ValueError, '^web_receiver_refused$'):
            self.receive(**changes)

    def test_receives_signed_in_progress_or_successful_latest_run(self):
        for status, conclusion in [('in_progress', None), ('completed', 'success')]:
            self.row.update(status=status, conclusion=conclusion)
            payload = self.receive()
            self.assertEqual(payload, web_delivery.parse_delivery(self.raw))
        self.assertGreaterEqual(self.calls.count('git/ref/heads/main'), 4)
        listings = [call for call in self.calls if '/runs?' in call]
        self.assertTrue(all('branch=main&created=' in call and 'per_page=100' in call for call in listings))
        self.assertEqual(len(set(listings)), 1)

    def test_refuses_replay_and_malformed_sequence_before_registry(self):
        for last in [103, 104, -1, True, '102', 2 ** 53]:
            with self.subTest(last=last):
                self.refuse(last_run_id=last)

    def test_refuses_invalid_latest_run_identity_or_status(self):
        changes = [{'run_attempt': 2}, {'event': 'push'}, {'head_sha': 'b' * 40},
                   {'head_branch': 'other'}, {'workflow_id': 8}, {'path': 'wrong.yml'},
                   {'status': 'queued'}, {'status': 'completed', 'conclusion': 'failure'},
                   {'status': 'completed', 'conclusion': 'cancelled'},
                   {'status': 'in_progress', 'conclusion': 'success'},
                   {'id': True}, {'id': 2 ** 53}, {'created_at': 'bad'},
                   {'run_started_at': None}, {'repository': {**self.repo, 'private': True}},
                   {'head_repository': {'full_name': 'elsewhere/liwan', 'private': False}}]
        original = copy.deepcopy(self.row)
        for change in changes:
            with self.subTest(change=change):
                self.row.clear()
                self.row.update(original | change)
                self.refuse()

    def test_refuses_wrong_or_malformed_main(self):
        for main in [{}, {'ref': 'refs/heads/other', 'object': self.main['object']},
                     {'ref': 'refs/heads/main', 'object': {'type': 'commit', 'sha': 'b' * 40}}]:
            self.main = main
            self.refuse()

    def test_refuses_truncated_duplicate_ambiguous_and_superseding_runs(self):
        original = copy.deepcopy(self.listing)
        other = copy.deepcopy(self.row)
        for listing in [{}, {**original, 'total_count': 2}, {**original, 'total_count': True},
                        {'total_count': 0, 'workflow_runs': []},
                        {'total_count': 2, 'workflow_runs': [self.row, self.row]},
                        {'total_count': 2, 'workflow_runs': [self.row, {**other, 'id': 104}]},
                        {'total_count': 2, 'workflow_runs': [self.row, {**other, 'id': 104,
                         'created_at': '2027-01-15T08:01:00Z', 'status': 'queued'}]}]:
            with self.subTest(listing=listing):
                self.listing = listing
                self.refuse()

    def test_refuses_old_out_of_window_runs(self):
        self.row['created_at'] = self.row['run_started_at'] = '2020-01-01T00:00:00Z'
        self.refuse()

    def test_refuses_main_or_latest_run_change_during_registry_read(self):
        for change in ['main', 'publisher']:
            counters = {'main': 0, 'publisher': 0}
            def transport(endpoint):
                result = self.transport(endpoint)
                kind = 'main' if endpoint == 'git/ref/heads/main' else 'publisher' if '/runs?' in endpoint else None
                if kind:
                    counters[kind] += 1
                    if counters[kind] > 1 and kind == change:
                        if kind == 'main':
                            result['object']['sha'] = 'b' * 40
                        else:
                            result['workflow_runs'][0]['id'] = 104
                return result
            with self.subTest(change=change):
                self.refuse(transport=transport)

    def test_refuses_attempt_metadata_changed_from_listing(self):
        def transport(endpoint):
            result = self.transport(endpoint)
            if '/attempts/' in endpoint:
                result['status'], result['conclusion'] = 'completed', 'cancelled'
            return result
        self.refuse(transport=transport)

    def test_refuses_tampered_signature_expired_or_independently_wrong_digest(self):
        raw = self.raw
        self.raw = raw.replace(b'"audience":"e', b'"audience":"f', 1)
        self.refuse()
        self.raw = raw
        self.refuse(now=lambda: self.at + 900)
        self.images['linux/amd64'] = self.images['linux/amd64'][:-1] + '3'
        self.refuse()

    def test_refuses_signature_mismatch_with_unchanged_payload_and_pins(self):
        document = json.loads(self.raw)
        document['signature'] = base64.b64encode(b'\0' * 64).decode()
        self.raw = proof.canonical(document)
        self.refuse()

    def test_refuses_carrier_from_previous_publication_when_newer_run_is_ready(self):
        self.row['id'] = 104
        self.refuse()

    def test_uses_fresh_clock_after_rechecks(self):
        times = iter([self.at, self.at + 900])
        self.refuse(now=lambda: next(times))

    def test_sanitizes_transport_registry_and_verifier_failure(self):
        for target in ['Api', 'Registry', 'verify_delivery']:
            with self.subTest(target=target), \
                 patch.object(self.module, 'Api', return_value=self.transport) as api, \
                 patch.object(self.module, 'Registry') as registry, \
                 patch.object(self.module.web_delivery, 'verify_delivery') as verifier:
                registry.return_value.delivery.return_value = self.raw
                registry.return_value.images.return_value = copy.deepcopy(self.images)
                failure = {'Api': api, 'Registry': registry, 'verify_delivery': verifier}[target]
                failure.side_effect = OSError('private-secret')
                with self.assertRaisesRegex(ValueError, '^web_receiver_refused$'):
                    self.module.receive_delivery(expected_evidence=self.evidence, audience=self.audience,
                        public_key=self.public, docker_config=self.config, now=lambda: self.at, last_run_id=0)
                failure.assert_called_once()

    def test_refuses_tag_changes_and_wrong_registry_platform(self):
        original = copy.deepcopy(self.images)
        with patch.object(self.module, 'Api', return_value=self.transport), \
             patch.object(self.module, 'Registry') as registry:
            registry.return_value.delivery.return_value = self.raw
            registry.return_value.images.side_effect = [original, {**original, 'linux/amd64': 'changed'}]
            with self.assertRaisesRegex(ValueError, '^web_receiver_refused$'):
                self.module.receive_delivery(expected_evidence=self.evidence, audience=self.audience,
                    public_key=self.public, docker_config=self.config, now=lambda: self.at, last_run_id=0)

    def test_refuses_non_monotonic_run_metadata(self):
        older = {**self.row, 'id': 104, 'created_at':
                 datetime.fromtimestamp(self.at - 120, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}
        self.listing = {'total_count': 2, 'workflow_runs': [self.row, older]}
        self.refuse()

    def test_refuses_future_run_start(self):
        self.row['run_started_at'] = datetime.fromtimestamp(self.at + 1, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        self.refuse()

    def test_accepts_unsorted_complete_run_metadata_and_ignores_old_failed_attempts(self):
        older = {**self.row, 'id': 102, 'created_at':
                 datetime.fromtimestamp(self.at - 120, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                 'run_started_at': None, 'status': 'completed', 'conclusion': 'failure'}
        self.listing = {'total_count': 2, 'workflow_runs': [older, self.row]}
        self.assertEqual(self.receive(), web_delivery.parse_delivery(self.raw))


class RegistryReader(unittest.TestCase):
    def setUp(self):
        try:
            self.module = importlib.import_module('deploy.release.web_registry')
        except ModuleNotFoundError:
            self.fail('bounded shared registry reader is missing')
        self.scratch = tempfile.TemporaryDirectory(prefix='liwan-registry-test-')
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name).resolve()
        self.root.chmod(0o700)
        self.config = self.root / 'config.json'
        self.config.write_text('{"auths":{"ghcr.io":{"auth":"dGVzdDp0ZXN0"}}}')
        self.config.chmod(0o600)
        self.registry = self.module.Registry(self.root)
        self.tag = 'ghcr.io/tariiq222/liwan-release:staging-web-103'
        self.digest = 'sha256:' + '1' * 64
        self.raw = b'{"example":true}'
        self.commands = []
        self.archive = self.tar()
        self.descriptor = {'mediaType': 'application/vnd.oci.image.manifest.v1+json',
                           'digest': self.digest, 'size': 500}
        self.manifest = {'schemaVersion': 2, 'mediaType': self.descriptor['mediaType'],
                         'config': {'digest': 'sha256:' + 'c' * 64,
                                    'mediaType': 'application/vnd.oci.image.config.v1+json', 'size': 100},
                         'layers': [{'digest': 'sha256:' + 'b' * 64,
                                     'mediaType': 'application/vnd.oci.image.layer.v1.tar+gzip', 'size': 100}]}
        self.image = {'os': 'linux', 'architecture': 'amd64', 'config': {}}

    def tar(self, *, name='staging-web.json', kind=tarfile.REGTYPE, size=None, extra=False):
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode='w', format=tarfile.USTAR_FORMAT) as archive:
            info = tarfile.TarInfo(name)
            info.type, info.linkname = kind, 'elsewhere' if kind != tarfile.REGTYPE else ''
            info.size = len(self.raw) if size is None else size
            archive.addfile(info, io.BytesIO(self.raw.ljust(info.size, b'x')) if info.isreg() else None)
            if extra:
                more = tarfile.TarInfo('other')
                archive.addfile(more, io.BytesIO())
        return output.getvalue()

    def docker(self, arguments, **kwargs):
        self.commands.append(arguments)
        if arguments[:3] == ['buildx', 'imagetools', 'inspect']:
            if '--raw' in arguments:
                return json.dumps(self.manifest).encode()
            return json.dumps(self.image if '{{json .Image}}' in arguments else self.descriptor).encode()
        if arguments[0] == 'create':
            return ('a' * 64 + '\n').encode()
        if arguments[0] == 'cp':
            return self.archive
        if arguments[0] == 'rm':
            return b''
        raise AssertionError(arguments)

    def test_reads_one_regular_file_without_starting_and_removes_volumes(self):
        with patch.object(self.registry, '_docker', side_effect=self.docker):
            self.assertEqual(self.registry.delivery(103), self.raw)
        create = next(command for command in self.commands if command[0] == 'create')
        self.assertIn('--network=none', create)
        self.assertIn('--pull=always', create)
        self.assertIn('--read-only', create)
        self.assertIn(self.tag.split(':staging')[0] + '@' + self.digest, create)
        self.assertTrue(any(command[:3] == ['rm', '--force', '--volumes'] for command in self.commands))
        self.assertFalse(any(command[0] in ['start', 'run', 'pull'] for command in self.commands))

    def test_cleans_named_container_after_ambiguous_create_or_copy_failure(self):
        for fail in ['create', 'cp']:
            self.commands.clear()
            def docker(arguments, **kwargs):
                result = self.docker(arguments, **kwargs)
                if arguments[0] == fail:
                    raise ValueError('secret command error')
                return result
            with self.subTest(fail=fail), patch.object(self.registry, '_docker', side_effect=docker):
                with self.assertRaisesRegex(ValueError, '^web_registry_refused$'):
                    self.registry.delivery(103)
            self.assertEqual(self.commands[-1][:3], ['rm', '--force', '--volumes'])

    def test_refuses_cleanup_failure(self):
        def docker(arguments, **kwargs):
            if arguments[0] == 'rm':
                raise ValueError('secret cleanup error')
            return self.docker(arguments, **kwargs)
        with patch.object(self.registry, '_docker', side_effect=docker):
            with self.assertRaisesRegex(ValueError, '^web_registry_refused$'):
                self.registry.delivery(103)

    def test_refuses_unsafe_oversized_duplicate_or_trailing_archives(self):
        variants = [dict(name='../staging-web.json'), dict(name='/staging-web.json'),
                    dict(name='./staging-web.json'), dict(kind=tarfile.SYMTYPE),
                    dict(kind=tarfile.LNKTYPE), dict(kind=tarfile.DIRTYPE),
                    dict(size=32769), dict(extra=True)]
        for change in variants:
            self.archive = self.tar(**change)
            with self.subTest(change=change), patch.object(self.registry, '_docker', side_effect=self.docker):
                with self.assertRaisesRegex(ValueError, '^web_registry_refused$'):
                    self.registry.delivery(103)
        for archive in [b'not tar', self.tar() + b'evil', self.tar() + self.tar()]:
            self.archive = archive
            with patch.object(self.registry, '_docker', side_effect=self.docker):
                with self.assertRaisesRegex(ValueError, '^web_registry_refused$'):
                    self.registry.delivery(103)

    def test_refuses_carrier_declared_volumes_and_wrong_platform(self):
        for image in [{'os': 'linux', 'architecture': 'arm64', 'config': {}},
                      {'os': 'linux', 'architecture': 'amd64', 'config': {'Volumes': {'/tmp': {}}}}]:
            self.image = image
            with patch.object(self.registry, '_docker', side_effect=self.docker):
                with self.assertRaisesRegex(ValueError, '^web_registry_refused$'):
                    self.registry.delivery(103)
            self.assertFalse(any(command[0] == 'create' for command in self.commands))

    def test_requires_plain_manifest_exact_digest_and_independent_platform(self):
        self.tag = 'ghcr.io/tariiq222/liwan-web:staging-web-103-amd64'
        with patch.object(self.registry, '_docker', side_effect=self.docker):
            identity = self.registry.image_identity(self.tag)
        self.assertEqual(identity, {'platform': 'linux/amd64', 'imageId': 'sha256:' + 'c' * 64})
        self.manifest['manifests'] = []
        with patch.object(self.registry, '_docker', side_effect=self.docker):
            with self.assertRaisesRegex(ValueError, '^web_registry_refused$'):
                self.registry.image_identity(self.tag)

    def test_rejects_multi_manifest_or_malformed_registry_descriptor(self):
        for descriptor in [[], {}, {**self.descriptor, 'digest': 'sha256:bad'},
                           {**self.descriptor, 'mediaType': 'application/vnd.oci.image.index.v1+json'},
                           {**self.descriptor, 'size': True}]:
            self.descriptor = descriptor
            with patch.object(self.registry, '_docker', side_effect=self.docker):
                with self.assertRaisesRegex(ValueError, '^web_registry_refused$'):
                    self.registry.digest(self.tag)

    def test_rejects_unpinned_refs_and_expected_carrier_digest_mismatch(self):
        with patch.object(self.registry, '_docker', side_effect=self.docker):
            for reference in ['other.io/a:b', 'ghcr.io/tariiq222/liwan-web:latest',
                              'ghcr.io/tariiq222/liwan-web:staging-web-103-amd64;bad']:
                with self.assertRaisesRegex(ValueError, '^web_registry_refused$'):
                    self.registry.digest(reference)
            with self.assertRaisesRegex(ValueError, '^web_registry_refused$'):
                self.registry.delivery(103, expected_digest='sha256:' + '2' * 64)

    def test_independently_reads_both_platforms_without_application_pull(self):
        def docker(arguments, **kwargs):
            arm = any('-arm64' in arg or ('@sha256:' + '2' * 64) in arg for arg in arguments)
            result = self.docker(arguments, **kwargs)
            if arguments[:3] == ['buildx', 'imagetools', 'inspect']:
                data = json.loads(result)
                if '{{json .Manifest}}' in arguments:
                    data['digest'] = 'sha256:' + ('2' if arm else '1') * 64
                if '{{json .Image}}' in arguments:
                    data['architecture'] = 'arm64' if arm else 'amd64'
                return json.dumps(data).encode()
            return result
        with patch.object(self.registry, '_docker', side_effect=docker):
            images = self.registry.images(103)
        self.assertEqual(images, {'linux/amd64': 'ghcr.io/tariiq222/liwan-web@sha256:' + '1' * 64,
                                 'linux/arm64': 'ghcr.io/tariiq222/liwan-web@sha256:' + '2' * 64})
        self.assertTrue(all(command[0] == 'buildx' for command in self.commands))
        with patch.object(self.registry, '_docker', side_effect=self.docker):
            with self.assertRaisesRegex(ValueError, '^web_registry_refused$'):
                self.registry.images(103)

    def test_refuses_foreign_descriptors_and_oversized_or_multilayer_carrier(self):
        original = copy.deepcopy(self.manifest)
        changes = [('config', 'urls', ['https://elsewhere/config']),
                   ('layers', 'mediaType', 'application/vnd.docker.image.rootfs.foreign.diff.tar.gzip'),
                   ('layers', 'size', 65537)]
        for location, key, value in changes:
            self.manifest = copy.deepcopy(original)
            target = self.manifest[location][0] if location == 'layers' else self.manifest[location]
            target[key] = value
            with self.subTest(location=location, key=key), patch.object(self.registry, '_docker', side_effect=self.docker):
                with self.assertRaisesRegex(ValueError, '^web_registry_refused$'):
                    self.registry.delivery(103)
        self.manifest = copy.deepcopy(original)
        self.manifest['layers'] *= 2
        with patch.object(self.registry, '_docker', side_effect=self.docker):
            with self.assertRaisesRegex(ValueError, '^web_registry_refused$'):
                self.registry.delivery(103)

    def test_refuses_helpers_context_other_registries_or_unsafe_config_modes(self):
        for config in [{'credsStore': 'helper'}, {'auths': {}, 'currentContext': 'remote'},
                       {'auths': {'elsewhere.io': {'auth': 'abc'}}}]:
            self.config.write_text(json.dumps(config))
            with self.assertRaisesRegex(ValueError, '^web_registry_refused$'):
                self.module.Registry(self.root)
        self.config.write_text('{"auths":{"ghcr.io":{"auth":"dGVzdDp0ZXN0"}}}')
        self.config.chmod(0o644)
        with self.assertRaisesRegex(ValueError, '^web_registry_refused$'):
            self.module.Registry(self.root)

class HttpBoundary(unittest.TestCase):
    def setUp(self):
        self.module = importlib.import_module('deploy.release.web_receiver')
        self.endpoint = 'git/ref/heads/main'
        self.headers = {}
        self.status = 200
        self.body = b'{"example":true}'
        self.requested = []
        owner = self
        class Connection:
            sock = None
            def __init__(self, host, *, timeout):
                owner.requested.append((host, timeout))
            def request(self, method, path, headers):
                owner.requested.append((method, path, headers))
            def getresponse(self):
                self.stream = io.BytesIO(owner.body)
                self.status = owner.status
                return self
            def getheader(self, key, default=None):
                return owner.headers.get(key, default)
            def read1(self, size):
                return self.stream.read(size)
            def close(self):
                owner.requested.append('closed')
        self.connection = patch.object(self.module.http.client, 'HTTPSConnection', Connection)
        self.connection.start()
        self.addCleanup(self.connection.stop)

    def test_fixed_origin_get_uses_no_authorization_and_closes(self):
        with patch.dict(os.environ, {'GH_TOKEN': 'should-not-be-used', 'HTTPS_PROXY': 'not-used'}):
            self.assertEqual(self.module.Api()(self.endpoint), {'example': True})
        self.assertEqual(self.requested[0], ('api.github.com', 10))
        self.assertEqual(self.requested[1][0:2], ('GET', '/repos/tariiq222/liwan/git/ref/heads/main'))
        self.assertNotIn('Authorization', self.requested[1][2])
        self.assertEqual(self.requested[-1], 'closed')

    def test_refuses_redirect_truncation_compression_and_pagination(self):
        for status, headers in [(302, {}), (403, {}), (200, {'Content-Encoding': 'gzip'}),
                (200, {'Link': '<https://evil/next>; rel="next"'}),
                (200, {'Content-Length': str(len(self.body) + 1)}),
                (200, {'Content-Length': '999999999'}), (200, {'Content-Length': 'bad'})]:
            self.status, self.headers = status, headers
            with self.subTest(status=status, headers=headers):
                with self.assertRaisesRegex(ValueError, '^web_receiver_refused$'):
                    self.module.Api()(self.endpoint)
            self.assertEqual(self.requested[-1], 'closed')

    def test_refuses_oversized_duplicate_and_non_json_response(self):
        for body in [b'x' * (self.module.MAX_RESPONSE + 1), b'{"a":1,"a":2}', b'{"a":NaN}', b'not JSON']:
            self.body = body
            with self.assertRaisesRegex(ValueError, '^web_receiver_refused$'):
                self.module.Api()(self.endpoint)

    def test_refuses_arbitrary_endpoint_without_connection(self):
        for endpoint in ['https://evil/a', 'git/ref/heads/other', 'actions/runs/1/attempts/2']:
            with self.assertRaisesRegex(ValueError, '^web_receiver_refused$'):
                self.module.Api()(endpoint)
        self.assertEqual(self.requested, [])


class DockerBoundary(unittest.TestCase):
    def setUp(self):
        self.module = importlib.import_module('deploy.release.web_registry')
        self.registry = object.__new__(self.module.Registry)
        self.registry.config = '/operator/private/config'

    def command(self, script, *, limit=1024):
        original = subprocess.Popen
        captured = []
        def popen(arguments, **kwargs):
            captured.append((arguments, kwargs))
            import sys
            return original([sys.executable, '-c', script], **kwargs)
        with patch.object(self.module.subprocess, 'Popen', side_effect=popen):
            result = self.registry._docker(['test-double'], limit=limit)
        return result, captured

    def test_bounded_local_child_uses_fixed_cli_socket_and_clean_environment(self):
        with patch.dict(os.environ, {'UNRELATED_SECRET': 'must-not-reach-child'}):
            raw, captured = self.command('import os; print("UNRELATED_SECRET" not in os.environ)')
        self.assertEqual(raw, b'True\n')
        argv, options = captured[0]
        self.assertEqual(argv[:5], ['/usr/bin/docker', '--config', self.registry.config,
                                   '--host', 'unix:///var/run/docker.sock'])
        self.assertEqual(set(options['env']), {'PATH', 'HOME', 'LC_ALL', 'DOCKER_CONFIG'})
        self.assertTrue(options['start_new_session'])

    def test_successful_create_stdout_excludes_stderr_pull_progress(self):
        raw, captured = self.command(
            'import sys; sys.stderr.write("Pulling carrier layer\\n"); '
            'sys.stdout.write("a" * 64 + "\\n")')
        self.assertEqual(raw, b'a' * 64 + b'\n')
        self.assertEqual(captured[0][1]['stderr'], subprocess.DEVNULL)

    def test_binary_stdout_is_preserved_while_stderr_is_discarded(self):
        raw, _ = self.command(
            'import sys; sys.stderr.write("copy progress\\n"); '
            'sys.stdout.buffer.write(bytes(range(256)))')
        self.assertEqual(raw, bytes(range(256)))

    def test_stderr_failure_and_timeout_still_refuse(self):
        with self.assertRaisesRegex(ValueError, '^web_registry_refused$'):
            self.command('import sys; sys.stdout.write("a" * 64 + "\\n"); '
                         'sys.stderr.write("synthetic private diagnostic\\n"); sys.exit(17)')
        with patch.object(self.module, 'COMMAND_TIMEOUT', 0.05):
            with self.assertRaisesRegex(ValueError, '^web_registry_refused$'):
                self.command('import sys, time; sys.stderr.write("pull progress\\n"); '
                             'sys.stderr.flush(); time.sleep(10)')

    def test_refuses_child_failure_excess_output_and_timeout(self):
        for script, limit in [('raise SystemExit(1)', 1024), ('print("x" * 2048)', 1024)]:
            with self.assertRaisesRegex(ValueError, '^web_registry_refused$'):
                self.command(script, limit=limit)
        with patch.object(self.module, 'COMMAND_TIMEOUT', 0.05):
            with self.assertRaisesRegex(ValueError, '^web_registry_refused$'):
                self.command('import time; time.sleep(10)')


if __name__ == '__main__':
    unittest.main()
