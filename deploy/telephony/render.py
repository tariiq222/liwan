# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Render a FreeSWITCH telephony cell from one environment file.

``compose.yml`` and the ``freeswitch/`` and ``coturn/`` templates are the cell package; this command turns them into
the directory Compose runs, with the static ``cell-db`` schema, test page and sounds directory beside them. The exact same templates
serve a multi-tenant SaaS cell (``LIWAN_TELEPHONY_TENANTS_FILE``) and a single-company dedicated/``non_saas`` cell
(single-tenant variables; design D2 2026-12-08).

Its only structural variation is a block between ``@if LIWAN_TELEPHONY_<NAME>`` and ``@endif`` lines (using ``#`` in
Compose, ``;`` in INI files, or ``<!-- ... -->`` in XML): the block stays when that toggle is on and goes when it is
off. Three toggles are typed in the env file and two are derived here from optional file paths:

- ``LIWAN_TELEPHONY_PUBLIC_SIP`` (``true`` or ``false``): publishes standard SIP (5060 UDP/TCP) on the static address.
- ``LIWAN_TELEPHONY_SIP_TLS`` (optional ``true`` or ``false``, default ``false``): publishes SIP TLS (5061 TCP),
  mounts ``LIWAN_TELEPHONY_SIP_TLS_CERT_DIR`` read-only into FreeSWITCH, and enables TLS on the external SIP profile
  (requires ``LIWAN_TELEPHONY_PUBLIC_SIP=true``).
- ``LIWAN_TELEPHONY_TURN_PUBLISHED`` (``true`` or ``false``): publishes coturn when this cell runs its own TURN server
  (requires ``LIWAN_TELEPHONY_ADDRESS_DEDICATED=true``).
- ``LIWAN_TELEPHONY_TENANTS_FILE_MOUNT`` (derived): bind-mounts ``LIWAN_TELEPHONY_TENANTS_FILE`` read-only into
  ``pbx-agent`` when set.
- ``LIWAN_TELEPHONY_KEYS_FILE_MOUNT`` (derived): bind-mounts ``LIWAN_TELEPHONY_KEYS_FILE`` read-only into
  ``pbx-agent`` when set.

The FreeSWITCH and coturn templates take strict ``{{KEY}}`` placeholders whose key is the env variable without its
``LIWAN_TELEPHONY_`` prefix. Missing variables, unsafe values, overlapping port ranges, and any attempt to place the
root ``LIWAN_TELEPHONY_KEY`` on a cell host are refused before anything reaches the disk.

Nothing here prints a value, a derived key or a secret: the output is file names and a final count.

    python3 -B deploy/telephony/render.py --env <env file> --out <directory> [--force]
