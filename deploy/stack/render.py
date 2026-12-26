# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Render the one stack definition from an environment file.

``compose.yml`` is a compose template. Its only structural variation is a block between ``# @if LIWAN_STACK_<NAME>``
and ``# @endif`` lines: it stays when that key of the env file is exactly ``true`` and goes when it is ``false``. Blocks
do not nest, every block is closed, every block's key is a toggle of this template (``TOGGLES``), and each of those is present in
the env file and exactly ``true`` or ``false``; anything else is refused before a file is written. Another ``LIWAN_STACK_`` key
is ignored and named once on stderr (``ignored: <names>``): it belongs to a newer or older stack. Everything else is compose's own ``${VAR}`` interpolation. Nothing here reads
or tests the name of an environment: the env file is the whole difference between environments.

The hosts the web egress proxy allows are derived from ``NUXT_FEEDBACK_INTAKE_URL`` and, when the platform center calls through
the proxy, ``NUXT_PLATFORM_CENTER_CONTROL_URL`` (``web_egress_hosts``). The host and the address list of the Liwan instance's edge site
are refused here when Caddy could not load them or the list names more than public addresses (``check_platform_site``): one bad value
stops the edge for every tenant.

Sizing comes from ``deploy/odoo_sizing.py``: ``sizing.env`` (beside the rendered compose file) carries the values the
template interpolates, and ``odoo_conf`` renders the Odoo config with the same plan. The Odoo config template takes strict
``{{KEY}}`` placeholders: a key the template needs and the caller did not give, or one the template does not use, is refused.

    python3 -B -m deploy.stack.render <env file> [<more env files>]   # prints the rendered compose file
