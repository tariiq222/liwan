# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The production definition of the control plane and the vendor console (compose.production.yml and its env templates).

These tests read the files; no service is started. They pin the hardening properties, the single scheduler, the unpublished
database, the documentation of every environment variable the code reads, and the absence of secret defaults.
"""
from __future__ import annotations

import ipaddress
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONTROL = ROOT / 'deploy' / 'control-plane'
COMPOSE = CONTROL / 'compose.production.yml'
HOST_LINK = CONTROL / 'compose.host-link.yml'
UNIT = CONTROL / 'liwan-shared-worker.service'
SOURCE = ROOT / 'apps' / 'control-plane' / 'src'
ENV_TEMPLATES = (CONTROL / 'env.production.example', CONTROL / 'env.migrate.example', CONTROL / 'shared-worker.env.example', CONTROL / 'env.example',
                 ROOT / 'deploy' / 'vendor-admin' / 'env.example')
SECRET_NAME = re.compile(r'(?:KEY|PAYMENT_TOKEN_KEYS|SECRET|PASSWORD|TOKEN|DATABASE_URL)$')
# Names that look like secrets but are not: identifiers and public keys.
NOT_SECRET = {'LIWAN_SIGNUP_TURNSTILE_SITE_KEY', 'MOYASAR_ACCOUNT_NAME',
              'MOYASAR_PUBLISHABLE_KEY',
              # Paths of key files, not key material.
              'CONTROL_TLS_KEY', 'INTERNAL_EFFECT_TLS_KEY'}
LONG_RUNNING = ('control-db', 'control-api', 'vendor-console')

ENV_READS = (
    re.compile(r'(?:process\.env|\benv)\.([A-Z][A-Z0-9_]+)'),
    re.compile(r"\benv\[\s*['\"]([A-Z][A-Z0-9_]+)['\"]\s*\]"),
    re.compile(r"\b(?:required|need)\(\s*['\"]([A-Z][A-Z0-9_]+)['\"]"),
    re.compile(r"['\"]((?:LIWAN|CONTROL|MOYASAR|ADMIN|INTERNAL_EFFECT|CUSTOMER_COMMERCIAL|PAYMENT_TOKEN|PLATFORM)_[A-Z0-9_]*[A-Z0-9])['\"]"),
)
NOT_ENVIRONMENT = {'CONTROL_TEST_DATABASE_URL'}


def _source_files():
    for path in sorted(SOURCE.rglob('*.ts')):
        if '__tests__' in path.parts or path.name.endswith('.test.ts'):
            continue
        yield path


def variables_read_by_the_code() -> set[str]:
    found: set[str] = set()
    for path in _source_files():
        text = path.read_text(encoding='utf-8')
        for pattern in ENV_READS:
            found.update(pattern.findall(text))
    found = {name for name in found if '_' in name or name == 'NODE_ENV'} - NOT_ENVIRONMENT
    return {name for name in found if re.match(r'^(?:LIWAN|CONTROL|MOYASAR|ADMIN|INTERNAL_EFFECT|CUSTOMER_COMMERCIAL|PAYMENT_TOKEN|PLATFORM|NODE_ENV)', name)}


def assigned_names(path: Path) -> dict[str, str]:
    """Every `NAME=value` line, commented or not, with its value."""
    result: dict[str, str] = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        match = re.match(r'^#?\s*([A-Z][A-Z0-9_]+)=(.*)$', line)
        if match:
            result[match.group(1)] = match.group(2).strip()
    return result


class ProductionCompose(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.document = yaml.safe_load(COMPOSE.read_text(encoding='utf-8'))
        cls.services = cls.document['services']

    def test_expected_services_exist(self):
        self.assertEqual(set(self.services), {'control-db', 'control-migrate', 'control-api', 'control-worker', 'control-admin', 'vendor-console'})

    def test_every_service_is_hardened(self):
        for name, service in self.services.items():
            with self.subTest(service=name):
                self.assertEqual(service['cap_drop'], ['ALL'])
                self.assertNotIn('cap_add', service)
                self.assertIn('no-new-privileges:true', service['security_opt'])
                self.assertIs(service['read_only'], True)
                self.assertIn('/tmp', ' '.join(service['tmpfs']))
                self.assertIn('mem_limit', service)
                self.assertIn('pids_limit', service)
                self.assertEqual(service['logging']['options']['max-size'], '10m')
                self.assertIn('max-file', service['logging']['options'])
                self.assertNotIn('privileged', service)
                self.assertNotIn('network_mode', service)

    def test_the_control_database_is_reserved_whole_and_protected_from_the_oom_killer(self):
        # The same kill order as the tenant database (deploy/odoo_sizing.py): the kernel takes an Odoo worker, never PostgreSQL.
        database = self.services['control-db']
        self.assertEqual(database['mem_reservation'], database['mem_limit'])
        self.assertEqual(database['oom_score_adj'], -900)
        for name, service in self.services.items():
            if name != 'control-db':
                with self.subTest(service=name):
                    self.assertNotIn('oom_score_adj', service)

    def test_no_service_runs_as_root(self):
        for name, service in self.services.items():
            with self.subTest(service=name):
                user = str(service['user'])
                self.assertFalse(user.startswith(('root', '0:', '0')), user)

    def test_long_running_services_restart_and_have_health_checks(self):
        for name in LONG_RUNNING:
            with self.subTest(service=name):
                self.assertEqual(self.services[name]['restart'], 'unless-stopped')
                self.assertIn('test', self.services[name]['healthcheck'])
        for name in ('control-migrate', 'control-admin'):
            self.assertEqual(self.services[name]['restart'], 'no')

    def test_images_are_pinned_or_built_here(self):
        self.assertRegex(self.services['control-db']['image'], r'@sha256:[0-9a-f]{64}$')
        for name in ('control-api', 'control-migrate', 'control-worker', 'control-admin'):
            self.assertRegex(self.services[name]['image'], r'^liwan-control-plane:\$\{LIWAN_IMAGE_TAG:\?')
        self.assertRegex(self.services['vendor-console']['image'], r'^liwan-vendor-admin:\$\{LIWAN_IMAGE_TAG:\?')

    def test_exactly_one_scheduler_runs_and_it_is_the_systemd_unit(self):
        text = COMPOSE.read_text(encoding='utf-8')
        self.assertNotIn('shared-worker-main', text)
        self.assertNotIn('worker:shared', text)
        self.assertNotIn('run-shared-worker', text)
        commands = {name: ' '.join(service.get('command') or service.get('entrypoint') or []) for name, service in self.services.items()}
        self.assertEqual({n for n, c in commands.items() if 'src/main.ts' in c}, {'control-api'})
        self.assertEqual({n for n, c in commands.items() if 'worker-main' in c}, {'control-worker'})
        unit = UNIT.read_text(encoding='utf-8')
        self.assertEqual(len(re.findall(r'(?m)^ExecStart=.*run-shared-worker\.sh$', unit)), 1)
        # That unit file is the only one that defines the scheduler's process; the health alert unit starts a script of its own.
        starters = sorted(p.name for p in CONTROL.glob('*.service') if 'shared-worker' in p.read_text(encoding='utf-8').split('[Service]')[1])
        self.assertEqual(starters, ['liwan-shared-worker.service'])
        # The effect gate is a separate account and unit: only it may join the docker group, and the worker unit never names it.
        effect = (CONTROL / 'liwan-effect@.service').read_text(encoding='utf-8')
        self.assertIn('SupplementaryGroups=docker', effect)
        self.assertNotIn('SupplementaryGroups', unit)
        self.assertNotIn('Requires=docker.service', unit)
        # The network instance of the gate runs the same account without the docker group, and no unit besides the docker instance has it.
        self.assertEqual(['liwan-effect@.service'], sorted(p.name for p in CONTROL.glob('*.service') if 'SupplementaryGroups=docker' in p.read_text(encoding='utf-8').split('[Service]')[1]))

    def test_the_ordinary_worker_is_off_unless_asked_for(self):
        self.assertEqual(self.services['control-worker']['profiles'], ['operator-jobs'])
        self.assertEqual(self.services['control-migrate']['profiles'], ['migrate'])
        self.assertEqual(self.services['control-admin']['profiles'], ['admin'])
        for name in ('control-db', 'control-api', 'vendor-console'):
            self.assertNotIn('profiles', self.services[name])

    def test_no_container_gets_the_docker_socket(self):
        self.assertNotIn('docker.sock', COMPOSE.read_text(encoding='utf-8'))
        self.assertNotIn('docker.sock', HOST_LINK.read_text(encoding='utf-8'))

    def test_the_database_is_not_published_and_sits_on_internal_networks(self):
        for name, service in self.services.items():
            with self.subTest(service=name):
                self.assertNotIn('ports', service)
        networks = self.document['networks']
        self.assertEqual(self.services['control-db']['networks'], ['control_data'])
        self.assertIs(networks['control_data']['internal'], True)
        for name, service in self.services.items():
            for network in service['networks']:
                if network != 'control_egress':
                    self.assertIs(networks[network].get('internal'), True, f'{name}: {network}')

    def test_only_the_api_has_an_outbound_route(self):
        users = [n for n, s in self.services.items() if 'control_egress' in s['networks']]
        self.assertEqual(users, ['control-api'])

    def test_the_host_link_overlay_publishes_the_database_on_loopback_only(self):
        overlay = yaml.safe_load(HOST_LINK.read_text(encoding='utf-8'))
        self.assertEqual(list(overlay['services']), ['control-db'])
        ports = overlay['services']['control-db']['ports']
        self.assertEqual(len(ports), 1)
        self.assertTrue(ports[0].startswith('127.0.0.1:'), ports[0])
        net = overlay['networks']['control_db_host'] or {}
        self.assertNotIn('internal', net)
        opts = net.get('driver_opts') or {}
        self.assertEqual(opts.get('com.docker.network.bridge.name'), 'liwan-cpdbhost')
        self.assertEqual(opts.get('com.docker.network.bridge.enable_ip_masquerade'), 'false')

    def test_the_console_cannot_reach_the_database_or_the_web_tier_network(self):
        self.assertEqual(set(self.services['vendor-console']['networks']), {'control_api_admin', 'admin_edge'})
        self.assertNotIn('control_api_web', self.services['vendor-console']['networks'])
        self.assertIn('control_api_web', self.services['control-api']['networks'])

    def test_the_edge_network_to_the_api_is_its_own_and_only_the_api_joins_it(self):
        users = [n for n, s in self.services.items() if 'control_api_edge_pinned' in s['networks']]
        self.assertEqual(users, ['control-api'])
        networks = self.document['networks']
        self.assertIs(networks['control_api_edge_pinned']['internal'], True)
        self.assertNotEqual(networks['control_api_edge_pinned']['name'], networks['control_api_web']['name'])
        # A key and a name the releases before the fixed subnet never used, so a rollback finds its own network untouched.
        self.assertNotIn('control_api_edge', networks)
        self.assertRegex(networks['control_api_edge_pinned']['name'], r'^\$\{LIWAN_CONTROL_EDGE_NETWORK:\?[^}]*\}-pinned$')
        stack = (ROOT / 'deploy' / 'stack' / 'compose.yml').read_text(encoding='utf-8')
        self.assertIn(f"  control_edge:\n    external: true\n    name: {networks['control_api_edge_pinned']['name']}\n", stack)

    def test_the_example_platform_allowlist_is_the_container_range_of_the_edge_network(self):
        """The control API sees the edge's address, never the Liwan host's: the list names the range the edge's container gets, and
        neither the gateway (a process on the host) nor any other pinned network of the two stacks."""
        networks = self.document['networks']
        (pool,) = networks['control_api_edge_pinned']['ipam']['config']
        subnet, containers = ipaddress.ip_network(pool['subnet']), ipaddress.ip_network(pool['ip_range'])
        self.assertTrue(containers.subnet_of(subnet))
        self.assertIn(ipaddress.ip_address(pool['gateway']), subnet)
        self.assertNotIn(ipaddress.ip_address(pool['gateway']), containers)
        self.assertFalse(subnet.overlaps(ipaddress.ip_network(networks['control_egress']['ipam']['config'][0]['subnet'])))
        stack = (ROOT / 'deploy' / 'stack' / 'compose.yml').read_text(encoding='utf-8')
        self.assertFalse(subnet.overlaps(ipaddress.ip_network(re.search(r'LIWAN_EDGE_SUBNET:-([0-9./]+)', stack).group(1))))
        for template in (CONTROL / 'env.production.example', CONTROL / 'env.example'):
            with self.subTest(template=template.name):
                self.assertEqual(assigned_names(template)['PLATFORM_API_ALLOWED_ADDRESSES'], pool['ip_range'])

    def test_the_api_serves_https_only(self):
        environment = self.services['control-api']['environment']
        self.assertEqual(environment['CONTROL_HOST'], '0.0.0.0')
        self.assertIn('CONTROL_TLS_KEY', environment)
        self.assertIn('CONTROL_TLS_CERT', environment)
        self.assertEqual(environment['LIWAN_TENANCY_MODE'], 'shared')

    def test_every_secret_file_the_control_env_points_at_is_mounted(self):
        template = assigned_names(CONTROL / 'env.production.example')
        mounted_files = {name: spec['file'] for name, spec in self.document['secrets'].items()}
        checked = 0
        for name, service in self.services.items():
            if 'LIWAN_CONTROL_ENV_FILE' not in str(service.get('env_file')):
                continue
            wanted = {value for value in template.values() if value.startswith('/run/secrets/')}
            wanted.update(str(value) for value in (service.get('environment') or {}).values()
                          if str(value).startswith('/run/secrets/'))
            mounted = {f'/run/secrets/{secret}' for secret in service.get('secrets', [])}
            with self.subTest(service=name):
                self.assertEqual(sorted(wanted - mounted), [], 'mount these secrets in the service')
            self.assertLessEqual({path.rsplit('/', 1)[1] for path in wanted}, set(mounted_files))
            checked += 1
        self.assertGreaterEqual(checked, 3, 'the control env file services were not found')

    def test_only_control_migrate_holds_the_owners_database_url(self):
        migrate = self.services['control-migrate']
        self.assertIn('LIWAN_CONTROL_MIGRATE_ENV_FILE', str(migrate['env_file']))
        self.assertNotIn('LIWAN_CONTROL_ENV_FILE', str(migrate['env_file']))
        # It mounts no TLS key, service key, state directory or secret, and reaches only the control database.
        for key in ('secrets', 'volumes', 'environment', 'ports'):
            self.assertNotIn(key, migrate)
        self.assertEqual(migrate['networks'], ['control_data'])
        self.assertEqual(migrate['command'], ['node', '--import', 'tsx', 'src/migrate.ts'])
        for name, service in self.services.items():
            if name != 'control-migrate':
                self.assertNotIn('LIWAN_CONTROL_MIGRATE_ENV_FILE', str(service.get('env_file')), name)
                self.assertNotIn('CONTROL_MIGRATION_DATABASE_URL', str(service.get('environment')), name)
        for template in (CONTROL / 'env.production.example', CONTROL / 'shared-worker.env.example'):
            self.assertNotIn('CONTROL_MIGRATION_DATABASE_URL', assigned_names(template), template.name)
            self.assertNotIn('CONTROL_ALLOW_EMPTY_DATABASE', assigned_names(template), template.name)
        self.assertEqual(set(assigned_names(CONTROL / 'env.migrate.example')), {'CONTROL_MIGRATION_DATABASE_URL', 'CONTROL_ALLOW_EMPTY_DATABASE'})

    def test_the_control_database_service_is_unchanged_by_the_roles(self):
        # The roles reach it through psql on standard input (ensure-roles.sh): no password file is mounted for them, so a release that
        # only converges the roles never recreates the container that still serves.
        self.assertEqual(self.services['control-db']['secrets'], ['control_db_password'])
        self.assertEqual(set(self.document['secrets']), {'control_db_password', 'control_tls_key', 'control_tls_cert', 'control_ca'})

    def test_no_secret_has_a_default_in_the_compose_files(self):
        for path in (COMPOSE, HOST_LINK):
            for name, default in re.findall(r'\$\{([A-Z0-9_]+):-([^}]*)\}', path.read_text(encoding='utf-8')):
                with self.subTest(file=path.name, name=name):
                    self.assertFalse(SECRET_NAME.search(name), f'{name} has default {default!r}')
        environment = {}
        for service in self.services.values():
            environment.update(service.get('environment') or {})
        for name, value in environment.items():
            if SECRET_NAME.search(name):
                self.assertTrue(str(value).startswith('/run/secrets/'), f'{name} must be a secret file path')


class Dockerfile(unittest.TestCase):
    def test_pinned_base_and_unprivileged_user(self):
        text = (CONTROL / 'Dockerfile').read_text(encoding='utf-8')
        for image in re.findall(r'(?m)^FROM\s+(\S+)', text):
            self.assertRegex(image, r'@sha256:[0-9a-f]{64}$')
        users = re.findall(r'(?m)^USER\s+(\S+)', text)
        self.assertEqual(users[-1], 'node')
        self.assertNotIn('shared-worker-main', text)


class EnvTemplates(unittest.TestCase):
    def test_every_variable_the_code_reads_is_documented(self):
        documented: set[str] = set()
        for template in ENV_TEMPLATES:
            documented.update(assigned_names(template))
        read = variables_read_by_the_code()
        self.assertIn('MOYASAR_WEBHOOK_SECRET', read, 'the scan lost its grip on the source')
        self.assertIn('CONTROL_DATABASE_URL', read)
        self.assertLessEqual({'PAYMENT_TOKEN_KEYS', 'PAYMENT_TOKEN_KEY_ID'}, read)
        self.assertIn('LIWAN_ALERT_TELEGRAM_BOT_TOKEN', read)
        self.assertLessEqual({'PLATFORM_SERVICE_ISSUER', 'PLATFORM_SERVICE_KEY', 'PLATFORM_API_ALLOWED_ADDRESSES'}, read)
        self.assertEqual(sorted(read - documented), [], 'document these variables in an env template')

    def test_payment_token_ring_is_declared_for_every_control_plane_process(self):
        # Not control-migrate: it reads the ring only while it seals text tokens, and its own env file is pinned to the owner's URL.
        for template in (CONTROL / 'env.production.example', CONTROL / 'shared-worker.env.example', CONTROL / 'env.example'):
            self.assertLessEqual({'PAYMENT_TOKEN_KEYS', 'PAYMENT_TOKEN_KEY_ID'}, assigned_names(template).keys())

    def test_the_platform_allowlist_rule_is_stated(self):
        for template in (CONTROL / 'env.production.example', CONTROL / 'env.example'):
            text = template.read_text(encoding='utf-8')
            with self.subTest(template=template.name):
                self.assertIn('Required for the control API when NODE_ENV=production and the issuer and key are set: '
                              'it refuses to start without it, and refuses a /0 range or an IPv6 range that holds all of ::ffff:0:0/96 (every IPv4 address).', text)
                self.assertIn('The CLI and the workers are not refused. Optional outside production.', text)

    def test_no_secret_has_a_value(self):
        for template in ENV_TEMPLATES:
            if template.name == 'env.example' and template.parent == CONTROL:
                continue  # the local harness template carries only file paths and example hosts
            for name, value in assigned_names(template).items():
                if SECRET_NAME.search(name) and name not in NOT_SECRET:
                    with self.subTest(template=template.name, name=name):
                        self.assertEqual(value, '')

    def test_secrets_are_marked(self):
        for template in (CONTROL / 'env.production.example', CONTROL / 'env.migrate.example', CONTROL / 'shared-worker.env.example', ROOT / 'deploy' / 'vendor-admin' / 'env.example'):
            lines = template.read_text(encoding='utf-8').splitlines()
            for index, line in enumerate(lines):
                match = re.match(r'^#?\s*([A-Z][A-Z0-9_]+)=$', line)
                if match and SECRET_NAME.search(match.group(1)) and match.group(1) not in NOT_SECRET:
                    with self.subTest(template=template.name, name=match.group(1)):
                        self.assertIn('[SECRET]', lines[index - 1])

    def test_development_login_is_never_enabled(self):
        for template in ENV_TEMPLATES:
            for name, value in assigned_names(template).items():
                if name in ('ADMIN_DEV_LOGIN_EMAIL', 'NUXT_PUBLIC_DEV_LOGIN'):
                    self.assertTrue(template.read_text(encoding='utf-8').count(f'# {name}=') >= 1 or value in ('', 'false'))


def _block_body(text: str, start: int) -> str:
    """The text from `start` (the opening brace of a block) to the brace that closes it, counting nesting."""
    depth = 0
    for index in range(start, len(text)):
        if text[index] == '{':
            depth += 1
        elif text[index] == '}':
            depth -= 1
            if depth == 0:
                return text[start:index]
    message = 'block is not closed'
    raise AssertionError(message)


def _zone_body(text: str, name: str) -> str:
    """The body of one `zone <name> { ... }` block, braces counted so a nested `match` block does not end it."""
    return _block_body(text, text.index(f'zone {name} {{'))


def _header_block(text: str) -> str:
    """The body of the site's blanket `header { ... }` block (the one with no matcher)."""
    return _block_body(text, text.index('\n\theader {') + len('\n\theader '))


