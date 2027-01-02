# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The shared telephony edge renderer: what it routes, what it refuses, and what it must never print.

The rendered snippet is also handed to the real Caddy in the pinned proxy image (as the other edge tests do), so the
two forwards, the 404 of every other path and the identical 404 of an unknown host are checked by Caddy itself, not
only by reading the text.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import shlex
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

from deploy.telephony.edge import render_edge
from deploy.test_edge_rate_limit import ACCESS_LOG_CASES, _access_lines

ROOT = Path(__file__).resolve().parents[3]
SHARED_CADDYFILE = ROOT / 'deploy' / 'stack' / 'Caddyfile'
DOCKERFILE = ROOT / 'deploy' / 'proxy' / 'Dockerfile'
CADDY_IMAGE = 'caddy:2'
PROBE_PORT = 18290
BACKEND_PORT = 18291
# The headers the echo upstream reports: the forwarding claims, one private name of each family the stack reads, the
# agent's own trust headers, and names no list could know (the prefix rules must remove those too).
ECHOED = ('X-Forwarded-For', 'X-Forwarded-Host', 'X-Forwarded-Proto', 'X-Forwarded-Unlisted', 'Forwarded',
          'X-Liwan-Proxy-Token', 'X-Liwan-Telephony-Signature', 'X-Liwan-Unlisted', 'X-Odoo-Uid', 'X-Odoo-Unlisted',
          'X-Openerp-Unlisted')
COMPANY_HOST = 'acme.example.test'
OTHER_HOST = 'globex.example.test'
APEX_HOST = 'example.test'
DOMAIN = f'http://{APEX_HOST}, http://*.{APEX_HOST}'

SNAPSHOT = {
    'companies': {
        COMPANY_HOST: {'freeswitch': '10.0.3.11:5066', 'agent': '10.0.3.11:8601'},
        OTHER_HOST: {'freeswitch': '10.0.3.12:5066', 'agent': '10.0.3.12:8601'},
    },
}


def _write(path: Path, value: object) -> Path:
    path.write_text(json.dumps(value), encoding='utf-8')
    return path


def _docker(arguments: list[str], **kwargs) -> subprocess.CompletedProcess:
    options = {'capture_output': True, 'text': True, 'timeout': 600}
    options.update(kwargs)
    return subprocess.run(['docker', *arguments], check=False, **options)


def _caddy_image() -> str:
    """The proxy image by its Dockerfile digest, built once when absent (the rule of deploy/test_edge_rate_limit.py).

    The image is `deploy/proxy/Dockerfile`'s, not the stock one, because the shared Caddyfile the snippet is imported
    into uses the rate-limit module; the stock image cannot adapt it.
    """
    recipe = DOCKERFILE.read_text(encoding='utf-8')
    reads_context = 'deploy/proxy/Dockerfile reads its build context; hash those inputs too'
    if re.search(r'^\s*(ADD|COPY)(?!\s+--from=)', recipe, re.MULTILINE | re.IGNORECASE):
        raise AssertionError(reads_context)
    image = f'liwan-caddy-test:{hashlib.sha256(recipe.encode()).hexdigest()[:16]}'
    if _docker(['image', 'inspect', image], timeout=30).returncode:
        built = _docker(['build', '-t', image, '-'], input=recipe, timeout=1800)
        if built.returncode:
            raise unittest.SkipTest(f'cannot build the proxy image: {built.stderr.strip()[:300]}')
    return image


def _tenant_site() -> str:
    """The tenant site block of the shared Caddyfile, verbatim, so the probe exercises the lines that ship."""
    text = SHARED_CADDYFILE.read_text(encoding='utf-8')
    start = text.index('{$DOMAIN} {')
    end = text.index('\n}\n', start) + len('\n}\n')
    return text[start:end]


def _maintenance_gate() -> str:
    """The shared request-time gate, verbatim, before the telephony and tenant routes."""
    text = SHARED_CADDYFILE.read_text(encoding='utf-8')
    start = text.index('(maintenance_gate) {')
    end = text.index('\n}\n', start) + len('\n}\n')
    return text[start:end]


