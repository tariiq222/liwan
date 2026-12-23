# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Signing, the address rules and the network seam of outbound events (spec sections 4 and 5). No test reaches the network."""
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .events_common import (
    PUBLIC_ADDRESS,
    URL,
    EventsCase,
    FakeConnection,
    FakeResponse,
)
from odoo.addons.liwan_integrations_sa.models import webhook_sender
from odoo.addons.liwan_integrations_sa.models.constants import RESPONSE_READ_MAX_BYTES
from odoo.addons.liwan_integrations_sa.models.webhook_sender import (
    AddressRefused,
    is_blocked,
    parse_url,
    signature_header,
)

FIXTURES = Path(__file__).resolve().parents[3] / 'packages' / 'contracts' / 'fixtures' / 'events'
TOLERANCE = 300
HEX_DIGEST = re.compile(r'^[0-9a-f]{64}$')
TIMESTAMP = re.compile(r'^(0|[1-9][0-9]*)$')
TOKEN = re.compile(r'^whsec_[A-Za-z0-9_-]{43}$')


def receiver_parse(header):
    """The receiver's grammar (``apps/control-plane/src/events/signature.ts``): one decimal ``t``, one or two ``v1``."""
    t, v1 = None, []
    for part in header.split(','):
        key, separator, entry = part.partition('=')
        key, entry = key.strip(), entry.strip()
        if not separator or not key:
            return None
        if key == 't':
            if t is not None:
                return None
            t = entry
        elif key == 'v1':
            v1.append(entry)
    if t is None or not TIMESTAMP.match(t) or not 1 <= len(v1) <= 2:
        return None
    return t, v1


def receiver_verifies(secret, header, body, now):
    """A line-by-line port of ``verifySignature``: tolerance both ways, lowercase 64-hex digests, constant time."""
    parsed = receiver_parse(header)
    if parsed is None or abs(now - int(parsed[0])) > TOLERANCE:
        return False
    expected = hmac.new(secret.encode('utf-8'), parsed[0].encode() + b'.' + body, hashlib.sha256).digest()
    return any(
        HEX_DIGEST.match(candidate) and hmac.compare_digest(expected, bytes.fromhex(candidate)) for candidate in parsed[1]
    )


