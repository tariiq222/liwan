# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Auth-edge acceptance on the guarded shared stack: fresh private Compose stack, real peers and Odoo.

The edge is the product edge, `deploy/stack/Caddyfile`, in front of the guard, the shared web build and Odoo, with one
tenant in the registry. Requires local images: the pinned-module Caddy (`liwan-caddy`), the guard (`liwan-guard`), the
shared web build (`liwan-web`, built with `LIWAN_TENANCY_MODE=shared`), Odoo 19 (`liwan-odoo`) and Node/Postgres.
Publishes no ports. Stops only its own stack; scratch named volumes and evidence are retained. Never targets a live
database.
"""
import argparse
import json
import re
import secrets
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATABASE = 'liwan_auth_edge_scratch'
HOST = 'auth-edge.accept.liwan.localhost'  # a `.localhost` name is never public: Caddy signs it from its internal CA
TENANT_ID = 'auth-edge'
VENDOR_EMAIL = 'vendor@auth-edge.example.test'
SESSION_API_BUDGET = 750  # `liwan_api_session` of deploy/stack/Caddyfile, per 15 seconds
SMTP_SINK = r'''
import email
import email.policy
import http.server
import json
import re
import socketserver
import threading

latest = None

class SMTP(socketserver.StreamRequestHandler):
    def handle(self):
        global latest
        recipient = ''
        self.wfile.write(b'220 scratch SMTP\r\n')
        for line in self.rfile:
            command = line.split(None, 1)[0].upper()
            if command == b'EHLO':
                self.wfile.write(b'250-scratch\r\n250 8BITMIME\r\n')
            elif command == b'RCPT':
                recipient = line.decode().split('<', 1)[1].split('>', 1)[0]
                self.wfile.write(b'250 OK\r\n')
            elif command == b'DATA':
                self.wfile.write(b'354 End data with <CRLF>.<CRLF>\r\n')
                data = bytearray()
                for content in self.rfile:
                    if content == b'.\r\n':
                        break
                    data.extend(content[1:] if content.startswith(b'..') else content)
                message = email.message_from_bytes(bytes(data), policy=email.policy.default)
                match = re.search(r'^([0-9]{6}) · ', message['Subject'] or '')
                if match:
                    latest = {'recipient': recipient, 'code': match.group(1)}
                self.wfile.write(b'250 OK\r\n')
            elif command == b'QUIT':
                self.wfile.write(b'221 Bye\r\n')
                return
            else:
                self.wfile.write(b'250 OK\r\n')

class Mailbox(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if latest else 404)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps(latest).encode())

    def log_message(self, *_args):
        pass

with socketserver.ThreadingTCPServer(('0.0.0.0', 2525), SMTP) as smtp:
    threading.Thread(target=smtp.serve_forever, daemon=True).start()
    http.server.ThreadingHTTPServer(('0.0.0.0', 8025), Mailbox).serve_forever()
'''
NODE_REQUEST = r'''
const https = require('node:https'), fs = require('node:fs');
const HOST = '__HOST__';
let input = ''; process.stdin.on('data', chunk => input += chunk);
process.stdin.on('end', async () => {
  const results = []; const jar = new Map();
  for (const item of JSON.parse(input)) {
    let mailboxVerified = false;
    if (item.mail) {
      for (let attempt = 0; attempt < 50; attempt++) {
        const mailbox = await fetch('http://mail:8025/');
        if (mailbox.ok) {
          const { recipient, code } = await mailbox.json();
          if (recipient !== item.mail || !/^[0-9]{6}$/.test(code)) throw Error('unexpected mailbox delivery');
          item.body.code = item.wrong ? String((Number(code) + 1) % 1000000).padStart(6, '0') : code;
          mailboxVerified = true;
          break;
        }
        await new Promise(resolve => setTimeout(resolve, 100));
      }
      if (!mailboxVerified) throw Error('mail delivery timeout');
    }
    const cookie = [...jar.values()].join('; ');
    const body = item.body === undefined ? undefined : JSON.stringify(item.body);
    const result = await new Promise((resolve, reject) => {
      const req = https.request({hostname:'proxy', port:443, servername:HOST,
        ca:fs.readFileSync('/evidence/root.crt'), path:item.path,
        method:body === undefined ? 'GET':'POST',
        headers:{Host:HOST, ...(body === undefined ? {} : {'Content-Type':'application/json'}),
          ...(item.session && cookie ? {Cookie:item.plant ? cookie + '; ' + item.plant : cookie}:{}), ...item.headers}}, res => {
        let data = ''; res.on('data', chunk => data += chunk);
        res.on('end', () => {
          const cookies = res.headers['set-cookie'] || [];
          for (const cookie of cookies) {
            const first = cookie.split(';')[0], name = first.split('=')[0];
            if (/;\s*max-age=0(?:;|$)/i.test(cookie)) jar.delete(name);
            else if (name === '__Host-session_id' || name === '__Host-liwan_device') jar.set(name, first);
          }
          // Only whether each session cookie of the reply issues or clears one: an envelope stays out of the evidence.
          const sessionCookies = cookies.filter(c => c.startsWith('__Host-session_id='))
            .map(c => c.startsWith('__Host-session_id=;') || /;\s*max-age=0(?:;|$)/i.test(c) ? 'cleared' : 'issued');
          resolve({status:res.statusCode, sessionCookies, secureCookie:cookies.some(c => /;\s*secure\b/i.test(c)),
            secureDevice:cookies.some(c => c.startsWith('__Host-liwan_device=') && /;\s*secure\b/i.test(c) && /;\s*httponly\b/i.test(c)),
            mfa:data.includes('"mfa":"code"'), mailboxVerified});
        });
      });
      req.setTimeout(10000, () => req.destroy(new Error('deadline')));
      req.on('error', reject); req.end(body);
    });
    results.push(result);
  }
  console.log(JSON.stringify(results));
});
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='new private evidence directory')
    parser.add_argument('--caddy-image', default='liwan-caddy:sca')
    parser.add_argument('--odoo-image', default='liwan-odoo:sca')
    parser.add_argument('--guard-image', default='liwan-guard:sca')
    parser.add_argument('--web-image', default='liwan-web:sca', help='the shared web build')
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    project = 'liwan_auth_scratch_' + secrets.token_hex(4)
    password = secrets.token_hex(24)
    owner_password = secrets.token_hex(24)
    proxy_token = secrets.token_hex(32)
    compose_file = output / 'compose.json'
    result = {'passed': False, 'project': project, 'database': DATABASE, 'host': HOST,
              'policy_id': 'sol61-all-v1', 'checks': {}, 'published_ports': [],
              'limits': ['guarded shared edge only', 'no institution/LAN/load acceptance',
                         'Odoo behind the guard sees the guard address (proxy_mode=False): it delays a failed sign-in per '
                         'account and origin (the remembered device, else the X-Liwan-Client-Ip the edge writes and the '
                         'guard relays, else the guard address, shared) and caps failures per account per hour; the '
                         'per-address request budget is only at the edge'],
              'teardown': 'pending'}

    def run(command, *, stdin=None):
        process = subprocess.run(command, input=stdin, text=True, capture_output=True, timeout=180)
        if process.returncode:
            # Arguments never contain passwords; config and seed input stay private.
            raise RuntimeError(f'{command[:4]} exit {process.returncode}: {process.stderr[-2500:]}')
        return process.stdout

    def compose(*arguments, stdin=None):
        return run(['docker', 'compose', '-p', project, '-f', str(compose_file), *arguments], stdin=stdin)

    def check(name, passed, evidence):
        result['checks'][name] = {'passed': bool(passed), 'evidence': evidence}

    def request(peer, cases):
        return json.loads(compose('exec', '-T', peer, 'node', '-e', NODE_REQUEST.replace('__HOST__', HOST), stdin=json.dumps(cases)))

    # The guard rewrites the Host to the tenant's database, so the product config selects it with `^%h$`.
    config = (
        '[options]\ndb_host = db\ndb_user = odoo\ndb_password = ' + password
        + '\nadmin_passwd = ' + secrets.token_hex(24)
        + '\ndbfilter = ^%h$\nlist_db = False\nserver_wide_modules = base,web,liwan_shared_dbselect\nproxy_mode = False\n'
        + 'workers = 2\nmax_cron_threads = 0\nwithout_demo = True\ndata_dir = /var/lib/odoo\n'
    )
    seed_dir = output / 'seed'
    seed_dir.mkdir(mode=0o755)
    (seed_dir / 'branding.json').write_text(json.dumps({'name': 'Scratch auth acceptance'}))
    registry_dir = output / 'registry'
    registry_dir.mkdir(mode=0o755)
    (registry_dir / 'registry.json').write_text(json.dumps({
        'schemaVersion': 1, 'snapshotRevision': 1,
        'targets': [{'host': HOST, 'tenantId': TENANT_ID, 'database': DATABASE, 'filestore': DATABASE,
                     'enabled': True, 'registryRevision': 1}]}))
    (registry_dir / 'registry.json').chmod(0o644)
    (output / 'odoo.conf').write_text(config)
    (output / 'odoo.conf').chmod(0o644)  # Host directory is private; image UID 10001 needs read.
    run(['python3', '-B', str(ROOT / 'deploy/classification.py'), 'fixture', '--database', DATABASE,
         '--mode', 'non_saas', '--output', str(output / 'classification.json')])
    (output / 'classification.json').chmod(0o644)
    odoo_entrypoint = ['/usr/local/bin/liwan-odoo']
    odoo_volumes = [str(output / 'odoo.conf') + ':/etc/odoo/odoo.conf:ro',
                    str(output / 'classification.json') + ':/fixture/classification.json:ro',
                    str(seed_dir) + ':/seed:ro', 'odoo:/var/lib/odoo']
    stack = {'services': {
        'db': {'image': 'postgres:16-alpine', 'environment': {'POSTGRES_USER': 'odoo', 'POSTGRES_PASSWORD': password},
               'volumes': ['db:/var/lib/postgresql/data']},
        'odoo': {'image': args.odoo_image, 'environment': {'LIWAN_TENANCY_MODE': 'shared'},
                 'entrypoint': odoo_entrypoint, 'command': ['server', '-c', '/etc/odoo/odoo.conf'],
                 'volumes': odoo_volumes},
        'mail': {'image': args.odoo_image, 'entrypoint': ['/opt/venv/bin/python', '-u', '-c', SMTP_SINK]},
        'web': {'image': args.web_image,
                'environment': {'LIWAN_TENANCY_MODE': 'shared', 'LIWAN_TENANT_REGISTRY_PATH': '/etc/liwan/registry.json',
                                'LIWAN_SHARED_PROXY_TOKEN': proxy_token,
                                'NUXT_ODOO_URL': 'http://guard:8080', 'NUXT_ODOO_DB': '',
                                'NUXT_AUTH_PROXY_CLIENT_IP_HEADER': 'x-liwan-client-ip', 'NUXT_PUBLIC_WS_URL': ''},
                'volumes': [str(registry_dir) + ':/etc/liwan:ro']},
        'guard': {'image': args.guard_image,
                  'environment': {'LIWAN_TENANCY_MODE': 'shared', 'LIWAN_TENANT_REGISTRY_PATH': '/etc/liwan/registry.json',
                                  'LIWAN_SHARED_PROXY_TOKEN': proxy_token,
                                  'LIWAN_SESSION_KEYS': json.dumps({'k1': secrets.token_hex(32)}),
                                  'LIWAN_SESSION_ACTIVE_KID': 'k1', 'LIWAN_GUARD_PORT': '8080',
                                  'LIWAN_GUARD_ODOO_URL': 'http://odoo:8069', 'LIWAN_GUARD_WEB_URL': 'http://web:3000',
                                  'LIWAN_GUARD_WS_URL': 'http://odoo:8072'},
                  'volumes': [str(registry_dir) + ':/etc/liwan:ro']},
        # The product edge as it is: the stack Caddyfile, with the harness's own domain and no outer edge in front.
        'proxy': {'image': args.caddy_image,
                  'environment': {'DOMAIN': HOST, 'LIWAN_RESTORE_DOMAIN': 'restore.' + HOST,
                                  'LIWAN_TIKTOK_RELAY_HOST': 'tiktok.' + HOST},
                  'volumes': [str(ROOT / 'deploy/stack/Caddyfile') + ':/etc/caddy/Caddyfile:ro', 'caddy:/data']},
    }, 'volumes': {'db': {}, 'odoo': {}, 'caddy': {}}}
    for peer in ('a', 'b', 'budget', 'forged', 'mfa'):
        stack['services'][peer] = {'image': 'node:22-alpine', 'command': ['node', '-e', 'setInterval(()=>{},1000)'],
                                   'volumes': [str(output) + ':/evidence:ro']}
    compose_file.write_text(json.dumps(stack))
    compose_file.chmod(0o600)

    def wait_for(command, attempts=60):
        for attempt in range(1, attempts + 1):
            try:
                compose(*command)
                return attempt
            except RuntimeError:
                time.sleep(1)
        raise RuntimeError('readiness deadline exceeded')

    def odoo_oneoff(*arguments, stdin=None):
        return compose('run', '--rm', '-T', '--no-deps', '-e', 'LIWAN_COMMERCIAL_CONFIG=/fixture/classification.json',
                       '--entrypoint', odoo_entrypoint[0], 'odoo', *arguments, stdin=stdin)

    try:
        compose('up', '-d', '--pull', 'never', 'db')
        result['db_ready_attempts'] = wait_for(('exec', '-T', 'db', 'pg_isready', '-U', 'odoo'))
        odoo_oneoff('server', '-c', '/etc/odoo/odoo.conf', '-d', DATABASE, '--db-filter=^' + DATABASE + '$', '-i', 'liwan_api',
                    '--without-demo=all', '--workers', '0', '--max-cron-threads', '0', '--stop-after-init', '--no-http')
        seed = (
            "import os\n"
            f"os.environ['VENDOR_PASSWORD'] = {owner_password!r}\n"
            f"os.environ['VENDOR_EMAIL'] = {VENDOR_EMAIL!r}\n"
            + (ROOT / 'deploy/seed_branding.py').read_text()
            + "\nassert env.ref('base.user_admin').email == os.environ['VENDOR_EMAIL']\n"
            "env['ir.config_parameter'].set_param('mail.default.from', 'no-reply@auth-edge.example.test')\n"
            "env['ir.mail_server'].create({'name':'Scratch SMTP','smtp_host':'mail','smtp_port':2525})\n"
            "env.cr.commit()\n"
        )
        odoo_oneoff('shell', '-c', '/etc/odoo/odoo.conf', '-d', DATABASE, '--db-filter=^' + DATABASE + '$',
                    '--no-http', '--workers', '0', '--max-cron-threads', '0', stdin=seed)
        compose('up', '-d', '--pull', 'never')
        result['web_ready_attempts'] = wait_for(('exec', '-T', 'web', 'node', '-e',
            "fetch('http://localhost:3000/favicon.ico').then(r=>process.exit(r.ok?0:1),()=>process.exit(1))"))
        result['odoo_ready_attempts'] = wait_for(('exec', '-T', 'odoo', '/opt/venv/bin/python', '-c',
            "import urllib.request; urllib.request.urlopen('http://localhost:8069/web/health', timeout=2)"))
        result['guard_ready_attempts'] = wait_for(('exec', '-T', 'guard', 'node', 'deploy/shared/healthcheck.mjs'))
        result['tls_ready_attempts'] = wait_for(('exec', '-T', 'proxy', 'test', '-f', '/data/caddy/pki/authorities/local/root.crt'))
        compose('cp', 'proxy:/data/caddy/pki/authorities/local/root.crt', str(output / 'root.crt'))
        peers = {}
        for peer in ('a', 'b', 'budget', 'forged', 'mfa', 'guard'):
            info = json.loads(run(['docker', 'inspect', compose('ps', '-q', peer).strip()]))[0]
            peers[peer] = next(iter(info['NetworkSettings']['Networks'].values()))['IPAddress']
        if len({peers[peer] for peer in ('a', 'b', 'budget', 'forged', 'mfa')}) != 5:
            raise RuntimeError('independent peers were not allocated')

        # Forwarding headers a client sends never reach the guard, web or Odoo: Odoo logs the guard's address, never a claimed one.
        spoofed = {'X-Forwarded-For': '198.51.100.99', 'X-Liwan-Client-IP': '192.0.2.99',
                   'X-Liwan-Client-Host': 'evil.example.test', 'X-Liwan-Client-Proto': 'ftp',
                   'Connection': 'X-Liwan-Client-IP, X-Liwan-Client-Host, X-Liwan-Client-Proto'}
        for peer in ('a', 'b'):
            rows = request(peer, [{'path': '/api/auth/login', 'headers': spoofed,
                                   'body': {'login': 'admin', 'password': owner_password}}])
            logs = compose('logs', '--no-color', 'odoo')
            identities = re.findall(r'Login successful for login:admin from ([^\s]+)', logs)
            actual = identities[-1] if identities else None
            check('spoofed_forwarding_headers_ignored_' + peer,
                  rows[0]['status'] == 200 and rows[0]['secureCookie'] and actual == peers['guard']
                  and actual not in ('198.51.100.99', '192.0.2.99'),
                  {'response': rows[0], 'guard_ip': peers['guard'], 'odoo_ip': actual})

        mixed = [{'path': '/api/auth/login', 'body': {}, 'headers': {'X-Forwarded-For': f'198.51.100.{i + 1}'}} for i in range(10)]
        mixed += [{'path': '/web/login', 'headers': {'X-Forwarded-For': f'198.51.100.{i + 40}'}} for i in range(10)]
        # `/web/login/*` is not a counted path on the product edge: the guard closes it before Odoo, so it is not an alias here.
        aliases = ['/api/auth/code', '/api/auth/verify', '/api/auth/device', '/api/auth/login/',
                   '/api/auth/%6cogin', '/API/AUTH/LOGIN', '/api/v1/auth/verify',
                   '/web/session/authenticate']
        mixed += [{'path': path, 'body': {}} for path in aliases]
        codes = [r['status'] for r in request('budget', mixed)]
        check('aggregate_twenty_and_spoofed_aliases', 429 not in codes[:20] and codes[20:] == [429] * len(aliases), codes)
        codes = [r['status'] for r in request('budget', [{'path': path} for path in ['/login', '/web/health', '/web/session/get_session_info']])]
        check('noncredential_probes_not_auth_limited', 429 not in codes[:2], codes)

        # Odoo opens a session for anonymous callers too; none of it reaches them.
        logo, channels = request('a', [
            {'path': '/web/binary/company_logo?company=1&v=000000000000'},
            {'path': '/api/auth/channels'},
        ])
        check('anonymous_logo_issues_no_session', logo['status'] == 200 and not logo['sessionCookies'], logo)
        check('anonymous_auth_call_issues_no_session',
              channels['status'] == 401 and not channels['sessionCookies'], channels)

        # The edge routes a forged session cookie to the signed-in budget, and that is all it wins: the guard refuses every
        # admitted request (one audit line each, written instead of forwarding it) and the edge refuses the rest.
        def refused_by_guard():
            return len(re.findall(r'"event":"tenant_boundary_rejected".*"path":"/api/v1/me"', compose('logs', '--no-color', 'guard')))

        def odoo_api_calls():
            return len(re.findall(r'"[A-Z]+ /api/v1/', compose('logs', '--no-color', 'odoo')))

        audited, served = refused_by_guard(), odoo_api_calls()
        flood = [{'path': '/api/v1/me', 'headers': {'Cookie': '__Host-session_id=forged.forged'}}] * (SESSION_API_BUDGET + 1)
        codes = [r['status'] for r in request('forged', [*flood, {'path': '/api/v1/me'}])]
        evidence = {'first': codes[0], 'over_budget': codes[-2], 'without_cookie': codes[-1],
                    'guard_refusals': refused_by_guard() - audited, 'odoo_api_calls': odoo_api_calls() - served}
        check('forged_session_cookie_dies_at_the_guard',
              codes == [403] * SESSION_API_BUDGET + [429, 401]
              and evidence['guard_refusals'] == SESSION_API_BUDGET and evidence['odoo_api_calls'] == 0, evidence)

        result['mail_ready_attempts'] = wait_for(('exec', '-T', 'mfa', 'node', '-e',
            "fetch('http://mail:8025/').then(()=>process.exit(0),()=>process.exit(1))"))
        login = {'path': '/api/auth/login', 'body': {'login': 'admin', 'password': owner_password}}
        rows = request('mfa', [
            login,
            {'path': '/api/v1/me', 'session': True},
            {'path': '/api/auth/code', 'session': True, 'body': {'channel': 'email'}},
            {'path': '/api/auth/verify', 'session': True, 'mail': VENDOR_EMAIL, 'wrong': True, 'body': {}},
            {'path': '/api/auth/verify', 'session': True, 'mail': VENDOR_EMAIL, 'body': {'remember': True}},
            {'path': '/api/v1/me', 'session': True},
            {**login, 'session': True},
            {'path': '/api/auth/device', 'session': True, 'body': {}},
            {'path': '/api/v1/me', 'session': True},
            {'path': '/api/v1/me', 'session': True, 'plant': 'session_id =x'},
            {'path': '/api/v1/me', 'session': True, 'plant': 'session_id\u00a0=x'},
            {'path': '/api/auth/logout', 'session': True, 'body': {}},
        ])
        *rows, spaced, no_break, sign_out = rows
        check('provisioned_admin_email_code_and_remembered_device',
              [row['status'] for row in rows] == [200, 401, 200, 401, 200, 200, 200, 200, 200]
              and rows[0]['mfa'] and rows[3]['mailboxVerified'] and rows[4]['mailboxVerified']
              and rows[4]['secureDevice'] and rows[6]['mfa'], rows)
        check('look_alike_pair_leaves_the_signed_in_session_working',
              spaced['status'] == 200 and no_break['status'] == 200, [spaced, no_break])
        check('sign_out_answers_only_a_cleared_session',
              sign_out['status'] == 204 and set(sign_out['sessionCookies']) == {'cleared'}, sign_out)
        logs = compose('logs', '--no-color', 'odoo')
        result['odoo_worker_start_count'] = len(re.findall(r'Worker WorkerHTTP .* alive', logs))
        check('two_http_workers_started', result['odoo_worker_start_count'] >= 2, result['odoo_worker_start_count'])
        result['passed'] = all(item['passed'] for item in result['checks'].values())
    finally:
        for service in ('odoo', 'web', 'guard', 'proxy'):
            (output / (service + '.log')).write_text(compose('logs', '--no-color', service))
        compose('down', '--timeout', '10')
        result['teardown'] = 'owned stack stopped; named scratch volumes retained'
        (output / 'acceptance.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
    if not result['passed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