def _access_log() -> str:
    """The shared access-log snippets, verbatim, in dependency order: the tenant block imports `access_log`, which
    imports the `access_log_format` its encoder comes from. The probe must define both, as the deployed file does."""
    text = SHARED_CADDYFILE.read_text(encoding='utf-8')
    snippets = []
    for name in ('(access_log_format) {', '(access_log) {'):
        start = text.index(name)
        end = text.index('\n}\n', start) + len('\n}\n')
        snippets.append(text[start:end])
    return ''.join(snippets)


def _serve(snippet: str, requests: str, *, maintenance: bool = False, backend: str = '') -> str:
    """Serve the shared Caddyfile with this snippet imported, run the shell ``requests`` against it on loopback and return
    what the script printed: the request output, then ``LIWAN_ACCESS_LOG`` and everything Caddy wrote to its standard
    error, where the deployed `(access_log)` snippet sends the access log.

    The site is the one that ships: `_tenant_site()` copies the tenant block from `deploy/stack/Caddyfile` itself, so
    the deny route under test is the deployed text, not a paraphrase. Only `guarded_site` is a stand-in, because it
    needs the guard container; it answers a plain 200, so the probe shows whether a request reached liwan or was
    decided by the telephony route first. The shared `maintenance_gate` checks the marker before forwarding and
    answers 503 while it exists; otherwise an unreachable upstream keeps Caddy's 502. `access_log` is the shared block
    verbatim because the tenant block imports it. `http_port` moves the site onto
    `PROBE_PORT` on container loopback, and ``backend`` is an extra site (an upstream a snippet can name) served in the
    same container. Everything runs inside the one container (`--network none`), as the other edge
    tests do, so no host port is taken.
    """
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        (directory / 'etc' / 'caddy' / 'telephony').mkdir(parents=True)
        (directory / 'maintenance').mkdir()
        if maintenance:
            (directory / 'maintenance' / 'active').touch()
        (directory / 'etc' / 'caddy' / 'telephony' / 'telephony.caddy').write_text(snippet, encoding='utf-8')
        (directory / 'Caddyfile').write_text(
            f'{{\n\tauto_https off\n\tadmin off\n\thttp_port {PROBE_PORT}\n}}\n'
            '(guarded_site) {\n\troute {\n\t\trespond "liwan" 200\n\t}\n}\n'
            + _maintenance_gate() + _access_log() + _tenant_site() + backend, encoding='utf-8')
        script = (
            'set -eu\n'
            f'export DOMAIN={shlex.quote(DOMAIN)}\n'
            'caddy run --config /etc/caddy/Caddyfile --adapter caddyfile >/tmp/caddy.log 2>&1 &\n'
            'pid=$!\n'
            "trap 'kill \"$pid\" 2>/dev/null || true' EXIT\n"
            'ready=0\n'
            'for attempt in $(seq 1 100); do\n'
            f'  if curl -s --max-time 1 --noproxy "*" -o /dev/null -H {shlex.quote("Host: " + APEX_HOST)} '
            f'http://127.0.0.1:{PROBE_PORT}/; then ready=1; break; fi\n'
            '  sleep 0.1\n'
            'done\n'
            '[ "$ready" = 1 ] || { cat /tmp/caddy.log >&2; exit 1; }\n'
        ) + requests + "printf 'LIWAN_ACCESS_LOG\\n'\ncat /tmp/caddy.log\n"
        result = _docker(['run', '--rm', '--network', 'none',
                          '-v', f'{directory / "Caddyfile"}:/etc/caddy/Caddyfile:ro',
                          '-v', f'{directory / "maintenance"}:/srv/liwan-maintenance:ro',
                          '-v', f'{directory / "etc" / "caddy" / "telephony"}:/etc/caddy/telephony:ro', _caddy_image(),
                          'sh', '-c', script], timeout=600)
        if result.returncode:
            raise AssertionError(f'probe failed: {(result.stdout + result.stderr).strip()[:600]}')
        return result.stdout


def _request(host: str, method: str, path: str, headers: tuple[str, ...], output: str) -> str:
    """One loopback ``curl`` that prints ``output`` (``status`` for the response code, anything else for the response body)."""
    sent = ''.join(f'-H {shlex.quote(header)} ' for header in headers)
    target = '-o /dev/null -w "%{http_code}"' if output == 'status' else ''
    return (f'printf \'%s\\n\' "$(curl -s --path-as-is --max-time 5 --noproxy "*" {target} -X {shlex.quote(method)} '
            f'-H {shlex.quote("Host: " + host)} {sent}--request-target {shlex.quote(path)} '
            f'http://127.0.0.1:{PROBE_PORT}/)"\n')


