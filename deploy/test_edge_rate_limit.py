# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Edge template checks and shared rate-zone matcher regressions.

Matcher probes run the real Caddy matchers on container loopback only, without
publishing ports, starting compose stacks, or contacting application services.
"""
from __future__ import annotations

import copy
import functools
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from deploy import odoo_sizing
from deploy.stack import render

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = ROOT / 'deploy' / 'proxy' / 'Dockerfile'
STACK_COMPOSE = ROOT / 'deploy' / 'stack' / 'compose.yml'
LOCAL_ENV = ROOT / 'deploy' / 'environments' / 'local.env.example'

# Every zone of the stack Caddyfile: (events, window in seconds). A budget changes here and in deploy/security/edge-rate-limit.md together.
ZONE_BUDGETS = {
    'liwan_auth': (20, 60), 'liwan_provider_hook': (1200, 60), 'liwan_account': (20, 60), 'liwan_integration': (600, 60),
    'liwan_api': (300, 60), 'liwan_api_session': (750, 15), 'liwan_public_appointments_ip': (60, 60),
    'liwan_queue_pairing': (4, 60),
    'liwan_odoo_image': (1200, 60), 'liwan_odoo': (600, 60), 'liwan_public_site': (30, 60), 'liwan_demo': (30, 60),
    'liwan_websocket': (120, 60), 'liwan_web': (600, 60), 'liwan_tiktok': (1200, 60),
}
SHARED_CADDYFILE = ROOT / 'deploy' / 'stack' / 'Caddyfile'
RESERVED_PROXY = '192.0.2.1/32'  # TEST-NET-1: the default trusted list trusts no real peer
CADDY_IMAGE_REPOSITORY = 'liwan-caddy-test'
DOCKER_UNAVAILABLE = ('cannot connect to the docker daemon', 'is the docker daemon running',
                      'error during connect', 'failed to connect to the docker api')

EXPORT_DOWNLOAD = '/api/v1/admin/tenant-export/7/download'  # the one API route the guard sends to Odoo without the web server
# Independent review observations: expected singleton sets also detect overlaps.
SHARED_ZONE_CASES = (
    ('/web/session/get_session_info', {'liwan_odoo'}),
    ('/web/session/get_session_info/', {'liwan_auth'}),
    ('/web/session/get_session_info/../authenticate', {'liwan_auth'}),
    ('//web/session/get_session_info', {'liwan_odoo'}),
    ('/web%2Fsession%2Fget_session_info', {'liwan_odoo'}),
    ('/web/session/%67et_session_info', {'liwan_odoo'}),
    ('/web/session/Get_Session_Info', {'liwan_odoo'}),
    ('/WEB/session/get_session_info', {'liwan_odoo'}),
    ('/web/session/get_session_info;x=1', {'liwan_auth'}),
    ('/web/session/get_session_info?db=x', {'liwan_odoo'}),
    ('/web/session/x/../get_session_info', {'liwan_odoo'}),
    ('/web/image/../../web/session/authenticate', {'liwan_auth'}),
    ('/web/binary/company_logo/../session/authenticate', {'liwan_odoo'}),
    ('/web/session/authenticate', {'liwan_auth'}),
    ('/api/auth/login', {'liwan_auth'}),
    ('/api/commercial/public/human-check', {'liwan_public_site', 'liwan_web'}),
    ('/api/commercial/public/contact', {'liwan_public_site', 'liwan_web'}),
    ('/api/commercial/demo/status', {'liwan_demo', 'liwan_web'}),
    ('/api/commercial/demo', {'liwan_web'}),
    ('/api/commercial/payment-callback', {'liwan_web'}),
    ('/web/image/res.company/1/logo', {'liwan_odoo_image'}),
    ('/api/v1/me', {'liwan_api'}),
    ('/api/v1/integration/crm/leads', {'liwan_integration'}),
    ('/api/v1/integration/crm/leads?x=1', {'liwan_integration'}),
    ('/api/v1/integrations/x', {'liwan_api'}),
    ('/api/v1/integration', {'liwan_api'}),
    (EXPORT_DOWNLOAD, {'liwan_api'}),
    ('/api/v1/inbox/hooks/whatsapp', {'liwan_provider_hook'}),
    ('/api/v1/inbox/hooks/tiktok', {'liwan_provider_hook'}),
    ('/api/v1/public/account/password/forgot', {'liwan_account'}),
    ('/api/v1/public/appointments/bookings/7/slots', {'liwan_public_appointments_ip'}),
    ('/api/v1/public/queue/pairing', {'liwan_queue_pairing'}),
    ('/api/v1/public/queue/pairing/', {'liwan_queue_pairing'}),
    ('/api/v1/public/queue/pairing?x=1', {'liwan_queue_pairing'}),
    ('/API/v1/public/queue/Pairing', {'liwan_queue_pairing'}),
    ('//api/v1/public//queue/%70airing', {'liwan_queue_pairing'}),
    ('/api/v1/public/queue%2Fpairing', {'liwan_queue_pairing'}),
    ('/api/v1/public/queue/pairing/status', {'liwan_api'}),
    ('/api/v1/public/queue/displays/7/board', {'liwan_api'}),
    ('/websocket', {'liwan_websocket'}),
    ('/WebSocket', {'liwan_websocket'}),
    ('/websocket?version=1', {'liwan_websocket'}),
    ('/', {'liwan_web'}),
)

SESSION_COOKIE = '__Host-session_id=payload.signature'
# Which `Cookie` lines carry the session cookie, as the zones read them on an ordinary API call.
COOKIE_ZONE_CASES = (
    ('no Cookie header', (), 'liwan_api'),
    ('the session cookie alone', (SESSION_COOKIE,), 'liwan_api_session'),
    ('among other cookies', (f'a=1; {SESSION_COOKIE}; b=2',), 'liwan_api_session'),
    ('after a separator with no space', (f'a=1;{SESSION_COOKIE}',), 'liwan_api_session'),
    ('on the second Cookie line', ('a=1', SESSION_COOKIE), 'liwan_api_session'),
    ('on the first Cookie line', (SESSION_COOKIE, 'a=1'), 'liwan_api_session'),
    ('an empty value', ('__Host-session_id=',), 'liwan_api'),
    ('an empty value before another cookie', ('__Host-session_id=; a=1',), 'liwan_api'),
    ('an unprefixed name', ('session_id=payload.signature',), 'liwan_api'),
    ('a name that ends with it', ('x__Host-session_id=payload.signature',), 'liwan_api'),
    ('a name that contains it', ('x__Host-session_id_y=payload.signature',), 'liwan_api'),
    ('a name that starts with it', ('__Host-session_id_y=payload.signature',), 'liwan_api'),
    ('the name in another case', ('__host-session_id=payload.signature',), 'liwan_api'),
    ('the name inside a value', ('a=__Host-session_id=payload.signature',), 'liwan_api'),
)
# The zone of each path for a request that carries the session cookie: only the signed-in API leaves its zone. Every family that reaches
# Odoo without the web server's session check (public, branding, auth, hooks, integration, the export file) is listed outside `liwan_api_session`.
SESSION_PATH_CASES = (
    ('/api/v1/me', 'liwan_api_session'),
    ('/API/V1/me', 'liwan_api_session'),
    ('//api/v1/me', 'liwan_api_session'),
    ('/api/v1/public/../me', 'liwan_api_session'),
    ('/api/v1/integrations/x', 'liwan_api_session'),
    ('/api/v1/branding/x', 'liwan_api_session'),
    ('/api/v1/public/quotations/7', 'liwan_api'),
    ('/api/v1/%70ublic/quotations/7', 'liwan_api'),
    ('/api/v1/x/../public/quotations/7', 'liwan_api'),
    ('/api/v1/branding', 'liwan_api'),
    ('/api/v1/branding/', 'liwan_api'),
    ('/api/v1/branding?x=1', 'liwan_api'),
    (EXPORT_DOWNLOAD, 'liwan_api'),
    ('/API/v1/admin/Tenant-Export/7/download', 'liwan_api'),
    ('/api/v1/admin/tenant%2Dexport/7/download', 'liwan_api'),
    ('/api/v1/x/../admin/tenant-export/7/download', 'liwan_api'),
    ('/api/v1/admin/tenant-export', 'liwan_api_session'),
    ('/api/v1/public/account/password/forgot', 'liwan_account'),
    ('/api/v1/public/appointments/bookings/7/slots', 'liwan_public_appointments_ip'),
    ('/api/v1/public/queue/pairing', 'liwan_queue_pairing'),
    ('/api/v1/public/queue/pairing/status', 'liwan_api'),
    ('/api/v1/auth/verify', 'liwan_auth'),
    ('/api/v1/inbox/hooks/whatsapp', 'liwan_provider_hook'),
    ('/api/v1/integration/crm/leads', 'liwan_integration'),
    ('/api/auth/login', 'liwan_auth'),
    ('/websocket', 'liwan_websocket'),
    ('/', 'liwan_web'),
)


def _find_handlers(obj: object, handler_name: str) -> list[dict]:
    found = []
    if isinstance(obj, dict):
        if obj.get('handler') == handler_name:
            found.append(obj)
        for value in obj.values():
            found.extend(_find_handlers(value, handler_name))
    elif isinstance(obj, list):
        for item in obj:
            found.extend(_find_handlers(item, handler_name))
    return found


def _has_allowlist_matcher(route: dict) -> bool:
    """A route whose match is `not client_ip …` — Caddy drops the matcher's name, so the shape is the identity."""
    for match in route.get('match', []):
        for negated in match.get('not', []):
            if isinstance(negated, dict) and 'client_ip' in negated:
                return True
    return False


def _status_handlers(site: dict, _matcher_name: str = '') -> list[dict]:
    """Static responses on the allowlist route, walking Caddy's `subroute` nesting."""
    found = []
    for route in site['handle'][0]['routes']:
        if _has_allowlist_matcher(route):
            found.extend(_find_handlers(route.get('handle'), 'static_response'))
    return found


def _refuses_restore_before_proxying(site: dict) -> bool:
    """The allowlist route is evaluated, and mutually exclusive with, the guarded route that follows it.

    `handle` becomes one `group`, so the two branches cannot both run; the guard's route must come second.
    """
    routes = site['handle'][0]['routes']
    if len(routes) != 2:
        return False
    refusal, guarded = routes
    return (
        refusal.get('group') is not None
        and refusal.get('group') == guarded.get('group')
        and _has_allowlist_matcher(refusal)
        and not _has_allowlist_matcher(guarded)
        and bool(_proxy_handlers(guarded, 'guard:8080'))
    )


def _docker(args: list[str], *, stdin: str | None = None, timeout: int) -> subprocess.CompletedProcess:
    if not shutil.which('docker'):
        raise unittest.SkipTest('docker executable unavailable')
    result = subprocess.run(['docker', *args], input=stdin, capture_output=True, text=True, timeout=timeout)
    if result.returncode and any(reason in result.stderr.lower() for reason in DOCKER_UNAVAILABLE):
        raise unittest.SkipTest(f'docker daemon unavailable: {result.stderr.strip()}')
    return result


@functools.cache
def _caddy_image() -> str:
    """Tag the proxy image by its Dockerfile digest and build it when absent.

    The Dockerfile copies nothing from a build context, so it is built from stdin
    and its content alone determines the image.
    """
    recipe = DOCKERFILE.read_text(encoding='utf-8')
    if re.search(r'^\s*(ADD|COPY)(?!\s+--from=)', recipe, re.MULTILINE | re.IGNORECASE):
        raise AssertionError('deploy/proxy/Dockerfile reads its build context; hash those inputs too')
    image = f'{CADDY_IMAGE_REPOSITORY}:{hashlib.sha256(recipe.encode()).hexdigest()[:16]}'
    if _docker(['image', 'inspect', image], timeout=30).returncode:
        built = _docker(['build', '-t', image, '-'], stdin=recipe, timeout=1800)
        if built.returncode:
            raise AssertionError(f'Caddy image build exit {built.returncode}: {built.stderr}')
    return image


