"""Isolated web handover contracts; no host or external service."""
import copy
import gzip
import importlib
import json
import os
import random
import shutil
import subprocess
from pathlib import Path
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import unittest
from unittest.mock import patch

from deploy.release.common import Lock, ReleaseError, write_json
from deploy.shared.assets import publish_assets


def manifest(release, web):
    return {
        'releaseId': release, 'liwanCommit': web * 40, 'odooCommit': 'a' * 40,
        'images': {'odoo': 'lab/odoo@sha256:' + 'a' * 64, 'web': 'lab/web@sha256:' + web * 64},
        'assetsId': release, 'moduleVersions': {'liwan_core': '19.0.1.0.0'},
        'upgradeModules': [], 'installModules': [], 'mode': 'online', 'affectedServices': ['web'],
        'aiStateVersion': 'ai1',
        'compatibilityEvidence': {'reviewer': 'lab_reviewer', 'reference': 'lab_review',
                                  'apiCompatible': True, 'sessionCompatible': True,
                                  'concurrentWritesCompatible': True, 'jobsCompatible': True},
        'rollbackPolicy': {'oldWritesCompatible': True},
    }


class WebHandover(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix='liwan-web-handover-')
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name).resolve()
        (self.root / '.web-handover-lab').write_text('isolated-loopback-only\n')
        self.tenant = {'tenantId': 'tenant_a', 'host': 'a.example.test', 'database': 'db_a',
                       'filestore': 'db_a', 'enabled': True, 'registryRevision': 1}
        self.source, self.target = manifest('r1', 'b'), manifest('r2', 'c')
        self.route = {'schemaVersion': 1, 'tenantId': 'tenant_a', 'identityRevision': 1,
                      'routeRevision': 1, 'fence': 1, 'releaseId': 'r1', 'poolId': 'blue', 'state': 'serving'}
        self.pools = {'schemaVersion': 1, 'pools': {
            name: {'poolId': name, 'releaseId': release, 'odooUrl': 'http://127.0.0.1:19001',
                   'webUrl': f'http://127.0.0.1:{port}', 'wsUrl': 'http://127.0.0.1:19001'}
            for name, release, port in [('blue', 'r1', 19002), ('green', 'r2', 19003)]}}
        self.probe_modes = {}
        self.probe_requests = []
        for pool_id, release_id in [('blue', 'r1'), ('green', 'r2')]:
            self.pools['pools'][pool_id]['webUrl'] = self.probe_server(pool_id, release_id)
            public = self.root / ('public-' + release_id)
            (public / '_nuxt').mkdir(parents=True)
            (public / '_nuxt' / (release_id + '.abcdefgh.js')).write_text('synthetic ' + release_id)
            publish_assets(str(public), str(self.root / 'assets'), release_id)
        self.registry = {'schemaVersion': 1, 'snapshotRevision': 1, 'targets': [self.tenant]}
        write_json(self.root / 'registry.json', self.registry)
        write_json(self.root / 'pools.json', self.pools)
        write_json(self.root / 'tenant_a.json', self.route)

    def probe_server(self, pool_id, release_id):
        root, modes, requests = self.root, self.probe_modes, self.probe_requests
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                if self.path != '/.well-known/liwan-web-readiness':
                    self.send_error(404)
                    return
                fixture = json.loads((root / '.web-readiness-session.json').read_text())
                length = self.headers.get('Content-Length', '')
                if not length.isascii() or not length.isdigit() or not 0 < int(length) <= 128:
                    self.send_error(400)
                    return
                body = self.rfile.read(int(length))
                requests.append({'headers': dict(self.headers), 'body': body, 'challenge': fixture['challenge']})
                if (self.headers.get('Content-Type') != 'application/json'
                        or self.headers.get('Transfer-Encoding') is not None
                        or any(name.lower().startswith(('x-liwan-', 'x-odoo-', 'x-openerp-')) for name in self.headers)
                        or len(body) != int(length)
                        or json.loads(body) != {'challenge': fixture['challenge']}):
                    self.send_error(400)
                    return
                mode = modes.get(pool_id)
                if mode == 'hang':
                    time.sleep(2.2)
                    return
                if mode == 'redirect':
                    self.send_response(302)
                    self.send_header('Location', 'http://127.0.0.1:1/')
                    self.end_headers()
                    return
                cookie = self.headers.get('Cookie')
                valid_session = cookie == 'liwan_lab_session=' + fixture['sessionId']
                reply = {'challenge': fixture['challenge'], 'tenantId': 'tenant_a',
                    'identityRevision': 1, 'releaseId': release_id, 'poolId': pool_id,
                    'sessionIdentity': fixture['sessionIdentity'] if valid_session or cookie is None else 'invalid'}
                if mode == 'identity':
                    reply['releaseId'] = 'wrong'
                if mode == 'session':
                    reply['sessionIdentity'] = 'wrong'
                if mode == 'challenge':
                    reply['challenge'] = '0' * 64
                body = (json.dumps(reply) if mode != 'oversize' else 'x' * 17000).encode()
                if mode == 'malformed':
                    body = b'{'
                if mode == 'duplicate':
                    body = body[:-1] + b', \"poolId\": \"wrong\"}'
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Set-Cookie', 'liwan_lab_session=' + fixture['sessionId'])
                self.end_headers()
                try:
                    if mode == 'trickle':
                        for value in body:
                            self.wfile.write(bytes([value]))
                            self.wfile.flush()
                            time.sleep(.05)
                    else:
                        self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.daemon_threads = True
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return 'http://127.0.0.1:' + str(server.server_port)

    def invoke(self, *, source=None, target=None, expected=None, ready=None, reverse=False, dry_run=False):
        try:
            module = importlib.import_module('deploy.release.web_handover')
        except ModuleNotFoundError:
            self.fail('the isolated web-only handover routine is missing')
        return module.rehearse_web_handover(
            self.root, tenant=self.tenant, source=source or self.source, target=target or self.target,
            expected=expected or self.pin(self.route), target_pool='blue' if reverse else 'green',
            readiness=self.readiness(reverse) if ready is None else ready, reverse=reverse, dry_run=dry_run)

    @staticmethod
    def pin(route):
        return {key: route[key] for key in ('releaseId', 'poolId', 'routeRevision', 'fence')}

    def readiness(self, reverse=False):
        return {'tenantId': 'tenant_a', 'identityRevision': 1, 'releaseId': 'r1' if reverse else 'r2',
                'poolId': 'blue' if reverse else 'green', 'routeRevision': 2 if reverse else 1,
                'fence': 2 if reverse else 1, 'sampledAtMs': time.time_ns() // 1_000_000,
                'memoryTotalBytes': 1000, 'memoryAvailableBytes': 250,
                'diskAvailableBytes': 1000, 'rollbackBytes': 500, 'cpuPercent': 80,
                'cpuWindowSeconds': 120, 'activeTrials': 0, 'queuedTrials': 0,
                'sessionIdentity': 'lab_subject_a'}

    def stored(self):
        return json.loads((self.root / 'tenant_a.json').read_text())

    def refused(self, **kwargs):
        before = (self.root / 'tenant_a.json').read_bytes()
        with self.assertRaises(ReleaseError):
            self.invoke(**kwargs)
        self.assertEqual((self.root / 'tenant_a.json').read_bytes(), before)

    def test_probe_uses_bounded_json_body_and_standard_headers(self):
        self.invoke()
        self.assertEqual(len(self.probe_requests), 3)
        challenges = {request['challenge'] for request in self.probe_requests}
        self.assertEqual(len(challenges), 1)
        for request in self.probe_requests:
            self.assertEqual(json.loads(request['body']), {'challenge': request['challenge']})
            self.assertEqual(len(request['body']), int(request['headers']['Content-Length']))
            self.assertLessEqual(len(request['body']), 128)
            self.assertEqual(request['headers']['Content-Type'], 'application/json')
            self.assertFalse(any(name.lower().startswith(('x-liwan-', 'x-odoo-', 'x-openerp-'))
                for name in request['headers']))
        # Each new attempt receives a different one-time challenge.
        next_route = self.stored()
        self.invoke(source=self.target, target=self.source, expected=self.pin(next_route), reverse=True)
        self.assertNotEqual(self.probe_requests[-1]['challenge'], self.probe_requests[0]['challenge'])

    def test_boolean_checklist_cannot_authorize_a_switch(self):
        self.refused(ready={'tenantId': 'tenant_a', 'identityRevision': 1,
            'releaseId': 'r2', 'poolId': 'green', 'routeRevision': 1, 'fence': 1,
            'health': True, 'retainedAssets': True, 'sessions': True,
            'capacity': True, 'activityClear': True})

    def test_dry_run_checks_without_publishing_and_preexisting_probe_marker_refuses(self):
        before = (self.root / 'tenant_a.json').read_bytes()
        proposed = self.invoke(dry_run=True)
        self.assertEqual(proposed['routeRevision'], 2)
        self.assertEqual((self.root / 'tenant_a.json').read_bytes(), before)
        marker = self.root / '.web-readiness-session.json'
        self.assertFalse(marker.exists())
        self.assertFalse((self.root / 'tenant_a.web-readiness.json').exists())
        marker.write_text('{}')
        self.refused(dry_run=True)
        self.assertEqual(marker.read_text(), '{}')

    def test_fresh_capacity_and_clear_trial_measurements_are_required(self):
        cases = [('sampledAtMs', 0), ('sampledAtMs', time.time_ns() // 1_000_000 - 16000),
            ('sampledAtMs', time.time_ns() // 1_000_000 + 60000), ('memoryTotalBytes', 0),
            ('memoryAvailableBytes', 249), ('memoryAvailableBytes', 1001),
            ('diskAvailableBytes', 499), ('rollbackBytes', 0), ('cpuPercent', 81),
            ('cpuWindowSeconds', 119), ('cpuWindowSeconds', 601), ('activeTrials', 1), ('queuedTrials', 1),
            ('sessionIdentity', ''), ('unknown', 1)]
        cases += [(key, True) for key in ('sampledAtMs', 'memoryTotalBytes', 'memoryAvailableBytes',
            'diskAvailableBytes', 'rollbackBytes', 'cpuPercent', 'cpuWindowSeconds', 'activeTrials', 'queuedTrials')]
        for key, value in cases:
            with self.subTest(key=key, value=value):
                self.refused(ready={**self.readiness(), key: value})

    def test_both_manifests_must_be_reviewed_online_web_only(self):
        for field, value in [('mode', 'service_maintenance'), ('affectedServices', ['web', 'guard'])]:
            bad = {**self.source, field: value}
            self.refused(source=bad)

    def test_probe_rejects_redirect_bad_identity_bad_session_oversize_and_hang(self):
        for mode in ('redirect', 'identity', 'session', 'challenge', 'oversize', 'malformed', 'duplicate', 'hang', 'trickle'):
            with self.subTest(mode=mode):
                self.probe_modes['green'] = mode
                before = time.monotonic()
                self.refused()
                self.assertLess(time.monotonic() - before, 2.5)
                self.assertFalse((self.root / '.web-readiness-session.json').exists())
        self.probe_modes.clear()

    def test_shared_endpoint_and_missing_mutated_or_symlinked_assets_refuse(self):
        original = copy.deepcopy(self.pools)
        self.pools['pools']['green']['webUrl'] = self.pools['pools']['blue']['webUrl']
        write_json(self.root / 'pools.json', self.pools)
        self.refused()
        write_json(self.root / 'pools.json', original)
        for release_id in ('r1', 'r2'):
            asset = self.root / 'assets' / '_nuxt' / (release_id + '.abcdefgh.js')
            content = asset.read_bytes()
            asset.write_bytes(b'changed')
            self.refused()
            asset.unlink()
            self.refused()
            outside = self.root / 'outside.js'
            outside.write_bytes(content)
            asset.symlink_to(outside)
            self.refused()
            asset.unlink()
            asset.write_bytes(content)

    def test_forged_receipt_digest_refuses(self):
        receipt_path = self.root / 'assets' / 'releases' / 'r1.json'
        receipt = json.loads(receipt_path.read_text())
        write_json(receipt_path, {**receipt, 'sourceDigest': 'f' * 64})
        self.refused()

    def test_rollback_measurement_must_cover_the_retained_bytes(self):
        self.refused(ready={**self.readiness(), 'rollbackBytes': 1})

    def test_post_probe_expiry_or_route_registry_and_pool_mutation_keeps_route(self):
        module = importlib.import_module('deploy.release.web_handover')
        checker = importlib.import_module('deploy.release.web_readiness')
        original = checker.probe_sessions
        for mutation in ('expiry', 'route', 'registry', 'pools', 'marker'):
            with self.subTest(mutation=mutation):
                self.setUp()
                before = (self.root / 'tenant_a.json').read_bytes()
                def probe(*args, **kwargs):
                    original(*args, **kwargs)
                    if mutation == 'route':
                        write_json(self.root / 'tenant_a.json', {**self.route, 'fence': 2})
                    elif mutation == 'registry':
                        write_json(self.root / 'registry.json', {**self.registry, 'snapshotRevision': 2})
                    elif mutation == 'pools':
                        write_json(self.root / 'pools.json', {**self.pools, 'schemaVersion': 2})
                    elif mutation == 'marker':
                        (self.root / 'run.json').write_text('{}')
                ready = self.readiness()
                with patch.object(checker, 'probe_sessions', side_effect=probe):
                    if mutation == 'expiry':
                        with patch.object(checker.time, 'time_ns', side_effect=[ready['sampledAtMs'] * 1_000_000,
                                (ready['sampledAtMs'] + 16000) * 1_000_000]):
                            self.refused(ready=ready)
                    else:
                        with self.assertRaises(ReleaseError):
                            self.invoke(ready=ready)
                if mutation != 'route':
                    self.assertEqual((self.root / 'tenant_a.json').read_bytes(), before)
                else:
                    self.assertEqual(self.stored()['releaseId'], 'r1')

    def test_reverse_recovers_healthy_retained_pool_when_new_pool_is_unresponsive(self):
        next_route = self.invoke()
        self.probe_modes['green'] = 'hang'
        before = time.monotonic()
        back = self.invoke(source=self.target, target=self.source, expected=self.pin(next_route), reverse=True)
        self.assertEqual(back['poolId'], 'blue')
        self.assertLess(time.monotonic() - before, .5)

    def test_reverse_requires_healthy_target_and_bound_prior_forward_proof(self):
        next_route = self.invoke()
        proof_path = self.root / 'tenant_a.web-readiness.json'
        self.assertTrue(proof_path.is_file())
        proof = json.loads(proof_path.read_text())
        kwargs = {'source': self.target, 'target': self.source, 'expected': self.pin(next_route), 'reverse': True}
        self.probe_modes['blue'] = 'session'
        self.refused(**kwargs)
        self.probe_modes.clear()
        self.refused(ready={**self.readiness(True), 'sessionIdentity': 'lab_other_subject'}, **kwargs)
        proof_path.unlink()
        self.refused(**kwargs)
        write_json(proof_path, {**proof, 'target': self.pin(self.route)})
        self.refused(**kwargs)
        write_json(proof_path, proof)
        other = self.root / 'proof-copy.json'
        other.write_bytes(proof_path.read_bytes())
        proof_path.unlink()
        proof_path.symlink_to(other)
        self.refused(**kwargs)

    def test_crash_between_forward_proof_and_route_preserves_retry_and_rejects_duplicate(self):
        module = importlib.import_module('deploy.release.web_handover')
        publish = module._publish
        def crash(root, path, value):
            if path.name == 'tenant_a.json':
                raise OSError('synthetic crash after proof')
            publish(root, path, value)
        with patch.object(module, '_publish', side_effect=crash):
            self.refused()
        self.assertTrue((self.root / 'tenant_a.web-readiness.json').is_file())
        next_route = self.invoke()
        self.assertEqual(next_route['routeRevision'], 2)
        self.refused()
        back = self.invoke(source=self.target, target=self.source, expected=self.pin(next_route), reverse=True)
        self.assertEqual(back['routeRevision'], 3)

    def test_boolean_substitution_cannot_forge_a_prior_forward_proof(self):
        next_route = self.invoke()
        proof_path = self.root / 'tenant_a.web-readiness.json'
        proof = json.loads(proof_path.read_text())
        write_json(proof_path, {**proof, 'schemaVersion': True})
        self.refused(source=self.target, target=self.source, expected=self.pin(next_route), reverse=True)

    def test_complete_source_receipts_allow_known_live_paths_and_compressed_sidecars(self):
        for release_id, build_id in [('r1', '11111111-1111-4111-8111-111111111111'),
                                     ('r2', '22222222-2222-4222-8222-222222222222')]:
            public = self.root / ('public-' + release_id)
            latest = public / '_nuxt' / 'builds' / 'latest.json'
            latest.parent.mkdir(parents=True)
            latest.write_text(json.dumps({'id': build_id, 'timestamp': 1}))
            meta = latest.parent / 'meta' / (build_id + '.json')
            meta.parent.mkdir()
            meta.write_text(json.dumps({'id': build_id}))
            for name in ('favicon.ico', 'favicon.svg', 'apple-touch-icon.png', 'robots.txt',
                         'fonts/LICENSE.txt', 'fonts/LICENSE-Rubik.txt', 'email/mark.png',
                         'email/sadu-tile.png', '_nuxt/sadu-panel.7id89g33.svg',
                         'fonts/Arabic-Regular.woff2'):
                path = public / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('stable bytes')
            (public / '_nuxt' / (release_id + '.abcdefgh.js.br')).write_bytes(b'compressed fixture')
            # Republish an actual full receipt, never edit/filter its unsupported list.
            (self.root / 'assets' / 'releases' / (release_id + '.json')).unlink()
            publish_assets(str(public), str(self.root / 'assets'), release_id)
        self.assertEqual(self.invoke(dry_run=True)['poolId'], 'green')
        public = self.root / 'public-r2'
        (public / 'favicon.ico').write_text('changed stable icon')
        (self.root / 'assets' / 'releases' / 'r2.json').unlink()
        publish_assets(str(public), str(self.root / 'assets'), 'r2')
        self.refused()

    @staticmethod
    def compressed(data, suffix, *, alternate=False):
        if suffix == '.gz':
            return gzip.compress(data, compresslevel=1 if alternate else 9, mtime=1 if alternate else 2)
        return subprocess.run([shutil.which('node'), '-e',
            "const z=require('node:zlib');process.stdout.write(z.brotliCompressSync("
            "require('node:fs').readFileSync(0),{params:{[z.constants.BROTLI_PARAM_QUALITY]:"
            + ('1' if alternate else '6') + '}}));'], input=data, capture_output=True,
            check=True, timeout=5, env={'PATH': os.defpath}).stdout

    def republish(self, release_id):
        (self.root / 'assets' / 'releases' / (release_id + '.json')).unlink()
        return publish_assets(str(self.root / ('public-' + release_id)), str(self.root / 'assets'), release_id)

    def static_originals(self):
        for release_id in ('r1', 'r2'):
            public = self.root / ('public-' + release_id)
            for name in ('favicon.svg', 'robots.txt', 'fonts/LICENSE.txt', 'fonts/LICENSE-Rubik.txt',
                         '_nuxt/mark.abcdefgh.svg', 'email/mark.png'):
                path = public / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'unchanged static original ' * 10)
            self.republish(release_id)

    def static_refused(self, **kwargs):
        proof = self.root / 'tenant_a.web-readiness.json'
        before = proof.read_bytes() if proof.exists() else None
        self.refused(**kwargs)
        self.assertEqual(proof.read_bytes() if proof.exists() else None, before)

    def test_optional_static_encodings_preflight_switch_reverse_preserve_complete_sources(self):
        self.static_originals()
        for release_id in ('r1', 'r2'):
            public = self.root / ('public-' + release_id)
            for name in ('favicon.svg', 'fonts/LICENSE.txt', 'fonts/LICENSE-Rubik.txt', '_nuxt/mark.abcdefgh.svg'):
                plain = public / name
                for suffix in ('.gz', '.br'):
                    # Models 28/30: extra companions, differing streams and one absent variant.
                    if release_id == 'r1' and name != 'favicon.svg' and (
                            name != 'fonts/LICENSE.txt' or suffix != '.gz'):
                        continue
                    (public / (name + suffix)).write_bytes(self.compressed(plain.read_bytes(), suffix,
                        alternate=release_id == 'r1'))
            receipt = self.republish(release_id)
            self.assertIn('/favicon.svg.gz', receipt['unsupported'])
            self.assertIn('/fonts/LICENSE.txt', receipt['unsupported'])
        before = {path: path.read_bytes() for release in ('r1', 'r2')
                  for path in (self.root / ('public-' + release)).rglob('*') if path.is_file()}
        self.assertEqual(self.invoke(dry_run=True)['poolId'], 'green')
        self.assertFalse((self.root / 'tenant_a.web-readiness.json').exists())
        next_route = self.invoke()
        proof = (self.root / 'tenant_a.web-readiness.json').read_bytes()
        back = self.invoke(source=self.target, target=self.source, expected=self.pin(next_route), reverse=True)
        self.assertEqual(back['poolId'], 'blue')
        self.assertEqual((self.root / 'tenant_a.web-readiness.json').read_bytes(), proof)
        self.assertEqual({path: path.read_bytes() for path in before}, before)

    def test_invalid_static_encodings_refuse_preflight_switch_and_reverse_without_publication(self):
        self.static_originals()
        plain = (self.root / 'public-r1' / 'favicon.svg').read_bytes()
        for suffix in ('.gz', '.br'):
            valid = self.compressed(plain, suffix)
            cases = {'corrupt': b'not compressed', 'truncated': valid[:-1],
                     'wrong_payload': self.compressed(b'different', suffix),
                     'oversized': self.compressed(b'x' * (1024 * 1024), suffix),
                     'trailing': valid + b'junk', 'duplicate': valid + valid,
                     'empty_second_stream': valid + self.compressed(b'', suffix)}
            for case, payload in cases.items():
                with self.subTest(suffix=suffix, case=case):
                    # Equal corrupt companions on both releases must still refuse.
                    for release in ('r1', 'r2'):
                        (self.root / ('public-' + release) / ('favicon.svg' + suffix)).write_bytes(payload)
                        self.republish(release)
                    self.static_refused(dry_run=True)
                    self.static_refused()
                    for release in ('r1', 'r2'):
                        (self.root / ('public-' + release) / ('favicon.svg' + suffix)).write_bytes(valid)
                        self.republish(release)
                    next_route = self.invoke()
                    for release in ('r1', 'r2'):
                        (self.root / ('public-' + release) / ('favicon.svg' + suffix)).write_bytes(payload)
                        self.republish(release)
                    self.static_refused(source=self.target, target=self.source,
                        expected=self.pin(next_route), reverse=True)
                    write_json(self.root / 'tenant_a.json', self.route)
                    (self.root / 'tenant_a.web-readiness.json').unlink()
                    for release in ('r1', 'r2'):
                        (self.root / ('public-' + release) / ('favicon.svg' + suffix)).unlink()
                        self.republish(release)

    def test_static_encoding_requires_plain_original_known_path_and_untampered_receipt(self):
        self.static_originals()
        public = self.root / 'public-r2'
        plain = (public / 'favicon.svg').read_bytes()
        for name in ('absent.svg.gz', 'favicon.svg.gz.br', 'unhashed.js.gz'):
            with self.subTest(name=name):
                path = public / name
                path.write_bytes(self.compressed(plain, '.gz'))
                if name == 'favicon.svg.gz.br':
                    (public / 'favicon.svg.gz').write_bytes(self.compressed(plain, '.gz'))
                if name == 'unhashed.js.gz':
                    (public / 'unhashed.js').write_bytes(plain)
                self.republish('r2')
                self.static_refused(dry_run=True)
                self.static_refused()
                path.unlink()
                for extra in ('favicon.svg.gz', 'unhashed.js'):
                    (public / extra).unlink(missing_ok=True)
                self.republish('r2')
        (public / 'favicon.svg.gz').write_bytes(self.compressed(plain, '.gz'))
        self.republish('r2')
        (public / 'favicon.svg.gz').write_bytes(self.compressed(plain, '.gz', alternate=True))
        self.static_refused(dry_run=True)
        self.static_refused()
        self.republish('r2')
        (public / 'favicon.svg').write_bytes(b'changed original')
        (public / 'favicon.svg.gz').write_bytes(self.compressed(b'changed original', '.gz'))
        self.republish('r2')
        self.static_refused(dry_run=True)
        self.static_refused()

    def test_brotli_codec_absence_timeout_and_failure_refuse_without_publication(self):
        self.static_originals()
        public = self.root / 'public-r2'
        (public / 'favicon.svg.br').write_bytes(self.compressed((public / 'favicon.svg').read_bytes(), '.br'))
        self.republish('r2')
        checker = importlib.import_module('deploy.release.web_readiness')
        with patch.object(checker.shutil, 'which', return_value=None):
            self.static_refused(dry_run=True)
            self.static_refused()
        for failure in (OSError('codec unavailable'), subprocess.TimeoutExpired('node', 5)):
            with self.subTest(failure=type(failure).__name__):
                with patch.object(checker.subprocess, 'run', side_effect=failure):
                    self.static_refused(dry_run=True)
                    self.static_refused()
        # Gzip needs no external codec, and must still work on a Python-only host.
        (public / 'favicon.svg.br').unlink()
        (public / 'favicon.svg.gz').write_bytes(self.compressed((public / 'favicon.svg').read_bytes(), '.gz'))
        self.republish('r2')
        with patch.object(checker.shutil, 'which', return_value=None):
            self.assertEqual(self.invoke(dry_run=True)['poolId'], 'green')

    def test_expired_static_decode_budget_refuses_without_publication(self):
        self.static_originals()
        public = self.root / 'public-r2'
        checker = importlib.import_module('deploy.release.web_readiness')
        for suffix in ('.gz', '.br'):
            with self.subTest(suffix=suffix):
                path = public / ('favicon.svg' + suffix)
                path.write_bytes(self.compressed((public / 'favicon.svg').read_bytes(), suffix))
                self.republish('r2')
                with patch.object(checker, 'STATIC_DECODE_SECONDS', 0):
                    self.static_refused(dry_run=True)
                    self.static_refused()
                path.unlink()
                self.republish('r2')

    def test_brotli_batch_ignores_node_environment_and_immutable_sidecar_count(self):
        self.static_originals()
        for release in ('r1', 'r2'):
            public = self.root / ('public-' + release)
            for number in range(1000):
                name = '_nuxt/chunk.' + f'{number:08x}' + '.js'
                (public / name).write_bytes(b'immutable chunk')
                # Immutable sidecars retain their existing behavior: no decoder calls.
                (public / (name + '.br')).write_bytes(b'existing opaque immutable sidecar')
            for name in ('favicon.svg', 'robots.txt', 'fonts/LICENSE.txt', 'fonts/LICENSE-Rubik.txt',
                         '_nuxt/mark.abcdefgh.svg', 'email/mark.png'):
                (public / (name + '.br')).write_bytes(self.compressed((public / name).read_bytes(), '.br'))
            self.republish(release)
        marker = self.root / 'inherited-node-options'
        preload = self.root / 'preload.cjs'
        preload.write_text("require('node:fs').writeFileSync(" + json.dumps(str(marker)) + ", 'unsafe')")
        checker = importlib.import_module('deploy.release.web_readiness')
        with patch.dict(os.environ, {'NODE_OPTIONS': '--require=' + str(preload), 'NODE_PATH': str(self.root)}):
            with patch.object(checker.subprocess, 'run', wraps=checker.subprocess.run) as codec:
                ready = {**self.readiness(), 'rollbackBytes': 100000, 'diskAvailableBytes': 100000}
                self.assertEqual(self.invoke(dry_run=True, ready=ready)['poolId'], 'green')
                # Four build verifications (two before and two after probing), not
                # one process per optional encoding or per immutable sidecar.
                self.assertEqual(codec.call_count, 4)
        self.assertFalse(marker.exists())

    def test_empty_and_multichunk_static_originals_use_exact_output_limits(self):
        for plain in (b'', random.Random(0).randbytes(128 * 1024)):
            with self.subTest(size=len(plain)):
                for release in ('r1', 'r2'):
                    public = self.root / ('public-' + release)
                    (public / 'favicon.svg').write_bytes(plain)
                    for suffix in ('.gz', '.br'):
                        (public / ('favicon.svg' + suffix)).write_bytes(self.compressed(plain, suffix))
                    self.republish(release)
                self.assertEqual(self.invoke(dry_run=True)['poolId'], 'green')

    def test_static_companion_tamper_after_probe_refuses_before_proof_or_route_publication(self):
        self.static_originals()
        checker = importlib.import_module('deploy.release.web_readiness')
        probe = checker.probe_sessions
        for suffix in ('.gz', '.br'):
            for dry_run in (True, False):
                with self.subTest(suffix=suffix, dry_run=dry_run):
                    public = self.root / 'public-r2'
                    path = public / ('favicon.svg' + suffix)
                    path.write_bytes(self.compressed((public / 'favicon.svg').read_bytes(), suffix))
                    self.republish('r2')
                    def tamper(*args, **kwargs):
                        probe(*args, **kwargs)
                        path.write_bytes(b'corrupted after probe')
                        # Even a complete newly published receipt cannot hide corruption.
                        self.republish('r2')
                    with patch.object(checker, 'probe_sessions', side_effect=tamper):
                        self.static_refused(dry_run=dry_run)
                    path.unlink()
                    self.republish('r2')

    def test_unknown_unsupported_script_and_source_symlink_refuse(self):
        public = self.root / 'public-r2'
        (public / 'unhashed.js').write_text('executable')
        (self.root / 'assets' / 'releases' / 'r2.json').unlink()
        publish_assets(str(public), str(self.root / 'assets'), 'r2')
        self.refused()
        (public / 'unhashed.js').unlink()
        (public / 'alias').symlink_to(self.root / 'public-r1', target_is_directory=True)
        self.refused()

    def test_verified_mode_is_explicit_through_reverse_partial_and_final_retirement(self):
        next_route = self.invoke()
        self.assertEqual(next_route.get('drainMode'), 'web-only')
        back = self.invoke(source=self.target, target=self.source, expected=self.pin(next_route), reverse=True)
        self.assertEqual(back.get('drainMode'), 'web-only')
        self.assertTrue(self.retire(back, self.route))
        self.assertEqual(self.stored().get('drainMode'), 'web-only')
        self.assertTrue(self.retire(self.stored(), next_route))
        self.assertNotIn('drainMode', self.stored())

    def test_inconsistent_mode_and_unmarked_reverse_refuse_without_route_changes(self):
        for value in ('web-only', 'all', True, None):
            write_json(self.root / 'tenant_a.json', {**self.route, 'drainMode': value})
            self.refused()
        write_json(self.root / 'tenant_a.json', self.route)
        next_route = self.invoke()
        for value in ('all', True, None):
            write_json(self.root / 'tenant_a.json', {**next_route, 'drainMode': value})
            self.refused(source=self.target, target=self.source, expected=self.pin(next_route), reverse=True)
            with self.assertRaises(ReleaseError):
                self.retire(next_route, self.route)
        unmarked = {key: value for key, value in next_route.items() if key != 'drainMode'}
        write_json(self.root / 'tenant_a.json', unmarked)
        self.refused(source=self.target, target=self.source, expected=self.pin(next_route), reverse=True)
        # Ordinary cutovers may retire but can never gain the verified exception.
        self.assertTrue(self.retire(next_route, self.route))
        self.assertNotIn('drainMode', self.stored())

    def test_stale_marked_pool_destinations_refuse_retirement(self):
        next_route = self.invoke()
        for field in ('odooUrl', 'wsUrl'):
            bad = copy.deepcopy(self.pools)
            bad['pools']['blue'][field] = 'http://127.0.0.1:19099'
            write_json(self.root / 'pools.json', bad)
            before = (self.root / 'tenant_a.json').read_bytes()
            with self.assertRaises(ReleaseError):
                self.retire(next_route, self.route)
            self.assertEqual((self.root / 'tenant_a.json').read_bytes(), before)
            self.assertFalse((self.root / 'tenant_a.blue.1.retired').exists())

    def test_switch_and_reverse_preserve_both_pins_and_pending_leases(self):
        lease = self.root / 'leases' / 'tenant_a' / 'active.json'
        lease.parent.mkdir(parents=True)
        lease.write_text('{"poolId":"pending","routeRevision":0,"fence":0}')
        lease_bytes, pools_bytes = lease.read_bytes(), (self.root / 'pools.json').read_bytes()
        next_route = self.invoke()
        self.assertEqual(next_route, {**self.route, 'releaseId': 'r2', 'poolId': 'green',
                                     'routeRevision': 2, 'fence': 2, 'draining': [self.pin(self.route)], 'drainMode': 'web-only'})
        self.assertEqual(self.stored(), next_route)
        back = self.invoke(source=self.target, target=self.source, expected=self.pin(next_route), reverse=True)
        self.assertEqual(back, {**self.route, 'routeRevision': 3, 'fence': 3,
                                'draining': [self.pin(self.route), self.pin(next_route)], 'drainMode': 'web-only'})
        self.assertEqual(lease.read_bytes(), lease_bytes)
        self.assertEqual((self.root / 'pools.json').read_bytes(), pools_bytes)
        self.assertEqual(list(self.root.glob('*.retired')), [])
        self.refused(expected=self.pin(back))

    def test_stale_identity_generation_and_unproven_readiness_are_refused(self):
        for field in ('health', 'retainedAssets', 'sessions', 'capacity', 'activityClear'):
            for wrong in (False, 1):
                with self.subTest(field=field, wrong=wrong):
                    self.refused(ready={**self.readiness(), field: wrong})
        for field, wrong in [('releaseId', 'wrong'), ('poolId', 'blue'), ('tenantId', 'tenant_b'),
                             ('identityRevision', 2), ('routeRevision', 2), ('fence', 2), ('unknown', True)]:
            self.refused(ready={**self.readiness(), field: wrong})
        for field, wrong in [('releaseId', 'r0'), ('poolId', 'green'), ('routeRevision', 2), ('fence', 2)]:
            self.refused(expected={**self.pin(self.route), field: wrong})

    def test_incompatible_unreviewed_or_non_web_candidate_is_refused(self):
        variants = []
        for field, value in [('odooCommit', 'd' * 40), ('aiStateVersion', 'ai2'),
                             ('affectedServices', ['web', 'odoo']), ('mode', 'tenant_maintenance'),
                             ('upgradeModules', ['liwan_core']), ('moduleVersions', {'liwan_core': '19.0.2.0.0'}),
                             ('unknown', 'value')]:
            variants.append({**copy.deepcopy(self.target), field: value})
        for field, value in [('images', {'odoo': 'lab/odoo@sha256:' + 'd' * 64}),
                             ('compatibilityEvidence', {'sessionCompatible': False}),
                             ('compatibilityEvidence', {'reference': ''}),
                             ('compatibilityEvidence', {'unknown': True}),
                             ('rollbackPolicy', {'oldWritesCompatible': False}),
                             ('rollbackPolicy', {'unknown': True})]:
            candidate = copy.deepcopy(self.target)
            candidate[field].update(value)
            variants.append(candidate)
        for index, candidate in enumerate(variants):
            with self.subTest(index=index):
                self.refused(target=candidate)

    def test_ci_placeholder_is_not_review_evidence_on_either_side(self):
        for side, release in (('source', self.source), ('target', self.target)):
            write_json(self.root / 'tenant_a.json', self.route)
            unreviewed = copy.deepcopy(release)
            unreviewed['compatibilityEvidence']['reviewer'] = 'unreviewed-ci'
            with self.subTest(side=side):
                self.refused(**{side: unreviewed})

    def operation_fixture(self, mode):
        if mode == 'forward':
            return self.invoke
        next_route = self.invoke()
        if mode == 'reverse':
            return lambda: self.invoke(source=self.target, target=self.source,
                                      expected=self.pin(next_route), reverse=True)
        return lambda: self.retire(next_route, self.route)

    def test_registry_pending_barrier_refuses_all_operations_and_dangling_links(self):
        for mode in ('forward', 'reverse', 'retire'):
            for dangling in (False, True):
                with self.subTest(mode=mode, dangling=dangling):
                    self.setUp()
                    action = self.operation_fixture(mode)
                    before = (self.root / 'tenant_a.json').read_bytes()
                    barrier = self.root / 'registry.json.pending'
                    if dangling:
                        barrier.symlink_to(self.root / 'absent')
                    else:
                        barrier.write_text('{}')
                    with self.assertRaises(ReleaseError):
                        action()
                    self.assertEqual((self.root / 'tenant_a.json').read_bytes(), before)
                    self.assertEqual(list(self.root.glob('*.retired')), [])

    def test_registry_barrier_appearing_during_reads_refuses_all_operations(self):
        module = importlib.import_module('deploy.release.web_handover')
        for mode in ('forward', 'reverse', 'retire'):
            for filename, occurrence in (('registry.json', 1), ('pools.json', 1), ('pools.json', 2)):
                with self.subTest(mode=mode, filename=filename):
                    self.setUp()
                    action = self.operation_fixture(mode)
                    before = (self.root / 'tenant_a.json').read_bytes()
                    original, count = module._json, 0

                    def read(path):
                        nonlocal count
                        value = original(path)
                        if path.name == filename:
                            count += 1
                            if count == occurrence:
                                (self.root / 'registry.json.pending').write_text('{}')
                        return value

                    with patch.object(module, '_json', side_effect=read), self.assertRaises(ReleaseError):
                        action()
                    self.assertEqual((self.root / 'tenant_a.json').read_bytes(), before)

    def test_barrier_after_final_snapshot_check_still_blocks_route_publication(self):
        module = importlib.import_module('deploy.release.web_handover')
        for mode in ('forward', 'reverse', 'retire'):
            self.setUp()
            action = self.operation_fixture(mode)
            before = (self.root / 'tenant_a.json').read_bytes()
            original, count = module._registry, 0

            def read(root):
                nonlocal count
                value = original(root)
                count += 1
                if count == 2:
                    (self.root / 'registry.json.pending').write_text('{}')
                return value

            with patch.object(module, '_registry', side_effect=read), self.assertRaises(ReleaseError):
                action()
            self.assertEqual((self.root / 'tenant_a.json').read_bytes(), before)

    def test_registry_barrier_read_error_and_retirement_publications_fail_closed(self):
        module = importlib.import_module('deploy.release.web_handover')
        for mode in ('forward', 'reverse', 'retire'):
            self.setUp()
            action = self.operation_fixture(mode)
            before = (self.root / 'tenant_a.json').read_bytes()
            original = Path.lstat

            def inspect(path, *args, **kwargs):
                if path.name == 'registry.json.pending':
                    raise PermissionError('synthetic unreadable publication barrier')
                return original(path, *args, **kwargs)

            with patch.object(Path, 'lstat', inspect), self.assertRaises(ReleaseError):
                action()
            self.assertEqual((self.root / 'tenant_a.json').read_bytes(), before)
        for occurrence in (1, 2):
            self.setUp()
            action = self.operation_fixture('retire')
            before = (self.root / 'tenant_a.json').read_bytes()
            original, count = module._unblocked, 0

            def unblocked(*args):
                nonlocal count
                original(*args)
                count += 1
                if count == occurrence:
                    (self.root / 'registry.json.pending').write_text('{}')

            with patch.object(module, '_unblocked', side_effect=unblocked), self.assertRaises(ReleaseError):
                action()
            self.assertEqual((self.root / 'tenant_a.json').read_bytes(), before)
            self.assertEqual(len(list(self.root.glob('*.retired'))), occurrence - 1)

    def test_registry_host_and_resource_rules_apply_to_every_tenant(self):
        invalid = [('host', 'INVALID'), ('host', 'A.EXAMPLE.TEST'), ('host', 'a..example.test'),
                   ('host', 'a.example.test.'), ('host', 'a.' + 'b' * 64 + '.test'),
                   ('host', 'a.' + '.'.join(['b' * 63] * 4)), ('host', 'ä.example.test'),
                   ('database', 'bad/name'), ('database', 'db-invalid'), ('database', 'a' * 64),
                   ('filestore', 'bad/name'), ('filestore', 'db-invalid')]
        for selected in (True, False):
            for field, value in invalid:
                with self.subTest(selected=selected, field=field, value=value):
                    self.setUp()
                    row = self.tenant if selected else {**self.tenant, 'tenantId': 'tenant_b',
                        'host': 'b.example.test', 'database': 'db_b', 'filestore': 'db_b', 'enabled': False}
                    row = {**row, field: value}
                    if field in ('database', 'filestore'):
                        row['database'] = row['filestore'] = value
                    if selected:
                        self.tenant = row
                    write_json(self.root / 'registry.json', {**self.registry,
                        'targets': [row] if selected else [self.tenant, row]})
                    self.refused()

    def test_maintenance_and_unfinished_release_blockers_keep_the_route(self):
        for marker in ('tenant_a.maintenance', 'ai.maintenance', 'run.json', 'halted.json',
                       'maintenance/active', 'tenant_a.blue.1.retired', 'tenant_a.green.2.retired'):
            path = self.root / marker
            path.parent.mkdir(exist_ok=True)
            path.write_text('{}')
            with self.subTest(marker=marker):
                self.refused()
            path.unlink()

    def test_unsafe_unknown_or_mismatched_routing_and_pools_are_refused(self):
        for field, value in [('tenantId', 'tenant_b'), ('identityRevision', 2), ('state', 'maintenance'),
                             ('routeRevision', True), ('fence', 0), ('releaseId', 'r0'),
                             ('unknown', 1), ('draining', [{'poolId': 'missing'}])]:
            write_json(self.root / 'tenant_a.json', {**self.route, field: value})
            with self.subTest(route=field):
                self.refused()
        write_json(self.root / 'tenant_a.json', self.route)
        changes = [('green', 'releaseId', 'wrong'), ('green', 'odooUrl', 'http://127.0.0.1:19099'),
                   ('green', 'webUrl', 'https://example.test'), ('green', 'unknown', True),
                   ('blue', 'wsUrl', 'http://127.0.0.1:19099')]
        for pool, field, value in changes:
            bad = copy.deepcopy(self.pools)
            bad['pools'][pool][field] = value
            write_json(self.root / 'pools.json', bad)
            with self.subTest(pool=pool, field=field):
                self.refused()
        extra = copy.deepcopy(self.pools)
        extra['pools']['third'] = {**extra['pools']['blue'], 'poolId': 'third'}
        write_json(self.root / 'pools.json', extra)
        self.refused()

    def test_wrong_registry_identity_symlinks_and_missing_lab_marker_are_refused(self):
        for change in ({'enabled': False}, {'database': 'other_db'}, {'registryRevision': 2}):
            write_json(self.root / 'registry.json', {**self.registry, 'targets': [{**self.tenant, **change}]})
            self.refused()
        write_json(self.root / 'registry.json', self.registry)
        for filename in ('registry.json', 'pools.json', 'tenant_a.json', '.web-handover-lab'):
            path, outside = self.root / filename, self.root / 'outside.json'
            content = path.read_bytes()
            outside.write_bytes(content)
            path.unlink()
            path.symlink_to(outside)
            self.refused()
            path.unlink()
            path.write_bytes(content)
            outside.unlink()
        (self.root / '.web-handover-lab').unlink()
        self.refused()

    def test_unknown_or_clashing_other_registry_entry_blocks_publication(self):
        for other in ({'tenantId': 'tenant_b', 'unknown': True},
                      {**self.tenant, 'tenantId': 'tenant_b', 'host': 'b.example.test'}):
            write_json(self.root / 'registry.json', {**self.registry, 'targets': [self.tenant, other]})
            self.refused()

    def test_reverse_requires_compatible_writes_health_and_retained_target(self):
        self.refused(reverse=True, source=self.target, target=self.source)
        next_route = self.invoke()
        broken = copy.deepcopy(self.source)
        broken['rollbackPolicy']['oldWritesCompatible'] = False
        self.refused(source=self.target, target=broken, expected=self.pin(next_route), reverse=True)
        self.refused(source=self.target, target=self.source, expected=self.pin(next_route),
                     ready={**self.readiness(True), 'health': False}, reverse=True)
        self.refused(expected=self.pin(next_route))

    def test_one_writer_wins_and_lock_conflicts_never_publish(self):
        with Lock(self.root / 'lock') as held:
            self.assertTrue(held)
            self.refused()
        barrier = Barrier(2)

        def switch():
            barrier.wait(timeout=3)
            try:
                return self.invoke()
            except ReleaseError:
                return None

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(lambda _: switch(), range(2)))
        self.assertEqual(sum(result is not None for result in outcomes), 1)
        self.assertEqual(self.stored()['routeRevision'], 2)

    def retire(self, expected, generation):
        module = importlib.import_module('deploy.release.web_handover')
        action = getattr(module, 'retire_web_generation', None)
        self.assertTrue(callable(action), 'safe retirement routine is missing')
        return action(self.root, tenant=self.tenant, expected=self.pin(expected), generation=self.pin(generation))

    def test_retirement_blocks_on_active_and_pending_then_allows_another_forward(self):
        next_route = self.invoke()
        back = self.invoke(source=self.target, target=self.source, expected=self.pin(next_route), reverse=True)
        directory = self.root / 'leases' / self.tenant['tenantId']
        directory.mkdir(parents=True)
        lease = {'tenantId': 'tenant_a', 'pid': 42, 'operation': 'http', **self.pin(self.route)}
        lease.pop('releaseId')
        old, pending, current = [directory / (f'00000000-0000-4000-8000-{n:012d}.json') for n in range(3)]
        write_json(old, lease)
        write_json(pending, {**lease, 'poolId': 'pending', 'routeRevision': 0, 'fence': 0})
        write_json(current, {**lease, 'routeRevision': 3, 'fence': 3})
        before = {path: path.read_bytes() for path in (old, pending, current)}
        self.assertFalse(self.retire(back, self.route))
        self.assertTrue((self.root / 'tenant_a.blue.1.retired').is_file())
        self.assertEqual(self.stored(), back)
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        old.unlink()  # only the test simulates the operation naturally finishing
        self.assertFalse(self.retire(back, self.route))
        pending.unlink()
        self.assertTrue(self.retire(back, self.route))
        self.refused(expected=self.pin(back), ready={**self.readiness(), 'routeRevision': 3, 'fence': 3})
        self.assertTrue(self.retire(self.stored(), next_route))
        clean = self.stored()
        self.assertEqual(clean['draining'], [])
        self.assertEqual(current.read_bytes(), before[current])
        again = self.invoke(expected=self.pin(clean), ready={**self.readiness(), 'routeRevision': 3, 'fence': 3})
        self.assertEqual((again['routeRevision'], again['fence']), (4, 4))

    def test_uncertain_or_malformed_lease_blocks_retirement_without_deletion(self):
        next_route = self.invoke()
        directory = self.root / 'leases' / self.tenant['tenantId']
        directory.mkdir(parents=True)
        path = directory / '00000000-0000-4000-8000-000000000000.json'
        for text in ('{', '{}', '{"tenantId":"tenant_b"}',
                     '{"tenantId":"tenant_a","tenantId":"tenant_b"}'):
            path.write_text(text)
            with self.assertRaises(ReleaseError):
                self.retire(next_route, self.route)
            self.assertEqual(path.read_text(), text)
            self.assertEqual(self.stored(), next_route)
        path.unlink()
        temporary = directory / '00000000-0000-4000-8000-000000000000.json.tmp'
        temporary.write_text('{}')
        self.assertFalse(self.retire(next_route, self.route))
        self.assertEqual(temporary.read_text(), '{}')

    def test_retirement_refuses_current_or_stale_generation_and_unsafe_lease_tree(self):
        next_route = self.invoke()
        for expected, generation in ((self.route, self.route), (next_route, next_route)):
            with self.assertRaises(ReleaseError):
                self.retire(expected, generation)
        outside = self.root / 'outside'
        outside.mkdir()
        (self.root / 'leases').symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ReleaseError):
            self.retire(next_route, self.route)
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