"""
from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from deploy import odoo_sizing
from deploy.release import pools
from deploy.release.common import ReleaseError, parse_env_text

STACK = Path(__file__).resolve().parent
CADDYFILE = STACK / 'Caddyfile'  # the one edge of every environment
TOGGLES = frozenset({'LIWAN_STACK_COMMERCIAL_EDGE', 'LIWAN_STACK_DB_HOST_LINK'})
TOGGLE_PREFIX = 'LIWAN_STACK_'
IF_LINE = re.compile(r'^\s*# @if (\S+)\s*$')
ENDIF_LINE = re.compile(r'^\s*# @endif\s*$')
PLACEHOLDER = re.compile(r'\{\{([A-Z0-9_]+)\}\}')
BOOLEANS = {'true': True, 'false': False}
SIZING_FILE = 'sizing.env'
CAPACITY_KEY_PREFIX = 'NUXT_ODOO_POOL_'
CAPACITY_KEYS = frozenset({
    'NUXT_ODOO_MAX_CONCURRENCY',
    odoo_sizing.WEB_SESSION_CHECK_CONCURRENCY_KEY,
    odoo_sizing.PROXY_GOMEMLIMIT_KEY,
})
# The web server's own default is what a deployment runs with; only test stacks without an edge raise it.
SESSION_BUDGET_KEY = 'NUXT_SESSION_BUDGET_PER_MINUTE'
REFUSED_KEY_MENTION = re.compile(
    rf'(?<![A-Za-z0-9_])({CAPACITY_KEY_PREFIX}[A-Za-z0-9_]*|{"|".join(sorted(CAPACITY_KEYS | {SESSION_BUDGET_KEY}))})(?![A-Za-z0-9_])'
)
FEEDBACK_INTAKE_URL = 'NUXT_FEEDBACK_INTAKE_URL'
PLATFORM_CENTER_CONTROL_URL = 'NUXT_PLATFORM_CENTER_CONTROL_URL'
PLATFORM_CENTER_PROXY_URL = 'NUXT_PLATFORM_CENTER_PROXY_URL'
WEB_EGRESS_HOSTS = 'LIWAN_WEB_EGRESS_HOSTS'
HOSTNAME = re.compile(r'[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*')
PLATFORM_DOMAIN = 'CONTROL_PLATFORM_DOMAIN'
PLATFORM_ALLOW = 'LIWAN_PLATFORM_ALLOW'
# The other single-host sites of the edge, each with the reserved address compose.yml gives it while it is unset.
OTHER_SITES = {'CONTROL_WEBHOOK_DOMAIN': 'control-webhook.invalid', 'ADMIN_DOMAIN': 'vendor-admin.invalid',
               'LIWAN_TIKTOK_RELAY_HOST': 'invalid.invalid'}
# One item of Caddy's `client_ip`: an address, or an address and a prefix length. `ipaddress` alone also takes netmasks and zone
# ids, and a prefix with leading zeros, which stop Caddy from loading.
ALLOW_ENTRY = re.compile(r'[0-9A-Fa-f:.]+(/(0|[1-9][0-9]{0,2}))?')
# The special-purpose IPv4 ranges, and the global unicast IPv6 space with its own special-purpose ranges: an IPv6 network outside
# that space (`::1`, `fc00::/7`, `fe80::/10`, `ff00::/8`, IPv4-mapped) is never public.
SPECIAL_IPV4 = tuple(ipaddress.ip_network(item) for item in (
    '0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '127.0.0.0/8', '169.254.0.0/16', '172.16.0.0/12', '192.0.0.0/24', '192.0.2.0/24',
    '192.168.0.0/16', '198.18.0.0/15', '198.51.100.0/24', '203.0.113.0/24', '224.0.0.0/4', '240.0.0.0/4'))
GLOBAL_IPV6 = ipaddress.ip_network('2000::/3')
SPECIAL_IPV6 = tuple(ipaddress.ip_network(item) for item in ('2001::/23', '2001:db8::/32', '2002::/16', '3fff::/20'))


class StackError(Exception):
    """The template, the env file or the placeholder keys cannot produce a stack."""


def read_env(*paths: Path) -> dict[str, str]:
    """Merge env files in order (later wins), parsed exactly as the release command parses them (``common.parse_env_text``)."""
    values: dict[str, str] = {}
    for path in paths:
        text = Path(path).read_bytes().decode('utf-8')  # the line ends as Compose sees them
        for name in (PLATFORM_DOMAIN, PLATFORM_ALLOW):
            require_plain_line(text, name)
        values.update(parse_env_text(text))
    return values


def require_plain_line(text: str, name: str) -> None:
    """Refuse an env file that sets ``name`` in a way Compose reads and ``parse_env_text`` does not (``export``, a colon, a byte
    order mark, a line of another variable, an exotic line break): Compose would hand the proxy a value never checked here. One
    ``NAME=value`` line of printable ASCII is read alike by both; the line itself is never echoed. A comment may mention the name, but
    not after a quote: that quote can close a value begun on an earlier line, and Compose reads what follows it as a setting."""
    mention = re.compile(rf'(?<![A-Za-z0-9_]){name}(?![A-Za-z0-9_])')
    plain = re.compile(rf'[ \t]*{name}[ \t]*=[ -~\t]*\r?')
    comment = re.compile(rf'(?![^\n]*["\'].*{name})[ \t]*#')
    lines = [line for line in text.split('\n')
             if mention.search(line) and not (comment.match(line) and len(line.splitlines()) == 1)]
    if len(lines) > 1 or any(not plain.fullmatch(line) or len(mention.findall(line)) > 1 for line in lines):
        raise StackError(f'{name} must be set by one plain {name}=value line of the env file')


def toggles_of(env: dict[str, str]) -> dict[str, bool]:
    """The toggles this template uses (``TOGGLES``), each present and exactly ``true`` or ``false``. Another ``LIWAN_STACK_`` key
    belongs to a newer or older stack and is ignored here (``ignored_toggles`` names it); a misspelled known one fails because the
    real toggle is then missing."""
    result = {}
    for name in sorted(TOGGLES):
        if name not in env:
            raise StackError(f'{name} is missing from the env file (true or false)')
        if env[name] not in BOOLEANS:
            raise StackError(f'{name} must be exactly true or false')
        result[name] = BOOLEANS[env[name]]
    return result


def ignored_toggles(env: dict[str, str]) -> list[str]:
    """The ``LIWAN_STACK_`` keys of the env that this template does not use, by name only."""
    return sorted(name for name in env if name.startswith(TOGGLE_PREFIX) and name not in TOGGLES)


def note_ignored(env: dict[str, str]) -> None:
    ignored = ignored_toggles(env)
    if ignored:
        sys.stderr.write(f'render: ignored: {", ".join(ignored)}\n')


def render_template(text: str, toggles: dict[str, bool]) -> str:
    """The template with each ``# @if`` block kept or dropped by its toggle, marker lines removed."""
    output: list[str] = []
    open_key: str | None = None
    keep = True
    for number, line in enumerate(text.splitlines(keepends=True), 1):
        start = IF_LINE.match(line)
        if start:
            if open_key is not None:
                raise StackError(f'line {number}: blocks do not nest ({open_key} is still open)')
            if start.group(1) not in TOGGLES:
                raise StackError(f'line {number}: unknown toggle {start.group(1)}')
            open_key, keep = start.group(1), toggles[start.group(1)]
        elif ENDIF_LINE.match(line):
            if open_key is None:
                raise StackError(f'line {number}: # @endif without a block')
            open_key, keep = None, True
        elif keep:
            output.append(line)
    if open_key is not None:
        raise StackError(f'block {open_key} is never closed')
    return ''.join(output)