def _caddy_container(script: str, mounts: tuple[tuple[str, str], ...] = ()) -> subprocess.CompletedProcess:
    args = ['run', '--rm', '-i']
    for source, target in mounts:
        args += ['--mount', f'type=bind,source={source},target={target},readonly']
    result = _docker([*args, _caddy_image(), 'sh', '-s'], stdin=script, timeout=60)
    if result.returncode:
        # Invalid configuration and probe failures are not skips.
        raise AssertionError(f'Caddy container exit {result.returncode}: {result.stderr}')
    return result


def _adapt_shared_caddyfile(text: str, *, restore_allow: str | None = None, domain: str = 'a.example.test',
                            env: dict[str, str] | None = None) -> dict:
    """`caddy adapt` of the Caddyfile text; `env` adds variables (the trusted proxy list, the auto_https mode)."""
    allow = '' if restore_allow is None else f'export LIWAN_RESTORE_ALLOW="{restore_allow}"\n'
    extra = ''.join(f'export {name}={shlex.quote(value)}\n' for name, value in (env or {}).items())
    result = _caddy_container(
        "set -eu\nexport DOMAIN=" + shlex.quote(domain) + "\nexport LIWAN_TIKTOK_RELAY_HOST=hooks.example.test\n"
        + allow + extra
        + "cat > /tmp/source.Caddyfile <<'LIWAN_CADDY_SOURCE'\n"
        + text + "\nLIWAN_CADDY_SOURCE\n"
        + 'caddy adapt --config /tmp/source.Caddyfile --adapter caddyfile\n'
    )
    return json.loads(result.stdout)



PROBE_PORT = 8090
TRUST_KEYS = ('trusted_proxies', 'trusted_proxies_strict', 'client_ip_headers')


def _probe_config(adapted: dict, host: str | None) -> dict:
    """A one-server Caddy config on container loopback that keeps the adapted trust settings and routes.

    With `host` None the only route answers the client address Caddy derived; with a host, the adapted route for
    that host is kept as it is (served in plain HTTP) so its allowlist answers the probes.
    """
    servers = adapted['apps']['http']['servers']
    trust = next({key: server[key] for key in TRUST_KEYS if key in server} for server in servers.values())
    if host is None:
        routes = [{'handle': [{'handler': 'static_response', 'body': '{http.vars.client_ip}'}]}]
    else:
        routes = [route for server in servers.values() for route in server['routes']
                  if route['match'][0]['host'] == [host]]
    probe = {'listen': [f'127.0.0.1:{PROBE_PORT}'], 'routes': routes, 'automatic_https': {'disable': True}, **trust}
    return {'admin': {'disabled': True}, 'apps': {'http': {'servers': {'probe': probe}}}}


def _serve_script(config: dict, port: int = PROBE_PORT) -> str:
    """The shell lines that run `config` in the real Caddy on container loopback and wait until it answers."""
    return (
        "set -eu\ncat > /tmp/probe.json <<'LIWAN_PROBE'\n" + json.dumps(config)
        + "\nLIWAN_PROBE\ncaddy run --config /tmp/probe.json >/tmp/caddy.log 2>&1 &\n"
        + "pid=$!\ntrap 'kill \"$pid\" 2>/dev/null || true' EXIT\n"
        + "ready=0\nfor attempt in $(seq 1 50); do\n"
        + f"  if curl -s --max-time 1 --noproxy '*' -o /dev/null http://127.0.0.1:{port}/; then ready=1; break; fi\n"
        + "  sleep 0.1\ndone\n[ \"$ready\" = 1 ] || { cat /tmp/caddy.log >&2; exit 1; }\n"
    )


def _probe_requests(config: dict, requests: list[tuple[str, dict[str, str]]]) -> list[tuple[int, str]]:
    """Run the real Caddy on container loopback and send each request from 127.0.0.1; return (status, body)."""
    script = _serve_script(config)
    for index, (host, headers) in enumerate(requests):
        script += f"printf 'LIWAN_PROBE_CASE {index}\\n'\n"
        script += ('curl --silent --max-time 5 --noproxy "*" --write-out "\\n%{http_code}\\n" '
                   + ''.join(f'--header {shlex.quote(f"{name}: {value}")} ' for name, value in headers.items())
                   + f'--header {shlex.quote("Host: " + host)} http://127.0.0.1:{PROBE_PORT}/\n')
    records = _caddy_container(script).stdout.split('LIWAN_PROBE_CASE ')[1:]
    results = []
    for index, record in enumerate(records):
        lines = record.rstrip('\n').split('\n')
        if lines[0] != str(index):
            raise AssertionError('probe response ordering mismatch')
        results.append((int(lines[-1]), '\n'.join(lines[1:-1])))
    if len(results) != len(requests):
        raise AssertionError(f'expected {len(requests)} probe responses, got {len(results)}')
    return results


def _probe_bursts(config: dict, host: str, bursts: list[tuple[int, str, str, str | None]]) -> list[list[tuple[int, int | None]]]:
    """Send each burst (count, client address, path, Cookie) in turn to one running Caddy; return (status, Retry-After).

    The peer is 127.0.0.1, which `config` must trust, so `X-Forwarded-For` names the client. One curl keeps one
    connection for a whole burst, which puts hundreds of requests well inside a 15 s window.
    """
    script = _serve_script(config)
    for index, (count, client, path, cookie) in enumerate(bursts):
        script += (f"printf 'LIWAN_PROBE_BURST {index}\\n'\n"
                   'curl --silent --show-error --max-time 10 --noproxy "*" --output /dev/null '
                   '--write-out "%{http_code} %header{retry-after}\\n" '
                   + (f'--header {shlex.quote("Cookie: " + cookie)} ' if cookie else '')
                   + f'--header {shlex.quote("X-Forwarded-For: " + client)} --header {shlex.quote("Host: " + host)} '
                   + shlex.quote(f'http://127.0.0.1:{PROBE_PORT}{path}?n=[1-{count}]') + '\n')
    records = _caddy_container(script).stdout.split('LIWAN_PROBE_BURST ')[1:]
    results = []
    for index, record in enumerate(records):
        lines = record.splitlines()
        if lines[0] != str(index) or len(lines) != bursts[index][0] + 1:
            raise AssertionError(f'invalid burst response: {record[:600]}')
        answers = [line.partition(' ') for line in lines[1:]]
        results.append([(int(status), int(retry) if retry else None) for status, _, retry in answers])
    if len(results) != len(bursts):
        raise AssertionError(f'expected {len(bursts)} bursts, got {len(results)}')
    return results


SEEN_CLIENT_HEADER = 'x-seen-client-ip'
ECHO_PORT = 8091


def _echo_upstreams(config: dict) -> dict:
    """A copy of a probe config whose every `reverse_proxy` dials an echo in the same Caddy, which answers 200 and names the client
    address header it received.

    The matchers, the refusals, the rate limits, the header writes and the hop itself stay the adapted ones; only the address of the
    upstream (which the probe container does not have) is replaced.
    """
    echoed = copy.deepcopy(config)
    for proxy in _find_handlers(echoed, 'reverse_proxy'):
        proxy['upstreams'] = [{'dial': f'127.0.0.1:{ECHO_PORT}'}]
    echoed['apps']['http']['servers']['echo'] = {
        'listen': [f'127.0.0.1:{ECHO_PORT}'], 'automatic_https': {'disable': True},
        'routes': [{'handle': [{'handler': 'static_response', 'status_code': 200,
                                'headers': {SEEN_CLIENT_HEADER: ['{http.request.header.X-Liwan-Client-Ip}']}}]}]}
    return echoed


def _adapt_whole_edge() -> dict:
    """The stack Caddyfile followed by every snippet the compose file mounts for it to import, behind a trusted 127.0.0.1."""
    files = (SHARED_CADDYFILE, *odoo_sizing.compose_commercial_caddy_snippets())
    return _adapt_shared_caddyfile('\n'.join(path.read_text(encoding='utf-8') for path in files),
                                   env={'LIWAN_TRUSTED_PROXIES': '127.0.0.1/32'})


def _zone_handlers(adapted: dict) -> dict[str, dict]:
    """Every zone of the adapted edge by name, each as its own `rate_limit` handler without the other zones."""
    zones: dict[str, dict] = {}
    for handler in _find_handlers(adapted, 'rate_limit'):
        for name, zone in handler['rate_limits'].items():
            alone = {**handler, 'rate_limits': {name: zone}}
            if zones.setdefault(name, alone) != alone:
                raise AssertionError(f'zone {name} is declared twice with different settings')
    return zones


def _zone_request(zone: dict) -> tuple[str, str | None]:
    """A (path, Cookie) the first matcher set of the adapted zone accepts; a wrong guess is never refused, so the caller sees it."""
    match = zone.get('match', [{}])[0]
    return match.get('path', ['/'])[0].replace('*', 'x'), SESSION_COOKIE if 'header_regexp' in match else None


# The release proof route (`deploy/release/proof.py`): the root the Caddyfile serves and one commit whose file exists.
PROOF_ROOT = '/srv/liwan-release-proof'
PROOF_COMMIT = '0123456789abcdef0123456789abcdef01234567'
PROOF_BODY = b'{"contract":1,"payload":{"commit":"0123456789abcdef0123456789abcdef01234567"},"signature":""}'


def _probe_downloads(config: dict, cases: list[tuple[str, dict[str, str], str]],
                    mounts: tuple[tuple[str, str], ...] = ()) -> list[tuple[int, dict[str, str]]]:
    """Serve `config` in the real Caddy on container loopback and request each path; return (status, headers).

    `mounts` are host directories bound read-only into the probe container, so a route that serves files reads the
    fixture the test wrote and the root the adapted configuration names, not a copy of it.
    """
    script = _serve_script(config)
    for index, (host, headers, path) in enumerate(cases):
        script += f"printf 'LIWAN_PROBE_CASE {index}\\n'\n"
        script += ('curl --silent --max-time 5 --noproxy "*" --path-as-is --dump-header /tmp/headers '
                   '--output /dev/null --write-out "%{http_code}\\n" '
                   + ''.join(f'--header {shlex.quote(f"{name}: {value}")} ' for name, value in headers.items())
                   + f'--header {shlex.quote("Host: " + host)} '
                   + shlex.quote(f'http://127.0.0.1:{PROBE_PORT}{path}') + '\n'
                   + 'printf "LIWAN_PROBE_HEADERS\\n"\ncat /tmp/headers\n')
    records = _caddy_container(script, mounts).stdout.split('LIWAN_PROBE_CASE ')[1:]
    results = []
    for index, record in enumerate(records):
        lines = record.splitlines()
        if not lines or lines[0] != str(index) or 'LIWAN_PROBE_HEADERS' not in lines:
            raise AssertionError(f'invalid probe response: {record}')
        status, marker = int(lines[1]), lines.index('LIWAN_PROBE_HEADERS')
        headers = {}
        for line in lines[marker + 1:]:
            name, separator, value = line.partition(':')
            if separator:
                headers[name.strip().lower()] = value.strip()
        results.append((status, headers))
    if len(results) != len(cases):
        raise AssertionError(f'expected {len(cases)} probe responses, got {len(results)}')
    return results