"""
from __future__ import annotations

import ipaddress
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit
from xml.sax.saxutils import escape as xml_escape

PACKAGE = Path(__file__).resolve().parent
PREFIX = 'LIWAN_TELEPHONY_'
TOGGLES = frozenset({
    'LIWAN_TELEPHONY_PUBLIC_SIP',
    'LIWAN_TELEPHONY_SIP_TLS',
    'LIWAN_TELEPHONY_TURN_PUBLISHED',
    'LIWAN_TELEPHONY_TENANTS_FILE_MOUNT',
    'LIWAN_TELEPHONY_KEYS_FILE_MOUNT',
})
IF_LINE = re.compile(r'^\s*(?:[#;] @if (\S+)|<!-- @if (\S+) -->)\s*$')
ENDIF_LINE = re.compile(r'^\s*(?:[#;] @endif|<!-- @endif -->)\s*$')
PLACEHOLDER = re.compile(r'\{\{([A-Z0-9_]+)\}\}')
COMPOSE_VARIABLE = re.compile(r'\$\{([A-Za-z_][A-Za-z0-9_]*):\?')
BOOLEANS = {'true': True, 'false': False}
# Aligned with tools/shared_saas_lifecycle/tenant_telephony_effect.py (1..32 lowercase letters, digits or hyphens).
CELL_ID = re.compile(r'^[a-z][a-z0-9-]{0,31}$')
DATABASE_NAME = re.compile(r'^[a-z][a-z0-9_]{0,62}$')
HOSTNAME = re.compile(r'^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?$')
SOUND_WAV = re.compile(r'^/[A-Za-z0-9._/-]+\.wav$')
SOUND_TONE_STREAM = re.compile(r'^tone_stream://[A-Za-z0-9%(),:/=._;-]+$')
SOUND_VARS = frozenset({
    'LIWAN_TELEPHONY_RECORDING_ANNOUNCE_SOUND',
    'LIWAN_TELEPHONY_UNAVAILABLE_SOUND',
})
HTTP_URL = re.compile(r'^https?://[^\s/]+(?:/[^\s]*)?$')
STUN_URL = re.compile(r'^stuns?:[^\s]+$')
TURN_URL = re.compile(r'^turns?:[^\s]+$')
ABS_PATH = re.compile(r'^/[^\s]+$')
CELL_DB_PASSWORD = re.compile(r'^[A-Za-z0-9._~-]+$')
S3_BUCKET = re.compile(r'^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$')
S3_REGION = re.compile(r'^[a-z0-9-]+$')
S3_PREFIX_SEGMENT = re.compile(r'^[A-Za-z0-9_.-]+$')

# Every target file, in write order: the rendered FreeSWITCH and coturn configs, then Compose.
TEMPLATES = (
    ('freeswitch/freeswitch.xml', 'freeswitch/freeswitch.xml.template'),
    ('freeswitch/vars.xml', 'freeswitch/vars.xml.template'),
    ('freeswitch/autoload_configs/acl.conf.xml', 'freeswitch/autoload_configs/acl.conf.xml.template'),
    ('freeswitch/autoload_configs/modules.conf.xml', 'freeswitch/autoload_configs/modules.conf.xml.template'),
    ('freeswitch/autoload_configs/xml_curl.conf.xml', 'freeswitch/autoload_configs/xml_curl.conf.xml.template'),
    ('freeswitch/autoload_configs/event_socket.conf.xml', 'freeswitch/autoload_configs/event_socket.conf.xml.template'),
    ('freeswitch/autoload_configs/json_cdr.conf.xml', 'freeswitch/autoload_configs/json_cdr.conf.xml.template'),
    ('freeswitch/autoload_configs/switch.conf.xml', 'freeswitch/autoload_configs/switch.conf.xml.template'),
    ('freeswitch/autoload_configs/local_stream.conf.xml', 'freeswitch/autoload_configs/local_stream.conf.xml.template'),
    ('freeswitch/sip_profiles/internal.xml', 'freeswitch/sip_profiles/internal.xml.template'),
    ('freeswitch/sip_profiles/external.xml', 'freeswitch/sip_profiles/external.xml.template'),
    ('coturn/turnserver.conf', 'coturn/turnserver.conf.template'),
    ('compose.yml', 'compose.yml'),
)
# Written verbatim: none holds any secret or per-cell value. The sounds entry creates the directory Compose mounts.
STATIC_FILES = (
    ('postgres/01-schema.sql', 'postgres/01-schema.sql'),
    ('test-page/index.html', 'test-page/index.html'),
    ('sounds/README.md', 'sounds/README.md'),
)
# Created empty: ``mod_local_stream`` tries to play every file in the music directory.
STATIC_DIRECTORIES = ('sounds/music',)
# Defaults applied when the env file leaves an optional cell parameter absent or empty.
PORT_DEFAULTS = {
    'LIWAN_TELEPHONY_SIP_PORT': (5060, 1024, 65535),
    'LIWAN_TELEPHONY_TLS_PORT': (5061, 1024, 65535),
    'LIWAN_TELEPHONY_WS_PORT': (5066, 1024, 65535),
}
MAX_SESSIONS = ('LIWAN_TELEPHONY_MAX_SESSIONS', 1000, 10, 10000)
# The toll-fraud and noisy-neighbor ceilings of design 11.3: (default, lowest, highest).
OUTBOUND_LIMITS = {
    'LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS': (10, 1, 500),
    'LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS_PER_EXTENSION': (2, 1, 20),
    'LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS_PER_MINUTE': (5, 1, 60),
    'LIWAN_TELEPHONY_OUTBOUND_MAX_SECONDS': (3600, 60, 28800),
}
INTERNATIONAL_CALLS = 'LIWAN_TELEPHONY_INTERNATIONAL_CALLS'
SIP_TLS = 'LIWAN_TELEPHONY_SIP_TLS'
SIP_TLS_CERT_DIR = 'LIWAN_TELEPHONY_SIP_TLS_CERT_DIR'
ADDRESS_DEDICATED = 'LIWAN_TELEPHONY_ADDRESS_DEDICATED'
TENANTS_FILE = 'LIWAN_TELEPHONY_TENANTS_FILE'
KEYS_FILE = 'LIWAN_TELEPHONY_KEYS_FILE'
# The root telephony key stays on the shared side only and must never appear on a cell host (design D2 #5, 14 #14).
FORBIDDEN_KEYS = ('LIWAN_TELEPHONY_KEY',)
# Single-company cell variables required when LIWAN_TELEPHONY_TENANTS_FILE is not set.
SINGLE_TENANT_REQUIRED = (
    'LIWAN_TELEPHONY_DATABASE',
    'LIWAN_TELEPHONY_HOST_NAME',
    'LIWAN_TELEPHONY_SIP_DNS_NAME',
    'LIWAN_TELEPHONY_EVENTS_URL',
)
SINGLE_TENANT_DIRECT_KEYS = (
    'LIWAN_TELEPHONY_EVENTS_KEY',
    'LIWAN_TELEPHONY_REVERSE_KEY',
)
RECORDING_S3_REQUIRED = (
    'LIWAN_TELEPHONY_RECORDING_S3_ENDPOINT',
    'LIWAN_TELEPHONY_RECORDING_S3_REGION',
    'LIWAN_TELEPHONY_RECORDING_S3_BUCKET',
    'LIWAN_TELEPHONY_RECORDING_S3_ACCESS_KEY',
    'LIWAN_TELEPHONY_RECORDING_S3_SECRET_KEY',
)
RECORDING_S3_OPTIONAL = (
    'LIWAN_TELEPHONY_RECORDING_S3_PREFIX',
)
RECORDING_S3_ALL = (*RECORDING_S3_REQUIRED, *RECORDING_S3_OPTIONAL)
# Single-tenant variables that cannot be combined with a multi-tenant LIWAN_TELEPHONY_TENANTS_FILE.
SINGLE_TENANT_EXCLUSIVE = (
    KEYS_FILE,
    'LIWAN_TELEPHONY_DATABASE',
    *SINGLE_TENANT_DIRECT_KEYS,
    *RECORDING_S3_ALL,
)
SECRETS = (
    'LIWAN_TELEPHONY_ESL_PASSWORD',
    'LIWAN_TELEPHONY_XML_CURL_SECRET',
    'LIWAN_TELEPHONY_CELL_DB_PASSWORD',
    'LIWAN_TELEPHONY_TURN_SECRET',
    'LIWAN_TELEPHONY_EVENTS_KEY',
    'LIWAN_TELEPHONY_REVERSE_KEY',
    'LIWAN_TELEPHONY_RECORDING_S3_SECRET_KEY',
)
RESERVED_INTERNAL_PORTS = frozenset({5080, 8021, 8601})
DIRECTORY_MODE = 0o700
SUBDIRECTORY_MODE = 0o755
FILE_MODE = 0o644
EXIT_USAGE = 2
USAGE = 'usage: render.py --env <env file> --out <directory> [--force]\n'


class RenderError(Exception):
    """The env file, a template or the output directory cannot produce the cell package."""


def unquote(value: str) -> str:
    """One matching pair of surrounding quotes is syntax, as in a Compose env file."""
    return value[1:-1] if len(value) >= 2 and value[0] == value[-1] and value[0] in '"\'' else value


def read_env(path: Path) -> dict[str, str]:
    """``KEY=VALUE`` lines of the env file, with the same rules as the release command's reader."""
    values: dict[str, str] = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if line and not line.startswith('#') and '=' in line:
            key, value = line.split('=', 1)
            values[key.strip()] = unquote(value.strip())
    return values


