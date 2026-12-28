"""Offline regressions for the scratch-only cohort runner."""
import copy
import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tools.perf import cohorts


def fixture(count=2):
    return {'database': 'liwan_scratch_cohorts', 'users': [
        {'login': f'fixture-{i}', 'password': f'private-{i}', 'uid': i + 1, 'company_id': 17}
        for i in range(count)
    ]}


class FixtureTests(unittest.TestCase):
    def test_manifest_requires_private_regular_scratch_fixture_and_unique_identities(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'fixture.json'
            path.write_text(json.dumps(fixture()))
            path.chmod(0o600)
            self.assertEqual(cohorts.load_manifest(path)['users'][1]['uid'], 2)
            path.chmod(0o644)
            with self.assertRaises(cohorts.CohortError):
                cohorts.load_manifest(path)
        for change in (
            {'database': 'liwan_dev'}, {'database': 'liwan_scratch_'},
            {'database': 'liwan_scratch_a.*'}, {'users': []},
            {'users': [fixture()['users'][0]] * 2},
            {'users': [{**fixture()['users'][0], 'uid': True}]},
            {'users': [{**fixture()['users'][0], 'password': ''}]},
        ):
            with self.subTest(change=list(change)):
                with self.assertRaises(cohorts.CohortError):
                    cohorts.validate_manifest({**fixture(), **change})

    def test_explicit_caps_bound_steps_work_and_deadlines(self):
        options = cohorts.options(['--manifest', 'private.json', '--port', '8196'])
        self.assertEqual(options.steps, [1, 2, 4, 8, 10])
        for extra in (
            ['--port', '8069'], ['--steps', '1,11'], ['--steps', '2,1'],
            ['--max-concurrency', '65'], ['--runs', '0'], ['--runs', '101'],
            ['--timeout', 'nan'], ['--timeout', '31'], ['--deadline', 'inf'],
        ):
            with self.subTest(extra=extra), self.assertRaises(SystemExit):
                with mock.patch('sys.stderr', io.StringIO()):
                    cohorts.options(['--manifest', 'private.json', '--port', '8196', *extra])
        explicit = cohorts.options(['--manifest', 'p', '--port', '8196', '--steps', '1,12', '--max-concurrency', '12'])
        self.assertEqual(explicit.steps, [1, 12])


class WireTests(unittest.TestCase):
    def test_device_auth_uses_only_own_token_rotates_and_verifies_identity(self):
        user = {**fixture()['users'][0], 'device_token': 'a' * 43}
        cohorts.validate_manifest({**fixture(1), 'users': [user]})
        client = cohorts.Client(8196, 1)
        connections = [
            self.connection(b'{"result":{"uid":null}}', cookie='session_id=pending; Path=/'),
            self.connection(b'{"id":1,"company":{"id":17}}', cookie='session_id=final; Path=/'),
            self.connection(b'{"id":1,"company":{"id":17}}'),
        ]
        with mock.patch.object(cohorts.http.client, 'HTTPConnection', side_effect=connections):
            self.assertEqual(client.login('liwan_scratch_cohorts', user), 'final')
        self.assertNotIn('Cookie', connections[0].request.call_args.kwargs['headers'])
        self.assertEqual(connections[1].request.call_args.args[:2], ('POST', '/api/v1/auth/device'))
        self.assertEqual(connections[1].request.call_args.kwargs['headers']['Cookie'], 'session_id=pending; liwan_device=' + 'a' * 43)
        self.assertEqual(connections[2].request.call_args.kwargs['headers']['Cookie'], 'session_id=final')

    def test_device_auth_refuses_malformed_pending_wrong_identity_and_unrotated_cookie(self):
        user = {**fixture()['users'][0], 'device_token': 'a' * 43}
        for pending, final_body, final_cookie in (
            (b'{"result":{}}', b'{}', 'session_id=final'),
            (b'{"result":{"uid":false}}', b'{}', 'session_id=final'),
            (b'{"result":{"uid":null}}', b'{"id":2,"company":{"id":17}}', 'session_id=final'),
            (b'{"result":{"uid":null}}', b'{"id":1,"company":{"id":99}}', 'session_id=final'),
            (b'{"result":{"uid":null}}', b'{"id":1,"company":{"id":17}}', 'session_id=pending'),
        ):
            with self.subTest(pending=pending, final_cookie=final_cookie):
                client = cohorts.Client(8196, 1)
                responses = [self.connection(pending, cookie='session_id=pending'), self.connection(final_body, cookie=final_cookie)]
                with mock.patch.object(cohorts.http.client, 'HTTPConnection', side_effect=responses):
                    with self.assertRaises(cohorts.CohortError):
                        client.login('liwan_scratch_cohorts', user)

    def test_manifest_refuses_duplicate_or_malformed_device_tokens(self):
        for token in ('', 'has;cookie=injection', 'a' * 42, 'a' * 44):
            with self.assertRaises(cohorts.CohortError):
                cohorts.validate_manifest({**fixture(1), 'users': [{**fixture()['users'][0], 'device_token': token}]})
        users = [{**user, 'device_token': 'a' * 43} for user in fixture()['users']]
        with self.assertRaises(cohorts.CohortError):
            cohorts.validate_manifest({**fixture(), 'users': users})

    def test_pending_session_used_by_another_identity_is_refused_before_device_step(self):
        client = cohorts.Client(8196, 1)
        client.reserved_sessions = {'pending'}
        response = self.connection(b'{"result":{"uid":null}}', cookie='session_id=pending')
        with mock.patch.object(cohorts.http.client, 'HTTPConnection', return_value=response) as transport:
            with self.assertRaises(cohorts.CohortError):
                client.login('liwan_scratch_cohorts', {**fixture()['users'][0], 'device_token': 'a' * 43})
        self.assertEqual(transport.call_count, 1)

    def connection(self, body, status=200, cookie=None):
        response = mock.Mock()
        response.status = status
        response.read1.side_effect = [body, b'']
        response.getheaders.return_value = [('Set-Cookie', cookie)] if cookie else []
        connection = mock.Mock()
        connection.getresponse.return_value = response
        return connection

    def test_transport_refuses_arbitrary_paths_redirects_and_unbounded_bodies(self):
        client = cohorts.Client(8196, 0.1)
        for path in ('https://remote.test/', '//remote.test/', '/api/v1/tasks/1', '/api/v1/me?other=1'):
            with self.assertRaises(cohorts.CohortError):
                client.get(path)
        with mock.patch.object(cohorts.http.client, 'HTTPConnection', return_value=self.connection(b'{}')):
            with self.assertRaises(cohorts.CohortError):
                client.call('/api/v1/me', {'unwanted': 'write'})
        connection = self.connection(b'x' * (cohorts.MAX_BODY + 1))
        with mock.patch.object(cohorts.http.client, 'HTTPConnection', return_value=connection):
            with self.assertRaises(cohorts.CohortError):
                client.get('/api/v1/me')
        connection.getresponse.return_value.close.assert_called_once()
        with mock.patch.object(cohorts.http.client, 'HTTPConnection', return_value=self.connection(b'', 302)):
            with self.assertRaises(cohorts.CohortError) as caught:
                client.get('/api/v1/me')
        self.assertEqual(caught.exception.status, 302)

    def test_failure_does_not_expose_upstream_body_credentials_or_url(self):
        client = cohorts.Client(8196, 0.1)
        for error in (OSError('private-password'), TimeoutError('private-password')):
            with mock.patch.object(cohorts.http.client, 'HTTPConnection', side_effect=error):
                with self.assertRaises(cohorts.CohortError) as caught:
                    client.get('/api/v1/me')
            self.assertNotIn('private', str(caught.exception))
            self.assertNotIn('secret', str(caught.exception))

    def test_login_checks_uid_and_dedicated_session_and_only_posts_authentication(self):
        client = cohorts.Client(8196, 1)
        connection = self.connection(b'{"result":{"uid":1}}', cookie='session_id=private-session; Path=/; HttpOnly')
        with mock.patch.object(cohorts.http.client, 'HTTPConnection', return_value=connection):
            self.assertEqual(client.login('liwan_scratch_cohorts', fixture()['users'][0]), 'private-session')
        args, kwargs = connection.request.call_args
        self.assertEqual(args[:2], ('POST', '/web/session/authenticate'))
        self.assertEqual(json.loads(kwargs['body'])['params']['login'], 'fixture-0')
        bad = self.connection(b'{"result":{"uid":2}}', cookie='session_id=other; Path=/')
        with mock.patch.object(cohorts.http.client, 'HTTPConnection', return_value=bad):
            with self.assertRaises(cohorts.CohortError):
                client.login('liwan_scratch_cohorts', fixture()['users'][0])

    def test_slow_body_cannot_extend_request_deadline(self):
        client = cohorts.Client(8196, 1)
        connection = self.connection(b'{}')
        # First tick sets the deadline, next admits connect, third reaches body deadline.
        with mock.patch.object(cohorts.http.client, 'HTTPConnection', return_value=connection), \
                mock.patch.object(cohorts.time, 'monotonic', side_effect=[0, 0, 2]):
            with self.assertRaises(cohorts.CohortError) as caught:
                client.get('/api/v1/me')
        self.assertEqual(caught.exception.code, 'timeout')

    def test_total_timeout_interrupts_slow_headers(self):
        client = cohorts.Client(8196, .01)
        connection = self.connection(b'{}')
        interrupted = threading.Event()
        connection.sock.shutdown.side_effect = lambda _how: interrupted.set()

        def slow_headers():
            if interrupted.wait(.2):
                message = 'private-header-data'
                raise OSError(message)
            return self.connection(b'{}').getresponse()

        connection.getresponse.side_effect = slow_headers
        with mock.patch.object(cohorts.http.client, 'HTTPConnection', return_value=connection):
            with self.assertRaises(cohorts.CohortError) as caught:
                client.get('/api/v1/me')
        self.assertTrue(interrupted.is_set())
        self.assertEqual(caught.exception.code, 'timeout')

    def test_shapes_and_identity_are_checked(self):
        user = fixture()['users'][0]
        cohorts.validate_body('/api/v1/me', {'id': 1, 'company': {'id': 17}}, user)
        cohorts.validate_body('/api/v1/projects?minimal=1&limit=21', [{'id': 8, 'name': 'Project'}], user)
        cohorts.validate_body('/api/v1/tasks?filter=mine&limit=50', {'items': [{'id': 3}], 'total': 1}, user)
        cohorts.validate_body('/api/v1/tasks/summary?filter=mine', {'total': 1, 'open': 1, 'overdue': 0, 'done': 0}, user)
        for path, body in (
            ('/api/v1/me', {'id': 2, 'company': {'id': 17}}),
            ('/api/v1/me', {'id': 1, 'company': {'id': 99}}),
            ('/api/v1/tasks?filter=mine&limit=50', {'items': [], 'total': True}),
            ('/api/v1/tasks/summary?filter=mine', {'total': 0}),
            ('/api/v1/projects?minimal=1&limit=21', {'items': []}),
        ):
            with self.subTest(path=path), self.assertRaises(cohorts.CohortError):
                cohorts.validate_body(path, body, user)


class FakeClient:
    lock = threading.Lock()
    active = set()
    peak = 0
    fail = False

    def __init__(self, port, timeout):
        self.user = None
        self.session = None

    def login(self, database, user):
        self.user = user
        self.session = f'synthetic-{user["uid"]}'
        return self.session

    def get(self, path):
        with self.lock:
            if self.session in self.active:
                message = 'a session was reused concurrently'
                raise AssertionError(message)
            self.active.add(self.session)
            type(self).peak = max(type(self).peak, len(self.active))
        try:
            time.sleep(0.002)
            if self.fail:
                cohorts.fail('http_status', 403)
            if path == '/api/v1/me':
                body = {'id': self.user['uid'], 'company': {'id': 17}}
            elif path.startswith('/api/v1/tasks/summary'):
                body = {'total': 1, 'open': 1, 'overdue': 0, 'done': 0}
            elif path.startswith('/api/v1/tasks?'):
                body = {'items': [{'id': 3}], 'total': 1}
            else:
                body = [{'id': 8, 'name': 'Project'}]
            return 0.002, 200, 42, body
        finally:
            with self.lock:
                self.active.remove(self.session)


class CohortTests(unittest.TestCase):
    def setUp(self):
        FakeClient.active = set()
        FakeClient.peak = 0
        FakeClient.fail = False

    def test_independent_cohorts_record_metrics_without_fixture_secrets(self):
        manifest = fixture()
        with mock.patch.object(cohorts, 'Client', FakeClient):
            report = cohorts.run(manifest, port=8196, steps=[1, 2], runs=8, timeout=1, deadline=30)
        self.assertTrue(report['ok'])
        self.assertEqual([step['concurrency'] for step in report['cohorts']], [1, 2])
        self.assertEqual(report['cohorts'][1]['requests'], 64)
        self.assertEqual(FakeClient.peak, 2)
        self.assertGreater(report['cohorts'][1]['throughput_rps'], 0)
        self.assertIsNone(report['cohorts'][0]['routes'][0]['p95_s'])
        for secret in ('private-', 'fixture-', 'synthetic-', 'liwan_scratch_cohorts', 'company_id'):
            self.assertNotIn(secret, json.dumps(report))

    def test_failure_stops_ramp_and_duplicate_sessions_are_refused(self):
        FakeClient.fail = True
        with mock.patch.object(cohorts, 'Client', FakeClient):
            report = cohorts.run(fixture(), port=8196, steps=[1, 2], runs=2, timeout=1, deadline=30)
        self.assertFalse(report['ok'])
        self.assertEqual(len(report['cohorts']), 0)
        self.assertEqual(report['failure']['code'], 'http_status')
        FakeClient.fail = False
        original = FakeClient.login

        def same_session(client, database, user):
            original(client, database, user)
            client.session = 'shared'
            return 'shared'

        with mock.patch.object(cohorts, 'Client', FakeClient), mock.patch.object(FakeClient, 'login', same_session):
            report = cohorts.run(copy.deepcopy(fixture()), port=8196, steps=[1, 2], runs=2, timeout=1, deadline=30)
        self.assertFalse(report['ok'])
        self.assertEqual(report['failure']['code'], 'shared_session')

    def test_read_failure_records_partial_cohort_and_stops_later_steps(self):
        class ForbiddenSummary(FakeClient):
            def get(self, path):
                if path.startswith('/api/v1/tasks/summary'):
                    cohorts.fail('http_status', 403)
                return super().get(path)

        with mock.patch.object(cohorts, 'Client', ForbiddenSummary):
            report = cohorts.run(fixture(), port=8196, steps=[1, 2], runs=2, timeout=1, deadline=30)
        self.assertFalse(report['ok'])
        self.assertEqual(len(report['cohorts']), 1)
        self.assertEqual(report['cohorts'][0]['requests'], 2)
        self.assertEqual(report['cohorts'][0]['failures'], [{'code': 'http_status', 'status': 403}])

    def test_p95_uses_enough_samples_and_global_deadline_stops_setup(self):
        stats = cohorts.summary([(float(i), 200, 1) for i in range(1, 31)])
        self.assertEqual(stats['p50_s'], 15.5)
        self.assertEqual(stats['p95_s'], 29)
        with mock.patch.object(cohorts, 'Client', FakeClient):
            report = cohorts.run(fixture(), port=8196, steps=[1, 2], runs=2, timeout=.001, deadline=.001)
        self.assertFalse(report['ok'])
        self.assertEqual(report['failure']['code'], 'deadline')


if __name__ == '__main__':
    unittest.main()