def _probe_log(config: dict, host: str, targets: list[str], headers: dict[str, str], *,
               port: int = PROBE_PORT) -> tuple[list[int], str]:
    """Send raw request targets to the real Caddy and return the statuses and stderr log."""
    url = f'http://127.0.0.1:{port}/'
    script = _serve_script(config, port)
    for target in targets:
        script += ('curl --silent --show-error --max-time 5 --noproxy "*" --path-as-is '
                   '--output /dev/null --write-out "%{http_code}\\n" '
                   + ''.join(f'--header {shlex.quote(f"{name}: {value}")} ' for name, value in headers.items())
                   + f'--header {shlex.quote("Host: " + host)} --request-target {shlex.quote(target)} {url}\n')
    script += "printf 'LIWAN_PROBE_LOG\n'\ncat /tmp/caddy.log\n"
    output = _caddy_container(script).stdout
    statuses, marker, log = output.partition('LIWAN_PROBE_LOG\n')
    if not marker or len(statuses.splitlines()) != len(targets):
        raise AssertionError(f'invalid access-log probe: {output[:600]}')
    return [int(status) for status in statuses.splitlines()], log


def _access_lines(log: str, host: str) -> list[str]:
    """Exclude startup diagnostics and the readiness request to a different host."""
    return [line for line in log.splitlines()
            if '"logger":"http.log.access' in line and json.loads(line)['request']['host'] == host]


ACCESS_LOG_CASES = (
    ('root', '/', '/'),
    ('root query', '/?x=1', '/'),
    ('api query', '/api/v1/foo?token=S', '/api'),
    ('api with no suffix', '/api', '/api'),
    ('api with only query', '/api?token=SECRET-QS', '/api'),
    ('recording', '/pbx/recordings/TOK', '/pbx'),
    ('recording upper escape', '/pbx%2Frecordings%2FTOK', '/-'),
    ('recording lower escape', '/pbx%2frecordings%2fTOK', '/-'),
    ('secret first segment', '/SECRETFIRSTSEG', '/-'),
    ('api prefix', '/apix', '/-'),
    ('double slash', '//evil/TOK', '/-'),
    ('absolute form', 'http://u:pw@{host}/p?t', '/-'),
    ('absolute form with allowed path', 'http://u:SECRET-USER@{host}/api?token=SECRET-QS', '/-'),
    ('asterisk form', '*', '/-'),
    ('upper escape', '/%2F', '/-'),
    ('lower escape', '/%2f', '/-'),
    ('semicolon', '/;x', '/-'),
    ('long path', '/' + 'x' * 5000, '/-'),
    ('join link', '/join?token=SECRET-QS', '/-'),
    ('reset link', '/reset-password?token=SECRET-QS', '/-'),
    ('cased label', '/API/v1/foo', '/-'),
    ('Nuxt asset', '/_nuxt/asset.js', '/_nuxt'),
    ('favicon', '/favicon.ico', '/favicon.ico'),
    ('nonliteral dot', '/faviconXico', '/-'),
)


def _site_probe_config(adapted: dict, site: str) -> dict:
    """The adapted `site` block alone, on container loopback with HTTPS off, keeping its logger and the trust rules.

    `site` is the host pattern in the adapted configuration, so a restore site is exercised through its wildcard the
    way a browse request reaches it. A Host the block does not match falls to the server's default logger, which is the
    second place a request is written.
    """
    server = next(server for server in adapted['apps']['http']['servers'].values()
                  if any(route['match'][0]['host'] == [site] for route in server['routes']))
    probe = {key: server[key] for key in TRUST_KEYS if key in server}
    probe.update({'listen': [f'127.0.0.1:{PROBE_PORT}'],
                  'routes': [route for route in server['routes'] if route['match'][0]['host'] == [site]],
                  'logs': server['logs'], 'automatic_https': {'disable': True}})
    return {'admin': {'disabled': True}, 'logging': adapted['logging'],
            'apps': {'http': {'servers': {'probe': probe}}}}


def _redirect_probe_config(text: str) -> dict:
    """Keep the real automatic HTTP-to-HTTPS redirect on port 80 inside the container."""
    adapted = _adapt_shared_caddyfile(text, domain='example.test', env={'LIWAN_AUTO_HTTPS': 'disable_certs'})
    adapted['admin'] = {'disabled': True}
    return adapted


def _tenant_rate_limits(adapted: dict) -> dict:
    """The rate limits of the guarded sites (the hooks host has its own handler).

    The shared Caddyfile serves the tenant site and the restore site from one snippet, so every guarded site must
    carry identical limits: a restore host is throttled exactly like a tenant host.
    """
    handlers = [handler for handler in _find_handlers(adapted, 'rate_limit') if 'liwan_auth' in handler['rate_limits']]
    if not handlers:
        raise AssertionError('expected a tenant rate_limit handler, got none')
    if any(handler['rate_limits'] != handlers[0]['rate_limits'] for handler in handlers):
        raise AssertionError('every guarded site must share one set of rate limits')
    return handlers[0]['rate_limits']


def _proxy_handlers(obj: object, dial: str, inherited: tuple[str, ...] = ()) -> list[dict]:
    """Every reverse_proxy handler for `dial`, with the path matchers enclosing it."""
    found: list[dict] = []
    if isinstance(obj, dict):
        paths = list(inherited)
        for match in obj.get('match', []):
            paths.extend(match.get('path', []))
        if obj.get('handler') == 'reverse_proxy' and any(
                upstream.get('dial') == dial for upstream in obj.get('upstreams', [])):
            found.append({'paths': set(paths), 'handler': obj})
        for value in obj.values():
            found.extend(_proxy_handlers(value, dial, tuple(paths)))
    elif isinstance(obj, list):
        for item in obj:
            found.extend(_proxy_handlers(item, dial, inherited))
    return found


def _probe_shared_zones(text: str, paths: list[str], cookies: list[tuple[str, ...]] | None = None) -> list[set[str]]:
    """The zones the real Caddy matches for each request target, sent with its own `Cookie` header lines (none by default)."""
    cookie_lines = cookies or [()] * len(paths)
    adapted = _adapt_shared_caddyfile(text)
    zones = _tenant_rate_limits(adapted)
    # Each adapted matcher set (including OR and NOT) is transplanted unchanged
    # into a nonterminal marker route. Do not hand-copy or reimplement path rules.
    routes = [
        {'match': zone['match'], 'handle': [
            {'handler': 'headers', 'response': {'set': {f'X-Liwan-Zone-{name}': ['matched']}}}
        ]}
        for name, zone in zones.items()
    ]
    routes.append({'handle': [{'handler': 'static_response', 'body': 'zone_probe'}]})
    config = {'admin': {'disabled': True}, 'apps': {'http': {'servers': {'probe': {
        'listen': ['127.0.0.1:8080'], 'routes': routes,
    }}}}}
    script = (
        "set -eu\ncat > /tmp/probe.json <<'LIWAN_ZONE_PROBE'\n"
        + json.dumps(config) + '\nLIWAN_ZONE_PROBE\n'
        + 'caddy run --config /tmp/probe.json >/tmp/caddy.log 2>&1 &\n'
        + 'pid=$!\ntrap \'kill "$pid" 2>/dev/null || true\' EXIT\n'
        + 'ready=0\nfor attempt in $(seq 1 50); do\n'
        + '  if curl --silent --fail --max-time 1 http://127.0.0.1:8080/ >/dev/null; then ready=1; break; fi\n'
        + '  sleep 0.1\ndone\n'
        + 'if [ "$ready" != 1 ]; then cat /tmp/caddy.log >&2; exit 1; fi\n'
    )
    for index, (path, lines) in enumerate(zip(paths, cookie_lines)):
        script += f"printf 'LIWAN_PROBE {index}\\n'\n"
        # request-target prevents the HTTP client from cleaning ../ or // aliases.
        script += ('curl --silent --show-error --fail --max-time 2 --noproxy "*" '
                   '--path-as-is --request-target ' + shlex.quote(path)
                   + ''.join(f' --header {shlex.quote("Cookie: " + line)}' for line in lines)
                   + ' --dump-header - --output /dev/null http://127.0.0.1:8080/\n')
    output = _caddy_container(script).stdout
    records = output.split('LIWAN_PROBE ')[1:]
    if len(records) != len(paths):
        raise AssertionError(f'expected {len(paths)} probe responses, got {len(records)}')
    matched = []
    for index, record in enumerate(records):
        lines = record.splitlines()
        if lines[0] != str(index) or not lines[1].startswith('HTTP/1.1 200 '):
            raise AssertionError(f'invalid probe response: {record}')
        names = set()
        for line in lines[2:]:
            name, separator, value = line.partition(':')
            if separator and name.lower().startswith('x-liwan-zone-'):
                if value.strip() != 'matched':
                    raise AssertionError(f'invalid zone marker: {line}')
                names.add(name.lower().removeprefix('x-liwan-zone-'))
        matched.append(names)
    return matched


