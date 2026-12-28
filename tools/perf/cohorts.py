"""Bounded read cohorts against an explicitly provisioned loopback scratch Odoo."""
import argparse
import concurrent.futures
import http.client
import http.cookies
import json
import math
import os
import re
import socket
import stat
import statistics
import sys
import threading
import time
from pathlib import Path

ROUTES = (
    '/api/v1/me',
    '/api/v1/tasks?filter=mine&limit=50',
    '/api/v1/tasks/summary?filter=mine',
    '/api/v1/projects?minimal=1&limit=21',
)
MAX_BODY = 2 * 1024 * 1024
SCRATCH = re.compile(r'liwan_scratch_[A-Za-z0-9_]+\Z')


class CohortError(Exception):
    """Only fixed error classes and optional HTTP status leave the runner."""

    def __init__(self, code, status=None):
        super().__init__(code)
        self.code, self.status = code, status

    def report(self):
        return {'code': self.code, **({'status': self.status} if self.status is not None else {})}


def fail(code, status=None):
    raise CohortError(code, status)


def integer(value, minimum=1, maximum=2**31 - 1):
    return type(value) is int and minimum <= value <= maximum


def validate_manifest(value):
    if not isinstance(value, dict) or set(value) != {'database', 'users'}:
        fail('invalid_manifest')
    if not isinstance(value['database'], str) or not SCRATCH.fullmatch(value['database']):
        fail('invalid_manifest')
    users = value['users']
    if not isinstance(users, list) or not 1 <= len(users) <= 64:
        fail('invalid_manifest')
    logins, ids, tokens = set(), set(), set()
    for user in users:
        if not isinstance(user, dict) or set(user) - {'device_token'} != {'login', 'password', 'uid', 'company_id'}:
            fail('invalid_manifest')
        if 'device_token' in user:
            token = user['device_token']
            if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', token) or token in tokens:
                fail('invalid_device_fixture')
            tokens.add(token)
        if not all(isinstance(user[key], str) and 0 < len(user[key]) <= 256 for key in ('login', 'password')):
            fail('invalid_manifest')
        if not integer(user['uid']) or not integer(user['company_id']):
            fail('invalid_manifest')
        if user['uid'] in ids or user['login'] in logins:
            fail('duplicate_identity')
        ids.add(user['uid'])
        logins.add(user['login'])
    return value


def load_manifest(path):
    try:
        # Open once, refuse links and inspect the actual descriptor (not a separate path stat).
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor) as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
                fail('manifest_not_private')
            data = source.read(64 * 1024 + 1)
            if len(data) > 64 * 1024:
                fail('invalid_manifest')
            return validate_manifest(json.loads(data))
    except (OSError, ValueError, UnicodeError):
        fail('manifest_unreadable')


def check_bounds(port, steps, runs, timeout, deadline, max_concurrency=10):
    if not integer(port, 1024, 65535) or port in (3000, 8069, 8072):
        fail('invalid_port')
    if not integer(max_concurrency, 1, 64) or not integer(runs, 1, 100):
        fail('invalid_bounds')
    if not steps or len(steps) > 12 or any(not integer(n, 1, max_concurrency) for n in steps):
        fail('invalid_steps')
    if steps != sorted(set(steps)):
        fail('invalid_steps')
    if any(not isinstance(n, (float, int)) or not math.isfinite(n) for n in (timeout, deadline)):
        fail('invalid_deadline')
    if not 0 < timeout <= 30 or not timeout <= deadline <= 600:
        fail('invalid_deadline')


