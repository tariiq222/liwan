from __future__ import annotations

import hashlib
import http.client
import inspect
import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest import mock

from deploy.release.common import ReleaseError
from deploy.release.web_staging import _Layout
from deploy.release import web_route_probe


HOST = 'internal.stg.liwanos.com'
GENERATION = '/_nuxt/builds/latest.json'
ASSETS = {'original': '/_nuxt/entry.aaaaaaaa.js', 'candidate': '/_nuxt/entry.bbbbbbbb.js'}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


class RouteProbeTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.layout = _Layout(root=Path(self.folder.name), owner=os.getuid())
        self.layout.operator.mkdir(parents=True)
        self.bundle = self.layout.operator / 'prepared' / '31'
        self.bundle.mkdir(parents=True)
        self.edge = self.layout.path('/var/lib/openship/edge/sites-enabled')
        self.edge.mkdir(parents=True)
        self.bodies = {
            'original': {ASSETS['original']: b'old javascript', GENERATION: b'{"id":"old"}'},
            'candidate': {ASSETS['candidate']: b'new javascript', GENERATION: b'{"id":"new"}'},
        }
        self.bodies['candidate'][ASSETS['original']] = b'old javascript'
        self.bodies['recovery'] = {**self.bodies['original'], **{ASSETS['candidate']: b'new javascript'}}
        self.active = 'original'
        self.unaffected = b'original favicon'
        artifacts = {}
        for name, domain, target in (
                ('exact', HOST, 'http://127.0.0.1:18180'),
                ('apex', 'stg.liwanos.com', 'http://127.0.0.1:18080'),
                ('wildcard', '*.stg.liwanos.com', 'http://127.0.0.1:18080')):
            stem = domain.replace('*', '').replace('.', '-')
            artifacts[name] = {}
            route = {'domain': domain, 'tls': True, 'terminatesTlsLocally': True, 'targetUrl': target,
                     'proxy': {'clientMaxBodySize': '256m', 'clientBodyTimeout': '600s',
                               'proxyRequestBuffering': False, 'proxyReadTimeout': '600s', 'proxySendTimeout': '600s'},
                     'protection': None, 'edgePages': None}
            for kind, raw in (('route', json.dumps(route).encode()), ('conf', b'operator-reviewed-generated-conf-' + name.encode())):
                path = self.edge / (stem + ('.route.json' if kind == 'route' else '.conf'))
                path.write_bytes(raw)
                info = path.stat()
                artifacts[name][kind] = {'sha256': digest(raw), 'device': info.st_dev, 'inode': info.st_ino}
        self.proof = {'schemaVersion': 1, 'host': HOST, 'artifacts': artifacts, 'unaffectedSha256': digest(self.unaffected)}
        for version in ('original', 'candidate'):
            self.proof[version] = {'asset': {'path': ASSETS[version], 'sha256': digest(self.bodies[version][ASSETS[version]])},
                                   'generationSha256': digest(self.bodies[version][GENERATION])}
        self.policy = {'host': HOST, 'artifacts': artifacts, 'originalGenerationSha256': digest(self.bodies['original'][GENERATION]), 'unaffectedSha256': digest(self.unaffected)}
        policy_path = self.layout.operator / 'origin-policy.json'
        policy_path.write_text(json.dumps(self.policy))
        policy_path.chmod(0o600)
        self.save()

    def save(self):
        path = self.bundle / 'route-proof.json'
        path.write_text(json.dumps(self.proof))
        path.chmod(0o600)

    def get(self, host, port, path, *, tls):
        self.assertIn(port, (443, 18080, 18181, 18182))
        self.assertEqual(tls, port == 443)
        if host == 'app.stg.liwanos.com':
            self.assertEqual(path, '/favicon.ico')
            return self.unaffected
        self.assertEqual(host, self.proof['host'])
        version = self.active if tls else ('original' if port == 18080 else 'recovery' if port == 18182 else 'candidate')
        return self.bodies[version][path]

    def probe(self, phase='before', **kwargs):
        return web_route_probe.RouteProbe(self.layout, kwargs.pop('host', HOST), run_id=31, get=kwargs.pop('get', self.get))(phase)

    def test_apex_root_is_never_used_as_an_unaffected_health_proof(self):
        def get(host, port, path, *, tls):
            if host == 'stg.liwanos.com':
                raise AssertionError('apex intentionally refuses tenant-boundary requests')
            if host == 'app.stg.liwanos.com':
                return self.unaffected
            return self.get(host, port, path, tls=tls)
        probe = web_route_probe.RouteProbe(self.layout, HOST, run_id=31, get=get)
        probe.origin(self.policy)
        self.assertIsNone(probe('before'))

    def test_origin_policy_proves_original_before_any_candidate_exists(self):
        calls = []
        def get(host, port, path, *, tls):
            calls.append(port)
            self.assertNotEqual(port, 18181)
            return self.get(host, port, path, tls=tls)
        self.assertIn('run_id', inspect.signature(web_route_probe.RouteProbe).parameters, 'run-bound route proof is missing')
        probe = web_route_probe.RouteProbe(self.layout, HOST, run_id=31, get=get)
        probe.origin(self.policy)
        self.assertEqual(calls, [18080, 443, 18080, 443])

    def test_unapproved_artifact_repin_cannot_grant_route_authority(self):
        path = self.edge / 'stg-liwanos-com.conf'
        path.write_bytes(b'unapproved conf')
        self.proof['artifacts']['apex']['conf']['sha256'] = digest(path.read_bytes())
        self.save()
        with self.assertRaises(ReleaseError):
            self.probe()

    def test_original_candidate_and_restored_must_match_the_active_origin(self):
        self.assertIsNone(self.probe())
        self.active = 'candidate'
        self.assertIsNone(self.probe('after'))
        self.active = 'recovery'
        self.assertIsNone(self.probe('restored'))

    def test_retained_candidate_assets_do_not_prove_candidate_generation(self):
        self.bodies['original'][ASSETS['candidate']] = self.bodies['candidate'][ASSETS['candidate']]
        with self.assertRaises(ReleaseError):
            self.probe('after')

    def test_wrong_direct_candidate_generation_refuses_before_switch(self):
        self.bodies['candidate'][GENERATION] = self.bodies['original'][GENERATION]
        with self.assertRaises(ReleaseError):
            self.probe()

    def test_candidate_must_preserve_original_asset_for_existing_clients(self):
        self.bodies['candidate'][ASSETS['original']] = b'changed original javascript'
        with self.assertRaises(ReleaseError):
            self.probe()

    def test_active_candidate_must_preserve_original_asset_after_switch(self):
        self.active = 'candidate'
        def get(host, port, path, *, tls):
            if host == HOST and tls and path == ASSETS['original']:
                return b'not retained'
            return self.get(host, port, path, tls=tls)
        with self.assertRaises(ReleaseError):
            self.probe('after', get=get)

    def test_missing_or_equal_generation_discriminator_refuses(self):
        for value in (None, self.proof['original']['generationSha256']):
            with self.subTest(value=value):
                self.proof['candidate']['generationSha256'] = value
                self.save()
                with self.assertRaises(ReleaseError):
                    self.probe()

    def test_unrelated_staging_host_must_still_match_original_origin(self):
        def get(host, port, path, *, tls):
            if host == 'app.stg.liwanos.com' and tls:
                return b'changed staging'
            return self.get(host, port, path, tls=tls)
        with self.assertRaises(ReleaseError):
            self.probe(get=get)

    def test_changed_route_or_generated_conf_refuses(self):
        for suffix in ('.route.json', '.conf'):
            path = self.edge / ('internal-stg-liwanos-com' + suffix)
            original = path.read_bytes()
            path.write_bytes(b'changed')
            with self.assertRaises(ReleaseError):
                self.probe()
            path.write_bytes(original)

    def test_replaced_pinned_file_with_identical_bytes_refuses(self):
        path = self.edge / 'stg-liwanos-com.conf'
        replacement = path.with_suffix('.replacement')
        replacement.write_bytes(path.read_bytes())
        replacement.replace(path)
        with self.assertRaises(ReleaseError):
            self.probe()

    def test_even_rehashed_sidecar_cannot_change_wildcard_target_or_policy(self):
        path = self.edge / '-stg-liwanos-com.route.json'
        route = json.loads(path.read_text())
        route['targetUrl'] = 'http://127.0.0.1:18180'
        path.write_text(json.dumps(route))
        self.proof['artifacts']['wildcard']['route']['sha256'] = digest(path.read_bytes())
        self.save()
        with self.assertRaises(ReleaseError):
            self.probe()

    def test_untrusted_proof_or_symlink_refuses(self):
        path = self.bundle / 'route-proof.json'
        path.chmod(0o666)
        with self.assertRaises(ReleaseError):
            self.probe()
        path.chmod(0o600)
        conf = self.edge / 'stg-liwanos-com.conf'
        target = self.edge / 'other.conf'
        conf.rename(target)
        conf.symlink_to(target)
        with self.assertRaises(ReleaseError):
            self.probe()

    def test_reserved_multilevel_and_non_guard_host_refuse(self):
        for host in ('app.stg.liwanos.com', 'demo.stg.liwanos.com', 'demo-a.stg.liwanos.com',
                     'r-a.stg.liwanos.com', 'restore.stg.liwanos.com', 'admin.stg.liwanos.com',
                     'a.b.stg.liwanos.com', 'other.stg.liwanos.com'):
            with self.subTest(host=host), self.assertRaises(ReleaseError):
                self.probe(host=host)

    def test_non_immutable_or_same_asset_and_unknown_phase_refuse(self):
        for path in ('https://example.org/a.js', '/_nuxt/a.js?x=1', '/login', ASSETS['original']):
            self.proof['candidate']['asset']['path'] = path
            self.save()
            with self.subTest(path=path), self.assertRaises(ReleaseError):
                self.probe()
        with self.assertRaises(ReleaseError):
            self.probe('unknown')

    def test_actual_hash_only_nuxt_names_are_probed_with_pinned_bytes(self):
        for path in ('/_nuxt/Abc12345.js', '/_nuxt/0123456789abcdef.js'):
            with self.subTest(path=path):
                self.proof['candidate']['asset']['path'] = path
                self.bodies['candidate'][path] = b'new javascript'
                self.bodies['recovery'][path] = b'new javascript'
                self.save()
                self.assertIsNone(self.probe())
                self.active = 'candidate'
                self.assertIsNone(self.probe('after'))
                self.active = 'original'

    def test_paths_outside_precise_immutable_nuxt_javascript_shape_refuse(self):
        for path in ('/_nuxt/entry.ABCDEFGHI.js', '/_nuxt/entry.abcdefghi.js', '/_nuxt/short.js',
                     '/_nuxt/Abc12345.mjs', '/_nuxt/Abc12345.css', '/_nuxt/builds/latest.json',
                     '/_nuxt/sub/Abc12345.js', '/_nuxt/../Abc12345.js', '/_nuxt/%41bc12345.js',
                     '/_nuxt//Abc12345.js', '/_nuxt/Abc12345.js?x=1', '/_nuxt/Abc12345.js#x',
                     '/other/Abc12345.js', '/_nuxt/Abc12345.js.br'):
            self.proof['candidate']['asset']['path'] = path
            self.bodies['candidate'][path] = b'new javascript'
            self.save()
            with self.subTest(path=path), self.assertRaises(ReleaseError):
                self.probe()

    def test_non_injective_repeated_hyphen_host_cannot_select_a_lookalike_file(self):
        host = 'internal--blue.stg.liwanos.com'
        self.proof['host'] = host
        for kind, suffix in (('route', '.route.json'), ('conf', '.conf')):
            old = self.edge / ('internal-stg-liwanos-com' + suffix)
            path = self.edge / ('internal--blue-stg-liwanos-com' + suffix)
            old.rename(path)
            if kind == 'route':
                value = json.loads(path.read_text())
                value['domain'] = host
                path.write_text(json.dumps(value))
            info = path.stat()
            self.proof['artifacts']['exact'][kind] = {'sha256': digest(path.read_bytes()),
                                                     'device': info.st_dev, 'inode': info.st_ino}
        self.save()
        with self.assertRaises(ReleaseError):
            self.probe(host=host)

    def test_same_slug_sidecar_for_another_domain_refuses_even_if_repinned(self):
        path = self.edge / 'internal-stg-liwanos-com.route.json'
        value = json.loads(path.read_text())
        value['domain'] = 'internal-stg.liwanos.com'
        path.write_text(json.dumps(value))
        self.proof['artifacts']['exact']['route']['sha256'] = digest(path.read_bytes())
        self.save()
        with self.assertRaises(ReleaseError):
            self.probe()

    def test_network_failure_is_a_closed_refusal(self):
        def failed(*args, **kwargs):
            raise TimeoutError('not included in public error')
        with self.assertRaisesRegex(ReleaseError, 'web_route_probe_refused'):
            self.probe(get=failed)

    def test_restored_original_is_provable_when_failed_candidate_is_unreachable(self):
        self.active = 'recovery'
        def get(host, port, path, *, tls):
            if port == 18181:
                raise ConnectionRefusedError('failed candidate')
            return self.get(host, port, path, tls=tls)
        self.assertIsNone(self.probe('restored', get=get))
        with self.assertRaises(ReleaseError):
            self.probe('before', get=get)

    def test_recovery_must_serve_both_generations_without_candidate(self):
        self.active = 'recovery'
        def get(host, port, path, *, tls):
            if port == 18181:
                raise ConnectionRefusedError('candidate unavailable')
            return self.get(host, port, path, tls=tls)
        self.assertIsNone(self.probe('recovery', get=get))
        self.assertIsNone(self.probe('restored', get=get))
        del self.bodies['recovery'][ASSETS['candidate']]
        with self.assertRaises(ReleaseError):
            self.probe('restored', get=get)

    def test_direct_original_alone_cannot_prove_post_exposure_recovery(self):
        with self.assertRaises(ReleaseError):
            self.probe('restored')
        self.assertIsNone(self.probe('unexposed'))
        self.assertIsNone(self.probe('original'))

    def test_proof_changed_during_probe_refuses(self):
        def get(host, port, path, *, tls):
            body = self.get(host, port, path, tls=tls)
            self.proof['unaffectedSha256'] = 'a' * 64
            self.save()
            return body
        with self.assertRaises(ReleaseError):
            self.probe(get=get)

    def test_unreviewed_evidence_fields_and_duplicate_keys_refuse(self):
        self.proof['url'] = 'https://example.org/'
        self.save()
        with self.assertRaises(ReleaseError):
            self.probe()
        path = self.bundle / 'route-proof.json'
        path.write_bytes(b'{"schemaVersion":1,"schemaVersion":1}')
        with self.assertRaises(ReleaseError):
            self.probe()