class TestEdgeRateLimitTemplate(unittest.TestCase):
    def test_shared_caddyfile_gives_every_server_block_an_address(self) -> None:
        """A block keyed by a bare variable adapts to nothing, and Caddy refuses it.

        Caddy answers "server block without any key" when the address expands to an empty string. The
        TikTok block is keyed by LIWAN_TIKTOK_RELAY_HOST, which a deployment that runs no TikTok app
        leaves empty, so that block must carry a fallback address of its own. DOMAIN is always
        required of every deployment (the compose files interpolate it), so it is not at risk.
        """
        text = SHARED_CADDYFILE.read_text(encoding='utf-8')
        self.assertIn('{$LIWAN_TIKTOK_RELAY_HOST:invalid.invalid} {', text)
        bare_optional = [name for name in re.findall(r'^\{(\$[A-Z_]+)\}\s*\{', text, re.MULTILINE)
                         if name != '$DOMAIN']
        self.assertEqual(bare_optional, [], 'an optional variable keyed without a fallback adapts to nothing')

    def test_shared_caddyfile_declares_exactly_the_declared_zones(self) -> None:
        text = SHARED_CADDYFILE.read_text(encoding='utf-8')
        declared = re.findall(r'^\s*zone\s+(\S+)\s*\{', text, re.MULTILINE)
        self.assertEqual(sorted(declared), sorted(ZONE_BUDGETS))

    def test_every_zone_keeps_its_budget_and_its_key(self) -> None:
        """Every zone of every site, by events and window: an edit of any budget fails here."""
        adapted = _adapt_shared_caddyfile(SHARED_CADDYFILE.read_text(encoding='utf-8'))
        seen = set()
        for handler in _find_handlers(adapted, 'rate_limit'):
            for name, zone in handler['rate_limits'].items():
                with self.subTest(zone=name):
                    seen.add(name)
                    self.assertEqual((zone['max_events'], zone['window'] / 1_000_000_000), ZONE_BUDGETS[name])
                    self.assertEqual(zone['key'], '{http.vars.client_ip}')
        self.assertEqual(seen, set(ZONE_BUDGETS))

    def test_image_builds_the_rate_limit_module(self) -> None:
        text = DOCKERFILE.read_text(encoding='utf-8')
        self.assertIn('github.com/mholt/caddy-ratelimit@v0.1.1-0.20260612195517-5625512f24f6\n', text)
        self.assertIn("grep -q 'http.handlers.rate_limit'", text)
        self.assertIn('deploy/proxy/Dockerfile', STACK_COMPOSE.read_text(encoding='utf-8'))
        self.assertNotIn('caddy:2', STACK_COMPOSE.read_text(encoding='utf-8'))

    def test_stack_resolved_published_ports(self) -> None:
        """Behavioral: resolve the one stack and inspect published ports."""
        rendered = self._render_shared({})
        proxy = rendered['services']['proxy'].get('ports', [])
        self.assertEqual(
            sorted((p['host_ip'], str(p['published']), p['target']) for p in proxy),
            [('0.0.0.0', '443', 443), ('0.0.0.0', '80', 80)],
        )
        # The relay belongs to the `tiktok` profile, so a stack without the app renders no relay.
        self.assertNotIn('tiktok-relay', rendered['services'])
        for name in ('guard', 'odoo', 'db', 'web'):
            with self.subTest(service=name):
                self.assertFalse(rendered['services'][name].get('ports'))

        rendered = self._render_shared(
            {'LIWAN_EDGE_BIND': '127.0.0.1', 'LIWAN_EDGE_HTTPS_PORT': '8443', 'LIWAN_EDGE_HTTP_PORT': '8080'}
        )
        proxy = rendered['services']['proxy'].get('ports', [])
        self.assertEqual(
            sorted((p['host_ip'], str(p['published']), p['target']) for p in proxy),
            [('127.0.0.1', '8080', 80), ('127.0.0.1', '8443', 443)],
        )

    def test_stack_supplies_proxy_host_when_relay_host_is_empty(self) -> None:
        for configured, expected in (('', 'invalid.invalid'), ('hooks.example.test', 'hooks.example.test')):
            with self.subTest(configured=configured):
                services = self._render_shared({'LIWAN_TIKTOK_RELAY_HOST': configured})['services']
                self.assertEqual(services['proxy']['environment']['LIWAN_TIKTOK_RELAY_HOST'], expected)
                redirect = f'https://{configured}/tiktok/oauth/callback' if configured else ''
                self.assertEqual(services['odoo']['environment']['LIWAN_TIKTOK_REDIRECT_URI'], redirect)

    def test_healthchecks_probe_http_readiness_not_a_tcp_port(self) -> None:
        """Behavioral (AUDIT-058): every Odoo, web and relay probe makes an HTTP request; Odoo's also checks PostgreSQL."""
        shared = self._render_shared({}, profiles=('tiktok', 'restore'))['services']
        probes = {
            ('shared', 'odoo'): shared['odoo'], ('shared', 'web'): shared['web'],
            ('shared', 'restore-odoo'): shared['restore-odoo'], ('shared', 'tiktok-relay'): shared['tiktok-relay'],
        }
        for (_stack, name), service in probes.items():
            with self.subTest(service=name):
                hc = service['healthcheck']
                test = ' '.join(hc['test'])
                self.assertNotIn('socket', test)
                self.assertNotIn('net\').connect', test)
                self.assertTrue('urlopen(' in test or 'fetch(' in test, test)
                if name.endswith('odoo'):
                    self.assertIn('/web/health?db_server_status=1', test)
                # Rendered timings: unhealthy after about 30s of failures once started, never 20 retries.
                self.assertLessEqual(int(hc['retries']), 3)
                self.assertTrue(hc.get('start_period'), hc)
        # The shared web probe reads a public static file: no proxy token, no upstream call.
        self.assertIn('/favicon.ico', ' '.join(shared['web']['healthcheck']['test']))
        self.assertIn('/healthz', ' '.join(shared['tiktok-relay']['healthcheck']['test']))

    def test_shared_caddyfile_rate_limit_exempts_static_assets(self) -> None:
        """Behavioral: caddy adapt in built image verifies static asset exemptions in liwan_web."""
        adapted = _adapt_shared_caddyfile(SHARED_CADDYFILE.read_text(encoding='utf-8'))

        zones = _tenant_rate_limits(adapted)

        self.assertNotIn('liwan_signup', zones)

        public_site = zones['liwan_public_site']
        self.assertEqual(public_site['max_events'], 30)
        self.assertEqual(public_site['match'], [{'path': ['/api/commercial/public/*']}])

        demo = zones['liwan_demo']
        self.assertEqual((demo['max_events'], demo['window']), (30, 60000000000))
        self.assertEqual(demo['match'], [{'path': ['/api/commercial/demo/*']}])

        self.assertEqual(zones['liwan_auth']['max_events'], 20)
        self.assertEqual(zones['liwan_auth']['match'][0]['path'], ['/api/auth/*', '/api/v1/auth/*', '/web/session/*', '/web/login'])

        # The two `/api/v1` budgets split on one cookie matcher, negated in the first: a request is in exactly one of them.
        api = zones['liwan_api']['match']
        self.assertEqual(len(api), 2)
        self.assertEqual(api[0]['path'], ['/api/v1/*'])
        excluded, session_cookie = api[0]['not']
        self.assertEqual(excluded['path'], ['/api/v1/auth/*', '/api/v1/public/account/*', '/api/v1/public/appointments/*',
                                            '/api/v1/public/queue/pairing', '/api/v1/public/queue/pairing/',
                                            '/api/v1/inbox/hooks/*', '/api/v1/integration/*'])
        self.assertEqual(set(session_cookie['header_regexp']), {'Cookie'})
        self.assertEqual(api[1], {'path': ['/api/v1/public/*', '/api/v1/branding', '/api/v1/branding/', '/api/v1/admin/tenant-export/*'],
                                  'not': [{'path': ['/api/v1/public/account/*', '/api/v1/public/appointments/*',
                                                    '/api/v1/public/queue/pairing', '/api/v1/public/queue/pairing/']}]})
        self.assertEqual(zones['liwan_api_session']['match'], [{
            'path': ['/api/v1/*'], **session_cookie,
            'not': [{'path': ['/api/v1/auth/*', '/api/v1/public/*', '/api/v1/inbox/hooks/*', '/api/v1/integration/*',
                              '/api/v1/branding', '/api/v1/branding/', '/api/v1/admin/tenant-export/*']}]}])

        # The integration API has its own coarse budget above the largest per-key limit (600 a minute), kept out of the staff's budgets.
        integration = zones['liwan_integration']
        self.assertEqual(integration['max_events'], 600)
        self.assertEqual(integration['window'], 60000000000)
        self.assertEqual(integration['match'], [{'path': ['/api/v1/integration/*']}])

        # A9-F12: a provider webhook has its own budget, kept out of the UI's.
        hook = zones['liwan_provider_hook']
        self.assertEqual(hook['max_events'], 1200)
        self.assertEqual(hook['match'][0]['path'], ['/api/v1/inbox/hooks/*'])
        self.assertNotIn('not', hook['match'][0])

        # F5: get_session_info is a non-credential call and moves from the 20/min
        # auth bucket to the Odoo bucket; every other /web/session/* stays in auth.
        auth_match = zones['liwan_auth']['match']
        self.assertEqual(len(auth_match), 1)
        self.assertEqual(auth_match[0]['not'][0]['path'], ['/web/session/get_session_info'])
        self.assertEqual(zones['liwan_auth']['window'], 60000000000)
        self.assertNotIn('/web/image/*', zones['liwan_auth']['match'][0]['path'])

        # F5: image traffic has its own (ACL-checked, still limited) budget.
        img = zones['liwan_odoo_image']
        self.assertEqual(img['max_events'], 1200)
        self.assertEqual(len(img['match']), 1)
        self.assertEqual(img['match'][0]['path'], ['/web/image/*', '/web/binary/company_logo'])
        self.assertNotIn('not', img['match'][0])

        odoo = zones['liwan_odoo']
        self.assertEqual(odoo['max_events'], 600)
        self.assertEqual(odoo['match'][0]['path'], ['/web/*', '/odoo/*', '/jsonrpc', '/xmlrpc/*', '/report/*', '/mail/*', '/bus/*', '/discuss/*'])
        self.assertEqual(odoo['match'][0]['not'][0]['path'], ['/web/session/*', '/web/login', '/web/image/*', '/web/binary/company_logo'])
        self.assertEqual(odoo['match'][1]['path'], ['/web/session/get_session_info'])
        self.assertNotIn('not', odoo['match'][1])
        # No Odoo asset/attachment prefix is exempted anywhere: /web/content,
        # /web/assets and /web/static stay inside liwan_odoo (none is served through this
        # edge; attachments download from /api/v1/.../attachments/<id>/download).
        for zname in ('liwan_odoo', 'liwan_web'):
            for m in zones[zname]['match']:
                for neg in m.get('not', []):
                    for p in neg['path']:
                        self.assertFalse(p.startswith(('/web/content', '/web/assets', '/web/static')), p)
        # Nothing is exempt from all zones: the web zone still treats /web/* as Odoo-owned.
        self.assertIn('/web/*', zones['liwan_web']['match'][0]['not'][0]['path'])

        web_match = zones['liwan_web']['match'][0]
        self.assertIn('not', web_match)
        excluded_paths = web_match['not'][0]['path']

        for p in ['/api/auth/*', '/api/v1/*', '/web/*', '/odoo/*', '/jsonrpc', '/xmlrpc/*', '/report/*', '/mail/*', '/bus/*', '/discuss/*', '/websocket']:
            self.assertIn(p, excluded_paths)

        # The built web image serves only /_nuxt/*, /_i18n/* (Nitro route
        # /_i18n/:hash/:locale/messages.json), /fonts/*, /favicon.ico, /robots.txt.
        # There is no /i18n/* route, so it must NOT be exempted (r2 verification).
        required_asset_paths = ['/_nuxt/*', '/_i18n/*', '/fonts/*', '/favicon.ico', '/robots.txt']
        for p in required_asset_paths:
            self.assertIn(p, excluded_paths)
        self.assertNotIn('/i18n/*', excluded_paths)

        for p in excluded_paths:
            self.assertFalse(p.startswith('*'), f'broad extension glob {p} is forbidden')

    def test_shared_zone_matchers_for_reviewed_path_variants(self) -> None:
        actual = _probe_shared_zones(SHARED_CADDYFILE.read_text(encoding='utf-8'), [path for path, _ in SHARED_ZONE_CASES])
        for (path, expected), matched in zip(SHARED_ZONE_CASES, actual):
            with self.subTest(path=path):
                self.assertEqual(matched, expected)

    def test_the_session_cookie_chooses_one_api_zone(self) -> None:
        """Behavioral: every way of sending (or almost sending) the cookie lands in exactly one of the two API zones."""
        actual = _probe_shared_zones(SHARED_CADDYFILE.read_text(encoding='utf-8'),
                                     ['/api/v1/me'] * len(COOKIE_ZONE_CASES), [lines for _, lines, _ in COOKIE_ZONE_CASES])
        for (case, _, expected), matched in zip(COOKIE_ZONE_CASES, actual):
            with self.subTest(cookie=case):
                self.assertEqual(matched, {expected})

    def test_the_session_cookie_moves_only_the_signed_in_api(self) -> None:
        """Behavioral: with the cookie, public, branding and export file calls stay in `liwan_api` and every other zone keeps its paths."""
        actual = _probe_shared_zones(SHARED_CADDYFILE.read_text(encoding='utf-8'),
                                     [path for path, _ in SESSION_PATH_CASES], [(SESSION_COOKIE,)] * len(SESSION_PATH_CASES))
        for (path, expected), matched in zip(SESSION_PATH_CASES, actual):
            with self.subTest(path=path):
                self.assertEqual(matched, {expected})

    def test_the_two_api_budgets_are_spent_separately(self) -> None:
        """Behavioral: the real limiter refuses the first request over each budget and neither budget spends the other."""
        host = 'a.example.test'
        adapted = _adapt_shared_caddyfile(SHARED_CADDYFILE.read_text(encoding='utf-8'), domain=host,
                                          env={'LIWAN_TRUSTED_PROXIES': '127.0.0.1/32'})
        anonymous, window = ZONE_BUDGETS['liwan_api']
        session, session_window = ZONE_BUDGETS['liwan_api_session']
        bursts = [
            (anonymous + 1, '203.0.113.1', '/api/v1/me', None),
            # Signed-in calls to the limit and past it leave the whole cookie-less budget of the same address.
            (session + 1, '203.0.113.2', '/api/v1/me', SESSION_COOKIE),
            (anonymous + 1, '203.0.113.2', '/api/v1/me', None),
            # Public and branding calls with the cookie spend the cookie-less budget and leave the whole signed-in one.
            (anonymous - 100, '203.0.113.3', '/api/v1/public/quotations/7', SESSION_COOKIE),
            (100, '203.0.113.3', '/api/v1/branding', SESSION_COOKIE),
            (1, '203.0.113.3', '/api/v1/branding', SESSION_COOKIE),
            (1, '203.0.113.3', '/api/v1/me', None),
            (session + 1, '203.0.113.3', '/api/v1/me', SESSION_COOKIE),
        ]
        results = _probe_bursts(_echo_upstreams(_probe_config(adapted, host)), host, bursts)
        statuses = [[status for status, _ in burst] for burst in results]
        self.assertEqual(statuses[0], [200] * anonymous + [429])
        self.assertEqual(statuses[1], [200] * session + [429])
        self.assertEqual(statuses[2], [200] * anonymous + [429])
        self.assertEqual(statuses[3] + statuses[4], [200] * anonymous)
        self.assertEqual(statuses[5] + statuses[6], [429, 429])
        self.assertEqual(statuses[7], [200] * session + [429])
        # A refused signed-in call may retry within its own short window, a cookie-less one within the minute.
        self.assertTrue(0 < results[1][-1][1] <= session_window, results[1][-1])
        self.assertTrue(session_window < results[0][-1][1] <= window, results[0][-1])

    def test_pairing_codes_have_a_small_budget_of_their_own(self) -> None:
        """Behavioral: the fifth code of a minute is refused, by any spelling of the path, and nothing else of the client is."""
        host = 'a.example.test'
        adapted = _adapt_shared_caddyfile(SHARED_CADDYFILE.read_text(encoding='utf-8'), domain=host,
                                          env={'LIWAN_TRUSTED_PROXIES': '127.0.0.1/32'})
        budget, client, pairing = ZONE_BUDGETS['liwan_queue_pairing'][0], '203.0.113.5', '/api/v1/public/queue/pairing'
        results = _probe_bursts(_echo_upstreams(_probe_config(adapted, host)), host, [
            (budget + 1, client, pairing, None),
            (1, client, pairing + '/', None),
            (1, client, pairing, SESSION_COOKIE),
            (ZONE_BUDGETS['liwan_api'][0], client, pairing + '/status', None),
            (1, '203.0.113.6', pairing, None),
        ])
        statuses = [[status for status, _ in burst] for burst in results]
        self.assertEqual(statuses[0], [200] * budget + [429])
        self.assertEqual(statuses[1] + statuses[2], [429, 429])
        self.assertEqual(statuses[3], [200] * ZONE_BUDGETS['liwan_api'][0], 'the polls of a waiting screen are not refused with it')
        self.assertEqual(statuses[4], [200], 'another client has a budget of its own')

    def test_the_export_file_spends_the_cookie_less_budget(self) -> None:
        """Behavioral: a signed-in export download draws on the 300 a minute and leaves the whole signed-in budget."""
        host = 'a.example.test'
        adapted = _adapt_shared_caddyfile(SHARED_CADDYFILE.read_text(encoding='utf-8'), domain=host,
                                          env={'LIWAN_TRUSTED_PROXIES': '127.0.0.1/32'})
        anonymous, session = ZONE_BUDGETS['liwan_api'][0], ZONE_BUDGETS['liwan_api_session'][0]
        client = '203.0.113.4'
        results = _probe_bursts(_echo_upstreams(_probe_config(adapted, host)), host, [
            (anonymous + 1, client, EXPORT_DOWNLOAD, SESSION_COOKIE),
            (1, client, EXPORT_DOWNLOAD, None),
            (1, client, '/api/v1/me', None),
            (session + 1, client, '/api/v1/me', SESSION_COOKIE),
        ])
        statuses = [[status for status, _ in burst] for burst in results]
        self.assertEqual(statuses[0], [200] * anonymous + [429])
        self.assertEqual(statuses[1] + statuses[2], [429, 429])
        self.assertEqual(statuses[3], [200] * session + [429])

    def test_shared_zone_probe_detects_removed_auth_exemption(self) -> None:
        # Mutation is an in-memory COPY only; never write the shared Caddyfile.
        text = SHARED_CADDYFILE.read_text(encoding='utf-8')
        exemption = '\t\t\t\t\tnot path /web/session/get_session_info\n'
        self.assertEqual(text.count(exemption), 1)
        mutated = text.replace(exemption, '', 1)
        actual = _probe_shared_zones(mutated, [path for path, _ in SHARED_ZONE_CASES])
        self.assertEqual(actual[0], {'liwan_auth', 'liwan_odoo'})
        # The SAME full-matrix assertion must fail, not just a string assertion.
        with self.assertRaises(AssertionError):
            self.assertEqual(actual, [expected for _, expected in SHARED_ZONE_CASES])

    def _render_shared(self, extra: dict, profiles: tuple = ()) -> dict:
        """`docker compose config` of the one stack: the local env file plus this test's values, nothing else."""
        if not shutil.which('docker') or subprocess.run(
                ['docker', 'compose', 'version'], capture_output=True, timeout=60).returncode:
            self.skipTest('docker compose unavailable')
        env = {
            'LIWAN_IMAGE_TAG': 'test', 'ODOO_COMMIT': 'dummy', 'LIWAN_SESSION_KEYS': 'dummy',
            'LIWAN_TIKTOK_RELAY_HOST': 'hooks.example.test',
            'LIWAN_TIKTOK_CLIENT_KEY': 'test-only-client-key',
            'LIWAN_TIKTOK_CLIENT_SECRET': 'test-only-client-secret',
            'LIWAN_SESSION_ACTIVE_KID': 'k1', 'LIWAN_SHARED_PROXY_TOKEN': 'dummy', 'LIWAN_TIKTOK_RELAY_TOKEN': 'test-only-relay-token',
            'LIWAN_SHARED_ODOO_CONFIG': '/tmp/dummy-odoo.conf', 'LIWAN_TENANT_REGISTRY_DIR': '/tmp',
            'DB_PASSWORD': 'dummy', 'DB_ADMIN_PASSWORD': 'dummy-admin', 'DOMAIN': 'example.test',
            # The local env file turns the edge's TLS handling off and trusts nothing; these tests want the defaults.
            'LIWAN_AUTO_HTTPS': '', 'LIWAN_SITE_SCHEME': '', 'LIWAN_TRUSTED_PROXIES': '', 'LIWAN_RESTORE_DOMAIN': '',
            # The edge address and ports have no default in the compose file; production's values here.
            'LIWAN_EDGE_BIND': '0.0.0.0', 'LIWAN_EDGE_HTTP_PORT': '80', 'LIWAN_EDGE_HTTPS_PORT': '443', **extra,
        }
        with tempfile.TemporaryDirectory() as tmp:
            envfile = Path(tmp) / 'dummy.env'
            envfile.write_text(''.join(f'{k}={v}\n' for k, v in env.items()), encoding='utf-8')
            with render.rendered_stack(LOCAL_ENV, envfile) as compose_file:
                res = subprocess.run(
                    ['docker', 'compose', '--project-directory', str(ROOT / 'deploy'),
                     '--env-file', str(LOCAL_ENV), '--env-file', str(envfile),
                     '--env-file', str(compose_file.parent / render.SIZING_FILE),
                     *[arg for profile in profiles for arg in ('--profile', profile)],
                     '-f', str(compose_file), 'config', '--format', 'json'],
                    capture_output=True, text=True, timeout=60, cwd=ROOT,
                    env={k: v for k, v in os.environ.items() if not k.startswith(('LIWAN_', 'ODOO_', 'POSTGRES_'))},
                )
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def test_stack_runs_the_tiktok_relay_isolated(self) -> None:
        """Behavioral: the relay service owns its registry mount, bindings volume and networks."""
        rendered = self._render_shared({}, profiles=('tiktok',))
        relay = rendered['services']['tiktok-relay']
        self.assertEqual(relay['command'], ['node', 'deploy/shared/tiktok-relay.mjs'])
        self.assertEqual(relay['read_only'], True)
        self.assertEqual(relay.get('cap_drop'), ['ALL'])
        mounts = {mount['target']: mount for mount in relay['volumes']}
        self.assertTrue(mounts['/etc/liwan'].get('read_only'))
        self.assertIn('tiktok_bindings', mounts['/var/lib/liwan']['source'])
        self.assertIn('relay_odoo', relay['networks'])
        self.assertIn('relay_odoo', rendered['services']['odoo']['networks'])
        self.assertEqual(relay['environment']['LIWAN_TIKTOK_RELAY_PORT'], '8090')
        self.assertEqual(relay['environment']['LIWAN_TIKTOK_BINDINGS_PATH'], '/var/lib/liwan/tiktok-bindings.json')
        self.assertEqual(relay['environment']['LIWAN_TIKTOK_RELAY_TOKEN'], 'test-only-relay-token')

    def test_odoo_and_the_relay_never_hold_the_guard_token(self) -> None:
        """Behavioral (AUDIT-042): the guard's internal token stays with guard and web; Odoo and the relay share their own."""
        services = self._render_shared({}, profiles=('tiktok', 'restore'))['services']
        for name in ('guard', 'web'):
            self.assertEqual(services[name]['environment']['LIWAN_SHARED_PROXY_TOKEN'], 'dummy', name)
        for name in ('odoo', 'tiktok-relay', 'restore-odoo'):
            self.assertNotIn('LIWAN_SHARED_PROXY_TOKEN', services[name]['environment'], name)
        self.assertEqual(services['odoo']['environment']['LIWAN_TIKTOK_RELAY_TOKEN'], 'test-only-relay-token')
        self.assertNotIn('LIWAN_TIKTOK_RELAY_TOKEN', services['restore-odoo']['environment'])
        # A shared stack without the TikTok app still renders without the relay token.
        bare = self._render_shared({'LIWAN_TIKTOK_RELAY_TOKEN': ''})['services']
        self.assertEqual(bare['odoo']['environment']['LIWAN_TIKTOK_RELAY_TOKEN'], '')

    def test_hooks_host_forwards_only_tiktok_to_the_relay(self) -> None:
        """Behavioral: the hooks site proxies /tiktok/* to the relay with its own bounded budget."""
        adapted = _adapt_shared_caddyfile(SHARED_CADDYFILE.read_text(encoding='utf-8'))
        hooks = [handler for handler in _find_handlers(adapted, 'rate_limit') if 'liwan_tiktok' in handler['rate_limits']]
        self.assertEqual(len(hooks), 1)
        zone = hooks[0]['rate_limits']['liwan_tiktok']
        self.assertEqual(zone['max_events'], 1200)
        self.assertEqual(zone['match'][0]['path'], ['/tiktok/*'])
        forwarded = _proxy_handlers(adapted, 'tiktok-relay:8090')
        self.assertEqual([handler['paths'] for handler in forwarded], [{'/tiktok/*'}])
        self.assertIn('X-Liwan-Proxy-Token', forwarded[0]['handler']['headers']['request']['delete'])
        dials = {
            upstream['dial']
            for handler in _find_handlers(adapted, 'reverse_proxy')
            for upstream in handler.get('upstreams', [])
        }
        self.assertEqual(dials, {'guard:8080', 'tiktok-relay:8090'})

    def test_restore_hosts_get_the_tenant_edge_on_their_own_wildcard_site(self) -> None:
        """Behavioral: `*.restore.<domain>` is its own site with the identical guarded handlers.

        The restore host format is the control plane's `realRestoreHost`: one label under `restore.<domain>`.
        """
        adapted = _adapt_shared_caddyfile(SHARED_CADDYFILE.read_text(encoding='utf-8'))
        sites = {tuple(route['match'][0]['host']): route for route in adapted['apps']['http']['servers']['srv0']['routes']}
        self.assertEqual(set(sites), {('a.example.test',), ('*.restore.invalid.invalid',), ('hooks.example.test',)})
        self.assertTrue(_refuses_restore_before_proxying(sites[('*.restore.invalid.invalid',)]),
                        'the restore site must decide the allowlist before it reaches the guarded snippet')
        self.assertEqual(len([h for h in _find_handlers(adapted, 'rate_limit') if 'liwan_auth' in h['rate_limits']]), 2)
        forwarded = _proxy_handlers(sites[('*.restore.invalid.invalid',)], 'guard:8080')
        self.assertEqual(len(forwarded), 1)
        deleted = forwarded[0]['handler']['headers']['request']['delete']
        for header in ('X-Forwarded-For', 'X-Forwarded-Host', 'X-Forwarded-Proto', 'Forwarded', 'X-Liwan-Proxy-Token', 'X-Liwan-Tenant-Revision'):
            self.assertIn(header, deleted)

    def test_the_restore_suffix_is_independent_of_the_tenant_address_list(self) -> None:
        """Behavioral: a multi-host `DOMAIN` must not produce a restore wildcard no restore host matches.

        The shared acceptance stack sets `DOMAIN="a.accept.test b.accept.test"` for the tenant site, while the control
        plane publishes `r<hex>.restore.<domainSuffix>`. Deriving the restore wildcard from `DOMAIN` would yield
        `*.restore.a.accept.test`, which matches no published restore.
        """
        adapted = _adapt_shared_caddyfile(SHARED_CADDYFILE.read_text(encoding='utf-8'),
                                          domain='a.accept.test b.accept.test')
        sites = {tuple(route['match'][0]['host']) for route in adapted['apps']['http']['servers']['srv0']['routes']}
        self.assertIn(('a.accept.test', 'b.accept.test'), sites)
        self.assertIn(('*.restore.invalid.invalid',), sites)
        self.assertNotIn(('*.restore.a.accept.test',), sites)
    def test_the_restore_site_answers_404_outside_the_allowlist(self) -> None:
        """Behavioral: the restore site answers 404 outside `LIWAN_RESTORE_ALLOW`, and 404 for everyone when unset.

        A restored database holds the credentials its backup held, so the edge — not the restored app — is the
        access boundary. The tenant site must not carry the same restriction.
        """
        text = SHARED_CADDYFILE.read_text(encoding='utf-8')
        for allow in (None, '', '203.0.113.0/24 10.0.0.5'):
            with self.subTest(allow=allow):
                adapted = _adapt_shared_caddyfile(text, restore_allow=allow)
                sites = {tuple(route['match'][0]['host']): route
                         for route in adapted['apps']['http']['servers']['srv0']['routes']}
                restore = sites[('*.restore.invalid.invalid',)]
                tenant = sites[('a.example.test',)]
                refusals = _status_handlers(restore, 'notOperator')
                self.assertEqual(len(refusals), 1, 'the restore site must answer 404 for a non-allowlisted client')
                self.assertEqual(refusals[0]['status_code'], 404)
                self.assertTrue(_refuses_restore_before_proxying(restore),
                                'the refusal must be mutually exclusive with, and precede, the guarded route')
                self.assertEqual(_status_handlers(tenant, 'notOperator'), [],
                                 'the tenant site must not gain the restore allowlist')
                # No client header selects the allowlist: the matcher reads `client_ip`, which only a trusted
                # proxy's header can change (the probes below run the real matcher with and without a trusted edge).
                self.assertNotIn('trusted_proxies', json.dumps(restore))

    def test_the_default_trusts_no_proxy(self) -> None:
        """No variable set: the trusted list is the reserved TEST-NET-1 address, so no peer is ever trusted."""
        adapted = _adapt_shared_caddyfile(SHARED_CADDYFILE.read_text(encoding='utf-8'))
        for name, server in adapted['apps']['http']['servers'].items():
            with self.subTest(server=name):
                self.assertEqual(server['trusted_proxies'], {'source': 'static', 'ranges': [RESERVED_PROXY]})
                self.assertEqual(server['trusted_proxies_strict'], 1)
                self.assertEqual(server['client_ip_headers'], ['X-Forwarded-For'])
        # Compose passes the same fallback for an empty or unset variable (Caddy keeps an empty value as set).
        proxy = self._render_shared({})['services']['proxy']['environment']
        self.assertEqual(proxy['LIWAN_TRUSTED_PROXIES'], RESERVED_PROXY)
        self.assertEqual(proxy['LIWAN_AUTO_HTTPS'], 'ignore_loaded_certs')
        self.assertEqual(self._render_shared({'LIWAN_TRUSTED_PROXIES': ''})['services']['proxy']['environment'][
            'LIWAN_TRUSTED_PROXIES'], RESERVED_PROXY)

    def test_the_edge_network_has_the_pinned_subnet_the_trusted_gateway_comes_from(self) -> None:
        edge = self._render_shared({})['networks']['edge']
        self.assertEqual(edge['ipam']['config'], [{'subnet': '172.29.50.0/24'}])

    def test_the_edge_subnet_comes_from_one_variable(self) -> None:
        edge = self._render_shared({'LIWAN_EDGE_SUBNET': '172.29.51.0/24'})['networks']['edge']
        self.assertEqual(edge['ipam']['config'], [{'subnet': '172.29.51.0/24'}])

    def test_strict_trust_ignores_a_client_sent_forwarded_for(self) -> None:
        """Behavioral: behind a trusted edge `{client_ip}` is the address the edge appended, never a claimed one.

        The edge appends the real peer to the header (`$proxy_add_x_forwarded_for`), so a client that sends its own
        value arrives as `<claimed>, <real>`. The probe peer is 127.0.0.1 and plays the trusted edge.
        """
        text = SHARED_CADDYFILE.read_text(encoding='utf-8')
        trusted = _adapt_shared_caddyfile(text, env={'LIWAN_TRUSTED_PROXIES': '127.0.0.1/32'})
        untrusted = _adapt_shared_caddyfile(text)
        cases = [
            ('t.example.test', {'X-Forwarded-For': '6.6.6.6, 203.0.113.9'}),
            ('t.example.test', {'X-Forwarded-For': '6.6.6.6, 5.5.5.5, 203.0.113.9'}),
            ('t.example.test', {'X-Forwarded-For': '203.0.113.9'}),
            ('t.example.test', {'X-Forwarded-For': '6.6.6.6, 203.0.113.9, 127.0.0.1'}),
            ('t.example.test', {}),
        ]
        self.assertEqual(
            [body for _, body in _probe_requests(_probe_config(trusted, None), cases)],
            ['203.0.113.9', '203.0.113.9', '203.0.113.9', '203.0.113.9', '127.0.0.1'])
        # Without a trusted proxy the header is ignored: the client is the socket peer, whatever is claimed.
        self.assertEqual(
            [body for _, body in _probe_requests(_probe_config(untrusted, None), cases)],
            ['127.0.0.1'] * len(cases))

    def test_the_restore_route_stays_closed_behind_the_edge(self) -> None:
        """Behavioral: the restore allowlist matches the real client, so the edge's gateway address admits nobody.

        Restore host answers 404 when the client is outside the allowlist and anything else (here the unreachable
        guard, 502) when it is inside. A claimed address never counts, and an empty list refuses everyone.
        """
        text = SHARED_CADDYFILE.read_text(encoding='utf-8')
        host = 'rabc.restore.invalid.invalid'
        wildcard = '*.restore.invalid.invalid'

        def statuses(allow: str, trusted: str | None, cases: list[dict[str, str]]) -> list[int]:
            env = {} if trusted is None else {'LIWAN_TRUSTED_PROXIES': trusted}
            adapted = _adapt_shared_caddyfile(text, restore_allow=allow, env=env)
            config = _probe_config(adapted, wildcard)
            return [status for status, _ in _probe_requests(config, [(host, headers) for headers in cases])]

        open_ = 502  # allowlisted: the request reaches the proxy handler, whose guard upstream does not resolve here
        # Behind a trusted edge: the real client (rightmost untrusted address) is what the allowlist sees.
        self.assertEqual(statuses('203.0.113.0/24', '127.0.0.1/32', [
            {'X-Forwarded-For': '10.0.0.5, 203.0.113.9'},       # real client allowed, claimed one is not
            {'X-Forwarded-For': '203.0.113.9, 198.51.100.7'},   # claimed address allowed, real client is not
            {'X-Forwarded-For': '198.51.100.7'},
            {},                                                 # the edge's own peer is not allowlisted
        ]), [open_, 404, 404, 404])
        # The edge's gateway is private: `private_ranges` must not admit a public client through it.
        self.assertEqual(statuses('private_ranges', '127.0.0.1/32', [{'X-Forwarded-For': '198.51.100.7'}]), [404])
        # No trusted proxy: the header is ignored, so a claimed allowlisted address changes nothing.
        self.assertEqual(statuses('203.0.113.0/24', None, [{'X-Forwarded-For': '203.0.113.9'}]), [404])
        # Unset or empty allowlist: closed for everyone, trusted edge or not.
        for allow in ('', ):
            self.assertEqual(statuses(allow, '127.0.0.1/32', [{'X-Forwarded-For': '203.0.113.9'}, {}]), [404, 404])
            self.assertEqual(statuses(allow, None, [{}]), [404])

    def test_auto_https_off_starts_no_certificate_issuance(self) -> None:
        """`LIWAN_AUTO_HTTPS=off` disables automatic HTTPS on every server, including the schemeless restore and relay."""
        text = SHARED_CADDYFILE.read_text(encoding='utf-8')
        off = _adapt_shared_caddyfile(text, env={'LIWAN_AUTO_HTTPS': 'off'})
        self.assertTrue(off['apps']['http']['servers'])
        for name, server in off['apps']['http']['servers'].items():
            with self.subTest(server=name):
                self.assertEqual(server['automatic_https'], {'disable': True})
        self.assertNotIn('tls', off['apps'], 'no certificate automation policy is configured')
        default = _adapt_shared_caddyfile(text)
        for server in default['apps']['http']['servers'].values():
            self.assertNotIn('disable', server['automatic_https'], 'the default keeps Caddy\'s certificate handling')
            self.assertNotIn('disable_redirects', server['automatic_https'])

    def test_auth_zone_is_tighter_than_the_api_zone(self) -> None:
        text = SHARED_CADDYFILE.read_text(encoding='utf-8')
        auth = text.split('zone liwan_auth {', 1)[1].split('zone liwan_provider_hook {', 1)[0]
        api = text.split('zone liwan_api {', 1)[1].split('zone liwan_api_session {', 1)[0]
        hook = text.split('zone liwan_provider_hook {', 1)[1].split('zone liwan_api {', 1)[0]
        self.assertIn('events 20', auth)
        self.assertIn('events 300', api)
        integration = text.split('zone liwan_integration {', 1)[1].split('zone liwan_api {', 1)[0]
        self.assertIn('events 600', integration)
        self.assertIn('path /api/v1/integration/*', integration)
        self.assertIn('not path /api/v1/auth/* /api/v1/public/account/* /api/v1/public/appointments/* '
                      '/api/v1/public/queue/pairing /api/v1/public/queue/pairing/ /api/v1/inbox/hooks/*', api)
        # The provider webhook budget is the larger one and holds the hook paths alone.
        self.assertIn('events 1200', hook)
        self.assertIn('path /api/v1/inbox/hooks/*', hook)

    def test_the_edge_keeps_hooks_out_of_the_api_budget(self) -> None:
        text = SHARED_CADDYFILE.read_text(encoding='utf-8')
        hook = text.split('zone liwan_provider_hook {', 1)[1].split('zone liwan_api {', 1)[0]
        api = text.split('zone liwan_api {', 1)[1].split('zone liwan_api_session {', 1)[0]
        self.assertIn('path /api/v1/inbox/hooks/*', hook)
        self.assertIn('/api/v1/inbox/hooks/*', api.split('not path', 1)[1].split('}', 1)[0])


