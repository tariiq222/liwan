# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Container hardening guard: pinned images, non-root users, dropped capabilities."""
import re
import unittest
from pathlib import Path

import yaml

from deploy.stack import render as stack_render

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILES = sorted(p for base in ('apps', 'deploy') for p in (ROOT / base).rglob('Dockerfile')
                     if 'node_modules' not in p.parts)
COMPOSE_FILES = sorted((ROOT / 'deploy').rglob('*compose*.yml'))
# Both shapes of the one stack definition: every optional block kept, and every optional block dropped.
STACK_SHAPES = {'full': True, 'minimal': False}


def stack_text(shape='full'):
    return stack_render.render_template((stack_render.STACK / 'compose.yml').read_text(encoding='utf-8'),
                                        {name: STACK_SHAPES[shape] for name in stack_render.TOGGLES})

PINNED = re.compile(r'@sha256:[0-9a-f]{64}$')
# Images the repository builds itself carry a release tag, not a registry digest.
LOCAL_IMAGE = re.compile(r'^liwan-[a-z-]+:')
# YAML anchors do not cross files, so every file that introduces a service carries this block itself.
LOGGING_ANCHOR = re.compile(
    r'^x-logging: &liwan-logging\n  driver: json-file\n  options: \{ max-size: "\d+[km]", max-file: "\d+" \}$', re.M)
LOGGING_ALIAS = '    logging: *liwan-logging'
# A service that must not log at all (its output could carry a secret) is the one declared exception.
UNLOGGED = {'tenant-storage'}
POSTGRES_IMAGE = re.compile(r'^    image: (?:postgres|pgvector/pgvector)[:@]', re.M)
# What each PostgreSQL server may say in its own log: the error line, and nothing of the statement or its values.
POSTGRES_LOG_SETTINGS = {'log_min_error_statement': 'panic', 'log_error_verbosity': 'terse'}
# Admission keys sized by deploy/odoo_sizing.py (rendered into sizing.env, required in compose.yml).
PLAN_SIZED_ADMISSION_SETTINGS = {
    'NUXT_ODOO_POOL_SESSION_ACTIVE', 'NUXT_ODOO_POOL_SESSION_QUEUED', 'NUXT_SESSION_CHECK_CONCURRENCY',
}
# Non-capacity session-check tuning keys: optional pass-through in compose.yml, code defaults when unset.
OPTIONAL_ADMISSION_SETTINGS = {
    'NUXT_SESSION_CHECK_CACHE_SIZE', 'NUXT_SESSION_CHECK_TIMEOUT_MS', 'NUXT_SESSION_CHECK_TTL_MS',
}
# Capacity keys that keep their code defaults: never passed through compose.yml and refused by render.py in env files.
CODE_DEFAULT_CAPACITY_SETTINGS = {
    'NUXT_ODOO_MAX_CONCURRENCY',
    *(f'NUXT_ODOO_POOL_{pool}_{limit}' for pool in ('PUBLIC', 'BOOKING', 'HEAVY', 'INTEGRATION', 'PDF')
      for limit in ('ACTIVE', 'QUEUED')),
}
PROXY_ADMISSION_SETTINGS = PLAN_SIZED_ADMISSION_SETTINGS | OPTIONAL_ADMISSION_SETTINGS | CODE_DEFAULT_CAPACITY_SETTINGS


def services(compose_text):
    """Map each service name to its block of text (line based: the overlay files use !override tags)."""
    blocks, name, in_services = {}, None, False
    for line in compose_text.splitlines():
        if re.match(r'^\S', line):
            in_services = line.startswith('services:')
            name = None
        elif in_services and (match := re.match(r'^  ([\w-]+):\s*$', line)):
            name = match.group(1)
            blocks[name] = []
        elif in_services and name:
            blocks[name].append(line)
    return {key: '\n'.join(value) for key, value in blocks.items()}


def stages(dockerfile_text):
    """Split a Dockerfile into its build stages (list of instruction lists, FROM first)."""
    result = []
    for line in dockerfile_text.splitlines():
        line = line.strip()
        if line.startswith('FROM '):
            result.append([line])
        elif result and line and not line.startswith('#'):
            result[-1].append(line)
    return result