@tagged('post_install', '-at_install', 'liwan')
class TestEventSignature(EventsCase):

    def test_the_header_equals_the_receiver_rule_on_every_signed_fixture(self):
        fixtures = sorted(FIXTURES.glob('*.json'))
        self.assertTrue(fixtures, 'the signed event fixtures are part of the checkout')
        for path in fixtures:
            with self.subTest(fixture=path.name):
                signed = json.loads(path.read_text(encoding='utf-8'))['signed']
                body = signed['body'].encode('utf-8')
                header = signature_header([signed['secret']], body, signed['t'])
                self.assertEqual(header, signed['header'])
                self.assertTrue(receiver_verifies(signed['secret'], header, body, signed['t']))

    def test_the_signature_is_an_independent_hmac_over_t_dot_the_exact_body(self):
        secret, body, t = 'whsec_' + 'A' * 43, '{"id":"é"}'.encode(), 1_800_000_000
        digest = hmac.new(secret.encode(), b'1800000000.' + body, hashlib.sha256).hexdigest()
        self.assertEqual(signature_header([secret], body, t), f't={t},v1={digest}')
        self.assertFalse(receiver_verifies(secret, signature_header([secret], body + b' ', t), body, t))
        self.assertFalse(receiver_verifies(secret + 'x', signature_header([secret], body, t), body, t))

    def test_the_sent_request_carries_the_exact_body_and_a_verifiable_header(self):
        endpoint, secret = self.make_endpoint()
        event = self.emit(data={'name': 'فاتورة'})
        dispatch = self.dispatch_of(event, endpoint)
        self.Dispatch._liwan_run_deliveries()
        request, = self.opened
        self.assertEqual(request.body, event.body.encode('utf-8'))
        self.assertIn('فاتورة', event.body)
        self.assertEqual(request.headers['Content-Type'], 'application/json')
        self.assertEqual(request.headers['User-Agent'], 'LiwanOS-Webhook/1')
        t = int(request.headers['Liwan-Signature'].split(',')[0][2:])
        self.assertTrue(receiver_verifies(secret, request.headers['Liwan-Signature'], request.body, t))
        self.assertEqual(dispatch.state, 'delivered')

    def test_two_v1_entries_during_a_rotation_and_one_after_the_overlap(self):
        endpoint, old = self.make_endpoint()
        new = endpoint._liwan_rotate()
        self.assertRegex(new, TOKEN)
        self.assertNotEqual(new, old)
        now = self.now()
        header = signature_header(endpoint._liwan_signing_secrets(now), b'{}', 1_800_000_000)
        parsed = receiver_parse(header)
        self.assertEqual(len(parsed[1]), 2)
        for secret in (new, old):
            self.assertTrue(receiver_verifies(secret, header, b'{}', 1_800_000_000))
        # the new secret signs first
        self.assertTrue(receiver_verifies(new, f't=1800000000,v1={parsed[1][0]}', b'{}', 1_800_000_000))
        self.assertFalse(receiver_verifies(old, f't=1800000000,v1={parsed[1][0]}', b'{}', 1_800_000_000))
        after = endpoint.previous_valid_until
        self.assertEqual(len(endpoint._liwan_signing_secrets(after)), 1)
        self.assertEqual(endpoint._liwan_signing_secrets(after), [new])

    def test_rotating_inside_an_overlap_drops_the_oldest_secret_at_once(self):
        endpoint, first = self.make_endpoint()
        second = endpoint._liwan_rotate()
        third = endpoint._liwan_rotate()
        self.assertEqual(endpoint._liwan_signing_secrets(self.now()), [third, second])
        self.assertNotIn(first, endpoint._liwan_signing_secrets(self.now()))

    def test_every_attempt_signs_with_a_fresh_t(self):
        endpoint, _secret = self.make_endpoint()
        event = self.emit()
        dispatch = self.dispatch_of(event, endpoint)
        self.fail_with(status=500)
        with patch.object(webhook_sender, 'unix_now', side_effect=[1_800_000_000, 1_800_000_061, 1_800_000_999]):
            self.attempt(dispatch)
            self.attempt(dispatch)
            self.answers[:] = [200]
            dispatch._liwan_redeliver()
        times = [request.headers['Liwan-Signature'].split(',')[0] for request in self.opened]
        self.assertEqual(times, ['t=1800000000', 't=1800000061', 't=1800000999'])