class TestEdgeClientKey(unittest.TestCase):
    """What counts as one client: an IPv6 `/64` or one IPv4 address, in every zone of every file the edge loads."""

    IPV6, SAME_64, OTHER_64 = '2001:db8:aaaa:1::1', '2001:db8:aaaa:1:ffff::2', '2001:db8:aaaa:2::1'
    IPV4, IPV4_NEIGHBOUR = '203.0.113.1', '203.0.113.2'

    def _assert_client_grouping(self, config: dict, host: str, budget: int, path: str, cookie: str | None) -> None:
        """Exhaust `budget` from one address of each family, then ask once from its neighbours."""
        results = _probe_bursts(config, host, [
            (budget + 1, self.IPV6, path, cookie), (1, self.SAME_64, path, cookie), (1, self.OTHER_64, path, cookie),
            (budget + 1, self.IPV4, path, cookie), (1, self.IPV4_NEIGHBOUR, path, cookie),
        ])
        first6, same64, other64, first4, neighbour4 = ([status for status, _ in burst] for burst in results)
        self.assertEqual(first6, [200] * budget + [429])
        self.assertEqual(same64, [429], 'an address of the same /64 must share the exhausted budget')
        self.assertEqual(other64, [200], 'another /64 has a budget of its own')
        self.assertEqual(first4, [200] * budget + [429])
        self.assertEqual(neighbour4, [200], 'IPv4 clients are counted per address')

    def test_every_zone_groups_ipv6_by_64_and_ipv4_by_address(self) -> None:
        """Behavioral: the real limiter groups the clients of every zone the adapted edge declares.

        Each zone runs alone with its adapted matcher, key and prefix. Only `max_events` is lowered in the probe's copy: the property
        is which addresses share a budget, not its size (`test_every_zone_keeps_its_budget_and_its_key`).
        """
        adapted, budget = _adapt_whole_edge(), 2
        for name, handler in _zone_handlers(adapted).items():
            with self.subTest(zone=name):
                zone = handler['rate_limits'][name]
                config = _probe_config(adapted, None)
                config['apps']['http']['servers']['probe']['routes'][0]['handle'].insert(
                    0, {**handler, 'rate_limits': {name: {**zone, 'max_events': budget}}})
                self._assert_client_grouping(config, 'a.example.test', budget, *_zone_request(zone))

    def test_the_sign_in_budget_is_shared_by_a_64(self) -> None:
        """Behavioral: the whole adapted tenant site refuses the 21st sign-in of a /64, whichever of its addresses sends it."""
        host = 'a.example.test'
        config = _echo_upstreams(_probe_config(_adapt_whole_edge(), host))
        self._assert_client_grouping(config, host, ZONE_BUDGETS['liwan_auth'][0], '/api/auth/login', None)

    def test_every_zone_is_adapted_with_the_client_key_and_the_64_prefix(self) -> None:
        """Every zone of every file is keyed by the client address; one with another key needs a grouping rule of its own here."""
        zones = _zone_handlers(_adapt_whole_edge())
        self.assertEqual(set(zones), {zone.name for zone in odoo_sizing.caddyfile_rate_zones()})
        for name, handler in zones.items():
            with self.subTest(zone=name):
                zone = handler['rate_limits'][name]
                self.assertEqual((zone['key'], zone.get('ipv6_prefix')), ('{http.vars.client_ip}', 64))

    def test_an_unknown_rate_limit_option_fails_the_adaptation(self) -> None:
        """A misspelled or unsupported option must never be ignored, in a zone or in the `rate_limit` block itself."""
        text = SHARED_CADDYFILE.read_text(encoding='utf-8')
        for place, known in (('zone', 'ipv6_prefix 64\n'), ('handler', 'disable_metrics\n')):
            with self.subTest(place=place), self.assertRaisesRegex(AssertionError, "unrecognized subdirective 'no_such_option'"):
                _adapt_shared_caddyfile(text.replace(known, known + 'no_such_option 64\n', 1))

    def test_every_rate_limit_block_disables_its_metrics(self) -> None:
        handlers = _find_handlers(_adapt_whole_edge(), 'rate_limit')
        self.assertTrue(handlers)
        for handler in handlers:
            with self.subTest(zones=sorted(handler['rate_limits'])):
                self.assertIs(handler.get('disable_metrics'), True)

    def test_the_metrics_name_no_client(self) -> None:
        """Behavioral: after many clients no metric carries an address; the same site with the option removed proves the probe would see one."""
        host, metrics_host = 'a.example.test', 'metrics.example.test'
        clients = [f'203.0.113.{n}' for n in range(1, 51)] + [f'2001:db8:aaaa:{n:x}::1' for n in range(1, 51)]
        requests = [(host, {'X-Forwarded-For': client}) for client in clients] + [(metrics_host, {})]
        disabled = _echo_upstreams(_probe_config(_adapt_whole_edge(), host))
        disabled['apps']['http']['servers']['probe']['routes'].insert(
            0, {'match': [{'host': [metrics_host]}], 'handle': [{'handler': 'metrics'}]})
        enabled = copy.deepcopy(disabled)
        for handler in _find_handlers(enabled, 'rate_limit'):
            handler.pop('disable_metrics', None)
        for config, named in ((disabled, False), (enabled, True)):
            with self.subTest(metrics_enabled=named):
                *served, (status, exposition) = _probe_requests(config, requests)
                self.assertEqual({code for code, _ in served}, {200})
                self.assertEqual(status, 200)
                self.assertIn('go_goroutines', exposition)
                series = [line for line in exposition.splitlines() if '203.0.113.' in line or '2001:db8:' in line]
                self.assertEqual(bool(series), named, series[:3])