def _probe(snippet: str, cases: list[tuple], *, maintenance: bool = False) -> tuple[list[int], str]:
    """Request each (host, method, path, expected[, headers]) on loopback; `headers` is a tuple of `Name: value` request
    headers the client sends. The expected status is the caller's to compare; the probe returns what the requests
    answered, in case order, and Caddy's standard error."""
    requests = ''.join(_request(host, method, path, headers[0] if headers else (), 'status')
                       for host, method, path, _, *headers in cases)
    answers, marker, log = _serve(snippet, requests, maintenance=maintenance).partition('LIWAN_ACCESS_LOG\n')
    if not marker:
        raise AssertionError(f'probe wrote no access log marker: {answers[:400]}')
    statuses = [int(line) for line in answers.splitlines() if line.isdigit()]
    if len(statuses) != len(cases):
        raise AssertionError(f'probe answered {len(statuses)} of {len(cases)} cases: {answers[:400]}')
    return statuses, log


def _echoed(snippet: str, host: str, path: str, headers: tuple[str, ...]) -> dict[str, str]:
    """What the upstream of ``snippet`` received: the value of each ECHOED header, empty when it never arrived."""
    backend = (f'http://:{BACKEND_PORT} {{\n\trespond `'
               + '\n'.join(f'{name}={{http.request.header.{name}}}' for name in ECHOED) + '` 200\n}\n')
    body = _serve(snippet, _request(host, 'GET', path, headers, 'body'), backend=backend)
    received = dict(line.partition('=')[::2] for line in body.partition('LIWAN_ACCESS_LOG\n')[0].splitlines())
    if set(received) != set(ECHOED):
        raise AssertionError(f'the echo upstream was not reached: {body[:400]}')
    return received


# Names that look like a private header and are not one: the OpenAPI extension tools/api_surface.py reads.
NOT_HEADERS = frozenset({'x-liwan-contracts'})
PRIVATE_HEADER = re.compile(r'x-(?:liwan|odoo|openerp)-[a-z0-9-]*[a-z0-9](?![a-z0-9*-])', re.IGNORECASE)
SOURCE_FILE = re.compile(r'(\.(py|ts|mjs|js|vue|xml|yml|caddy|conf|template|sh)|Caddyfile)$')
TEST_PATH = re.compile(r'(^|/)(tests?|__tests__|test_[^/]*|[^/]*\.(test|spec)\.[a-z]+)(/|$)')


def _private_header_names() -> set[str]:
    """Every private header name written in a tracked, non-test source file outside this package's edge folder."""
    listing = subprocess.run(['git', 'ls-files', '-z', 'apps', 'packages', 'odoo-addons', 'deploy', 'tools'], cwd=ROOT,
                             capture_output=True, check=False)
    if listing.returncode:
        msg = 'git cannot list the tracked sources'
        raise unittest.SkipTest(msg)
    names: set[str] = set()
    for name in listing.stdout.decode().split('\0'):
        if not name or name.startswith('deploy/telephony/edge/') or TEST_PATH.search(name) or not SOURCE_FILE.search(name):
            continue
        try:
            text = (ROOT / name).read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            continue
        names.update(match.lower() for match in PRIVATE_HEADER.findall(text))
    return names


def _rendered(snapshot: object | None = SNAPSHOT) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / render_edge.SNAPSHOT_NAME
        if snapshot is not None:
            _write(path, snapshot)
        return render_edge.render(path)


def _rules(text: str) -> str:
    """The snippet without its comment lines: what Caddy reads, as opposed to what the header explains."""
    return '\n'.join(line for line in text.splitlines() if not line.lstrip().startswith('#'))