class TestImagePins(unittest.TestCase):
    def test_every_dockerfile_base_is_pinned_by_digest(self):
        self.assertTrue(DOCKERFILES)
        for path in DOCKERFILES:
            text = path.read_text()
            aliases = set(re.findall(r'^FROM\s+\S+\s+AS\s+(\S+)', text, re.M | re.I))
            for match in re.finditer(r'^FROM\s+(\S+)', text, re.M):
                image = match.group(1)
                if image in aliases or image == 'scratch':
                    continue
                with self.subTest(dockerfile=str(path.relative_to(ROOT)), image=image):
                    self.assertRegex(image, PINNED)

    def test_every_compose_image_is_pinned_or_built_here(self):
        self.assertTrue(COMPOSE_FILES)
        for path in COMPOSE_FILES:
            for image in re.findall(r'^\s+image:\s*(\S+)', path.read_text(), re.M):
                if LOCAL_IMAGE.match(image):
                    continue
                with self.subTest(compose=str(path.relative_to(ROOT)), image=image):
                    self.assertRegex(image, PINNED)

    def test_guard_rejects_an_unpinned_reference(self):
        self.assertIsNone(PINNED.search('postgres:16'))
        self.assertIsNone(PINNED.search('caddy:2.11.7'))
        self.assertTrue(PINNED.search('postgres:16@sha256:' + 'a' * 64))


class TestNonRoot(unittest.TestCase):
    def test_every_final_stage_drops_root(self):
        for path in DOCKERFILES:
            final = stages(path.read_text())[-1]
            users = [line.split(None, 1)[1] for line in final if line.startswith('USER ')]
            with self.subTest(dockerfile=str(path.relative_to(ROOT))):
                self.assertTrue(users, 'the final stage sets no USER')
                self.assertNotIn(users[-1].split(':')[0], ('root', '0'))