class TestEdgeRoutingHeaders(unittest.TestCase):
    """A routing header is the edge's to write: the internal ones are refused, client forwarding headers are removed, and the client address reaches the guard on every request."""

    HOST = 'a.example.test'
    FORGED = ({'X-Liwan-Client-Ip': '203.0.113.9'}, {'X-Liwan-Proxy-Token': 'forged'}, {'X-Liwan-Tenant-Revision': '1'})
    FORWARDING = ({'X-Forwarded-For': '203.0.113.9'}, {'X-Forwarded-Host': 'evil.example.test'}, {'X-Forwarded-Proto': 'https'},
                  {'X-Forwarded-Port': '8443'}, {'X-Forwarded-Server': 'evil.example.test'}, {'Forwarded': 'for=203.0.113.9'})
    UPGRADE = {'Connection': 'Upgrade', 'Upgrade': 'websocket', 'Sec-WebSocket-Version': '13', 'Sec-WebSocket-Key': 'dGhlIHNhbXBsZSBub25jZQ=='}
    # One request of every kind the guard receives: API, document, public, integration, sign-in, relay, export, image, asset and socket.
    GUARDED = (({}, '/api/v1/me'), ({'Cookie': SESSION_COOKIE}, '/api/v1/me'), ({}, '/'), ({}, '/projects/7?view=board'),
               ({}, '/api/v1/public/quotations/7'), ({}, '/api/v1/integration/crm/leads'), ({}, '/api/auth/channels'),
               ({}, '/api/invitations/check'), ({}, '/api/commercial/payment-callback?attempt=x'), ({}, '/api/commercial/public/contact'),
               ({'Cookie': SESSION_COOKIE}, EXPORT_DOWNLOAD), ({}, '/web/image/res.company/1/logo/32x32'), ({}, '/_nuxt/entry.js'),
               (UPGRADE, '/websocket'))

    def _probe(self, cases: list[tuple[dict[str, str], str]], *, host: str = HOST, site: str | None = None,
               env: dict[str, str] | None = None) -> list[tuple[int, dict[str, str]]]:
        """Send `cases` to `host`; `site` is its address in the Caddyfile when that is a wildcard."""
        adapted = _adapt_shared_caddyfile(SHARED_CADDYFILE.read_text(encoding='utf-8'), env=env)
        config = _echo_upstreams(_probe_config(adapted, site or host))
        return _probe_downloads(config, [(host, headers, path) for headers, path in cases])

    def test_a_forged_routing_header_is_answered_403(self) -> None:
        """Behavioral: with no trusted proxy, every internal routing header a client sends is refused before the hop."""
        paths = ('/', '/api/v1/me', '/api/invitations/check', '/api/commercial/public/human-check', '/websocket')
        cases = [(headers, path) for headers in self.FORGED for path in paths]
        self.assertEqual([status for status, _ in self._probe(cases)], [403] * len(cases))
        self.assertEqual([status for status, _ in self._probe([({}, path) for path in paths])], [200] * len(paths))

    def test_a_client_sent_address_is_refused_before_anything_else(self) -> None:
        """Behavioral: a claimed address is a 403 on every kind of request, and the refusal comes before the zones, so it spends no budget."""
        claimed = {'X-Liwan-Client-Ip': '203.0.113.9'}
        results = self._probe([({**headers, **claimed}, path) for headers, path in self.GUARDED])
        self.assertEqual([status for status, _ in results], [403] * len(self.GUARDED))
        self.assertEqual({headers.get(SEEN_CLIENT_HEADER) for _, headers in results}, {None})
        budget = ZONE_BUDGETS['liwan_auth'][0]
        login = '/api/auth/login'
        cases = [(claimed, login)] * (budget + 1) + [({}, login)] * (budget + 1) + [(claimed, login)]
        self.assertEqual([status for status, _ in self._probe(cases)], [403] * (budget + 1) + [200] * budget + [429, 403])

    def test_a_connection_header_nominating_a_routing_header_is_answered_403(self) -> None:
        """Behavioral: `Connection: X-Liwan-*` would make the proxy drop the address the edge sets, so it is refused; ordinary values are served."""
        paths = ('/', '/api/v1/integration/crm/leads', '/api/invitations/check')
        nominated = ('keep-alive, X-Liwan-Client-Ip', 'x-liwan-client-ip', 'close,  X-LIWAN-Proxy-Token')
        ordinary = ('keep-alive', 'close', 'keep-alive, TE')
        cases = [({'Connection': value}, path) for value in (*nominated, *ordinary) for path in paths]
        statuses = [status for status, _ in self._probe(cases)]
        self.assertEqual(statuses, [403 if value in nominated else 200 for value in (*nominated, *ordinary) for _ in paths])

    def test_a_client_forwarding_header_is_served_and_never_reaches_the_hop(self) -> None:
        """Behavioral (owner decision 2026-12-08): X-Forwarded-* and Forwarded from an untrusted peer are removed, not refused."""
        paths = ('/', '/api/v1/me', '/api/invitations/check', '/api/commercial/public/human-check', '/websocket')
        cases = [(headers, path) for headers in self.FORWARDING for path in paths]
        results = self._probe(cases)
        self.assertEqual([status for status, _ in results], [200] * len(cases))
        # The probe's echo reports the client address alone, so the removal is read from the adapted configuration.
        hops: list[dict] = []

        def walk(obj: object) -> None:
            if isinstance(obj, dict):
                if obj.get('handler') == 'reverse_proxy':
                    hops.append(obj)
                for value in obj.values():
                    walk(value)
            elif isinstance(obj, list):
                for item in obj:
                    walk(item)

        walk(_adapt_shared_caddyfile(SHARED_CADDYFILE.read_text(encoding='utf-8')))
        self.assertTrue(hops)
        for hop in hops:
            deleted = {name.lower() for name in hop.get('headers', {}).get('request', {}).get('delete', [])}
            self.assertGreaterEqual(deleted, {'x-forwarded-for', 'x-forwarded-host', 'x-forwarded-proto', 'forwarded'})
        relay = self._probe([(headers, '/tiktok/webhook') for headers in self.FORWARDING], host='hooks.example.test')
        self.assertEqual([status for status, _ in relay], [200] * len(self.FORWARDING))

    def test_the_relay_site_refuses_forged_routing_headers_too(self) -> None:
        cases = [(headers, '/tiktok/webhook') for headers in ({}, *self.FORGED)]
        statuses = [status for status, _ in self._probe(cases, host='hooks.example.test')]
        self.assertEqual(statuses, [200] + [403] * len(self.FORGED))

    def test_a_trusted_edge_forwards_but_never_names_the_client_address(self) -> None:
        """Behavioral: the outer edge's own `X-Forwarded-*` pass; the headers only this edge writes stay refused."""
        trusted = {'LIWAN_TRUSTED_PROXIES': '127.0.0.1/32'}
        forwarded = {'X-Forwarded-For': '203.0.113.9', 'X-Forwarded-Host': self.HOST, 'X-Forwarded-Proto': 'https'}
        results = self._probe([(forwarded, '/api/invitations/check'), (forwarded, '/'),
                               ({**forwarded, 'X-Liwan-Client-Ip': '198.51.100.7'}, '/api/invitations/check'),
                               ({**forwarded, 'X-Liwan-Proxy-Token': 'forged'}, '/')], env=trusted)
        self.assertEqual([status for status, _ in results], [200, 200, 403, 403])
        # The address the guard receives is the one the trusted edge appended, not a header of the client's.
        self.assertEqual([headers.get(SEEN_CLIENT_HEADER) for _, headers in results[:2]], ['203.0.113.9'] * 2)

    def test_the_client_address_reaches_the_guard_on_every_request(self) -> None:
        """Behavioral: tenant and restore sites hand the guard the connection's address whatever the request is, never a forwarded claim."""
        cases = [(headers, path) for sent, path in self.GUARDED for headers in (sent, {**sent, 'X-Forwarded-For': '203.0.113.9'})]
        restore = {'host': 'rabc.restore.invalid.invalid', 'site': '*.restore.invalid.invalid', 'env': {'LIWAN_RESTORE_ALLOW': '127.0.0.1'}}
        for name, site in (('tenant', {}), ('restore', restore)):
            with self.subTest(site=name):
                results = self._probe(cases, **site)
                self.assertEqual([status for status, _ in results], [200] * len(cases))
                self.assertEqual([headers.get(SEEN_CLIENT_HEADER) for _, headers in results], ['127.0.0.1'] * len(cases))

    def test_the_client_address_is_written_once_per_guarded_site_and_without_a_matcher(self) -> None:
        """Any method, a CORS preflight included, gets it; the TikTok relay, which is not behind the guard, gets none."""
        adapted = _adapt_shared_caddyfile(SHARED_CADDYFILE.read_text(encoding='utf-8'))
        writers: list[dict] = []

        def walk(obj: object) -> None:
            if isinstance(obj, dict):
                writers.extend(obj for handler in obj.get('handle', []) if isinstance(handler, dict) and handler.get('handler') == 'headers'
                               and 'X-Liwan-Client-Ip' in handler.get('request', {}).get('set', {}))
                for value in obj.values():
                    walk(value)
            elif isinstance(obj, list):
                for item in obj:
                    walk(item)

        walk(adapted['apps']['http']['servers'])
        self.assertEqual(len(writers), len(_proxy_handlers(adapted, 'guard:8080')))
        for writer in writers:
            self.assertNotIn('match', writer)
        (status, headers), = self._probe([({}, '/tiktok/webhook')], host='hooks.example.test')
        self.assertEqual((status, headers.get(SEEN_CLIENT_HEADER, '')), (200, ''))

    def test_the_guarded_route_compresses_before_it_proxies(self) -> None:
        """Every route that proxies to the guard (tenant and restore hosts) compresses its responses, zstd first."""
        adapted = _adapt_shared_caddyfile(SHARED_CADDYFILE.read_text(encoding='utf-8'))
        chains: list[list[dict]] = []

        def walk(obj: object) -> None:
            if isinstance(obj, dict):
                routes = obj.get('routes')
                if isinstance(routes, list):
                    chain = [handler for route in routes if isinstance(route, dict)
                             for handler in route.get('handle', []) if isinstance(handler, dict)]
                    if any(handler.get('handler') == 'reverse_proxy' and {'dial': 'guard:8080'} in handler.get('upstreams', [])
                           for handler in chain):
                        chains.append(chain)
                for value in obj.values():
                    walk(value)
            elif isinstance(obj, list):
                for item in obj:
                    walk(item)

        walk(adapted['apps']['http']['servers'])
        self.assertTrue(chains, 'the guarded route must still proxy to the guard')
        for chain in chains:
            names = [handler.get('handler') for handler in chain]
            self.assertIn('encode', names)
            self.assertLess(names.index('encode'), names.index('reverse_proxy'))
            self.assertEqual(['zstd', 'gzip'], list(chain[names.index('encode')]['prefer']))

    def test_the_websocket_upgrade_is_rate_limited_per_client(self) -> None:
        """Behavioral: the bus has its own budget, so a reconnect storm is refused without spending the UI's."""
        adapted = _adapt_shared_caddyfile(SHARED_CADDYFILE.read_text(encoding='utf-8'))
        zone = _tenant_rate_limits(adapted)['liwan_websocket']
        self.assertEqual(zone['match'], [{'path': ['/websocket']}])
        self.assertEqual(zone['key'], '{http.vars.client_ip}')
        self.assertEqual(zone['window'], 60000000000)
        budget = zone['max_events']
        self.assertEqual(budget, 120)
        results = self._probe([({}, '/websocket')] * (budget + 1) + [({}, '/')])
        self.assertEqual([status for status, _ in results], [200] * budget + [429, 200])