class TestRender(unittest.TestCase):
    """A valid snapshot renders both routes, one host at a time."""

    def test_a_company_host_gets_its_own_freeswitch_and_agent(self):
        rules = _rules(_rendered())
        self.assertIn('\t\thost acme.example.test\n\t\tpath /ws', rules)
        self.assertIn('reverse_proxy @telephony_websocket_0 10.0.3.11:5066', rules)
        self.assertIn('\t\thost acme.example.test\n\t\tmethod GET\n'
                      '\t\tpath_regexp telephony_recording_token_0 ^/pbx/recordings/[A-Za-z0-9_.-]+$', rules)
        self.assertIn('reverse_proxy @telephony_recording_0 10.0.3.11:8601', rules)
        # The other company's host is routed to its own cell, never to acme's.
        self.assertIn('reverse_proxy @telephony_websocket_1 10.0.3.12:5066', rules)

    def test_the_web_socket_carries_the_real_client_address(self):
        # FreeSWITCH keys failed SIP registrations by (domain, extension, real client IP) (design 11.3).
        self.assertIn('header_up X-Forwarded-For {client_ip}', _rules(_rendered()))

    def test_the_private_edge_headers_never_cross_to_a_pbx_host(self):
        text = _rules(_rendered())
        self.assertEqual(len(re.findall(r'header_up -X-Liwan-\*', text)), 2 * len(SNAPSHOT['companies']))

    def test_every_forwarded_request_loses_the_clients_routing_headers(self):
        """Both forwards sit above the guard, so each strips what the guarded site strips: the private families by
        prefix and the client's own forwarding claims. Only /ws then sets X-Forwarded-For, to the address Caddy derived."""
        rules = _rules(_rendered())
        proxies = re.findall(r'reverse_proxy @telephony_(websocket|recording)_(\d+) \S+ \{\n(.*?)\n\t\}', rules, re.S)
        self.assertEqual(sorted(kind for kind, _, _ in proxies), ['recording', 'recording', 'websocket', 'websocket'])
        for kind, index, body in proxies:
            removed = set(re.findall(r'header_up -(\S+)', body))
            with self.subTest(kind=kind):
                self.assertTrue({*(f'{prefix}*' for prefix in render_edge.PRIVATE_PREFIXES),
                                 *render_edge.STRIPPED_HEADERS} <= removed)
                self.assertIn(f'request_header @telephony_{kind}_{index} -X-Forwarded-*', rules)
                self.assertEqual('X-Forwarded-For' in removed, kind == 'recording')
                self.assertEqual('header_up X-Forwarded-For {client_ip}' in body, kind == 'websocket')

    def test_a_private_routing_header_is_refused_before_anything_is_forwarded(self):
        """X-Liwan-*, X-Odoo-* and X-Openerp-* are the edge's and Odoo's own: a client that sends one is answered 403 on
        each telephony path, above the proxy, for every company host."""
        rules = _rules(_rendered())
        for kind in ('websocket', 'recording'):
            for index in range(len(SNAPSHOT['companies'])):
                with self.subTest(kind=kind, index=index):
                    self.assertIn(f'respond @telephony_{kind}_forged_{index} 403', rules)
                    self.assertLess(rules.index(f'respond @telephony_{kind}_forged_{index} 403'),
                                    rules.index(f'reverse_proxy @telephony_{kind}_{index} '))
        for name in render_edge.REFUSED_HEADERS:
            self.assertEqual(rules.count(f'{{http.request.header.{name}}} != ""'), 2 * len(SNAPSHOT['companies']), name)
        # Caddy cannot match a header name by prefix, so the names are the repository's: the three private families all
        # have members, and none is refused under a prefix other than those the guard refuses.
        for prefix in render_edge.PRIVATE_PREFIXES:
            self.assertTrue([name for name in render_edge.REFUSED_HEADERS if name.startswith(prefix)], prefix)
        self.assertTrue(all(name.startswith(render_edge.PRIVATE_PREFIXES) for name in render_edge.REFUSED_HEADERS))

    def test_every_private_header_the_repository_uses_is_refused(self):
        """REFUSED_HEADERS is the names the source reads or writes: a new `X-Liwan-*`, `X-Odoo-*` or `X-Openerp-*` header
        in a non-test source file fails here until it is listed, so the 403 never lags behind the stack."""
        listed = {name.lower() for name in render_edge.REFUSED_HEADERS}
        found = _private_header_names()
        self.assertIn('x-liwan-telephony-signature', found)  # the scan reads the pbx-agent's own trust headers
        self.assertEqual(sorted(found - listed - NOT_HEADERS), [])

    def test_a_recording_token_is_one_path_segment(self):
        # The agent's own route takes one segment; a longer or empty one is not its route, so the edge must not send it.
        patterns = re.findall(r'path_regexp \S+ (\S+)', _rules(_rendered()))
        self.assertTrue(patterns)
        for pattern in patterns:
            self.assertTrue(pattern.endswith('/[A-Za-z0-9_.-]+$'), pattern)
            self.assertNotIn('(?:', pattern)

    def test_an_unknown_host_is_absent(self):
        text = _rules(_rendered())
        self.assertNotIn('nobody.example.test', text)
        self.assertNotIn('unknown.example.test', text)

    def test_control_paths_are_never_forwarded(self):
        text = _rules(_rendered())
        self.assertNotIn('/ari', text)
        self.assertNotIn('/fs/xml-curl', text)
        self.assertEqual(sorted(re.findall(r'^\t\tpath (/\S+)$', text, re.MULTILINE)),
                         ['/ws'] * 2 * len(SNAPSHOT['companies']))  # the 403 matcher and the forwarding one

    def test_rendering_twice_gives_the_same_bytes(self):
        self.assertEqual(_rendered().encode(), _rendered().encode())

    def test_hosts_render_in_sorted_order_whatever_the_snapshot_order(self):
        forward = _rendered({'companies': {'b.example.test': SNAPSHOT['companies'][COMPANY_HOST],
                                           'a.example.test': SNAPSHOT['companies'][OTHER_HOST]}})
        reverse = _rendered({'companies': {'a.example.test': SNAPSHOT['companies'][OTHER_HOST],
                                           'b.example.test': SNAPSHOT['companies'][COMPANY_HOST]}})
        self.assertEqual(forward, reverse)
        self.assertLess(forward.index('# a.example.test'), forward.index('# b.example.test'))

    def test_an_empty_snapshot_renders_a_route_that_forwards_nothing(self):
        # Valid and idempotent: the shared edge still validates, and every company host answers the Caddyfile's 404.
        text = _rendered({'companies': {}})
        self.assertIn('route {', text)
        self.assertNotIn('reverse_proxy', text)

    def test_nothing_prints_a_value(self):
        # A refusal names the host and the field, and never the upstream it refused.
        buffer = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            path = _write(Path(tmp) / render_edge.SNAPSHOT_NAME,
                          {'companies': {COMPANY_HOST: {'freeswitch': '10.0.3.11:99999', 'agent': '10.0.3.11:8601'}}})
            out = Path(tmp) / 'telephony.caddy'
            with redirect_stderr(buffer):
                self.assertEqual(render_edge.main(['--snapshot', str(path), '--out', str(out)]), 1)
            self.assertFalse(out.exists())
        self.assertNotIn('10.0.3.11', buffer.getvalue())
        self.assertIn(COMPANY_HOST, buffer.getvalue())