def tunnel_host(env: dict[str, str], name: str) -> str:
    """The host of the URL in the variable ``name``. The proxy tunnels only to port 443, so another scheme, port or host shape
    is refused. The URL itself is never echoed."""
    try:
        parts = urlsplit(env.get(name, ''))
        port = parts.port
    except ValueError:
        raise StackError(f'{name} is not a valid URL') from None
    if parts.scheme != 'https' or port not in (None, 443) or not HOSTNAME.fullmatch(parts.hostname or ''):
        raise StackError(f'{name} must be an https URL of a hostname on port 443')
    return parts.hostname


def web_egress_hosts(env: dict[str, str]) -> str:
    """The hosts ``web-egress`` may reach, comma separated: the feedback intake's, and the platform center's control host only
    when its calls go through the proxy (without the proxy URL they are direct, and the control URL is not this proxy's concern)."""
    names = [FEEDBACK_INTAKE_URL] if env.get(FEEDBACK_INTAKE_URL) else []
    if env.get(PLATFORM_CENTER_PROXY_URL):
        names.append(PLATFORM_CENTER_CONTROL_URL)
    return ','.join(dict.fromkeys(tunnel_host(env, name) for name in names))


def is_public_network(entry: str) -> bool:
    """Whether ``entry`` is an address or CIDR range that Caddy loads and that holds public addresses only."""
    if not ALLOW_ENTRY.fullmatch(entry):
        return False
    try:
        network = ipaddress.ip_network(entry)
    except ValueError:
        return False
    if network.version == 6 and not network.subnet_of(GLOBAL_IPV6):
        return False
    special = SPECIAL_IPV4 if network.version == 4 else SPECIAL_IPV6
    return not any(network.overlaps(item) for item in special)


def site_hosts(addresses: str) -> list[str]:
    """The hosts of a list of Caddy site addresses, whatever scheme, port or path each carries. A trailing dot is kept: Caddy serves
    ``a.test.`` and ``a.test`` as two sites."""
    return [address.split('://')[-1].split('/')[0].split(':')[0] for address in re.split(r'[,\s]+', addresses.lower())]