@tagged('post_install', '-at_install', 'liwan')
class TestEndpointAddressRules(EventsCase):

    def refuses(self, url):
        with self.assertRaises(ValidationError, msg=url):
            self.make_endpoint(url=url)

    def test_literal_addresses_that_are_not_public_are_refused(self):
        for url in (
            'https://127.0.0.1/', 'https://127.1.2.3:8443/hook', 'https://[::1]/',
            'https://10.0.0.1/', 'https://172.16.5.4/', 'https://192.168.1.1/',
            'https://169.254.1.1/', 'https://169.254.169.254/latest/meta-data',
            'https://100.64.0.1/', 'https://100.127.255.254/',
            'https://[fc00::1]/', 'https://[fd12:3456::1]/', 'https://[fd00:ec2::254]/', 'https://[fe80::1]/',
            'https://224.0.0.1/', 'https://[ff02::1]/', 'https://0.0.0.0/', 'https://[::]/', 'https://240.0.0.1/',
            'https://[::ffff:127.0.0.1]/', 'https://[::ffff:10.1.2.3]/', 'https://[::ffff:a9fe:a9fe]/',
            'https://[64:ff9b::7f00:1]/', 'https://[2002:7f00:1::]/',
        ):
            with self.subTest(url=url):
                self.refuses(url)

    def test_urls_with_user_information_a_fragment_or_no_host_are_refused(self):
        for url in (
            'https://user:secret@hooks.example.com/in', 'https://hooks.example.com@evil.example.org/in',
            'https://hooks.example.com/in#fragment', 'https://hooks.example.com/in#',
            'http://hooks.example.com/in', 'ftp://hooks.example.com/in', 'hooks.example.com/in', 'https:///in',
            'https://hooks.example.com:0/in', 'https://hooks.example.com:65536/in', 'https://hooks.example.com:abc/in',
            'https://localhost/in', 'https://intranet/in', 'https://hooks.example.com./in', 'https://hooks..example.com/in',
            'https://2130706433/in', 'https://127.1/in', 'https://0x7f.1/in',
            'https://hooks.example.com/in\r\nHost: evil', 'https://hooks.example.com/a b', '', ' https://hooks.example.com/',
        ):
            with self.subTest(url=url):
                self.refuses(url)

    def test_a_public_name_or_address_on_any_port_is_accepted(self):
        for url in (
            URL, 'https://hooks.example.com:8443/in?x=1&y=%20z', 'https://hooks.example.com:1/in', 'https://hooks.example.com:65535/',
            'https://93.184.216.34/in', 'https://[2606:2800:220:1::1]/in', 'https://HOOKS.Example.COM/in', 'https://bücher.example/in',
        ):
            with self.subTest(url=url):
                endpoint, _secret = self.make_endpoint(url=url)
                self.assertTrue(endpoint)

    def test_a_site_local_ipv6_literal_is_refused(self):
        self.refuses('https://[fec0::1]/')
        self.dns['hooks.example.com'] = ['fec0::1']
        self.refuses(URL)

    def test_a_name_that_resolves_to_a_forbidden_address_is_refused(self):
        for answer in (['127.0.0.1'], ['10.1.1.1'], ['169.254.169.254'], ['100.64.0.9'], ['::1'], ['fd00:ec2::254'], ['::ffff:10.0.0.1']):
            with self.subTest(answer=answer):
                self.dns['hooks.example.com'] = answer
                self.refuses(URL)

    def test_one_forbidden_address_among_several_answers_refuses_the_name(self):
        self.dns['hooks.example.com'] = [PUBLIC_ADDRESS, '10.0.0.5']
        self.refuses(URL)
        self.dns['hooks.example.com'] = ['2606:2800:220:1::1', '192.168.0.1', PUBLIC_ADDRESS]
        self.refuses(URL)

    def test_a_name_that_does_not_resolve_is_refused_without_a_proxy_and_left_to_the_proxy_with_one(self):
        self.dns['hooks.example.com'] = None
        self.refuses(URL)
        self.proxy = ('odoo-egress', 3128)
        endpoint, _secret = self.make_endpoint()
        self.assertTrue(endpoint)
        with self.assertRaises(ValidationError):
            self.make_endpoint(url='https://10.0.0.1/')

    def test_a_url_update_is_checked_too_and_a_refused_update_changes_nothing(self):
        endpoint, _secret = self.make_endpoint()
        for url in ('https://127.0.0.1/', 'https://user@hooks.example.com/', 'http://hooks.example.com/'):
            with self.subTest(url=url), self.assertRaises(ValidationError), self.env.cr.savepoint():
                endpoint._liwan_update({'url': url})
        self.assertEqual(endpoint.url, URL)
        endpoint._liwan_update({'url': 'https://other.example.com/x'})
        self.assertEqual(endpoint.url, 'https://other.example.com/x')

    def test_the_url_check_is_callable_from_a_controller(self):
        self.Endpoint._liwan_check_url(URL)
        with self.assertRaises(ValidationError):
            self.Endpoint._liwan_check_url('https://192.168.0.1/')

    def test_is_blocked_judges_ipv4_mapped_and_embedded_addresses_by_the_ipv4_inside(self):
        for blocked in (
            '::ffff:127.0.0.1', '::ffff:169.254.169.254', '::ffff:100.64.0.1', '64:ff9b::a00:1', '2002:c0a8:101::', '::7f00:1',
            'fec0::1', 'febf::1',
        ):
            self.assertTrue(is_blocked(ipaddress.ip_address(blocked)), blocked)
        for allowed in ('::ffff:93.184.216.34', '8.8.8.8', '2606:2800:220:1::1'):
            self.assertFalse(is_blocked(ipaddress.ip_address(allowed)), allowed)

    def test_parse_url_gives_the_host_the_default_port_and_the_path(self):
        target = parse_url('https://Hooks.Example.com/a/b?x=1')
        self.assertEqual((target.host, target.port, target.path, target.literal), ('hooks.example.com', 443, '/a/b?x=1', None))
        self.assertEqual(parse_url('https://hooks.example.com:8443').path, '/')
        with self.assertRaises(AddressRefused):
            parse_url('https://hooks.example.com:0/')