def options(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', required=True, type=Path)
    parser.add_argument('--port', required=True, type=int)
    parser.add_argument('--steps', default='1,2,4,8,10')
    parser.add_argument('--max-concurrency', type=int, default=10)
    parser.add_argument('--runs', type=int, default=8, help='cycles of all four routes per worker')
    parser.add_argument('--timeout', type=float, default=5)
    parser.add_argument('--deadline', type=float, default=120, help='total run deadline including setup')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args(argv)
    try:
        args.steps = [int(part) for part in args.steps.split(',')]
        check_bounds(args.port, args.steps, args.runs, args.timeout, args.deadline, args.max_concurrency)
    except (ValueError, CohortError):
        parser.error('invalid bounded cohort options')
    return args


class Client:
    def __init__(self, port, timeout):
        self.port = port
        self.timeout = timeout
        self.session = None
        self.session_history = set()
        self.reserved_sessions = set()
        self._device_token = None

    def call(self, path, payload=None):
        if not ((path in ROUTES and payload is None)
                or (path == '/web/session/authenticate' and isinstance(payload, dict))
                or (path == '/api/v1/auth/device' and payload == {} and self._device_token and self.session)):
            fail('route_not_allowed')
        data = json.dumps(payload).encode() if payload is not None else None
        headers = {
            'Content-Type': 'application/json', 'Accept': 'application/json', 'Connection': 'close',
        }
        if self.session:
            headers['Cookie'] = 'session_id=' + self.session
        if path == '/api/v1/auth/device':
            headers['Cookie'] += '; liwan_device=' + self._device_token
        started = time.monotonic()
        end = started + self.timeout
        connection = None
        response = None
        wire_socket = None
        expired = threading.Event()

        def interrupt():
            expired.set()
            if wire_socket is not None:
                try:
                    wire_socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass  # A completed/disconnected socket needs no further interruption.

        timer = threading.Timer(self.timeout, interrupt)
        timer.daemon = True

        def remaining():
            left = end - time.monotonic()
            if left <= 0:
                fail('timeout')
            return left

        try:
            # No URL input, proxies, redirects or shared connection pool. Keep the
            # socket reference: http.client may detach it for a Connection: close response.
            connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=remaining())
            timer.start()
            connection.connect()
            wire_socket = connection.sock
            wire_socket.settimeout(remaining())
            connection.request('POST' if data is not None else 'GET', path, body=data, headers=headers)
            wire_socket.settimeout(remaining())
            response = connection.getresponse()
            status = response.status
            if status != 200:
                fail('http_status', status)
            chunks, size = [], 0
            while True:
                wire_socket.settimeout(remaining())
                chunk = response.read1(min(64 * 1024, MAX_BODY + 1 - size))
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_BODY:
                    fail('body_limit')
                chunks.append(chunk)
            body = b''.join(chunks)
            remaining()
            parsed = json.loads(body)
            for name, value in response.getheaders():
                if name.lower() == 'set-cookie':
                    cookies = http.cookies.SimpleCookie()
                    cookies.load(value)
                    if 'session_id' in cookies:
                        session = cookies['session_id'].value
                        if not re.fullmatch(r'[A-Za-z0-9_-]{1,256}', session):
                            fail('login_session')
                        if session in self.reserved_sessions:
                            fail('shared_session')
                        if self.session and session != self.session and path != '/api/v1/auth/device':
                            fail('session_changed')
                        self.session = session
                        self.session_history.add(session)
        except TimeoutError:
            fail('timeout')
        except (OSError, http.client.HTTPException):
            fail('timeout' if expired.is_set() else 'transport')
        except (ValueError, UnicodeError, http.cookies.CookieError):
            fail('invalid_json')
        finally:
            timer.cancel()
            if timer.ident is not None:
                timer.join()
            if response is not None:
                response.close()
            if connection is not None:
                connection.close()
        return time.monotonic() - started, status, len(body), parsed

    def login(self, database, user):
        login_end = time.monotonic() + self.timeout

        def budget():
            self.timeout = login_end - time.monotonic()
            if self.timeout <= 0:
                fail('timeout')

        budget()
        body = self.call('/web/session/authenticate', {
            'jsonrpc': '2.0', 'method': 'call',
            'params': {'db': database, 'login': user['login'], 'password': user['password']},
        })[3]
        if not isinstance(body, dict) or 'error' in body or not isinstance(body.get('result'), dict):
            fail('login_failed')
        result = body['result']
        if 'uid' in result and result['uid'] is None and self.session and user.get('device_token'):
            pending = self.session
            self._device_token = user['device_token']
            try:
                budget()
                identity = self.call('/api/v1/auth/device', {})[3]
            finally:
                self._device_token = None
            validate_body(ROUTES[0], identity, user)
            if self.session == pending:
                fail('login_session')
            budget()
            validate_body(ROUTES[0], self.get(ROUTES[0])[3], user)
        elif not integer(result.get('uid')) or result['uid'] != user['uid']:
            fail('login_identity')
        if not self.session:
            fail('login_session')
        return self.session

    def get(self, path):
        if path not in ROUTES:
            fail('route_not_allowed')
        return self.call(path)