class TestRefusals(unittest.TestCase):
    """An invalid snapshot is refused and the last good snippet is left in place."""

    def _refused(self, snapshot: object) -> None:
        with self.assertRaises(render_edge.SnapshotError):
            _rendered(snapshot)

    def test_a_malformed_snapshot_is_refused(self):
        for snapshot in ({'companies': 'nope'}, {'companies': []}, {}, {'sites': {}},
                         {'companies': {COMPANY_HOST: {'freeswitch': '10.0.3.11:5066'}}},
                         {'companies': {COMPANY_HOST: {'asterisk': '10.0.3.11:8088', 'agent': '10.0.3.11:8601'}}},
                         {'companies': {COMPANY_HOST: {'freeswitch': '10.0.3.11:5066', 'agent': 'x', 'extra': 1}}}):
            with self.subTest(snapshot=snapshot):
                self._refused(snapshot)

    def test_an_upstream_that_is_not_host_and_port_is_refused(self):
        for upstream in ('10.0.3.11', '10.0.3.11:', 'acme:0', 'acme:65536', 'acme:80/../x', 'ACME.test:5066',
                         'acme test:5066', 'acme.test:5o66', ' acme.test:5066'):
            with self.subTest(upstream=upstream):
                self._refused({'companies': {COMPANY_HOST: {'freeswitch': upstream, 'agent': '10.0.3.11:8601'}}})

    def test_a_host_that_is_not_a_lowercase_name_is_refused(self):
        for host in ('Acme.example.test', 'acme', '-acme.example.test', 'acme..example.test', ''):
            with self.subTest(host=host):
                self._refused({'companies': {
                    host: {'freeswitch': '10.0.3.11:5066', 'agent': '10.0.3.11:8601'}}})

    def test_a_repeated_key_is_refused(self):
        # json keeps the last silently, which would drop a company's route without a word.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / render_edge.SNAPSHOT_NAME
            path.write_text('{"companies": {"a.example.test": {"freeswitch": "1.1.1.1:1", "agent": "1.1.1.1:2"},'
                            ' "a.example.test": {"freeswitch": "1.1.1.1:3", "agent": "1.1.1.1:4"}}}', encoding='utf-8')
            with self.assertRaises(render_edge.SnapshotError):
                render_edge.render(path)

    def test_a_missing_snapshot_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(render_edge.SnapshotError):
                render_edge.render(Path(tmp) / render_edge.SNAPSHOT_NAME)

    def test_an_interrupted_publication_is_refused(self):
        # The barrier of apps/web/server/utils/tenantRegistry.ts: the marker means the snapshot is being replaced.
        with tempfile.TemporaryDirectory() as tmp:
            path = _write(Path(tmp) / render_edge.SNAPSHOT_NAME, SNAPSHOT)
            Path(str(path) + render_edge.PENDING_SUFFIX).write_text('', encoding='utf-8')
            with self.assertRaises(render_edge.SnapshotError):
                render_edge.render(path)

    def test_a_refused_run_leaves_the_last_good_snippet_in_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'telephony.caddy'
            good = _write(Path(tmp) / 'good.json', SNAPSHOT)
            self.assertEqual(render_edge.main(['--snapshot', str(good), '--out', str(out)]), 0)
            before = out.read_bytes()
            bad = _write(Path(tmp) / 'bad.json', {'companies': {'nope': {}}})
            with redirect_stderr(io.StringIO()):
                self.assertEqual(render_edge.main(['--snapshot', str(bad), '--out', str(out)]), 1)
            self.assertEqual(out.read_bytes(), before)

    def test_usage_is_refused_without_a_path(self):
        with redirect_stderr(io.StringIO()):
            self.assertEqual(render_edge.main([]), render_edge.EXIT_USAGE)
            self.assertEqual(render_edge.main(['--snapshot', 'x']), render_edge.EXIT_USAGE)