class TestAccessLog(unittest.TestCase):
    """The shipped encoders emit only fixed URI labels and keep the other fields A8.6 reads."""

    SECRETS = ('SECRET-QS', 'SECRET-USER', 'SECRET-REF', 'SECRET-HDR', 'SECRET-COOKIE', 'SECRET-AUTH')
    HEADERS = {'Referer': 'https://x/?token=SECRET-REF',
               'X-Liwan-Proxy-Token': 'SECRET-HDR',
               'Cookie': 's=SECRET-COOKIE',
               'Authorization': 'Bearer SECRET-AUTH'}

    def _assert_labels(self, config: dict, host: str, *, status_override: tuple[int, int] | None = None,
                       port: int = PROBE_PORT) -> None:
        statuses, log = _probe_log(config, host, [target.format(host=host) for _, target, _ in ACCESS_LOG_CASES],
                                   self.HEADERS, port=port)
        lines = _access_lines(log, host)
        self.assertEqual(len(lines), len(ACCESS_LOG_CASES))
        for (case, _, uri), status, line in zip(ACCESS_LOG_CASES, statuses, lines):
            with self.subTest(host=host, case=case):
                record = json.loads(line)
                request = record['request']
                self.assertEqual(request['uri'], uri)
                if uri == '/':
                    self.assertIn('"uri":"/"', line)  # A8.6's literal grep.
                self.assertEqual(request['client_ip'], '127.0.0.1')
                self.assertEqual(request['method'], 'GET')
                self.assertIn('ts', record)
                self.assertIn('duration', record)
                self.assertNotIn('headers', request)
                self.assertNotIn('resp_headers', record)
                self.assertNotIn('"Location"', line)
                if status_override is None:
                    self.assertEqual(record['status'], status)
                else:
                    self.assertEqual((status, record['status']), status_override)
        for secret in self.SECRETS:
            self.assertNotIn(secret, log, f'{secret} reached the log')

    def test_the_access_log_keeps_the_a86_fields_and_no_secret(self) -> None:
        adapted = _adapt_shared_caddyfile(SHARED_CADDYFILE.read_text(encoding='utf-8'))
        tenant = _site_probe_config(adapted, 'a.example.test')
        self._assert_labels(tenant, 'a.example.test')
        self._assert_labels(_site_probe_config(adapted, '*.restore.invalid.invalid'),
                            'r0123456789abcdef.restore.invalid.invalid')
        # No handler answers an unmatched Host: Caddy logs status 0 and Go sends an empty 200.
        self._assert_labels(tenant, 'h', status_override=(200, 0))

    def test_the_http_to_https_redirect_log_is_clean_too(self) -> None:
        config = _redirect_probe_config(SHARED_CADDYFILE.read_text(encoding='utf-8'))
        self._assert_labels(config, 'example.test', status_override=(308, 308), port=80)