class LoopbackTransportTest(unittest.TestCase):
    def answer(self, response, *, tls=False):
        client, server = socket.socketpair()
        self.addCleanup(client.close)
        self.addCleanup(server.close)
        server.sendall(response)
        server.shutdown(socket.SHUT_WR)
        context = mock.Mock()
        context.wrap_socket.return_value = client
        with mock.patch.object(web_route_probe.socket, 'create_connection', return_value=client) as connect, \
                mock.patch.object(web_route_probe.ssl, 'create_default_context', return_value=context):
            body = web_route_probe._get(HOST, 443 if tls else 18080, GENERATION, tls=tls)
        request = server.recv(4096)
        return body, request, connect.call_args, context.wrap_socket.call_args

    def test_fixed_loopback_request_preserves_host_and_tls_sni_without_credentials(self):
        body, request, connect, wrap = self.answer(b'HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nnew', tls=True)
        self.assertEqual(body, b'new')
        self.assertEqual(connect.args[0], ('127.0.0.1', 443))
        self.assertEqual(wrap.kwargs, {'server_hostname': HOST})
        self.assertEqual(request, b'GET /_nuxt/builds/latest.json HTTP/1.1\r\nHost: internal.stg.liwanos.com\r\n'
                                 b'Accept-Encoding: identity\r\nConnection: close\r\n\r\n')

    def test_redirect_error_truncated_encoded_and_oversized_answers_refuse(self):
        responses = (
            b'HTTP/1.1 302 Found\r\nLocation: https://example.org/\r\nContent-Length: 1\r\n\r\nx',
            b'HTTP/1.1 503 Unavailable\r\nContent-Length: 1\r\n\r\nx',
            b'HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nx',
            b'HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nContent-Length: 1\r\n\r\nx',
            b'HTTP/1.1 200 OK\r\nContent-Length: 2097153\r\n\r\nx',
        )
        for response in responses:
            with self.subTest(response=response), self.assertRaises((ReleaseError, http.client.HTTPException)):
                self.answer(response)


if __name__ == '__main__':
    unittest.main()