def check_platform_site(env: dict[str, str]) -> None:
    """Refuse a host or an address list of the Liwan instance's edge site that is not what it must be; unset is valid (closed)."""
    domain = env.get(PLATFORM_DOMAIN, '')
    if domain and not (domain.isascii() and HOSTNAME.fullmatch(domain.lower())):
        raise StackError(f'{PLATFORM_DOMAIN} must be one hostname, without a scheme, port or path')
    # Caddy does not load a malformed `xn--` label; an encoded name is never needed here.
    if any(label[2:4] == '--' for label in domain.split('.')):
        raise StackError(f'{PLATFORM_DOMAIN} must not have a label with hyphens in its third and fourth place')
    sites = {'DOMAIN': env.get('DOMAIN', ''), 'LIWAN_RESTORE_DOMAIN': f"*.restore.{env.get('LIWAN_RESTORE_DOMAIN', '')}",
             **{name: env.get(name) or reserved for name, reserved in OTHER_SITES.items()}}
    for name, addresses in sites.items():
        if domain and domain.lower() in site_hosts(addresses):
            raise StackError(f'{PLATFORM_DOMAIN} must differ from the hosts of {name}: two sites of one host stop the edge or hide one')
    for number, entry in enumerate(filter(None, env.get(PLATFORM_ALLOW, '').split(' ')), 1):
        if not is_public_network(entry):
            raise StackError(f'{PLATFORM_ALLOW} entry {number} is not a public address or CIDR range (separate entries with spaces, '
                             'never commas; a range starts at its network address)')


def is_capacity_key(name: str) -> bool:
    """Whether ``name`` is a capacity key owned by the sizing plan (refused in environment env files)."""
    return name.startswith(CAPACITY_KEY_PREFIX) or name in CAPACITY_KEYS


def refusals(names) -> list[tuple[str, str]]:
    """Why each refused key among ``names`` may not be set: ``(reason, its keys)`` for every reason that applies."""
    reasons = (
        ('capacity keys come from deploy/odoo_sizing.py', sorted(name for name in names if is_capacity_key(name))),
        ('the per-session request budget is fixed in the web server', sorted(name for name in names if name == SESSION_BUDGET_KEY)),
    )
    return [(reason, ', '.join(keys)) for reason, keys in reasons if keys]


def check_refused_keys(env: dict[str, str]) -> None:
    """Refuse any capacity key and the session budget key set in an environment env file: capacity keys come from
    ``deploy/odoo_sizing.py`` only, and the release passes the shared env file after ``sizing.env`` so a hand-set value
    would silently win."""
    refused = refusals(env)
    if refused:
        raise StackError('; '.join(f'{reason} and must not be set in an env file: {keys}' for reason, keys in refused))


def check_raw_refused_keys(text: str) -> None:
    """Refuse such a key named outside a plain comment line (including forms Compose reads and ``parse_env_text``
    does not: ``export``, a colon, a BOM, a comment line with a quote before the key that could close a value above,
    or an inline comment after a value). Plain comment lines without a quote before the key may mention a key."""
    found: set[str] = set()
    for line in text.split('\n'):
        matches = REFUSED_KEY_MENTION.findall(line)
        if not matches:
            continue
        if len(line.splitlines()) == 1 and re.match(r'[ \t]*#', line):
            first = REFUSED_KEY_MENTION.search(line)
            if first and not re.search(r'["\']', line[:first.start()]):
                continue
        found.update(matches)
    refused = refusals(found)
    if refused:
        raise StackError('; '.join(f'{reason} and may be named in an env file only on a plain comment line: {keys}'
                                   for reason, keys in refused))


def _read_environment_env(*paths: Path) -> dict[str, str]:
    """Read environment env files and refuse the keys they may not set, in both raw Compose syntax and parsed keys."""
    for path in paths:
        check_raw_refused_keys(Path(path).read_bytes().decode('utf-8'))
    env = read_env(*paths)
    check_refused_keys(env)
    return env


def render_stack(env: dict[str, str]) -> str:
    check_refused_keys(env)
    web_egress_hosts(env)
    check_platform_site(env)
    return render_template((STACK / 'compose.yml').read_text(encoding='utf-8'), toggles_of(env))