class TestDedicatedCompose(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.services = services(stack_text())

    def test_every_service_drops_all_capabilities(self):
        for name in ('proxy', 'web', 'odoo', 'ai', 'db', 'guard'):
            with self.subTest(service=name):
                self.assertRegex(self.services[name], r'cap_drop:\s*\[ALL\]')

    def test_only_the_proxy_adds_a_capability_and_only_to_bind_ports(self):
        self.assertRegex(self.services['proxy'], r'cap_add:\s*\[NET_BIND_SERVICE\]')
        for name, block in self.services.items():
            if name != 'proxy':
                with self.subTest(service=name):
                    self.assertNotIn('cap_add', block)

    def test_services_other_than_proxy_cannot_gain_privileges(self):
        for name, block in self.services.items():
            if name != 'proxy':
                with self.subTest(service=name):
                    self.assertIn('no-new-privileges:true', block)

    def test_stateless_services_have_a_read_only_root_filesystem(self):
        for name in ('proxy', 'web', 'ai', 'db'):
            with self.subTest(service=name):
                self.assertRegex(self.services[name], r'read_only:\s*true')
                self.assertIn('tmpfs:', self.services[name])

    def test_shared_guard_is_hardened_like_the_rest(self):
        guard = self.services['guard']
        self.assertRegex(guard, r'cap_drop:\s*\[ALL\]')
        self.assertRegex(guard, r'read_only:\s*true')

    def test_database_does_not_start_as_root(self):
        self.assertRegex(self.services['db'], r'user:\s*postgres')


class TestProxyAdmissionSettings(unittest.TestCase):
    """Plan-sized capacity keys are required from sizing.env, tuning keys stay optional, and unsized capacity keys
    stay at their code defaults without pass-through."""

    def passed_required(self, service):
        block = services(stack_text())[service]
        return set(re.findall(r'^      (NUXT_[A-Z_]+): "\$\{\1:\?[^}]+\}"$', block, re.M))

    def passed_optional(self, service):
        block = services(stack_text())[service]
        return set(re.findall(r'^      (NUXT_[A-Z_]+): "\$\{\1:-\}"$', block, re.M))

    def test_web_receives_plan_sized_and_optional_admission_settings_only(self):
        self.assertLessEqual(PLAN_SIZED_ADMISSION_SETTINGS, self.passed_required('web'))
        self.assertLessEqual(OPTIONAL_ADMISSION_SETTINGS, self.passed_optional('web'))
        all_web_nuxt = set(re.findall(r'^      (NUXT_[A-Z_]+):', services(stack_text())['web'], re.M))
        self.assertEqual(set(), CODE_DEFAULT_CAPACITY_SETTINGS & all_web_nuxt)

    def test_guard_receives_the_pool_it_shares_with_web(self):
        self.assertEqual(self.passed_required('guard'),
                         {'NUXT_ODOO_POOL_SESSION_ACTIVE', 'NUXT_ODOO_POOL_SESSION_QUEUED'})
        self.assertEqual(self.passed_optional('guard'), set())

    def test_the_listed_settings_are_the_ones_the_proxy_reads(self):
        sources = ''.join((ROOT / 'apps/web/server/utils' / name).read_text()
                          for name in ('tenantTransport.ts', 'bufferAdmission.mjs', 'apiSessionAdmission.ts'))
        fixed = set(re.findall(r'NUXT_(?:ODOO_MAX_CONCURRENCY|SESSION_CHECK_[A-Z_]+)', sources))
        pools = set(re.findall(r'^  (\w+): \{ active: \d+, queued: \d+ \},$', sources, re.M))
        self.assertIn('`NUXT_ODOO_POOL_${pool.toUpperCase()}`', sources)
        self.assertEqual(PROXY_ADMISSION_SETTINGS, fixed | {
            f'NUXT_ODOO_POOL_{pool.upper()}_{limit}' for pool in pools for limit in ('ACTIVE', 'QUEUED')})


class TestSessionBudgetKey(unittest.TestCase):
    def test_no_compose_file_names_the_per_session_request_budget_key(self):
        for path in COMPOSE_FILES:
            with self.subTest(compose=str(path.relative_to(ROOT))):
                self.assertNotIn(
                    stack_render.SESSION_BUDGET_KEY, path.read_text(encoding='utf-8'),
                    'the deployed per-session request budget is fixed: only test stacks without an edge raise it, '
                    'so no compose file may pass the key to a container',
                )


class TestBoundedLogs(unittest.TestCase):
    def test_every_service_of_the_stack_rotates_its_json_file_logs(self):
        for shape in STACK_SHAPES:
            text = stack_text(shape)
            self.assertRegex(text, LOGGING_ANCHOR)
            for name, block in services(text).items():
                if name not in UNLOGGED:
                    with self.subTest(shape=shape, service=name):
                        self.assertIn(LOGGING_ALIAS, block.splitlines(), 'no bounded json-file logging')

    def test_no_line_of_the_stack_sets_another_logging_configuration(self):
        text = stack_text()
        for name, block in services(text).items():
            for line in re.findall(r'^ +logging:.*$', block, re.M):
                with self.subTest(service=name):
                    if name in UNLOGGED:
                        self.assertEqual(line, '    logging:')
                        self.assertIn('      driver: none', block)
                    else:
                        self.assertEqual(line, LOGGING_ALIAS)

    def test_every_postgresql_server_logs_no_statement_and_no_detail(self):
        servers = {}
        for path in COMPOSE_FILES:
            for name, block in services(path.read_text(encoding='utf-8')).items():
                if POSTGRES_IMAGE.search(block):
                    servers[f'{path.relative_to(ROOT / "deploy")}:{name}'] = dict(re.findall(r'"(log_\w+)=([^"]*)"', block))
        # Any other log setting is refused too: log_statement or log_min_duration_statement would write the statements again.
        self.assertEqual(servers, dict.fromkeys((
            'control-plane-outage/compose.yml:postgres', 'control-plane/compose.production.yml:control-db',
            'control-plane/compose.yml:control-db', 'stack/compose.yml:db', 'stack/compose.yml:restore-db',
            'telephony/compose.yml:cell-db'), POSTGRES_LOG_SETTINGS))

    def test_guard_rejects_unbounded_logging(self):
        self.assertIsNone(LOGGING_ANCHOR.search('x-logging: &liwan-logging\n  driver: json-file\n'))
        self.assertIsNone(LOGGING_ANCHOR.search(
            'x-logging: &liwan-logging\n  driver: json-file\n  options: { max-size: "10m" }'))


def _caddy_global_directives(caddyfile_text):
    """Top-level directive names inside Caddyfile global options blocks (comments stripped)."""
    directives = []
    in_global = False
    depth = 0
    for raw in caddyfile_text.splitlines():
        line = raw.split('#', 1)[0].strip()
        if not line:
            continue
        if not in_global:
            if line == '{':
                in_global = True
                depth = 1
            elif line.startswith('{') and line.endswith('}'):
                inner = line[1:-1].strip()
                if inner:
                    directives.append(inner.split()[0])
            continue
        if line == '}':
            depth -= 1
            if depth == 0:
                in_global = False
            continue
        if depth == 1:
            directives.append(line.split()[0])
        if line.endswith('{'):
            depth += 1
    return directives


def _service_port_lines(service_block):
    """Lines under a service's ``ports:`` key (line-based so compose overlays with ``!override`` still parse)."""
    lines, in_ports = [], False
    for line in service_block.splitlines():
        if re.match(r'^    ports(?:\s*:|\s+!)', line):
            in_ports = True
            lines.append(line)
        elif in_ports:
            if re.match(r'^      ', line) or not line.strip() or line.lstrip().startswith('#'):
                lines.append(line)
            else:
                in_ports = False
    return lines


class TestProxyHardening(unittest.TestCase):
    EXPECTED_HEALTHCHECK = {
        'test': ['CMD', 'wget', '-q', '-T', '3', '-O', '/dev/null', 'http://127.0.0.1:2019/reverse_proxy/upstreams'],
        'interval': '10s',
        'timeout': '5s',
        'retries': 3,
        'start_period': '15s',
    }

    def test_proxy_declares_healthcheck_and_memswap_equal_to_mem_limit(self):
        for shape in STACK_SHAPES:
            proxy = yaml.safe_load(stack_text(shape))['services']['proxy']
            with self.subTest(shape=shape):
                self.assertEqual(proxy['healthcheck'], self.EXPECTED_HEALTHCHECK)
                self.assertEqual(proxy['memswap_limit'], proxy['mem_limit'])
                self.assertIn('LIWAN_PROXY_MEM_LIMIT', proxy['mem_limit'])

    def test_caddy_admin_port_2019_is_not_published_by_any_service(self):
        for path in COMPOSE_FILES:
            for name, block in services(path.read_text(encoding='utf-8')).items():
                for line in _service_port_lines(block):
                    content = line.split('#', 1)[0]
                    with self.subTest(compose=str(path.relative_to(ROOT)), service=name, line=line.strip()):
                        self.assertNotRegex(content, r'(?:^|[^\d])2019(?:[^\d]|$)')
        for shape in STACK_SHAPES:
            ports = yaml.safe_load(stack_text(shape))['services']['proxy'].get('ports') or []
            for entry in ports:
                with self.subTest(shape=shape, port=entry):
                    self.assertNotIn('2019', str(entry))

    def test_caddyfile_has_no_admin_global_option(self):
        caddyfile = stack_render.CADDYFILE.read_text(encoding='utf-8')
        directives = _caddy_global_directives(caddyfile)
        self.assertTrue(directives, 'expected a global options block in deploy/stack/Caddyfile')
        self.assertNotIn(
            'admin',
            directives,
            'deploy/stack/Caddyfile must not set an admin global option (such as admin off): '
            'the proxy healthcheck depends on Caddy\'s default admin endpoint on 127.0.0.1:2019',
        )
        # Guard self-check: a future `admin off` is detected.
        self.assertIn('admin', _caddy_global_directives('{\n\tadmin off\n}\n'))
        self.assertIn('admin', _caddy_global_directives('{ admin off }\n'))


if __name__ == '__main__':
    unittest.main()