class TestReleaseProofRoute(unittest.TestCase):
    """Behavioral: the edge serves one signed proof per commit and nothing else under that route.

    The proof is what the next environment's release gate fetches (`deploy/release/proof.py`). The route must be exact:
    one lowercase 40-hex commit and `.json`, served read-only with a short public cache, and every other name answering
    404 at the edge instead of reaching the guard. A readiness probe keeps its way to the application.
    """

    HOST = 'a.example.test'

    def probe(self, paths: tuple[str, ...]) -> list[tuple[int, dict[str, str]]]:
        adapted = _adapt_shared_caddyfile(SHARED_CADDYFILE.read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as work:
            proof_dir = Path(work, 'release-proof')
            proof_dir.mkdir(mode=0o755)
            Path(proof_dir, f'{PROOF_COMMIT}.json').write_bytes(PROOF_BODY)
            Path(proof_dir, f'{PROOF_COMMIT}.json').chmod(0o644)
            # A file in the served directory whose name is not a proof: it must not be reachable either.
            Path(proof_dir, 'notes.json').write_bytes(PROOF_BODY)
            config = _probe_config(adapted, self.HOST)
            return _probe_downloads(config, [(self.HOST, {}, path) for path in paths], ((str(proof_dir), PROOF_ROOT),))

    def test_a_commit_proof_is_served_with_the_declared_cache_and_type(self) -> None:
        (status, headers), = self.probe((f'/_liwan/release-proof/{PROOF_COMMIT}.json',))
        self.assertEqual(200, status)
        self.assertEqual('public, max-age=300', headers.get('cache-control'))
        self.assertEqual('application/json', headers.get('content-type'))

    def test_every_other_name_answers_404_instead_of_reaching_the_guard(self) -> None:
        paths = (f'/_liwan/release-proof/{PROOF_COMMIT.upper()}.json',
                 f'/_liwan/release-proof/{PROOF_COMMIT[:39]}.json',
                 f'/_liwan/release-proof/{PROOF_COMMIT}.json.txt',
                 '/_liwan/release-proof/notes.json',
                 '/_liwan/release-proof/',
                 f'/_liwan/release-proof/sub/{PROOF_COMMIT}.json')
        for path, (status, headers) in zip(paths, self.probe(paths)):
            with self.subTest(path=path):
                self.assertEqual(404, status)
                self.assertNotIn('cache-control', headers)

    def test_a_readiness_probe_still_reaches_the_application(self) -> None:
        # 502 is the guard upstream's answer here: the request reached the proxy handler, not the proof route.
        (status, _), = self.probe(('/_liwan/release-readiness',))
        self.assertEqual(502, status)


if __name__ == '__main__':
    unittest.main()