def sizing_plan(env: dict[str, str]) -> odoo_sizing.Sizing:
    """The sizing plan of one env file: the box profile comes from ``LIWAN_BOX_PROFILE`` and the tenants it may serve
    from ``LIWAN_TENANT_CAPACITY``; ``LIWAN_SIZING_SERVICES`` names the optional containers the plan reserves (tiktok, tenant-storage, restore);
    without any key the plan's own default applies. A box that cannot serve that many
    tenants is refused here by name: a plan that quietly serves fewer than the declared capacity is a lie to the customer."""
    check_refused_keys(env)
    try:
        tenants = pools.capacity(env)
        plan = odoo_sizing.plan_for_profile(env.get(odoo_sizing.BOX_PROFILE_KEY), tenants=tenants,
                                           sizing_services=env.get(odoo_sizing.SIZING_SERVICES_KEY))
    except ReleaseError as error:
        raise StackError(error.detail or error.reason) from None
    except odoo_sizing.SizingError as error:
        raise StackError(str(error)) from None
    if plan.tenants_served < tenants:
        raise StackError(f'plan_serves_fewer_tenants: the {plan.box.name} plan serves {plan.tenants_served} tenants but '
                         f'{pools.CAPACITY_KEY} declares {tenants}; lower {pools.CAPACITY_KEY} or use a larger box')
    return plan


def sizing_variables(env: dict[str, str]) -> dict[str, str]:
    """The values the renderer computes for the template: the sizing plan (container limits, database settings and web/guard
    admission ceilings) and the hosts the web tier may reach."""
    return {**odoo_sizing.compose_variables(sizing_plan(env)), WEB_EGRESS_HOSTS: web_egress_hosts(env)}


def render_placeholders(template: str, values: dict[str, str]) -> str:
    """Fill every ``{{KEY}}`` of the template; refuse a missing key and a key the template does not use."""
    needed = set(PLACEHOLDER.findall(template))
    missing, unused = sorted(needed - set(values)), sorted(set(values) - needed)
    if missing or unused:
        raise StackError(f'odoo.conf.template keys differ: missing {missing}, unused {unused}')
    return PLACEHOLDER.sub(lambda match: values[match.group(1)], template)


def odoo_conf_values(env: dict[str, str]) -> dict[str, str]:
    """The placeholder values of ``odoo.conf.template``: the two secrets of the env file and the sizing plan's Odoo budget."""
    sizing = sizing_plan(env)
    return {
        'DB_PASSWORD': env['DB_PASSWORD'],
        'LIWAN_ODOO_ADMIN_PASSWD': env['LIWAN_ODOO_ADMIN_PASSWD'],
        'ODOO_WORKERS': str(sizing.workers),
        'ODOO_MAX_CRON_THREADS': str(sizing.max_cron_threads),
        'ODOO_DB_MAXCONN': str(sizing.db_maxconn),
        'ODOO_DB_MAXCONN_GEVENT': str(sizing.db_maxconn_gevent),
        'ODOO_LIMIT_MEMORY_SOFT': str(sizing.limit_memory_soft),
        'ODOO_LIMIT_MEMORY_HARD': str(sizing.limit_memory_hard),
    }


def odoo_conf(env: dict[str, str]) -> str:
    """The rendered Odoo config; it holds secrets, so the caller writes it with the owner and mode the validator demands."""
    missing = [key for key in ('DB_PASSWORD', 'LIWAN_ODOO_ADMIN_PASSWD') if not env.get(key)]
    if missing:
        raise StackError(f'the env file lacks {", ".join(missing)}')
    return render_placeholders((STACK / 'odoo.conf.template').read_text(encoding='utf-8'), odoo_conf_values(env))