class TestWiring(unittest.TestCase):
    """The shared Caddyfile imports the snippet once, in the existing style, inside the tenant site."""

    def test_the_caddyfile_imports_the_telephony_glob(self):
        text = SHARED_CADDYFILE.read_text(encoding='utf-8')
        self.assertEqual(text.count('import /etc/caddy/telephony/*.caddy'), 1)

    def test_the_import_sits_inside_the_tenant_site_above_the_guard(self):
        # A site of its own for a company host would shadow the tenant site (Caddy's host route is terminal), and the
        # employee's liwan would stop being served from that host (design 12.8 decision 2).
        text = SHARED_CADDYFILE.read_text(encoding='utf-8')
        site = text[text.index('{$DOMAIN} {'):]
        site = site[:site.index('\n}\n')]
        self.assertIn('import /etc/caddy/telephony/*.caddy', site)
        self.assertLess(site.index('import /etc/caddy/telephony/*.caddy'), site.index('import guarded_site'))

    def test_the_caddyfile_routes_no_path_into_the_telephony_namespace(self):
        # Comments explain `/ari`; no route may forward it. A directive line is what Caddy reads.
        directives = [line for line in _rules(SHARED_CADDYFILE.read_text(encoding='utf-8')).splitlines()
                      if 'reverse_proxy' in line or 'handle ' in line]
        self.assertEqual([line for line in directives if '/ari' in line], [])


@unittest.skipIf(subprocess.run(['which', 'docker'], capture_output=True, check=False).returncode,
                 'docker CLI not installed')