class EdgeSnippets(unittest.TestCase):
    def test_the_control_api_exposes_only_the_payment_event_route(self):
        text = (CONTROL / 'Caddyfile.snippet').read_text(encoding='utf-8')
        self.assertEqual(re.findall(r'(?m)^\s*path\s+(\S+)', text), ['/v1/commercial/payment-events/moyasar'])
        self.assertIn('method POST', text)
        self.assertIn('reverse_proxy @moyasar control-api:4187', text)
        self.assertRegex(text, r'(?m)^\s*respond 404$')
        self.assertNotIn('tls_insecure_skip_verify', text)
        self.assertNotRegex(text, r'(?m)^\s*log\b')

    def test_the_payment_route_matches_the_code(self):
        routes = (SOURCE / 'commercial' / 'routes-b.ts').read_text(encoding='utf-8')
        self.assertIn(r'/^\/v1\/commercial\/payment-events\/([^/]+)$/', routes)

    def test_the_platform_site_exposes_only_the_two_families_to_the_listed_address(self):
        text = (CONTROL / 'Caddyfile.platform.snippet').read_text(encoding='utf-8')
        self.assertEqual(re.findall(r'(?m)^\s*path\s+(.+)$', text), ['/v1/liwan/events /v1/platform/*'])
        self.assertEqual(re.findall(r'(?m)^\s*method\s+(.+)$', text), ['POST'])
        self.assertEqual(re.findall(r'(?m)^\s*reverse_proxy\s+(.+)$', text), ['@platform control-api:4187 {'])
        self.assertIn('@notLiwan not client_ip {$LIWAN_PLATFORM_ALLOW}\n', text)
        self.assertNotIn('tls_insecure_skip_verify', text)
        # Refused addresses are logged through the shared filter alone.
        self.assertRegex(text, r'(?m)^\timport access_log$')
        self.assertNotRegex(text, r'(?m)^\s*log\b')
        zone = _zone_body(text, 'liwan_platform')
        self.assertEqual(re.search(r'events (\d+)', zone).group(1), '1200')
        self.assertIn('key {client_ip}', zone)
        self.assertIn('window 1m', zone)

    def test_the_console_block_points_at_the_compose_service(self):
        text = (ROOT / 'deploy' / 'vendor-admin' / 'Caddyfile.snippet').read_text(encoding='utf-8')
        self.assertIn('reverse_proxy vendor-console:3100', text)
        self.assertIn('Cache-Control "no-store"', text)
        self.assertIn('not client_ip {$LIWAN_ADMIN_ALLOW}', text)
        self.assertNotIn('{remote_host}', text)
        self.assertNotRegex(text, r'(?m)^\s*log\b')

    def test_the_console_caches_only_its_hashed_build_assets(self):
        """Documents, API answers and build metadata stay private; the hashed assets are the one cacheable class.

        Their names carry the content hash and change with every release, so a stored copy is never stale, and the
        document that names them stays `no-store`. The behavioral proof against the real edge lives in
        `deploy/test_commercial_edge.py:test_only_the_hashed_build_assets_are_stored`; this test pins the wiring, so a
        rule that is present in the file but no longer applied to the asset matcher fails here.
        """
        text = (ROOT / 'deploy' / 'vendor-admin' / 'Caddyfile.snippet').read_text(encoding='utf-8')
        # The header rule must be bound to the asset matcher, not to the whole site: `header {` would cache documents
        # and API answers for a year.
        self.assertIn('header @buildAssets {', text)
        # The matcher must be defined, and its exclusion is what keeps Nuxt's build metadata out: `latest.json`
        # keeps its name while its content changes with every build, so a one-year copy of it would freeze the console on an old release.
        self.assertRegex(text, r'@buildAssets \{\s*path /_nuxt/\*\s*not path /_nuxt/builds/\*\s*\}')
        # A 404 after a release must not be kept for a year, but a 304 must keep the caching value: the deferred
        # `no-store` of the blanket rule would otherwise reach the revalidation answer and discard the proven copy.
        self.assertRegex(text, r'(?m)^\s*match status 2xx 304\s*$')
        # `private` keeps the browser as the only holder: no shared proxy stores the console's code.
        self.assertIn('>Cache-Control "private, max-age=31536000, immutable"', text)
        # The blanket rule stays and stays on the whole site: a response that is not a hashed asset is never stored.
        blanket = _header_block(text)
        self.assertIn('Cache-Control "no-store"', blanket)
        self.assertNotIn('_nuxt', blanket)

    def test_the_console_budget_covers_one_cold_load(self):
        """A cold sign-in page draws 89 requests, 84 of them build files: the budget must not refuse it."""
        text = (ROOT / 'deploy' / 'vendor-admin' / 'Caddyfile.snippet').read_text(encoding='utf-8')
        general = _zone_body(text, 'liwan_admin')
        self.assertEqual(re.search(r'events (\d+)', general).group(1), '600')
        # The budget is per client address over one minute, IPv6 grouped by /64: a wider window or a different key
        # would change what the number means.
        self.assertIn('key {client_ip}', general)
        self.assertIn('window 1m', general)
        self.assertIn('ipv6_prefix 64', general)
        # Credential attempts keep their own tight budget, keyed and windowed the same way.
        auth = _zone_body(text, 'liwan_admin_auth')
        self.assertEqual(re.search(r'events (\d+)', auth).group(1), '20')
        self.assertIn('key {client_ip}', auth)
        self.assertIn('window 1m', auth)


if __name__ == '__main__':
    unittest.main()