@contextlib.contextmanager
def rendered_stack(*env_files: Path):
    """Yield the path of the rendered compose file, with ``sizing.env`` beside it (pass it as an extra ``--env-file``)."""
    env = _read_environment_env(*env_files)
    text = render_stack(env)
    variables = sizing_variables(env)
    with tempfile.TemporaryDirectory() as directory:
        compose = Path(directory) / 'compose.yml'
        compose.write_text(text, encoding='utf-8')
        (Path(directory) / SIZING_FILE).write_text(
            ''.join(f'{name}={value}\n' for name, value in variables.items()), encoding='utf-8')
        yield compose


BUNDLE_CONTRACT = 1
BUNDLE_COMPOSE, BUNDLE_ODOO_CONF, BUNDLE_MANIFEST = 'compose.yml', 'odoo.conf', 'stack.json'
BUNDLE_DIRECTORY_MODE = 0o700
BUNDLE_FILE_MODE = 0o600
EXIT_USAGE = 2


def write_private(path: Path, text: str) -> None:
    """A new file at mode 0600 from its first byte; a bundle file holds interpolated secrets or sits beside one."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, BUNDLE_FILE_MODE)
    with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
        handle.write(text)
    path.chmod(BUNDLE_FILE_MODE)


def write_bundle(env_files: list[Path], out: Path) -> None:
    """The whole stack of this checkout for one environment, in ``out``: the compose file, the sizing values (an extra
    ``--env-file``), the Odoo config and ``stack.json``, the manifest the release command reads (it never reads this
    checkout's templates itself, so each release renders with its own code)."""
    env = _read_environment_env(*env_files)
    compose, odoo, variables = render_stack(env), odoo_conf(env), sizing_variables(env)
    note_ignored(env)
    write_private(out / BUNDLE_COMPOSE, compose)
    write_private(out / SIZING_FILE, ''.join(f'{name}={value}\n' for name, value in variables.items()))
    write_private(out / BUNDLE_ODOO_CONF, odoo)
    write_private(out / BUNDLE_MANIFEST, json.dumps({
        'contract': BUNDLE_CONTRACT, 'compose': BUNDLE_COMPOSE, 'envFiles': [SIZING_FILE], 'odooConf': BUNDLE_ODOO_CONF,
        'projectDirectory': 'deploy'}, indent=2) + '\n')


def bundle_main(argv: list[str]) -> int:
    env_files: list[Path] = []
    out = None
    arguments = iter(argv)
    for argument in arguments:
        value = next(arguments, None)
        if value is None or argument not in ('--env-file', '--out'):
            sys.stderr.write(USAGE)
            return EXIT_USAGE
        if argument == '--env-file':
            env_files.append(Path(value))
        else:
            out = Path(value)
    if out is None or not env_files:
        sys.stderr.write(USAGE)
        return EXIT_USAGE
    if not out.is_dir() or stat.S_IMODE(out.stat().st_mode) != BUNDLE_DIRECTORY_MODE:
        sys.stderr.write(f'render: {out} must be an existing directory with mode 0700\n')
        return EXIT_USAGE
    try:
        write_bundle(env_files, out)
    except StackError as error:
        sys.stderr.write(f'render: {error}\n')
        return 1
    except OSError as error:
        sys.stderr.write(f'render: {error.filename or "a file"}: {error.strerror}\n')
        return 1
    return 0


USAGE = ('usage: render.py bundle --env-file <env file> [--env-file <env file> ...] --out <directory 0700>\n'
         '       render.py <env file> [<env file> ...]   (the compose file on stdout)\n')


def main(argv: list[str]) -> int:
    if argv[:1] == ['bundle']:
        return bundle_main(argv[1:])
    if not argv or argv[0].startswith('--'):
        sys.stderr.write(USAGE)
        return EXIT_USAGE
    try:
        env = _read_environment_env(*(Path(path) for path in argv))
        sys.stdout.write(render_stack(env))
        note_ignored(env)
    except StackError as error:
        sys.stderr.write(f'render: {error}\n')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