def required(env: dict[str, str], name: str) -> str:
    if not env.get(name):
        raise RenderError(f'{name} is missing from the env file')
    return env[name]


def boolean(env: dict[str, str], name: str) -> bool:
    if name not in env:
        raise RenderError(f'{name} is missing from the env file (true or false)')
    if env[name] not in BOOLEANS:
        raise RenderError(f'{name} must be exactly true or false')
    return BOOLEANS[env[name]]


def optional_boolean(env: dict[str, str], name: str) -> bool:
    """A switch that is off unless the env file says exactly ``true``: absent or empty keeps it off."""
    value = env.get(name, '')
    if not value:
        return False
    if value not in BOOLEANS:
        raise RenderError(f'{name} must be exactly true or false')
    return BOOLEANS[value]


def with_defaults(env: dict[str, str]) -> dict[str, str]:
    """Fill optional cell defaults (ports, SIP TLS, max sessions, outbound ceilings) when absent or empty."""
    filled = dict(env)
    for name, (default, _low, _high) in PORT_DEFAULTS.items():
        if not filled.get(name):
            filled[name] = str(default)
    if not filled.get(SIP_TLS):
        filled[SIP_TLS] = 'false'
    sessions_name, sessions_default, _low, _high = MAX_SESSIONS
    if not filled.get(sessions_name):
        filled[sessions_name] = str(sessions_default)
    for name, (default, _low, _high) in OUTBOUND_LIMITS.items():
        if not filled.get(name):
            filled[name] = str(default)
    return filled