@tagged('post_install', '-at_install', 'liwan')
class TestSenderAtAttemptTime(EventsCase):

    def setUp(self):
        super().setUp()
        self.endpoint, self.secret = self.make_endpoint()
        self.event = self.emit()
        self.dispatch = self.dispatch_of(self.event, self.endpoint)

    def delivery(self):
        return self.Delivery.search([('dispatch_id', '=', self.dispatch.id)], order='id')

    def test_dns_rebinding_to_a_private_address_blocks_the_attempt_and_makes_no_request(self):
        self.dns['hooks.example.com'] = ['10.0.0.5']
        self.Dispatch._liwan_run_deliveries()
        self.assertEqual(self.opened, [])
        row, = self.delivery()
        self.assertEqual((row.status, row.error, row.http_status), ('failed', 'blocked_address', 0))

    def test_one_private_answer_among_public_ones_blocks_the_attempt(self):
        self.dns['hooks.example.com'] = [PUBLIC_ADDRESS, '169.254.169.254']
        self.Dispatch._liwan_run_deliveries()
        self.assertEqual(self.opened, [])
        self.assertEqual(self.delivery().error, 'blocked_address')

    def test_a_name_that_stopped_resolving_fails_as_dns(self):
        self.dns['hooks.example.com'] = None
        self.Dispatch._liwan_run_deliveries()
        self.assertEqual(self.opened, [])
        self.assertEqual(self.delivery().error, 'dns')

    def test_the_connection_is_pinned_to_the_checked_address_and_names_the_host(self):
        self.dns['hooks.example.com'] = [PUBLIC_ADDRESS]
        self.Dispatch._liwan_run_deliveries()
        request, = self.opened
        self.assertEqual((str(request.address), request.host, request.port, request.path), (PUBLIC_ADDRESS, 'hooks.example.com', 443, '/in'))
        self.assertIsNone(request.proxy)

    def test_a_connect_failure_tries_the_next_checked_address_only(self):
        self.dns['hooks.example.com'] = [PUBLIC_ADDRESS, '2606:2800:220:1::1']
        self.fail_with('connect')
        self.Dispatch._liwan_run_deliveries()
        self.assertEqual([str(request.address) for request in self.opened], [PUBLIC_ADDRESS, '2606:2800:220:1::1'])
        self.assertEqual(self.delivery().status, 'delivered')

    def test_through_a_proxy_there_is_no_pinned_address_and_the_name_is_still_checked_first(self):
        self.proxy = ('odoo-egress', 3128)
        self.Dispatch._liwan_run_deliveries()
        request, = self.opened
        self.assertEqual((request.address, request.proxy, request.host), (None, ('odoo-egress', 3128), 'hooks.example.com'))
        self.dns['hooks.example.com'] = ['10.0.0.5']
        other = self.dispatch_of(self.emit(), self.endpoint)
        self.attempt(other)
        self.assertEqual(len(self.opened), 1)
        self.assertEqual(self.Delivery.search([('dispatch_id', '=', other.id)]).error, 'blocked_address')

    def test_an_answer_that_is_not_2xx_is_a_failed_attempt_with_its_status_class(self):
        for status in (301, 302, 307, 400, 401, 404, 410, 429, 500, 503):
            with self.subTest(status=status):
                dispatch = self.dispatch_of(self.emit(), self.endpoint)
                self.answers[:] = [status]
                self.attempt(dispatch)
                row = self.Delivery.search([('dispatch_id', '=', dispatch.id)])
                self.assertEqual((row.status, row.http_status, row.error), ('failed', status, f'http_{status}'))
        for status in (200, 201, 204, 299):
            with self.subTest(status=status):
                dispatch = self.dispatch_of(self.emit(), self.endpoint)
                self.answers[:] = [status]
                self.attempt(dispatch)
                row = self.Delivery.search([('dispatch_id', '=', dispatch.id)])
                self.assertEqual((row.status, row.http_status, row.error), ('delivered', status, False))