class TestCaddy(unittest.TestCase):
    """Caddy itself decides the routing: two forwards, everything else 404, and the same 404 for an unknown host."""

    CASES = [
        (COMPANY_HOST, 'GET', '/ws', 502),
        (COMPANY_HOST, 'GET', '/ari', 404),
        (COMPANY_HOST, 'GET', '/ari/applications', 404),
        (COMPANY_HOST, 'GET', '/ARI', 404),
        (COMPANY_HOST, 'GET', '/%61ri', 404),
        (COMPANY_HOST, 'GET', '/pbx/recordings/token.abc', 502),
        (COMPANY_HOST, 'POST', '/pbx/recordings/token.abc', 404),
        (COMPANY_HOST, 'GET', '/pbx/recordings/token.abc/wav', 404),
        (COMPANY_HOST, 'GET', '/pbx/health', 404),
        (COMPANY_HOST, 'GET', '/pbx', 404),
        (COMPANY_HOST, 'GET', '/ws/x', 404),
        (COMPANY_HOST, 'GET', '/ws%00', 404),
        (COMPANY_HOST, 'GET', '/websocket', 200),
        (COMPANY_HOST, 'GET', '/api/v1/me', 200),
    ]
    UNKNOWN = [(OTHER_HOST, 'GET', '/ws', 404),
               (OTHER_HOST, 'GET', '/ari', 404),
               (OTHER_HOST, 'GET', '/pbx/recordings/token.abc', 404)]

    def test_the_two_paths_forward_and_every_other_path_answers_404(self):
        # The upstream is a reserved TEST-NET address: a forwarded request answers Caddy's own 502, which is the proof
        # the request was handed to that company's package and not answered locally.
        answers, _ = _probe(_rendered({'companies': {COMPANY_HOST: SNAPSHOT['companies'][COMPANY_HOST]}}),
                            self.CASES)
        for (host, method, path, expected), status in zip(self.CASES, answers):
            with self.subTest(case=f'{host} {method} {path}'):
                self.assertEqual(status, expected)

    def test_a_forged_routing_header_is_refused_and_a_forwarding_claim_is_not(self):
        """Caddy answers 403 for a private header on either path (any case, any value) before it forwards, and still
        forwards (502 from the unreachable upstream) when the client only claims a forwarding address."""
        company = COMPANY_HOST
        cases = [
            (company, 'GET', '/ws', 403, ('X-Liwan-Proxy-Token: forged',)),
            (company, 'GET', '/ws', 403, ('x-liwan-client-ip: 1.2.3.4',)),
            (company, 'GET', '/ws', 403, ('x-liwan-support-entry: server-to-server',)),
            (company, 'GET', '/ws', 403, ('X-Odoo-Database: other',)),
            (company, 'GET', '/ws', 403, ('X-Openerp-Session-Id: abc',)),
            (company, 'GET', '/pbx/recordings/token.abc', 403, ('X-Liwan-Tenant-Revision: 1',)),
            (company, 'GET', '/pbx/recordings/token.abc', 403, ('x-odoo-dbfilter: .*',)),
            (company, 'GET', '/ws', 502, ('X-Forwarded-For: 6.6.6.6', 'X-Forwarded-Host: evil.test', 'Forwarded: for=6.6.6.6')),
            (company, 'GET', '/pbx/recordings/token.abc', 502, ('X-Forwarded-For: 6.6.6.6', 'X-Forwarded-Proto: https')),
            (company, 'GET', '/api/v1/me', 200, ('X-Odoo-Database: other',)),
        ]
        answers, _ = _probe(_rendered({'companies': {COMPANY_HOST: SNAPSHOT['companies'][COMPANY_HOST]}}), cases)
        for (host, method, path, expected, headers), status in zip(cases, answers):
            with self.subTest(case=f'{method} {path} {headers}'):
                self.assertEqual(status, expected)

    def test_the_upstream_never_sees_a_forged_header_and_freeswitch_sees_the_real_client(self):
        """An echoing upstream shows what each forward hands over. The client claims every forwarding and private header
        (none of the private ones listed, so the 403 does not decide it: only the prefix rules do) and the upstream gets
        none of them. /ws gets X-Forwarded-For equal to the client address; the recording forward gets no address."""
        snapshot = {'companies': {COMPANY_HOST: {'freeswitch': f'127.0.0.1:{BACKEND_PORT}',
                                                 'agent': f'127.0.0.1:{BACKEND_PORT}'}}}
        claims = ('X-Forwarded-For: 6.6.6.6', 'X-Forwarded-Host: evil.test', 'X-Forwarded-Proto: gopher',
                  'X-Forwarded-Unlisted: 1', 'Forwarded: for=6.6.6.6', 'X-Liwan-Unlisted: 1', 'X-Odoo-Unlisted: 1',
                  'X-Openerp-Unlisted: 1')
        for path, address in (('/ws', '127.0.0.1'), ('/pbx/recordings/token.abc', '')):
            with self.subTest(path=path):
                received = _echoed(_rendered(snapshot), COMPANY_HOST, path, claims)
                self.assertEqual(received.pop('X-Forwarded-For'), address)
                self.assertEqual({name: value for name, value in received.items() if value}, {})

    def test_a_listed_private_header_never_reaches_the_upstream(self):
        """The 403 answers before the proxy, so the upstream sees nothing; the pbx-agent's own trust headers are among
        the names refused (a client must not be able to present a signature to the agent through the edge)."""
        snapshot = {'companies': {COMPANY_HOST: {'freeswitch': f'127.0.0.1:{BACKEND_PORT}',
                                                 'agent': f'127.0.0.1:{BACKEND_PORT}'}}}
        cases = [(COMPANY_HOST, 'GET', path, 403, (f'{name}: forged',))
                 for path in ('/ws', '/pbx/recordings/token.abc')
                 for name in ('X-Liwan-Telephony-Signature', 'X-Liwan-Telephony-Timestamp',
                              'X-Liwan-Telephony-Database', 'X-Liwan-Csrf', 'X-Liwan-Ui-Locale',
                              'X-Liwan-Support-Entry', 'X-Odoo-Uid')]
        answers, _ = _probe(_rendered(snapshot), cases)
        self.assertEqual(answers, [403] * len(cases))

    def test_maintenance_blocks_telephony_before_forwarding(self):
        cases = [self.CASES[0], self.CASES[5], self.CASES[12], self.CASES[13], *self.UNKNOWN]
        answers, _ = _probe(_rendered({'companies': {COMPANY_HOST: SNAPSHOT['companies'][COMPANY_HOST]}}),
                            cases, maintenance=True)
        self.assertEqual(answers, [503] * len(cases))

    def test_the_access_log_uses_fixed_labels_on_the_recording_site(self):
        # Encoded slashes can reach the rendered recording proxy, but the raw target must not get the /pbx label.
        cases = [(COMPANY_HOST, 'GET', target.format(host=COMPANY_HOST), 502 if target.startswith('/pbx') else 200)
                 for _, target, _ in ACCESS_LOG_CASES]
        answers, log = _probe(_rendered({'companies': {COMPANY_HOST: SNAPSHOT['companies'][COMPANY_HOST]}}), cases)
        lines = _access_lines(log, COMPANY_HOST)
        self.assertEqual(len(lines), len(cases))
        for (case, target, uri), (_, _, _, expected), status, line in zip(ACCESS_LOG_CASES, cases, answers, lines):
            with self.subTest(case=case):
                record = json.loads(line)
                self.assertEqual(record['request']['uri'], uri)
                self.assertNotIn('headers', record['request'])
                self.assertNotIn('resp_headers', record)
                if target.startswith('/pbx'):
                    self.assertEqual(status, expected)
        self.assertNotIn('TOK', log)

    def test_an_unknown_host_answers_the_same_404_as_the_absent_path(self):
        answers, _ = _probe(_rendered({'companies': {COMPANY_HOST: SNAPSHOT['companies'][COMPANY_HOST]}}),
                            self.UNKNOWN)
        for (host, method, path, expected), status in zip(self.UNKNOWN, answers):
            with self.subTest(case=f'{host} {method} {path}'):
                self.assertEqual(status, expected)
        # And it is the same 404 the Caddyfile gives an absent snapshot: no upstream and no local answer differ.
        absent, _ = _probe('', self.UNKNOWN)
        self.assertEqual(absent, [expected for *_, expected in self.UNKNOWN])


if __name__ == '__main__':
    unittest.main()