def toggles_of(env: dict[str, str]) -> dict[str, bool]:
    """The template's toggles: three typed in the env file, two derived from optional mount paths."""
    return {
        'LIWAN_TELEPHONY_PUBLIC_SIP': boolean(env, 'LIWAN_TELEPHONY_PUBLIC_SIP'),
        SIP_TLS: optional_boolean(env, SIP_TLS),
        'LIWAN_TELEPHONY_TURN_PUBLISHED': boolean(env, 'LIWAN_TELEPHONY_TURN_PUBLISHED'),
        'LIWAN_TELEPHONY_TENANTS_FILE_MOUNT': bool(env.get(TENANTS_FILE)),
        'LIWAN_TELEPHONY_KEYS_FILE_MOUNT': bool(env.get(KEYS_FILE)),
    }


def render_template(text: str, toggles: dict[str, bool]) -> str:
    """Keep or drop each ``@if`` block by its toggle and strip marker lines (``#``, ``;``, or XML comment)."""
    output: list[str] = []
    open_key: str | None = None
    keep = True
    for number, line in enumerate(text.splitlines(keepends=True), 1):
        start = IF_LINE.match(line)
        if start:
            key = start.group(1) or start.group(2)
            if open_key is not None:
                raise RenderError(f'line {number}: blocks do not nest ({open_key} is still open)')
            if key not in TOGGLES:
                raise RenderError(f'line {number}: unknown toggle {key}')
            open_key, keep = key, toggles[key]
        elif ENDIF_LINE.match(line):
            if open_key is None:
                raise RenderError(f'line {number}: @endif without a block')
            open_key, keep = None, True
        elif keep:
            output.append(line)
    if open_key is not None:
        raise RenderError(f'block {open_key} is never closed')
    return ''.join(output)


def placeholder_values(env: dict[str, str]) -> dict[str, str]:
    """Every ``LIWAN_TELEPHONY_`` value under its short key, so a template writes ``{{ESL_PASSWORD}}``."""
    return {key[len(PREFIX):]: value for key, value in env.items() if key.startswith(PREFIX)}


def required_variables(rendered: dict[str, str]) -> set[str]:
    """Every env name a rendered file needs: its placeholders and Compose's ``${VAR:?}`` names."""
    names: set[str] = set()
    for text in rendered.values():
        names |= {PREFIX + key for key in PLACEHOLDER.findall(text)}
        names |= set(COMPOSE_VARIABLE.findall(text))
    return names


def check_values(env: dict[str, str]) -> None:
    """Refuse a value that cannot be written safely into one line of a rendered file."""
    for name in FORBIDDEN_KEYS:
        if env.get(name):
            raise RenderError(f'{name} is the shared root key and must never be placed on a telephony cell host')
    for name, value in env.items():
        if '\n' in value or '\r' in value:
            raise RenderError(f'{name} must be a single line')
        if '#' in value:
            raise RenderError(f'{name} cannot contain "#": it starts a comment in the rendered files')
        if ';' in value and not (name in SOUND_VARS and value.startswith('tone_stream://')):
            raise RenderError(f'{name} cannot contain ";": it starts a comment in the rendered files')


def pattern(env: dict[str, str], name: str, regex: re.Pattern[str], meaning: str) -> None:
    if not regex.match(env.get(name, '')):
        raise RenderError(f'{name} must be {meaning}')


def validate_sound(env: dict[str, str], name: str) -> None:
    """Validate a FreeSWITCH sound target: either an absolute ``.wav`` path (no ``..``) or a safe ``tone_stream://`` URI."""
    value = required(env, name)
    if value.startswith('tone_stream://'):
        if not SOUND_TONE_STREAM.fullmatch(value):
            raise RenderError(f'{name} must be a valid tone_stream:// URI without quotes, XML or shell characters')
        return
    if '..' in value or not SOUND_WAV.fullmatch(value):
        raise RenderError(f'{name} must be an absolute .wav path (without "..") or a tone_stream:// URI')