@tagged('post_install', '-at_install', 'liwan')
class TestRealSeam(EventsCase):
    """``_liwan_open`` itself, with ``socket``, ``ssl`` and ``http.client`` replaced by fakes."""

    def setUp(self):
        super().setUp()
        self.webhook = self.env['liwan.integration.webhook']
        FakeConnection.instances = []
        FakeConnection.response = FakeResponse(200)
        FakeConnection.failure = None
        FakeConnection.reader = None
        self.context = MagicMock()
        self.context.wrap_socket.side_effect = lambda sock, server_hostname=None: sock
        self.connect = MagicMock(return_value=MagicMock())
        for patcher in (
            patch.object(http.client, 'HTTPSConnection', FakeConnection),
            patch.object(socket, 'create_connection', self.connect),
            patch.object(ssl, 'create_default_context', return_value=self.context),
            patch.object(type(self.webhook), '_liwan_open', self.real_open),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def send(self, url=URL, body=b'{"id":1}', secrets=('whsec_x',)):
        return self.webhook._liwan_send(url, body, list(secrets))

    def test_the_socket_goes_to_the_checked_address_and_the_handshake_names_the_host(self):
        outcome = self.send('https://hooks.example.com:8443/in?x=1')
        self.assertTrue(outcome.delivered)
        self.connect.assert_called_once()
        self.assertEqual(self.connect.call_args.args[0], (PUBLIC_ADDRESS, 8443))
        self.assertEqual(self.context.wrap_socket.call_args.kwargs['server_hostname'], 'hooks.example.com')
        connection, = FakeConnection.instances
        self.assertEqual((connection.host, connection.port), ('hooks.example.com', 8443))
        self.assertEqual((connection.sent['method'], connection.sent['path'], connection.sent['body']), ('POST', '/in?x=1', b'{"id":1}'))
        self.assertTrue(connection.closed)

    def test_the_verifying_default_context_is_used_and_never_relaxed(self):
        self.send()
        self.assertEqual(ssl.create_default_context.call_count, 1)
        self.assertEqual(ssl.create_default_context.call_args, ((), {}))
        self.assertIsNot(self.context.check_hostname, False)
        self.assertNotIn('verify_mode', vars(self.context))

    def test_a_literal_address_is_connected_to_directly(self):
        self.send('https://93.184.216.34/in')
        self.assertEqual(self.connect.call_args.args[0], (PUBLIC_ADDRESS, 443))
        self.assertEqual(self.context.wrap_socket.call_args.kwargs['server_hostname'], '93.184.216.34')

    def test_a_redirect_is_never_followed_and_fails_as_its_status(self):
        FakeConnection.response = FakeResponse(302, [b'Location: https://10.0.0.1/'])
        outcome = self.send()
        self.assertEqual((outcome.delivered, outcome.http_status, outcome.error), (False, 302, 'http_302'))
        self.assertEqual(len(FakeConnection.instances), 1)
        self.assertEqual(self.connect.call_count, 1)

    def test_the_answer_is_read_up_to_a_bound_and_dropped(self):
        response = FakeResponse(200, endless=True)
        FakeConnection.response = response
        outcome = self.send()
        self.assertTrue(outcome.delivered)
        self.assertGreaterEqual(response.served, RESPONSE_READ_MAX_BYTES)
        self.assertLessEqual(response.served, RESPONSE_READ_MAX_BYTES + 4096)
        self.assertIsNone(outcome.error)

    def test_a_failure_before_an_answer_is_a_fixed_class(self):
        cases = (
            (TimeoutError(), 'timeout'),
            (ssl.SSLCertVerificationError(1, 'bad certificate'), 'tls'), (ssl.SSLError(1, 'handshake failure'), 'tls'),
            (ConnectionRefusedError(), 'connect'), (ConnectionResetError(), 'connect'), (OSError('unreachable'), 'connect'),
            (http.client.RemoteDisconnected('closed'), 'connect'), (http.client.BadStatusLine('x'), 'connect'),
            (socket.gaierror(socket.EAI_NONAME, 'gone'), 'dns'),
        )
        for failure, error in cases:
            with self.subTest(failure=type(failure).__name__, error=error):
                FakeConnection.failure = failure
                outcome = self.send()
                self.assertEqual((outcome.delivered, outcome.http_status, outcome.error), (False, None, error))

    def test_a_certificate_failure_at_the_handshake_is_tls(self):
        self.context.wrap_socket.side_effect = ssl.SSLCertVerificationError(1, 'hostname mismatch')
        outcome = self.send()
        self.assertEqual(outcome.error, 'tls')
        self.connect.return_value.close.assert_called_once()

    def test_a_connect_refusal_is_connect_and_a_slow_connect_is_timeout(self):
        self.connect.side_effect = ConnectionRefusedError()
        self.assertEqual(self.send().error, 'connect')
        self.connect.side_effect = TimeoutError()
        self.assertEqual(self.send().error, 'timeout')

    def test_an_answer_later_than_ten_seconds_is_a_timeout(self):
        self.send()
        self.assertLessEqual(FakeConnection.instances[0].timeout, 10)
        self.assertLessEqual(self.connect.call_args.kwargs['timeout'], 10)
        clock = {'now': 100.0}
        FakeConnection.clock = clock
        FakeConnection.delay = 11.0
        self.addCleanup(setattr, FakeConnection, 'clock', None)
        self.addCleanup(setattr, FakeConnection, 'delay', 0)
        with patch.object(webhook_sender.time, 'monotonic', lambda: clock['now']):
            outcome = self.send()
        self.assertEqual((outcome.delivered, outcome.error), (False, 'timeout'))

    def drip(self, interval):
        """A real socket pair whose far end sends one byte every ``interval`` seconds until the test ends."""
        near, far = socket.socketpair()
        stop = threading.Event()

        def send():
            while not stop.is_set():
                try:
                    far.send(b'x')
                except OSError:
                    return
                stop.wait(interval)

        thread = threading.Thread(target=send, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(far.close)
        self.addCleanup(near.close)
        self.addCleanup(stop.set)
        self.connect.return_value = near
        return near

    @staticmethod
    def read_forever(sock, failure):
        """What ``http.client`` does with a receiver that never finishes its status line: read, byte by byte."""
        while sock.recv(1):
            pass
        raise failure

    def test_a_receiver_that_sends_a_byte_before_each_read_times_out_still_ends_at_the_total_deadline(self):
        self.drip(0.2)
        FakeConnection.reader = lambda sock: self.read_forever(sock, http.client.RemoteDisconnected('closed'))
        started = time.monotonic()
        with patch.object(webhook_sender, 'SEND_TIMEOUT_SECONDS', 1.0):
            outcome = self.send()
        elapsed = time.monotonic() - started
        self.assertEqual((outcome.delivered, outcome.http_status, outcome.error), (False, None, 'timeout'))
        self.assertGreaterEqual(elapsed, 0.9)
        self.assertLess(elapsed, 3.0, 'the per-read timeout alone would let this run for ever')
        self.assertLess(outcome.duration_ms, 3000)

    def test_a_receiver_that_drips_during_the_tls_handshake_is_a_timeout_not_a_tls_failure(self):
        near = self.drip(0.2)

        def handshake(sock, server_hostname=None):
            self.read_forever(sock, ssl.SSLEOFError(8, 'EOF occurred in violation of protocol'))

        self.context.wrap_socket.side_effect = handshake
        started = time.monotonic()
        with patch.object(webhook_sender, 'SEND_TIMEOUT_SECONDS', 1.0):
            outcome = self.send()
        self.assertEqual((outcome.delivered, outcome.error), (False, 'timeout'))
        self.assertLess(time.monotonic() - started, 3.0)
        self.assertEqual(near.fileno(), -1, 'the raw socket was closed after the failed handshake')

    def test_a_normal_answer_leaves_no_watchdog_behind(self):
        before = threading.active_count()
        self.assertTrue(self.send().delivered)
        deadline = time.monotonic() + 2
        while threading.active_count() > before and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertLessEqual(threading.active_count(), before)

    def test_a_name_lookup_that_does_not_answer_is_cut_and_one_that_answers_is_returned(self):
        release = threading.Event()
        self.addCleanup(release.set)
        with patch.object(socket, 'getaddrinfo', lambda *args, **kwargs: release.wait(10) and []):
            started = time.monotonic()
            with self.assertRaises(TimeoutError):
                webhook_sender.resolve_bounded('hooks.example.com', 443, 0.2)
            self.assertLess(time.monotonic() - started, 3.0)
        answer = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (PUBLIC_ADDRESS, 443))]
        with patch.object(socket, 'getaddrinfo', lambda *args, **kwargs: answer):
            self.assertEqual(webhook_sender.resolve_bounded('hooks.example.com', 443, 1), answer)
        with patch.object(socket, 'getaddrinfo', side_effect=socket.gaierror(socket.EAI_NONAME, 'gone')):
            with self.assertRaises(socket.gaierror):
                webhook_sender.resolve_bounded('hooks.example.com', 443, 1)

    def test_through_a_proxy_the_connection_tunnels_to_the_host_by_name(self):
        self.proxy = ('odoo-egress', 3128)
        outcome = self.send()
        self.assertTrue(outcome.delivered)
        connection, = FakeConnection.instances
        self.assertEqual((connection.host, connection.port, connection.tunnel), ('odoo-egress', 3128, ('hooks.example.com', 443)))
        self.connect.assert_not_called()

    def test_a_proxy_refusal_is_a_connect_failure(self):
        self.proxy = ('odoo-egress', 3128)
        FakeConnection.failure = OSError('Tunnel connection failed: 403 Forbidden')
        self.assertEqual(self.send().error, 'connect')

    def test_the_proxy_comes_from_the_environment_and_ignores_credentials(self):
        environment = {'HTTPS_PROXY': 'http://user:pw@odoo-egress:3128', 'NO_PROXY': 'db,localhost'}
        with patch.dict(os.environ, environment):
            self.assertEqual(self.real_proxy_for('hooks.example.com'), ('odoo-egress', 3128))
            self.assertIsNone(self.real_proxy_for('db'))
        with patch.dict(os.environ, {'HTTPS_PROXY': 'https://odoo-egress:3128', 'NO_PROXY': ''}):
            self.assertIsNone(self.real_proxy_for('hooks.example.com'))
        with patch.dict(os.environ, {'HTTPS_PROXY': 'http://odoo-egress', 'NO_PROXY': ''}):
            self.assertEqual(self.real_proxy_for('hooks.example.com'), ('odoo-egress', 80))

    def test_nothing_secret_reaches_a_log(self):
        FakeConnection.response = FakeResponse(500)
        with self.captured_logs() as logs:
            self.send(secrets=('whsec_logged_secret',), body=b'{"private":"body"}')
        text = '\n'.join(logs.messages)
        for value in ('whsec_logged_secret', 'private', 'v1=', 'Liwan-Signature'):
            self.assertNotIn(value, text)