def validate_body(path, body, user):
    valid = False
    if path == ROUTES[0]:
        valid = (isinstance(body, dict) and integer(body.get('id')) and body['id'] == user['uid']
                 and isinstance(body.get('company'), dict) and integer(body['company'].get('id'))
                 and body['company']['id'] == user['company_id'])
    elif path == ROUTES[1]:
        valid = (isinstance(body, dict) and integer(body.get('total'), 0)
                 and isinstance(body.get('items'), list) and len(body['items']) <= 50
                 and body['total'] >= len(body['items'])
                 and all(isinstance(row, dict) and integer(row.get('id')) for row in body['items']))
    elif path == ROUTES[2]:
        valid = isinstance(body, dict) and all(integer(body.get(key), 0) for key in ('total', 'open', 'overdue', 'done'))
        valid = valid and body['overdue'] <= body['open'] <= body['total'] and body['done'] <= body['total']
    elif path == ROUTES[3]:
        valid = (isinstance(body, list) and len(body) <= 21
                 and all(isinstance(row, dict) and integer(row.get('id')) and isinstance(row.get('name'), str) for row in body))
    if not valid:
        fail('response_identity' if path == ROUTES[0] else 'response_shape')


def summary(samples):
    durations = sorted(sample[0] for sample in samples)
    return {
        'samples': len(samples), 'statuses': {'200': len(samples)},
        'bytes': sum(sample[2] for sample in samples),
        'p50_s': round(statistics.median(durations), 6) if durations else None,
        'p95_s': round(durations[math.ceil(len(durations) * .95) - 1], 6) if len(durations) >= 30 else None,
        'max_s': round(max(durations), 6) if durations else None,
    }


def run(manifest, *, port, steps, runs, timeout, deadline, max_concurrency=10):
    validate_manifest(manifest)
    check_bounds(port, steps, runs, timeout, deadline, max_concurrency)
    if max(steps) > len(manifest['users']):
        fail('insufficient_identities')
    report = {'ok': False, 'target': 'loopback_odoo', 'cohorts': [], 'sql_statistics': None}
    end = time.monotonic() + deadline
    clients, sessions = [], set()

    def remaining():
        left = end - time.monotonic()
        if left <= 0:
            fail('deadline')
        return min(timeout, left)

    try:
        for user in manifest['users'][:max(steps)]:
            client = Client(port, remaining())
            client.reserved_sessions = sessions
            session = client.login(manifest['database'], user)
            history = getattr(client, 'session_history', {session})
            if history & sessions:
                fail('shared_session')
            sessions.update(history)
            client.timeout = remaining()
            validate_body(ROUTES[0], client.get(ROUTES[0])[3], user)
            remaining()
            clients.append((client, user))
        for concurrency in steps:
            stop = threading.Event()
            barrier = threading.Barrier(concurrency)
            samples = {path: [] for path in ROUTES}
            failures = []
            lock = threading.Lock()

            def worker(pair):
                client, user = pair
                try:
                    barrier.wait(timeout=remaining())
                    for _ in range(runs):
                        for path in ROUTES:
                            if stop.is_set():
                                return
                            client.timeout = remaining()
                            sample = client.get(path)
                            validate_body(path, sample[3], user)
                            remaining()
                            with lock:
                                samples[path].append(sample[:3])
                except CohortError as error:
                    with lock:
                        failures.append(error.report())
                    stop.set()
                except threading.BrokenBarrierError:
                    with lock:
                        failures.append({'code': 'deadline'})
                    stop.set()

            started = time.monotonic()
            with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
                list(pool.map(worker, clients[:concurrency]))
            elapsed = time.monotonic() - started
            requests = sum(len(rows) for rows in samples.values())
            report['cohorts'].append({
                'concurrency': concurrency, 'requests': requests, 'failures': failures,
                'elapsed_s': round(elapsed, 6), 'throughput_rps': round(requests / elapsed, 3),
                'routes': [{'path': path, **summary(rows)} for path, rows in samples.items()],
            })
            if failures:
                report['failure'] = failures[0]
                return report
        report['ok'] = True
    except CohortError as error:
        report['failure'] = error.report()
    return report


def main(argv=None):
    args = options(argv)
    try:
        report = run(load_manifest(args.manifest), port=args.port, steps=args.steps, runs=args.runs,
                     timeout=args.timeout, deadline=args.deadline, max_concurrency=args.max_concurrency)
        text = json.dumps(report, indent=2) + '\n'
        if args.output:
            args.output.write_text(text, encoding='utf-8')
        sys.stdout.write(text)
        return 0 if report['ok'] else 1
    except (CohortError, OSError) as error:
        sys.stdout.write(json.dumps({'ok': False, 'failure': error.report() if isinstance(error, CohortError) else {'code': 'output_unavailable'}}) + '\n')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