def integer(env: dict[str, str], name: str, low: int, high: int) -> int:
    raw = required(env, name)
    if not raw.isdigit() or not low <= int(raw) <= high:
        raise RenderError(f'{name} must be a whole number between {low} and {high}')
    return int(raw)


def optional_integer(env: dict[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = env.get(name, '')
    if not raw:
        return default
    if not raw.isdigit() or not low <= int(raw) <= high:
        raise RenderError(f'{name} must be a whole number between {low} and {high}')
    return int(raw)


def escape_xml_attr(value: str) -> str:
    """Escape a value for safe interpolation inside double-quoted XML attributes."""
    return xml_escape(value, {'"': '&quot;', "'": '&apos;'})


def substitute(target: str, text: str, values: dict[str, str]) -> str:
    escape = escape_xml_attr if target.endswith('.xml') else (lambda value: value)
    return PLACEHOLDER.sub(lambda match: escape(values[match.group(1)]), text)


def range_of(env: dict[str, str], first: str, last: str) -> tuple[int, int]:
    low, high = integer(env, first, 1024, 65535), integer(env, last, 1024, 65535)
    if low > high:
        raise RenderError(f'{first} must not be greater than {last}')
    return low, high


def overlaps(first: int, last: int, other_first: int, other_last: int) -> bool:
    return first <= other_last and other_first <= last


def check_ranges(env: dict[str, str]) -> None:
    """The shared RTP block, TURN relay block and listening ports share one address, so none may overlap (12.3)."""
    rtp_start, rtp_end = range_of(env, 'LIWAN_TELEPHONY_RTP_START', 'LIWAN_TELEPHONY_RTP_END')
    turn_start, turn_end = range_of(env, 'LIWAN_TELEPHONY_TURN_MIN_PORT', 'LIWAN_TELEPHONY_TURN_MAX_PORT')
    sip_port = integer(env, 'LIWAN_TELEPHONY_SIP_PORT', 1024, 65535)
    tls_port = integer(env, 'LIWAN_TELEPHONY_TLS_PORT', 1024, 65535)
    ws_port = integer(env, 'LIWAN_TELEPHONY_WS_PORT', 1024, 65535)
    turn_port = integer(env, 'LIWAN_TELEPHONY_TURN_PORT', 1024, 65535)
    if overlaps(rtp_start, rtp_end, turn_start, turn_end):
        raise RenderError(
            f'LIWAN_TELEPHONY_RTP_START..END ({rtp_start}-{rtp_end}) must not overlap '
            f'LIWAN_TELEPHONY_TURN_MIN_PORT..MAX_PORT ({turn_start}-{turn_end})',
        )
    published_ports = (
        ('LIWAN_TELEPHONY_SIP_PORT', sip_port),
        ('LIWAN_TELEPHONY_TLS_PORT', tls_port),
        ('LIWAN_TELEPHONY_TURN_PORT', turn_port),
    )
    for name, port in published_ports:
        if rtp_start <= port <= rtp_end or turn_start <= port <= turn_end:
            raise RenderError(f'{name} must not fall inside the RTP or TURN relay ranges')
    seen: dict[int, str] = {}
    for name, port in published_ports:
        if port in seen:
            raise RenderError(f'{seen[port]} and {name} ({port}) must differ')
        seen[port] = name
    for name, port in (('LIWAN_TELEPHONY_SIP_PORT', sip_port), ('LIWAN_TELEPHONY_TLS_PORT', tls_port)):
        if port in RESERVED_INTERNAL_PORTS:
            raise RenderError(f'{name} ({port}) must not collide with reserved internal ports')
    if ws_port == sip_port:
        raise RenderError(f'LIWAN_TELEPHONY_WS_PORT and LIWAN_TELEPHONY_SIP_PORT ({ws_port}) must differ')
    if ws_port == tls_port:
        raise RenderError(f'LIWAN_TELEPHONY_WS_PORT and LIWAN_TELEPHONY_TLS_PORT ({ws_port}) must differ')
    if ws_port in RESERVED_INTERNAL_PORTS:
        raise RenderError(f'LIWAN_TELEPHONY_WS_PORT ({ws_port}) must not collide with reserved internal ports')


def validate_sip_tls(env: dict[str, str], toggles: dict[str, bool]) -> None:
    """Validate optional SIP TLS wiring and its read-only certificate directory."""
    cert_dir = env.get(SIP_TLS_CERT_DIR, '')
    if toggles[SIP_TLS]:
        if not toggles['LIWAN_TELEPHONY_PUBLIC_SIP']:
            raise RenderError(
                f'{SIP_TLS} requires LIWAN_TELEPHONY_PUBLIC_SIP=true: '
                'SIP TLS cannot be enabled without public SIP',
            )
        if not cert_dir or not ABS_PATH.match(cert_dir) or '..' in cert_dir.split('/') or ':' in cert_dir:
            raise RenderError(
                f'{SIP_TLS_CERT_DIR} must be an absolute path without whitespace, ":" or ".." segments '
                f'when {SIP_TLS}=true',
            )
    elif cert_dir:
        raise RenderError(f'{SIP_TLS_CERT_DIR} must be empty when {SIP_TLS} is false')


def validate_recording_s3(env: dict[str, str]) -> None:
    """Validate optional single-tenant OCI S3 recording storage settings (all-or-nothing)."""
    if not any(env.get(name) for name in RECORDING_S3_ALL):
        return
    missing = [name for name in RECORDING_S3_REQUIRED if not env.get(name)]
    if missing:
        raise RenderError(
            f'single-tenant S3 recording storage requires all of {", ".join(RECORDING_S3_REQUIRED)} '
            f'(missing {", ".join(missing)})',
        )
    endpoint = env['LIWAN_TELEPHONY_RECORDING_S3_ENDPOINT']
    endpoint_msg = (
        'LIWAN_TELEPHONY_RECORDING_S3_ENDPOINT must be an http:// or https:// URL '
        'without whitespace, credentials, query or fragment'
    )
    if re.search(r'[\s\x00-\x1f\x7f]', endpoint) or '?' in endpoint or '#' in endpoint:
        raise RenderError(endpoint_msg)
    try:
        parts = urlsplit(endpoint)
        _ = parts.port
    except ValueError:
        raise RenderError(endpoint_msg) from None
    if (
        parts.scheme not in ('http', 'https')
        or not parts.netloc
        or not parts.hostname
        or parts.query
        or parts.fragment
        or parts.username is not None
        or parts.password is not None
        or '@' in parts.netloc
    ):
        raise RenderError(endpoint_msg)
    region = env['LIWAN_TELEPHONY_RECORDING_S3_REGION']
    if len(region) > 64 or not S3_REGION.fullmatch(region):
        msg = 'LIWAN_TELEPHONY_RECORDING_S3_REGION must be 1 to 64 lowercase letters, digits or hyphens'
        raise RenderError(msg)
    bucket = env['LIWAN_TELEPHONY_RECORDING_S3_BUCKET']
    if '..' in bucket or not S3_BUCKET.fullmatch(bucket):
        msg = 'LIWAN_TELEPHONY_RECORDING_S3_BUCKET must be a valid S3 bucket name without ".."'
        raise RenderError(msg)
    if re.search(r'[\s\x00-\x1f\x7f]', env['LIWAN_TELEPHONY_RECORDING_S3_ACCESS_KEY']):
        msg = 'LIWAN_TELEPHONY_RECORDING_S3_ACCESS_KEY must not contain whitespace or control characters'
        raise RenderError(msg)
    prefix = env.get('LIWAN_TELEPHONY_RECORDING_S3_PREFIX', '')
    if prefix:
        if prefix.startswith('/') or prefix.endswith('/'):
            msg = 'LIWAN_TELEPHONY_RECORDING_S3_PREFIX must not have a leading or trailing slash'
            raise RenderError(msg)
        for segment in prefix.split('/'):
            if not segment or segment in ('.', '..') or not S3_PREFIX_SEGMENT.fullmatch(segment):
                msg = (
                    'LIWAN_TELEPHONY_RECORDING_S3_PREFIX must be slash-separated [A-Za-z0-9_.-]+ segments '
                    'without empty, "." or ".." segments'
                )
                raise RenderError(msg)


def validate_tenant_mode(env: dict[str, str]) -> None:
    """Validate either multi-tenant cell mode (LIWAN_TELEPHONY_TENANTS_FILE) or single-company cell mode."""
    tenants_file = env.get(TENANTS_FILE, '')
    if tenants_file:
        pattern(env, TENANTS_FILE, ABS_PATH, 'an absolute file path without whitespace')
        mixed = [name for name in SINGLE_TENANT_EXCLUSIVE if env.get(name)]
        if mixed:
            raise RenderError(
                f'{TENANTS_FILE} cannot be combined with single-tenant variables: {", ".join(mixed)}',
            )
        return
    missing = [name for name in SINGLE_TENANT_REQUIRED if not env.get(name)]
    keys_file = env.get(KEYS_FILE, '')
    if keys_file:
        pattern(env, KEYS_FILE, ABS_PATH, 'an absolute file path without whitespace')
        mixed_keys = [name for name in SINGLE_TENANT_DIRECT_KEYS if env.get(name)]
        if mixed_keys:
            raise RenderError(f'{KEYS_FILE} cannot be combined with {", ".join(mixed_keys)}')
    else:
        missing.extend(name for name in SINGLE_TENANT_DIRECT_KEYS if not env.get(name))
    if missing:
        raise RenderError(
            f'single-company cell mode requires {", ".join(missing)} (or set {TENANTS_FILE} for a multi-tenant cell)',
        )
    pattern(env, 'LIWAN_TELEPHONY_DATABASE', DATABASE_NAME,
            'a database name: a letter, then lowercase letters, digits or underscore')
    pattern(env, 'LIWAN_TELEPHONY_HOST_NAME', HOSTNAME, 'a lowercase host name')
    pattern(env, 'LIWAN_TELEPHONY_SIP_DNS_NAME', HOSTNAME, 'a lowercase host name')
    pattern(env, 'LIWAN_TELEPHONY_EVENTS_URL', HTTP_URL, 'an http:// or https:// URL without whitespace')


def validate(env: dict[str, str], toggles: dict[str, bool]) -> None:
    """Every fact the cell writes, checked before a byte is rendered."""
    check_values(env)
    pattern(env, 'LIWAN_TELEPHONY_CELL_ID', CELL_ID, 'a lowercase tag of 1 to 32 letters, digits or hyphens')
    validate_sound(env, 'LIWAN_TELEPHONY_UNAVAILABLE_SOUND')
    validate_sound(env, 'LIWAN_TELEPHONY_RECORDING_ANNOUNCE_SOUND')
    optional_boolean(env, INTERNATIONAL_CALLS)
    address = required(env, 'LIWAN_TELEPHONY_STATIC_ADDRESS')
    try:
        ipaddress.IPv4Address(address)
    except ValueError:
        raise RenderError(f'LIWAN_TELEPHONY_STATIC_ADDRESS must be an IPv4 address, not {address!r}') from None
    sessions_name, _default, low, high = MAX_SESSIONS
    integer(env, sessions_name, low, high)
    integer(env, 'LIWAN_TELEPHONY_RECORDINGS_MIN_FREE_BYTES', 0, 1 << 50)
    integer(env, 'LIWAN_TELEPHONY_RECONCILE_SECONDS', 30, 86400)
    integer(env, 'LIWAN_TELEPHONY_TURN_USER_QUOTA', 1, 64)
    integer(env, 'LIWAN_TELEPHONY_TURN_TOTAL_QUOTA', 1, 10000)
    integer(env, 'LIWAN_TELEPHONY_TURN_MAX_BPS', 0, 1000000000)
    for name, (_default, limit_low, limit_high) in OUTBOUND_LIMITS.items():
        integer(env, name, limit_low, limit_high)
    if int(env['LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS_PER_EXTENSION']) > int(env['LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS']):
        msg = 'LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS_PER_EXTENSION must not exceed LIWAN_TELEPHONY_OUTBOUND_MAX_CALLS'
        raise RenderError(msg)
    session_seconds = optional_integer(env, 'LIWAN_TELEPHONY_SESSION_SECONDS', 120, 30, 120)
    overlap_seconds = optional_integer(env, 'LIWAN_TELEPHONY_SESSION_OVERLAP_SECONDS', 30, 0, 60)
    if overlap_seconds >= session_seconds:
        raise RenderError(
            f'LIWAN_TELEPHONY_SESSION_OVERLAP_SECONDS ({overlap_seconds}) must be less than '
            f'LIWAN_TELEPHONY_SESSION_SECONDS ({session_seconds})',
        )
    if env.get('LIWAN_TELEPHONY_STUN_URL'):
        pattern(env, 'LIWAN_TELEPHONY_STUN_URL', STUN_URL, 'a stun: or stuns: URL without whitespace')
    if env.get('LIWAN_TELEPHONY_TURN_URL'):
        pattern(env, 'LIWAN_TELEPHONY_TURN_URL', TURN_URL, 'a turn: or turns: URL without whitespace')
    check_ranges(env)
    validate_sip_tls(env, toggles)
    if toggles['LIWAN_TELEPHONY_TURN_PUBLISHED'] and not optional_boolean(env, ADDRESS_DEDICATED):
        raise RenderError(
            f'{ADDRESS_DEDICATED} must be true when LIWAN_TELEPHONY_TURN_PUBLISHED is true: a TURN relay '
            'can reach every port of LIWAN_TELEPHONY_STATIC_ADDRESS, so that address must belong to this cell alone',
        )
    secret_length = len(required(env, 'LIWAN_TELEPHONY_TURN_SECRET'))
    if secret_length < 32:
        raise RenderError(f'LIWAN_TELEPHONY_TURN_SECRET must be at least 32 characters, not {secret_length}')
    if not CELL_DB_PASSWORD.fullmatch(required(env, 'LIWAN_TELEPHONY_CELL_DB_PASSWORD')):
        msg = (
            'LIWAN_TELEPHONY_CELL_DB_PASSWORD must use only URI-safe unreserved characters '
            '(letters, digits, ".", "_", "~", "-")'
        )
        raise RenderError(msg)
    validate_tenant_mode(env)
    validate_recording_s3(env)
    for name in SECRETS:
        if env.get(name) and re.search(r'[\s\x00-\x1f\x7f]', env[name]):
            raise RenderError(f'{name} must not contain whitespace or control characters')


def package_files(env: dict[str, str]) -> dict[str, str]:
    """Every rendered file of the cell package, or a refusal naming the env variable and never its value."""
    check_values(env)
    env = with_defaults(env)
    toggles = toggles_of(env)
    rendered = {
        target: render_template((PACKAGE / source).read_text(encoding='utf-8'), toggles)
        for target, source in TEMPLATES
    }
    missing = sorted(name for name in required_variables(rendered) if not env.get(name))
    if missing:
        raise RenderError(f'the env file lacks {", ".join(missing)}')
    validate(env, toggles)
    values = placeholder_values(env)
    files = {target: substitute(target, text, values) for target, text in rendered.items()}
    for target, source in STATIC_FILES:
        files[target] = (PACKAGE / source).read_text(encoding='utf-8')
    return files


def write_file(path: Path, text: str) -> None:
    """Write a rendered file at mode 0644 inside a 0700 directory so non-root uid 10002 can read it."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
    with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
        handle.write(text)
    path.chmod(FILE_MODE)


def write_package(out: Path, files: dict[str, str], force: bool) -> list[Path]:
    """Write the cell package into ``out``; an existing non-empty directory is refused unless ``force`` is set."""
    if out.exists() and not out.is_dir():
        raise RenderError(f'{out} exists and is not a directory')
    if out.is_dir() and any(out.iterdir()) and not force:
        raise RenderError(f'{out} is not empty: pass --force to overwrite the package files')
    if not out.is_dir():
        out.mkdir(parents=True)
    out.chmod(DIRECTORY_MODE)
    written = []
    for target, text in files.items():
        path = out / target
        if path.parent != out:
            path.parent.mkdir(parents=True, exist_ok=True)
            current = path.parent
            while current != out:
                current.chmod(SUBDIRECTORY_MODE)
                current = current.parent
        write_file(path, text)
        written.append(path)
    for target in STATIC_DIRECTORIES:
        path = out / target
        path.mkdir(parents=True, exist_ok=True)
        path.chmod(SUBDIRECTORY_MODE)
    return written


def main(argv: list[str]) -> int:
    env_file = out = None
    force = False
    arguments = iter(argv)
    for argument in arguments:
        if argument == '--force':
            force = True
            continue
        value = next(arguments, None)
        if value is None or argument not in ('--env', '--out'):
            sys.stderr.write(USAGE)
            return EXIT_USAGE
        if argument == '--env':
            env_file = Path(value)
        else:
            out = Path(value)
    if env_file is None or out is None:
        sys.stderr.write(USAGE)
        return EXIT_USAGE
    try:
        files = package_files(read_env(env_file))
    except RenderError as error:
        sys.stderr.write(f'render: {error}\n')
        return 1
    except OSError as error:
        sys.stderr.write(f'render: {error.filename or env_file}: {error.strerror}\n')
        return 1
    try:
        written = write_package(out, files, force)
    except (RenderError, OSError) as error:
        sys.stderr.write(f'render: {error}\n')
        return 1
    for path in written:
        sys.stdout.write(f'render: wrote {path}\n')
    sys.stdout.write(f'render: {len(written)} files written to {out}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
