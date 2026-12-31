"""Private lab admission at the signed CLI and real loopback boundaries."""
from __future__ import annotations

import importlib
import unittest

import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import patch

from deploy.ci.lib.web_qualification import issue_qualification
from deploy.release import proof
from deploy.release.common import Lock, ReleaseError, write_json
from deploy.release.test_web_admission import qualification_fixture
from deploy.shared.assets import publish_assets


class WebQualification(unittest.TestCase):
    def test_exact_wakeup_shape_is_required(self):
        try:
            module = importlib.import_module('deploy.release.web_qualification')
        except ModuleNotFoundError:
            self.fail('signed host qualification command is missing')
        for request in ({}, {'root': '/tmp', 'id': '1' * 32, 'token': 'secret'},
                        {'root': '/tmp', 'id': True}, {'root': '/tmp', 'id': 'A' * 32}):
            with self.subTest(request=request), self.assertRaises(ValueError):
                module.qualify_web(request, action='preflight')


class Lab:
    def __init__(self, case, *, large=False):
        temporary = tempfile.TemporaryDirectory(prefix='liwan-qualified-host-')
        case.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        issuer = tempfile.TemporaryDirectory(prefix='liwan-qualified-issuer-')
        case.addCleanup(issuer.cleanup)
        self.fixture = qualification_fixture(Path(issuer.name).resolve())
        self.payload = self.fixture['payload']
        self.modes, self.requests = {}, []
        self.root.chmod(0o700)
        (self.root / '.web-qualification-lab').write_text('isolated-qualification-only\n')
        (self.root / '.web-handover-lab').write_text('isolated-loopback-only\n')
        key = self.root / 'qualification-public.pem'
        key.write_bytes(self.fixture['public_key'].read_bytes())
        key.chmod(0o600)
        self.tokens = {'blue': os.urandom(32).hex(), 'green': os.urandom(32).hex()}
        self.pools = {'schemaVersion': 1, 'pools': {}}
        for pool, manifest in [('blue', self.payload['baseline']), ('green', self.payload['candidate'])]:
            public = self.root / ('public-' + manifest['assetsId'])
            files = {'_nuxt/' + manifest['releaseId'] + '.abcdefgh.js': b'console.log(1);',
                     '_nuxt/-abc1234.js': b'console.log(2);', '_nuxt/3abc1234.js': b'console.log(3);',
                     '_i18n/' + ('a' if pool == 'blue' else 'b') * 16 + '/ar/messages.json': b'{"title":"ar"}',
                     '_i18n/' + ('a' if pool == 'blue' else 'b') * 16 + '/en/messages.json': b'{"title":"en"}'}
            if large:
                for name in files:
                    if name.endswith('messages.json'):
                        files[name] = b'{"title":"' + b'a' * (1100000 if '/ar/' in name else 790000) + b'"}'
            for name, data in files.items():
                path = public / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            publish_assets(str(public), str(self.root / 'assets'), manifest['assetsId'])
            receipt = json.loads((self.root / 'assets/releases' / (manifest['assetsId'] + '.json')).read_text())
            self.payload['baseAssetsSha256' if pool == 'blue' else 'candidateAssetsSha256'] = receipt['sourceDigest']
            self.pools['pools'][pool] = {'poolId': pool, 'releaseId': manifest['releaseId'],
                'webUrl': self.server(case, pool, manifest, list('/' + name for name in files)),
                'odooUrl': 'http://127.0.0.1:19001', 'wsUrl': 'http://127.0.0.1:19001'}
        self.payload['poolsSha256'] = hashlib.sha256(proof.canonical(self.pools)).hexdigest()
        write_json(self.root / 'pools.json', self.pools)
        write_json(self.root / 'registry.json', {'schemaVersion': 1, 'snapshotRevision': 1,
                                                'targets': [self.payload['tenant']]})
        self.route = {'schemaVersion': 1, 'tenantId': 'tenant_a', 'identityRevision': 1,
                      'state': 'serving', **self.payload['basePin']}
        write_json(self.root / 'tenant_a.json', self.route)
        write_json(self.root / 'qualification-probes.json', self.tokens)
        self.readiness()
        self.issue()

    def server(self, case, pool, manifest, assets):
        lab = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, body, content='application/json', headers=None):
                self.send_response(200)
                self.send_header('Content-Type', content)
                self.send_header('Content-Length', str(len(body)))
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_GET(self):
                lab.requests.append((pool, self.path, dict(self.headers)))
                mode = lab.modes.get(pool)
                if self.path == '/_liwan/release-readiness':
                    if self.headers.get('x-liwan-release-probe') != lab.tokens[pool]:
                        self.send_error(403)
                        return
                    if mode == 'redirect':
                        self.send_response(302)
                        self.send_header('Location', 'http://example.invalid/')
                        self.end_headers()
                        return
                    if mode == 'hang':
                        time.sleep(2.2)
                        return
                    if mode == 'trickle-head':
                        try:
                            for byte in b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n':
                                self.connection.sendall(bytes([byte]))
                                time.sleep(.1)
                        except (BrokenPipeError, ConnectionResetError):
                            pass
                        return
                    value = {'releaseId': manifest['releaseId'], 'poolId': pool,
                             'assetsId': manifest['assetsId'], 'aiStateVersion': manifest['aiStateVersion'],
                             'assets': assets}
                    if mode == 'identity':
                        value['assetsId'] = 'wrong'
                    if mode == 'samples':
                        value['assets'] = ['/_nuxt/not-present.abcdefgh.js', *assets[1:]]
                    if mode == 'cross-tenant':
                        value['tenantId'] = 'other'
                    self.reply(proof.canonical(value))
                elif self.path in assets:
                    data = (lab.root / ('public-' + manifest['assetsId']) / self.path[1:]).read_bytes()
                    self.reply(b'wrong' if mode == 'bytes' else data, 'application/octet-stream')
                else:
                    self.send_error(404)

            def do_POST(self):
                lab.requests.append((pool, self.path, dict(self.headers)))
                fixture = json.loads((lab.root / '.web-readiness-session.json').read_text())
                length = int(self.headers.get('Content-Length', '0'))
                request = json.loads(self.rfile.read(length))
                if self.path != '/.well-known/liwan-web-readiness' or request != {'challenge': fixture['challenge']}:
                    self.send_error(403)
                    return
                self.reply(proof.canonical({'challenge': fixture['challenge'], 'tenantId': 'tenant_a',
                    'identityRevision': 1, 'releaseId': manifest['releaseId'], 'poolId': pool,
                    'sessionIdentity': fixture['sessionIdentity']}), headers={'Set-Cookie': 'liwan_lab_session=' + fixture['sessionId']})
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.daemon_threads = True
        Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True).start()
        case.addCleanup(server.server_close)
        case.addCleanup(server.shutdown)
        return 'http://127.0.0.1:' + str(server.server_port)

    def issue(self):
        observed = copy.deepcopy(self.fixture['observed'])
        for name in observed.keys() - {'checks', 'approvalId'}:
            observed[name] = copy.deepcopy(self.payload[name])
        observed['approvalId'] = self.payload['review']['approvalId']
        write_json(self.root / 'qualification-observed.json', observed)
        raw = issue_qualification(self.payload, private_key=self.fixture['private_key'],
            observed=observed, now_ms=time.time_ns() // 1_000_000)
        path = self.root / 'qualification-envelope.json'
        path.write_bytes(raw)
        path.chmod(0o600)

    def readiness(self, reverse=False):
        write_json(self.root / 'qualification-readiness.json', {
            'tenantId': 'tenant_a', 'identityRevision': 1, 'releaseId': 'r1' if reverse else 'r2',
            'poolId': 'blue' if reverse else 'green', 'routeRevision': 2 if reverse else 1,
            'fence': 2 if reverse else 1, 'sampledAtMs': time.time_ns() // 1_000_000,
            'memoryTotalBytes': 10000, 'memoryAvailableBytes': 5000,
            'diskAvailableBytes': 100 * 1024 * 1024, 'rollbackBytes': 10 * 1024 * 1024, 'cpuPercent': 10,
            'cpuWindowSeconds': 120, 'activeTrials': 0, 'queuedTrials': 0,
            'sessionIdentity': 'lab_subject_a'})

    def invoke(self, action='preflight'):
        return importlib.import_module('deploy.release.web_qualification').qualify_web(
            {'root': str(self.root), 'id': self.payload['id']}, action=action)

    def stored(self):
        return json.loads((self.root / 'tenant_a.json').read_text())


class SignedHostQualification(unittest.TestCase):
    def setUp(self):
        self.lab = Lab(self)

    def test_signed_preflight_measures_real_endpoints_without_consuming_permit(self):
        self.assertEqual(self.lab.invoke()['action'], 'preflight')
        self.assertEqual(self.lab.stored(), self.lab.route)
        self.assertFalse((self.lab.root / 'qualification-state.json').exists())
        self.assertEqual(self.lab.invoke()['action'], 'preflight')
        gets = [item for item in self.lab.requests if item[1] == '/_liwan/release-readiness']
        self.assertEqual({item[0] for item in gets}, {'blue', 'green'})

    def test_switch_and_reverse_keep_generations_and_one_use_sequence(self):
        switched = self.lab.invoke('switch')
        self.assertEqual(switched['generation'], {'poolId': 'green', 'releaseId': 'r2', 'routeRevision': 2, 'fence': 2})
        self.assertEqual(self.lab.stored()['draining'], [self.lab.payload['basePin']])
        with self.assertRaises(ValueError):
            self.lab.invoke('switch')
        self.lab.readiness(reverse=True)
        self.lab.modes['green'] = 'identity'
        reversed_route = self.lab.invoke('reverse')
        self.assertEqual(reversed_route['generation'], {'poolId': 'blue', 'releaseId': 'r1', 'routeRevision': 3, 'fence': 3})
        self.assertEqual(len(self.lab.stored()['draining']), 2)
        self.assertEqual(json.loads((self.lab.root / 'qualification-state.json').read_text())['phase'], 'reversed')
        with self.assertRaises(ValueError):
            self.lab.invoke('reverse')

    def test_legacy_cannot_write_or_retire_qualified_root(self):
        from deploy.release import web_handover
        with self.assertRaises(ReleaseError):
            web_handover.rehearse_web_handover(self.lab.root, tenant=self.lab.payload['tenant'],
                source=self.lab.payload['baseline'], target=self.lab.payload['candidate'],
                expected=self.lab.payload['basePin'], target_pool='green',
                readiness=json.loads((self.lab.root / 'qualification-readiness.json').read_text()))
        self.assertEqual(self.lab.stored(), self.lab.route)

    def test_native_header_trickle_has_total_deadline(self):
        self.lab.modes['green'] = 'trickle-head'
        started = time.monotonic()
        with self.assertRaises(ValueError):
            self.lab.invoke('switch')
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(self.lab.stored(), self.lab.route)

    def cli(self, request, *options):
        command = [os.sys.executable, '-B', 'deploy/release/release.py', 'qualify-web', *options]
        return subprocess.run(command, input=request, capture_output=True, timeout=10,
                              env={key: os.environ[key] for key in ('PATH', 'PYTHONPATH', 'TMPDIR', 'TEMP', 'TMP') if key in os.environ})

    def test_cli_uses_exact_bounded_input_and_never_opens_operational_config(self):
        request = proof.canonical({'root': str(self.lab.root), 'id': self.lab.payload['id']})
        result = self.cli(request, '--environment', 'lab', '--action', 'preflight')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['generation']['poolId'], 'green')
        malformed = [request + b'{}', request[:-1] + b',"id":"' + b'1' * 32 + b'"}', b'x' * 65537,
                     proof.canonical({'root': str(self.lab.root), 'id': '1' * 32, 'token': 'never_echo_me'})]
        for raw in malformed:
            result = self.cli(raw, '--environment', 'lab', '--action', 'switch')
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                             (2, b'', b'RESULT: refused web_qualification_refused\n'))
        for options in [('--environment', 'production', '--action', 'switch'),
                        ('--environment', 'lab', '--action', 'switch', '--tag', 'never_echo_me'),
                        ('--environment', 'lab', '--environment', 'lab', '--action', 'switch'),
                        ('--environment', 'lab', '--action', 'switch', '--action', 'switch')]:
            result = self.cli(request, *options)
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                             (2, b'', b'RESULT: refused web_qualification_refused\n'))
        self.assertEqual(self.lab.stored(), self.lab.route)

    def assert_refused_unchanged(self, action='switch'):
        before = (self.lab.root / 'tenant_a.json').read_bytes()
        with self.assertRaises(ValueError):
            self.lab.invoke(action)
        self.assertEqual((self.lab.root / 'tenant_a.json').read_bytes(), before)

    def test_bad_native_identity_samples_bytes_and_redirect_fail_closed(self):
        for mode in ('identity', 'samples', 'bytes', 'cross-tenant', 'redirect'):
            with self.subTest(mode=mode):
                self.lab.modes['green'] = mode
                self.assert_refused_unchanged()
                self.assertFalse((self.lab.root / 'qualification-state.json').exists())
                self.assertFalse((self.lab.root / 'tenant_a.web-readiness.json').exists())

    def test_samples_and_job_uncertainty_are_not_assumed_idle(self):
        sample_path = self.lab.root / 'qualification-readiness.json'
        original = json.loads(sample_path.read_text())
        for field, value in [('activeTrials', 1), ('queuedTrials', 1), ('memoryAvailableBytes', 0),
                             ('diskAvailableBytes', 0), ('sampledAtMs', original['sampledAtMs'] - 15001),
                             ('cpuPercent', 81)]:
            with self.subTest(field=field):
                write_json(sample_path, {**original, field: value})
                self.assert_refused_unchanged()
        write_json(sample_path, original)
        for marker in ('run.json', 'halted.json', 'active-jobs.json', 'uncertain-jobs.json',
                       'active-trials.json', 'uncertain-trials.json', 'registry.json.pending'):
            path = self.lab.root / marker
            path.write_text('unknown')
            self.assert_refused_unchanged()
            path.unlink()

    def test_wrong_signature_host_private_key_and_signed_pin_tampering(self):
        envelope = self.lab.root / 'qualification-envelope.json'
        raw = envelope.read_bytes()
        value = json.loads(raw)
        value['signature'] = 'A' * 88
        envelope.write_bytes(proof.canonical(value))
        self.assert_refused_unchanged()
        envelope.write_bytes(raw)
        private = self.lab.root / 'qualification-private.pem'
        private.write_bytes(self.lab.fixture['private_key'].read_bytes())
        private.chmod(0o600)
        self.assert_refused_unchanged()
        private.unlink()
        pools_path = self.lab.root / 'pools.json'
        write_json(pools_path, {**self.lab.pools, 'schemaVersion': 2})
        self.assert_refused_unchanged()
        write_json(pools_path, self.lab.pools)
        receipt = self.lab.root / 'assets/releases/r2.json'
        original = receipt.read_bytes()
        document = json.loads(original)
        document['sourceDigest'] = '0' * 64
        write_json(receipt, document)
        self.assert_refused_unchanged()
        receipt.write_bytes(original)
        (self.lab.root / 'assets/_nuxt/r2.abcdefgh.js').write_bytes(b'wrong')
        self.assert_refused_unchanged()

    def test_immutable_registry_and_replay_are_bound_across_reverse(self):
        sentinel = {'tenantId': 'tenant_b', 'host': 'sentinel.liwan.test', 'database': 'liwan_scratch_b',
                    'filestore': 'liwan_scratch_b', 'enabled': True, 'registryRevision': 1}
        path = self.lab.root / 'registry.json'
        registry = json.loads(path.read_text())
        registry['targets'].append(sentinel)
        write_json(path, registry)
        sentinel_path = self.lab.root / 'tenant_b.json'
        write_json(sentinel_path, {**self.lab.route, 'tenantId': 'tenant_b'})
        sentinel_bytes = sentinel_path.read_bytes()
        self.lab.invoke('switch')
        self.lab.readiness(reverse=True)
        registry['snapshotRevision'] = 2
        write_json(path, registry)
        self.assert_refused_unchanged('reverse')
        registry['snapshotRevision'] = 1
        write_json(path, registry)
        envelope = self.lab.root / 'qualification-envelope.json'
        original = envelope.read_bytes()
        self.lab.payload['sequence'] = 2
        self.lab.issue()
        self.assert_refused_unchanged('reverse')
        envelope.write_bytes(original)
        self.lab.payload['sequence'] = 1
        self.lab.issue()
        self.lab.invoke('reverse')
        self.assertEqual(sentinel_path.read_bytes(), sentinel_bytes)

    def test_freshness_and_activity_rechecked_after_challenge_before_publish(self):
        from deploy.release import web_readiness
        original = web_readiness.probe_sessions
        def activity_after_probe(*args, **kwargs):
            original(*args, **kwargs)
            path = self.lab.root / 'qualification-readiness.json'
            write_json(path, {**json.loads(path.read_text()), 'activeTrials': 1})
        with patch.object(web_readiness, 'probe_sessions', activity_after_probe):
            self.assert_refused_unchanged()
        self.assertFalse((self.lab.root / 'qualification-state.json').exists())
        self.assertFalse((self.lab.root / 'tenant_a.web-readiness.json').exists())

    def test_concurrent_wakeup_never_replays_route(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        barrier = Barrier(2)
        def invoke():
            barrier.wait()
            try:
                return self.lab.invoke('switch')['generation']
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: invoke(), range(2)))
        self.assertEqual(len([item for item in results if item]), 1)
        self.assertEqual(self.lab.stored()['routeRevision'], 2)
        with Lock(self.lab.root / 'lock'):
            self.lab.readiness(reverse=True)
            self.assert_refused_unchanged('reverse')

    def test_crash_after_route_write_recovers_without_republishing(self):
        from deploy.release import web_handover
        publish = web_handover._publish
        def crash_after_route(root, path, value):
            publish(root, path, value)
            if path.name == 'tenant_a.json':
                raise OSError('synthetic crash')
        with patch.object(web_handover, '_publish', crash_after_route):
            with self.assertRaises(ValueError):
                self.lab.invoke('switch')
        self.assertEqual(self.lab.stored()['routeRevision'], 2)
        self.assertEqual(json.loads((self.lab.root / 'qualification-state.json').read_text())['phase'], 'switching')
        path = self.lab.root / 'qualification-readiness.json'
        data = json.loads(path.read_text())
        write_json(path, {**data, 'routeRevision': 2, 'fence': 2, 'sampledAtMs': time.time_ns() // 1_000_000})
        with patch.object(web_handover, '_publish', side_effect=AssertionError('must never replay')):
            before_challenges = len([item for item in self.lab.requests if item[1].startswith('/.well-known/')])
            self.assertTrue(self.lab.invoke('switch')['recovered'])
            after_challenges = len([item for item in self.lab.requests if item[1].startswith('/.well-known/')])
            self.assertEqual(after_challenges - before_challenges, 2)
        self.lab.readiness(reverse=True)
        with patch.object(web_handover, '_publish', crash_after_route):
            with self.assertRaises(ValueError):
                self.lab.invoke('reverse')
        self.assertEqual(self.lab.stored()['routeRevision'], 3)
        data = json.loads(path.read_text())
        write_json(path, {**data, 'routeRevision': 3, 'fence': 3, 'sampledAtMs': time.time_ns() // 1_000_000})
        with patch.object(web_handover, '_publish', side_effect=AssertionError('must never replay')):
            self.assertTrue(self.lab.invoke('reverse')['recovered'])

    def test_crash_before_route_write_stays_uncertain_and_preserves_leases(self):
        from deploy.release import web_handover
        publish = web_handover._publish
        def crash_before_route(root, path, value):
            if path.name == 'tenant_a.json':
                raise OSError('synthetic crash')
            publish(root, path, value)
        leases = self.lab.root / 'leases/tenant_a'
        leases.mkdir(parents=True)
        lease = leases / '11111111-1111-1111-1111-111111111111.json'
        lease.write_text('{"tenantId":"tenant_a","pid":123,"operation":"download","poolId":"blue","routeRevision":1,"fence":1}')
        original = lease.read_bytes()
        with patch.object(web_handover, '_publish', crash_before_route):
            self.assert_refused_unchanged()
        state = (self.lab.root / 'qualification-state.json').read_bytes()
        proof_bytes = (self.lab.root / 'tenant_a.web-readiness.json').read_bytes()
        self.assert_refused_unchanged()
        self.assertEqual((self.lab.root / 'qualification-state.json').read_bytes(), state)
        self.assertEqual((self.lab.root / 'tenant_a.web-readiness.json').read_bytes(), proof_bytes)
        self.assertEqual(lease.read_bytes(), original)

    def test_real_git_composition_receipt_to_signed_switch_and_reverse(self):
        from deploy.ci.lib.web_candidate import compose_candidate
        from deploy.test_web_candidate import History, LOCALE, EDITED
        with tempfile.TemporaryDirectory(prefix='liwan-qualified-source-') as directory:
            root = Path(directory)
            history = History(root)
            history.merge({LOCALE: EDITED})
            source = compose_candidate(history.repo, base=history.base, change=history.change,
                                       main=history.change, output=root / 'source.tar')
            self.lab.payload['source'] = source
            self.lab.payload['baseline']['liwanCommit'] = source['baseCommit']
            self.lab.payload['candidate']['liwanCommit'] = source['changeCommit']
            self.lab.payload['review'].update(changeCommit=source['changeCommit'], candidateTree=source['candidateTree'])
            checks = self.lab.fixture['observed']['checks']
            checks.update(candidateTree=source['candidateTree'], archiveSha256=source['archiveSha256'])
            self.lab.payload['build'].update(candidateTree=source['candidateTree'], archiveSha256=source['archiveSha256'],
                lockSha256=source['lockSha256'], checksSha256=hashlib.sha256(proof.canonical(checks)).hexdigest())
            self.lab.issue()
            self.assertEqual(self.lab.invoke('switch')['generation']['poolId'], 'green')
            self.lab.readiness(reverse=True)
            self.assertEqual(self.lab.invoke('reverse')['generation']['poolId'], 'blue')
            self.assertEqual(history.git('status', '--porcelain'), b'')

    def test_large_realistic_locale_samples_and_leading_dash_digit_scripts(self):
        self.lab = Lab(self, large=True)
        self.assertEqual(self.lab.invoke('switch')['generation']['poolId'], 'green')
        self.lab.readiness(reverse=True)
        self.assertEqual(self.lab.invoke('reverse')['generation']['poolId'], 'blue')
        paths = {item[1] for item in self.lab.requests}
        self.assertIn('/_nuxt/-abc1234.js', paths)
        self.assertIn('/_nuxt/3abc1234.js', paths)

    def test_approval_expiry_is_rechecked_after_durable_intent_and_proof(self):
        from deploy.release import web_handover, web_qualification
        self.lab.payload['expiresAtMs'] = time.time_ns() // 1_000_000 + 4000
        self.lab.issue()
        publish = web_handover._publish
        real_clock = time.time_ns
        expired = False
        def clock():
            return self.lab.payload['expiresAtMs'] * 1_000_000 if expired else real_clock()
        def publish_then_expire(root, path, value):
            nonlocal expired
            publish(root, path, value)
            if path.name == 'tenant_a.web-readiness.json':
                expired = True
        with patch.object(web_qualification.time, 'time_ns', clock), patch.object(web_handover, '_publish', publish_then_expire):
            self.assert_refused_unchanged()
        self.assertEqual(json.loads((self.lab.root / 'qualification-state.json').read_text())['phase'], 'switching')
        self.assertTrue((self.lab.root / 'tenant_a.web-readiness.json').exists())

    def test_post_probe_asset_or_activity_change_never_publishes(self):
        from deploy.release import web_handover
        publish = web_handover._publish
        def activate_after_proof(root, path, value):
            publish(root, path, value)
            if path.name == 'tenant_a.web-readiness.json':
                (root / 'uncertain-jobs.json').write_text('unknown')
        with patch.object(web_handover, '_publish', activate_after_proof):
            self.assert_refused_unchanged()
        before = (self.lab.root / 'qualification-state.json').read_bytes()
        self.assert_refused_unchanged()
        self.assertEqual((self.lab.root / 'qualification-state.json').read_bytes(), before)

    def test_recovery_refuses_missing_proof_ambiguous_route_and_stale_samples(self):
        from deploy.release import web_handover
        publish = web_handover._publish
        def crash_after_route(root, path, value):
            publish(root, path, value)
            if path.name == 'tenant_a.json':
                raise OSError('synthetic crash')
        with patch.object(web_handover, '_publish', crash_after_route):
            with self.assertRaises(ValueError):
                self.lab.invoke('switch')
        # The old sample binds generation one, not the completed generation two.
        self.assert_refused_unchanged()
        path = self.lab.root / 'qualification-readiness.json'
        sample = json.loads(path.read_text())
        write_json(path, {**sample, 'routeRevision': 2, 'fence': 2})
        route = self.lab.stored()
        write_json(self.lab.root / 'tenant_a.json', {**route, 'draining': []})
        self.assert_refused_unchanged()
        write_json(self.lab.root / 'tenant_a.json', route)
        (self.lab.root / 'tenant_a.web-readiness.json').unlink()
        self.assert_refused_unchanged()
        self.assertEqual(json.loads((self.lab.root / 'qualification-state.json').read_text())['phase'], 'switching')

    def test_legacy_writer_cannot_race_qualification_marker_provisioning(self):
        from deploy.release import web_handover, web_readiness
        marker = self.lab.root / '.web-qualification-lab'
        marker.unlink()
        stash = self.lab.root / 'saved-roles'
        stash.mkdir()
        for path in self.lab.root.iterdir():
            if path.name.startswith('qualification-'):
                path.rename(stash / path.name)
        original = web_readiness.probe_sessions
        def mark_during_probe(*args, **kwargs):
            original(*args, **kwargs)
            marker.write_text('isolated-qualification-only\n')
        before = (self.lab.root / 'tenant_a.json').read_bytes()
        with patch.object(web_readiness, 'probe_sessions', mark_during_probe):
            with self.assertRaises(ReleaseError):
                web_handover.rehearse_web_handover(self.lab.root, tenant=self.lab.payload['tenant'],
                    source=self.lab.payload['baseline'], target=self.lab.payload['candidate'],
                    expected=self.lab.payload['basePin'], target_pool='green',
                    readiness=json.loads((stash / 'qualification-readiness.json').read_text()))
        self.assertEqual((self.lab.root / 'tenant_a.json').read_bytes(), before)
        self.assertFalse((self.lab.root / 'tenant_a.web-readiness.json').exists())

    def test_raw_root_spelling_must_be_canonical(self):
        from deploy.release.web_qualification import qualify_web
        for suffix in ('/', '/.', '//'):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                qualify_web({'root': str(self.lab.root) + suffix, 'id': self.lab.payload['id']}, action='preflight')
        self.assertEqual(self.lab.stored(), self.lab.route)

    def test_partial_qualification_root_still_blocks_legacy_switch_and_retire(self):
        from deploy.release import web_handover
        marker = self.lab.root / '.web-qualification-lab'
        marker.unlink()
        with self.assertRaises(ReleaseError):
            web_handover.rehearse_web_handover(self.lab.root, tenant=self.lab.payload['tenant'],
                source=self.lab.payload['baseline'], target=self.lab.payload['candidate'],
                expected=self.lab.payload['basePin'], target_pool='green',
                readiness=json.loads((self.lab.root / 'qualification-readiness.json').read_text()))
        marker.write_text('isolated-qualification-only\n')
        switched = self.lab.invoke('switch')
        marker.unlink()
        before = (self.lab.root / 'tenant_a.json').read_bytes()
        with self.assertRaises(ReleaseError):
            web_handover.retire_web_generation(self.lab.root, tenant=self.lab.payload['tenant'],
                expected=switched['generation'], generation=self.lab.payload['basePin'])
        self.assertEqual((self.lab.root / 'tenant_a.json').read_bytes(), before)
        self.assertFalse((self.lab.root / 'tenant_a.blue.1.retired').exists())

    def test_rotated_probe_setting_after_native_check_cannot_publish(self):
        from deploy.release import web_handover
        publish = web_handover._publish
        def rotate_after_proof(root, path, value):
            publish(root, path, value)
            if path.name == 'tenant_a.web-readiness.json':
                write_json(root / 'qualification-probes.json', {**self.lab.tokens, 'green': os.urandom(32).hex()})
        with patch.object(web_handover, '_publish', rotate_after_proof):
            self.assert_refused_unchanged()

    def test_late_forward_proof_deletion_or_mutation_prevents_route_publication(self):
        from deploy.release import web_handover
        publish = web_handover._publish
        for mutation in ('delete', 'overwrite'):
            with self.subTest(mutation=mutation):
                self.lab = Lab(self)
                def change_after_proof(root, path, value):
                    publish(root, path, value)
                    if path.name == 'tenant_a.web-readiness.json':
                        if mutation == 'delete':
                            path.unlink()
                        else:
                            write_json(path, {'invalid': True})
                with patch.object(web_handover, '_publish', change_after_proof):
                    self.assert_refused_unchanged()
                self.assertEqual(json.loads((self.lab.root / 'qualification-state.json').read_text())['phase'], 'switching')
                self.assert_refused_unchanged()

    def test_late_reverse_proof_deletion_or_mutation_preserves_uncertain_intent(self):
        from deploy.release import web_qualification
        for mutation in ('delete', 'overwrite'):
            with self.subTest(mutation=mutation):
                self.lab = Lab(self)
                self.lab.invoke('switch')
                self.lab.readiness(reverse=True)
                write = web_qualification.write_json
                def change_after_intent(path, value):
                    write(path, value)
                    if path.name == 'qualification-state.json' and value['phase'] == 'reversing':
                        proof_path = path.parent / 'tenant_a.web-readiness.json'
                        if mutation == 'delete':
                            proof_path.unlink()
                        else:
                            write(proof_path, {'invalid': True})
                with patch.object(web_qualification, 'write_json', change_after_intent):
                    self.assert_refused_unchanged('reverse')
                self.assertEqual(json.loads((self.lab.root / 'qualification-state.json').read_text())['phase'], 'reversing')
                self.assert_refused_unchanged('reverse')

    def test_retired_forward_target_after_proof_cannot_become_serving(self):
        from deploy.release import web_handover
        publish = web_handover._publish
        def retire_after_proof(root, path, value):
            publish(root, path, value)
            if path.name == 'tenant_a.web-readiness.json':
                (root / 'tenant_a.green.2.retired').write_text('retired')
        with patch.object(web_handover, '_publish', retire_after_proof):
            self.assert_refused_unchanged()
        self.assertEqual(json.loads((self.lab.root / 'qualification-state.json').read_text())['phase'], 'switching')

    def test_retired_reverse_target_after_intent_cannot_become_serving(self):
        from deploy.release import web_qualification
        self.lab.invoke('switch')
        self.lab.readiness(reverse=True)
        write = web_qualification.write_json
        def retire_after_intent(path, value):
            write(path, value)
            if path.name == 'qualification-state.json' and value['phase'] == 'reversing':
                (path.parent / 'tenant_a.blue.3.retired').write_text('retired')
        with patch.object(web_qualification, 'write_json', retire_after_intent):
            self.assert_refused_unchanged('reverse')
        self.assertEqual(json.loads((self.lab.root / 'qualification-state.json').read_text())['phase'], 'reversing')

    def test_permit_expiring_inside_last_signature_verification_cannot_publish(self):
        from deploy.release import web_admission, web_qualification
        for action in ('switch', 'reverse'):
            with self.subTest(action=action):
                self.lab = Lab(self)
                self.lab.payload['expiresAtMs'] = time.time_ns() // 1_000_000 + 4000
                self.lab.issue()
                if action == 'reverse':
                    self.lab.invoke('switch')
                    self.lab.readiness(reverse=True)
                verify, real_clock = web_admission.verify_qualification, time.time_ns
                pending_verifications, expired = 0, False
                pending_phase = 'switching' if action == 'switch' else 'reversing'
                def clock():
                    return self.lab.payload['expiresAtMs'] * 1_000_000 if expired else real_clock()
                def verify_then_expire(*args, **kwargs):
                    nonlocal pending_verifications, expired
                    value = verify(*args, **kwargs)
                    journal = self.lab.root / 'qualification-state.json'
                    if journal.exists() and json.loads(journal.read_text())['phase'] == pending_phase:
                        pending_verifications += 1
                        if pending_verifications == 2:
                            expired = True
                    return value
                with patch.object(web_qualification.time, 'time_ns', clock), patch.object(web_admission, 'verify_qualification', verify_then_expire):
                    self.assert_refused_unchanged(action)
                self.assertTrue(expired)
                self.assertEqual(json.loads((self.lab.root / 'qualification-state.json').read_text())['phase'], pending_phase)

    def test_clock_rollback_inside_last_verification_is_not_renewed_validity(self):
        from deploy.release import web_admission, web_qualification
        path = self.lab.root / 'qualification-readiness.json'
        sample = json.loads(path.read_text())
        write_json(path, {**sample, 'sampledAtMs': sample['sampledAtMs'] - 2000})
        verify, real_clock = web_admission.verify_qualification, time.time_ns
        pending_verifications, rolled_back = 0, False
        old_clock = real_clock() - 500_000_000
        def clock():
            return old_clock if rolled_back else real_clock()
        def verify_then_roll_back(*args, **kwargs):
            nonlocal pending_verifications, rolled_back
            value = verify(*args, **kwargs)
            if (self.lab.root / 'qualification-state.json').exists():
                pending_verifications += 1
                if pending_verifications == 2:
                    rolled_back = True
            return value
        with patch.object(web_qualification.time, 'time_ns', clock), patch.object(web_admission, 'verify_qualification', verify_then_roll_back):
            self.assert_refused_unchanged()
        self.assertTrue(rolled_back)

    def test_expiry_after_last_durable_proof_check_still_blocks_switch_and_reverse(self):
        from deploy.release import web_handover, web_qualification
        for action in ('switch', 'reverse'):
            with self.subTest(action=action):
                self.lab = Lab(self)
                self.lab.payload['expiresAtMs'] = time.time_ns() // 1_000_000 + 4000
                self.lab.issue()
                if action == 'reverse':
                    self.lab.invoke('switch')
                    self.lab.readiness(reverse=True)
                check_proof, real_clock = web_handover._require_proof, time.time_ns
                expired = False
                phase = 'switching' if action == 'switch' else 'reversing'
                def clock():
                    return self.lab.payload['expiresAtMs'] * 1_000_000 if expired else real_clock()
                def check_then_expire(path, expected):
                    nonlocal expired
                    check_proof(path, expected)
                    journal = self.lab.root / 'qualification-state.json'
                    if journal.exists() and json.loads(journal.read_text())['phase'] == phase:
                        expired = True
                with patch.object(web_qualification.time, 'time_ns', clock), patch.object(web_handover, '_require_proof', check_then_expire):
                    self.assert_refused_unchanged(action)
                self.assertTrue(expired)

    def test_missing_proof_after_cas_never_records_false_completion(self):
        from deploy.release import web_handover
        for action in ('switch', 'reverse'):
            with self.subTest(action=action):
                self.lab = Lab(self)
                if action == 'reverse':
                    self.lab.invoke('switch')
                    self.lab.readiness(reverse=True)
                publish = web_handover._publish
                def publish_then_lose_proof(root, path, value):
                    publish(root, path, value)
                    if path.name == 'tenant_a.json':
                        (root / 'tenant_a.web-readiness.json').unlink()
                with patch.object(web_handover, '_publish', publish_then_lose_proof):
                    with self.assertRaises(ValueError):
                        self.lab.invoke(action)
                self.assertEqual(self.lab.stored()['routeRevision'], 2 if action == 'switch' else 3)
                self.assertEqual(json.loads((self.lab.root / 'qualification-state.json').read_text())['phase'],
                                 'switching' if action == 'switch' else 'reversing')
                self.assert_refused_unchanged(action)

    def pending_after_cas(self, action, *, short_lifetime=False):
        from deploy.release import web_handover
        self.lab = Lab(self)
        if short_lifetime:
            self.lab.payload['expiresAtMs'] = time.time_ns() // 1_000_000 + 4000
            self.lab.issue()
        if action == 'reverse':
            self.lab.invoke('switch')
            self.lab.readiness(reverse=True)
        publish = web_handover._publish
        def crash_after_route(root, path, value):
            publish(root, path, value)
            if path.name == 'tenant_a.json':
                raise OSError('synthetic crash')
        with patch.object(web_handover, '_publish', crash_after_route):
            with self.assertRaises(ValueError):
                self.lab.invoke(action)
        self.lab.readiness(reverse=action == 'reverse')
        sample_path = self.lab.root / 'qualification-readiness.json'
        sample = json.loads(sample_path.read_text())
        actual = self.lab.stored()
        write_json(sample_path, {**sample, 'routeRevision': actual['routeRevision'], 'fence': actual['fence']})

    def test_recovery_rereads_durable_proof_after_final_journal_validation(self):
        from deploy.release import web_admission
        for action in ('switch', 'reverse'):
            with self.subTest(action=action):
                self.pending_after_cas(action)
                state_path = self.lab.root / 'qualification-state.json'
                prior = state_path.read_bytes()
                read = web_admission.read_lab_json
                journal_reads = 0
                def read_then_lose_proof(root, name):
                    nonlocal journal_reads
                    value = read(root, name)
                    if name == 'qualification-state.json':
                        journal_reads += 1
                        if journal_reads == 2:
                            (root / 'tenant_a.web-readiness.json').unlink()
                    return value
                with patch.object(web_admission, 'read_lab_json', read_then_lose_proof):
                    self.assert_refused_unchanged(action)
                self.assertGreaterEqual(journal_reads, 2)
                self.assertEqual(state_path.read_bytes(), prior)

    def test_recovery_expiry_inside_last_signature_never_completes(self):
        from deploy.release import web_admission, web_qualification
        for action in ('switch', 'reverse'):
            with self.subTest(action=action):
                self.pending_after_cas(action, short_lifetime=True)
                prior = (self.lab.root / 'qualification-state.json').read_bytes()
                verify, real_clock = web_admission.verify_qualification, time.time_ns
                verifications, expired = 0, False
                def clock():
                    return self.lab.payload['expiresAtMs'] * 1_000_000 if expired else real_clock()
                def verify_then_expire(*args, **kwargs):
                    nonlocal verifications, expired
                    value = verify(*args, **kwargs)
                    verifications += 1
                    if verifications == 5:
                        expired = True
                    return value
                with patch.object(web_qualification.time, 'time_ns', clock), patch.object(web_admission, 'verify_qualification', verify_then_expire):
                    self.assert_refused_unchanged(action)
                self.assertTrue(expired)
                self.assertEqual((self.lab.root / 'qualification-state.json').read_bytes(), prior)

    def test_journal_mutation_inside_last_verification_never_publishes(self):
        from deploy.release import web_admission
        for action in ('switch', 'reverse'):
            with self.subTest(action=action):
                self.lab = Lab(self)
                if action == 'reverse':
                    self.lab.invoke('switch')
                    self.lab.readiness(reverse=True)
                verify = web_admission.verify_qualification
                phase = 'switching' if action == 'switch' else 'reversing'
                pending_verifications = 0
                def verify_then_change_journal(*args, **kwargs):
                    nonlocal pending_verifications
                    value = verify(*args, **kwargs)
                    state_path = self.lab.root / 'qualification-state.json'
                    if state_path.exists():
                        record = json.loads(state_path.read_text())
                        if record['phase'] == phase:
                            pending_verifications += 1
                            if pending_verifications == 2:
                                write_json(state_path, {**record, 'phase': 'switched' if action == 'switch' else 'reversed'})
                    return value
                with patch.object(web_admission, 'verify_qualification', verify_then_change_journal):
                    self.assert_refused_unchanged(action)
                self.assertEqual(pending_verifications, 2)

    def test_expiry_during_cas_keeps_intent_instead_of_false_completion(self):
        from deploy.release import web_handover, web_qualification
        for action in ('switch', 'reverse'):
            with self.subTest(action=action):
                self.lab = Lab(self)
                if action == 'reverse':
                    self.lab.invoke('switch')
                    self.lab.readiness(reverse=True)
                publish, real_clock = web_handover._publish, time.time_ns
                expired = False
                def clock():
                    return self.lab.payload['expiresAtMs'] * 1_000_000 if expired else real_clock()
                def publish_then_expire(root, path, value):
                    nonlocal expired
                    publish(root, path, value)
                    if path.name == 'tenant_a.json':
                        expired = True
                with patch.object(web_qualification.time, 'time_ns', clock), patch.object(web_handover, '_publish', publish_then_expire):
                    with self.assertRaises(ValueError):
                        self.lab.invoke(action)
                self.assertTrue(expired)
                self.assertEqual(self.lab.stored()['routeRevision'], 2 if action == 'switch' else 3)
                self.assertEqual(json.loads((self.lab.root / 'qualification-state.json').read_text())['phase'],
                                 'switching' if action == 'switch' else 'reversing')
