# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Disposable 24-hour demo lifecycle effect: clone, rotate_credentials, extend, drop.

Strictly regex-locked to ``^liwan_demo_[a-f0-9]{12}$`` databases and matching
``demo-<12hex>.<domainSuffix>`` hosts so it can never address a customer tenant
(``liwan_scratch_*``), a sealed template (``liwan_demo_template_*``), or a system
database. Separate from ``tenant_drop_effect``'s 72-hour deletion ledger; ``drop``
verifies ``liwan_tenant_profile.is_demo = true`` as the non-superuser ``odoo`` role
before dropping.

JSON stdin/stdout through ``effect_gate`` (local scope). Never acquires
``runtime-gate`` (a crashed demo action never blocks paying tenants), refuses
``runtime_busy`` while ``runtime-gate`` exists, names every one-off container with
``-effect-demo-`` so ``release.py``'s ``drain_worker`` observes it, and never echoes
stdout, stderr, passwords, or device tokens on error.

A missing golden template is built lazily from the sealed base template, one build at a time (an advisory
lock in the state directory), and a missing base template is refused: the paying tenants' ``liwan_template_*``
is built only by the release command and the provision effect. The build writes ``{"progress":true}`` lines so
the gate and the worker see a running effect.
"""
from __future__ import annotations

from contextlib import contextmanager, suppress
from datetime import datetime
import errno
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import uuid

from deploy.release import demo_template, tenant_template
from deploy.release.databases import literal
from deploy.release.tenant_postgres import (
    ODOO_RUNTIME_ROLE, POSTGRES_ADMIN_ROLE, identifier, session_role,
)
from deploy.release.tenant_template import TemplateError
from tools import catalog_check, oca_addons
from tools.shared_saas_lifecycle import tenant_drop_files
from tools.shared_saas_lifecycle.odoo_effect import (
    EffectError, GATE_NAME, MAX_OUTPUT, ignore_termination, no_symlink,
)

ROOT = Path(__file__).resolve().parents[2]

ACTIONS = ('clone', 'rotate_credentials', 'extend', 'drop')
SENTINEL = 'LIWAN_DEMO_EFFECT:'
DEMO_DATABASE_RE = re.compile(r'^liwan_demo_([a-f0-9]{12})$')
DEMO_HOST_RE = re.compile(
    r'^demo-([a-f0-9]{12})\.([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+)$',
)
DEMO_EXPIRES_AT_RE = re.compile(
    r'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z$',
)
DOMAIN_SUFFIX_RE = re.compile(r'^[a-z0-9-]+(?:\.[a-z0-9-]+)+$')
PROJECT_NAME_RE = re.compile(r'^liwan-(?:saas|shared)-[a-z0-9-]{3,48}$')
CONFIG_KEYS = frozenset({'schemaVersion', 'projectName', 'composeFile', 'envFile', 'stateDir', 'domainSuffix'})
OPTIONAL_CONFIG_KEYS = frozenset({'aiEgressDir'})
PSQL_FLAGS = ('-X', '-q', '-At', '-v', 'ON_ERROR_STOP=1')
DEMO_VERIFY_SQL = 'SELECT count(*) FROM liwan_tenant_profile WHERE is_demo = true'

SHELL_TIMEOUT_SECONDS = 180
FILES_TIMEOUT_SECONDS = 300
COMMAND_TIMEOUT_SECONDS = 90
TERMINATION_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
# A lazy golden-template build holds this advisory lock (the kernel drops it when the effect dies). A waiter gives up
# after one full build, and writes a progress line each poll so the gate's silence limit never ends a waiting effect.
TEMPLATE_LOCK_NAME = 'demo-template.lock'
TEMPLATE_LOCK_POLL_SECONDS = 10
PROGRESS_LINE = '{"progress":true}'

ERROR_CODES = frozenset({
    'input_invalid',
    'runtime_invalid',
    'runtime_busy',
    'operation_unavailable',
    'demo_database_invalid',
    'demo_host_invalid',
    'demo_expires_at_invalid',
    'demo_database_exists',
    'demo_database_missing',
    'demo_expired',
    'demo_not_a_demo',
    'demo_drop_refused_not_demo',
    'demo_template_failed',
    'demo_identity_failed',
    'demo_command_failed',
    'demo_command_timeout',
    'demo_script_failed',
    'authority_lost',
})


class DemoEffectError(EffectError):
    """A refusal or failure carrying only a closed, non-secret error code."""


def validate_demo_database(value) -> tuple[str, str]:
    if not isinstance(value, str):
        raise DemoEffectError('demo_database_invalid')
    match = DEMO_DATABASE_RE.fullmatch(value)
    if not match:
        raise DemoEffectError('demo_database_invalid')
    return value, match.group(1)


def validate_demo_host(host, hex12: str, domain_suffix: str) -> str:
    if not isinstance(host, str) or not DEMO_HOST_RE.fullmatch(host) or host != f'demo-{hex12}.{domain_suffix}':
        raise DemoEffectError('demo_host_invalid')
    return host


def validate_expires_at(value) -> str:
    if not isinstance(value, str) or not DEMO_EXPIRES_AT_RE.fullmatch(value):
        raise DemoEffectError('demo_expires_at_invalid')
    try:
        datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise DemoEffectError('demo_expires_at_invalid') from None
    return value


def _validate_optional_email(value) -> str:
    if (not isinstance(value, str) or not 3 <= len(value) <= 254 or value != value.strip()
            or any(ord(c) < 32 or ord(c) == 127 or c.isspace() for c in value) or value.count('@') != 1):
        raise DemoEffectError('input_invalid')
    local, domain = value.split('@', 1)
    if not local or not domain or '.' not in domain or domain.startswith('.') or domain.endswith('.') or '..' in domain:
        raise DemoEffectError('input_invalid')
    return value


def _validate_optional_display_name(value) -> str:
    if (not isinstance(value, str) or not 1 <= len(value) <= 120 or not value.strip()
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise DemoEffectError('input_invalid')
    return value


def validate_config(config) -> dict:
    keys = set(config) if isinstance(config, dict) else set()
    if (not CONFIG_KEYS <= keys or keys - CONFIG_KEYS - OPTIONAL_CONFIG_KEYS
            or config.get('schemaVersion') != 1
            or not isinstance(config.get('projectName'), str)
            or not PROJECT_NAME_RE.fullmatch(config['projectName'])
            or not isinstance(config.get('domainSuffix'), str)
            or not DOMAIN_SUFFIX_RE.fullmatch(config['domainSuffix'])):
        raise DemoEffectError('runtime_invalid')
    for key in ('composeFile', 'envFile', 'stateDir', 'aiEgressDir'):
        if key in config:
            if not isinstance(config[key], str):
                raise DemoEffectError('runtime_invalid')
            try:
                no_symlink(config[key])
            except EffectError:
                raise DemoEffectError('runtime_invalid') from None
    return config


def validate_request(request) -> dict:
    if not isinstance(request, dict):
        raise DemoEffectError('input_invalid')
    action = request.get('action')
    if action not in ACTIONS:
        raise DemoEffectError('operation_unavailable')
    config = validate_config(request.get('config'))
    _database, hex12 = validate_demo_database(request.get('database'))
    keys = set(request)
    if action == 'clone':
        required = {'action', 'database', 'host', 'expires_at', 'config'}
        optional = {'login', 'admin_name', 'company_name'}
        if not required <= keys or keys - required - optional:
            raise DemoEffectError('input_invalid')
        validate_demo_host(request.get('host'), hex12, config['domainSuffix'])
        validate_expires_at(request.get('expires_at'))
        if 'login' in request:
            _validate_optional_email(request['login'])
        if 'admin_name' in request:
            _validate_optional_display_name(request['admin_name'])
        if 'company_name' in request:
            _validate_optional_display_name(request['company_name'])
    elif action == 'extend':
        if keys != {'action', 'database', 'expires_at', 'config'}:
            raise DemoEffectError('input_invalid')
        validate_expires_at(request.get('expires_at'))
    else:
        if keys != {'action', 'database', 'config'}:
            raise DemoEffectError('input_invalid')
    return request


def resolve_release_modules(root: Path = ROOT) -> list[str]:
    current = catalog_check.current_release(root)
    if current is None or not current[1]:
        raise DemoEffectError('demo_template_failed')
    return list(current[1])


def filestore_request_id(database: str) -> str:
    """Deterministic UUIDv5 per demo database so crash/retry resumes the same `<db>.deleting-<id>` rename."""
    validate_demo_database(database)
    return str(uuid.uuid5(uuid.NAMESPACE_OID, f'liwan-demo-filestore:{database}'))


def demo_drop_sql(database: str) -> str:
    """Fence PUBLIC, odoo and liwan_ai, terminate active backends, and drop a verified demo database."""
    validate_demo_database(database)
    db = identifier(database)
    return (
        f'ALTER DATABASE {db} ALLOW_CONNECTIONS false;\n'
        f'REVOKE CONNECT ON DATABASE {db} FROM PUBLIC;\n'
        f'REVOKE CONNECT ON DATABASE {db} FROM {identifier(ODOO_RUNTIME_ROLE)};\n'
        'DO $$\n'
        'BEGIN\n'
        f'    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = {literal(demo_template.AI_ROLE)}) THEN\n'
        f"        EXECUTE format('REVOKE CONNECT ON DATABASE %I FROM %I', {literal(database)}, {literal(demo_template.AI_ROLE)});\n"
        '    END IF;\n'
        'END $$;\n'
        f'SELECT pg_terminate_backend(pid, {tenant_template.TERMINATE_WAIT_MS}) FROM pg_stat_activity '
        f'WHERE datname = {literal(database)} AND pid <> pg_backend_pid();\n'
        f'DROP DATABASE IF EXISTS {db} WITH (FORCE);\n'
    )


def build_bootstrap(script: str) -> str:
    """Static Odoo shell bootstrap reading JSON values from stdin only (never argv, env, or source interpolation)."""
    return '''import json, logging, runpy, sys
logging.disable(logging.CRITICAL)
values = json.loads(sys.stdin.read(65537))
launcher = runpy.run_path('/opt/liwan/odoo_secure.py')
root, forwarded = launcher['_parse_args'](sys.argv[1:])
sys.argv = ['/opt/liwan/odoo_secure.py', *forwarded]
cli_main = launcher['_load_odoo_cli'](root)
from odoo.cli.shell import Shell
script = ''' + repr(script) + '''
def demo_console(self, local_vars):
    local_vars['values'] = values
    exec(script, local_vars)
Shell.console = demo_console
cli_main()
'''


def build_clone_script() -> str:
    """Static Odoo shell script: regenerate identity, bind demo profile/origin, set fresh credentials & device."""
    return '''import json
import secrets
from datetime import datetime, timezone
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

class Refusal(Exception):
    pass

password = None
raw_device = None
result = {'error_code': 'demo_script_failed'}
try:
    if env.cr.dbname != values['database'] or not env.su or env.uid != 1:
        raise Refusal('demo_script_failed')
    parameters = env['ir.config_parameter']
    inherited = [parameters.get_param(key) for key in values['identity_parameters']]
    parameters.init(force=True)
    tokens = []
    for model, field in values['identity_record_tokens']:
        if model not in env:
            continue
        for record in env[model].with_context(active_test=False).search([]):
            inherited.append(record[field])
            record[field] = env[model].default_get([field])[field]
            tokens.append(record[field])
    env.flush_all()
    fresh = [parameters.get_param(key) for key in values['identity_parameters']] + tokens
    if not (all(fresh) and len(fresh) == len(inherited) and all(new != old for new, old in zip(fresh, inherited))):
        raise Refusal('demo_identity_failed')
    expires_at = (
        datetime.fromisoformat(values['expires_at'].replace('Z', '+00:00'))
        .astimezone(timezone.utc)
        .replace(tzinfo=None)
    )
    if expires_at <= datetime.now(timezone.utc).replace(tzinfo=None):
        raise Refusal('demo_expires_at_invalid')
    profiles = env['liwan.tenant.profile'].search([], limit=2)
    if len(profiles) != 1:
        raise Refusal('demo_not_a_demo')
    profile = profiles._liwan_lock()
    if profile.commercial_mode != 'saas' or profile.entitlement_source != 'control_plane':
        raise Refusal('demo_not_a_demo')
    operator = profile.with_context(**{OPERATOR_CONTEXT: True})
    operator.env['liwan.entitlement.service']._liwan_assert_operator()
    operator.write({'is_demo': True, 'demo_expires_at': expires_at})
    operator._liwan_set_public_origin(values['host'])
    admin = env.ref('base.user_admin', raise_if_not_found=False)
    if (not admin or not admin.exists() or admin.id == 1 or not admin.active
            or admin.share or admin.has_group('liwan_core.group_vendor_support')):
        raise Refusal('demo_script_failed')
    password = secrets.token_urlsafe(32)
    admin_vals = {'password': password}
    if values.get('login'):
        admin_vals['login'] = values['login']
        admin_vals['email'] = values['login']
    if values.get('admin_name'):
        admin_vals['name'] = values['admin_name']
    admin.with_context(**{OPERATOR_CONTEXT: True}).write(admin_vals)
    if values.get('company_name') and profile.root_company_id:
        profile.root_company_id.with_context(**{OPERATOR_CONTEXT: True}).write({'name': values['company_name']})
    devices = env['liwan.login.device']
    devices._liwan_revoke_user(admin)
    device, raw_device = devices._liwan_issue(admin, 'demo')
    if not isinstance(raw_device, str) or not raw_device:
        raise Refusal('demo_script_failed')
    if device.expires_at > expires_at:
        device.write({'expires_at': expires_at})
    env.flush_all()
    env.cr.commit()
    env.registry.signal_changes()
    result = {
        'database': values['database'],
        'host': values['host'],
        'expires_at': values['expires_at'],
        'login': admin.login,
        'password': password,
        'device_token': raw_device,
    }
except Refusal as exc:
    env.cr.rollback()
    result = {'error_code': str(exc)}
except Exception:
    env.cr.rollback()
    result = {'error_code': 'demo_script_failed'}
finally:
    password = None
    raw_device = None
    values.clear()
print('LIWAN_DEMO_EFFECT:' + json.dumps(result, separators=(',', ':')))
'''


def build_rotate_script() -> str:
    """Static Odoo shell script: rotate demo admin password and remember-device token for an active demo."""
    return '''import json
import secrets
from odoo import fields
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

class Refusal(Exception):
    pass

password = None
raw_device = None
result = {'error_code': 'demo_script_failed'}
try:
    if env.cr.dbname != values['database'] or not env.su or env.uid != 1:
        raise Refusal('demo_script_failed')
    profiles = env['liwan.tenant.profile'].search([], limit=2)
    if len(profiles) != 1:
        raise Refusal('demo_not_a_demo')
    profile = profiles._liwan_lock()
    if profile.commercial_mode != 'saas' or profile.entitlement_source != 'control_plane' or profile.is_demo is not True:
        raise Refusal('demo_not_a_demo')
    if not profile.demo_expires_at or profile.demo_expires_at <= fields.Datetime.now():
        raise Refusal('demo_expired')
    admin = env.ref('base.user_admin', raise_if_not_found=False)
    if (not admin or not admin.exists() or admin.id == 1 or not admin.active
            or admin.share or admin.has_group('liwan_core.group_vendor_support')):
        raise Refusal('demo_script_failed')
    operator = admin.with_context(**{OPERATOR_CONTEXT: True})
    operator.env['liwan.entitlement.service']._liwan_assert_operator()
    password = secrets.token_urlsafe(32)
    operator.write({'password': password})
    devices = env['liwan.login.device']
    devices._liwan_revoke_user(admin)
    device, raw_device = devices._liwan_issue(admin, 'demo')
    if not isinstance(raw_device, str) or not raw_device:
        raise Refusal('demo_script_failed')
    if device.expires_at > profile.demo_expires_at:
        device.write({'expires_at': profile.demo_expires_at})
    env.flush_all()
    env.cr.commit()
    env.registry.signal_changes()
    result = {
        'database': values['database'],
        'login': admin.login,
        'password': password,
        'device_token': raw_device,
    }
except Refusal as exc:
    env.cr.rollback()
    result = {'error_code': str(exc)}
except Exception:
    env.cr.rollback()
    result = {'error_code': 'demo_script_failed'}
finally:
    password = None
    raw_device = None
    values.clear()
print('LIWAN_DEMO_EFFECT:' + json.dumps(result, separators=(',', ':')))
'''


def build_extend_script() -> str:
    """Static Odoo shell script: move demo_expires_at forward and extend unrevoked demo devices."""
    return '''import json
from datetime import datetime, timezone
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

class Refusal(Exception):
    pass

result = {'error_code': 'demo_script_failed'}
try:
    if env.cr.dbname != values['database'] or not env.su or env.uid != 1:
        raise Refusal('demo_script_failed')
    new_expires_at = (
        datetime.fromisoformat(values['expires_at'].replace('Z', '+00:00'))
        .astimezone(timezone.utc)
        .replace(tzinfo=None)
    )
    if new_expires_at <= datetime.now(timezone.utc).replace(tzinfo=None):
        raise Refusal('demo_expires_at_invalid')
    profiles = env['liwan.tenant.profile'].search([], limit=2)
    if len(profiles) != 1:
        raise Refusal('demo_not_a_demo')
    profile = profiles._liwan_lock()
    if profile.commercial_mode != 'saas' or profile.entitlement_source != 'control_plane' or profile.is_demo is not True:
        raise Refusal('demo_not_a_demo')
    operator = profile.with_context(**{OPERATOR_CONTEXT: True})
    operator.env['liwan.entitlement.service']._liwan_assert_operator()
    operator.write({'demo_expires_at': new_expires_at})
    admin = env.ref('base.user_admin', raise_if_not_found=False)
    if admin and admin.exists():
        devices = env['liwan.login.device'].search([
            ('user_id', '=', admin.id),
            ('revoked_at', '=', False),
            ('expires_at', '<', new_expires_at),
        ])
        if devices:
            devices.write({'expires_at': new_expires_at})
    env.flush_all()
    env.cr.commit()
    env.registry.signal_changes()
    result = {
        'database': values['database'],
        'expires_at': values['expires_at'],
    }
except Refusal as exc:
    env.cr.rollback()
    result = {'error_code': str(exc)}
except Exception:
    env.cr.rollback()
    result = {'error_code': 'demo_script_failed'}
finally:
    values.clear()
print('LIWAN_DEMO_EFFECT:' + json.dumps(result, separators=(',', ':')))
'''


def _parse_sentinel(stdout: str) -> dict:
    """Extract the single JSON sentinel line without ever echoing stdout on refusal."""
    try:
        if not isinstance(stdout, str) or len(stdout.encode('utf-8')) > MAX_OUTPUT:
            raise ValueError()
        rows = [line[len(SENTINEL):] for line in stdout.splitlines() if line.startswith(SENTINEL)]
        if len(rows) != 1 or stdout.count(SENTINEL) != 1:
            raise ValueError()
        value = json.loads(rows[0])
        if not isinstance(value, dict):
            raise ValueError()
        if set(value) == {'error_code'}:
            code = value['error_code']
            raise DemoEffectError(code if isinstance(code, str) and code in ERROR_CODES else 'demo_script_failed')
        return value
    except DemoEffectError:
        raise
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise DemoEffectError('demo_script_failed') from None


def _non_empty_str(value) -> bool:
    return isinstance(value, str) and bool(value)


def parse_clone_output(stdout: str, database: str, host: str, expires_at: str, expected_login: str | None = None) -> dict:
    value = _parse_sentinel(stdout)
    expected = {'database', 'host', 'expires_at', 'login', 'password', 'device_token'}
    if (set(value) != expected or value['database'] != database or value['host'] != host
            or value['expires_at'] != expires_at
            or not all(_non_empty_str(value[key]) for key in ('login', 'password', 'device_token'))):
        raise DemoEffectError('demo_script_failed')
    if expected_login is not None and value['login'] != expected_login:
        raise DemoEffectError('demo_script_failed')
    return value


def parse_rotate_output(stdout: str, database: str) -> dict:
    value = _parse_sentinel(stdout)
    expected = {'database', 'login', 'password', 'device_token'}
    if (set(value) != expected or value['database'] != database
            or not all(_non_empty_str(value[key]) for key in ('login', 'password', 'device_token'))):
        raise DemoEffectError('demo_script_failed')
    return value


def parse_extend_output(stdout: str, database: str, expires_at: str) -> dict:
    value = _parse_sentinel(stdout)
    if set(value) != {'database', 'expires_at'} or value['database'] != database or value['expires_at'] != expires_at:
        raise DemoEffectError('demo_script_failed')
    return value


class ComposeRunner:
    """Runs PostgreSQL, filestore and one-shot Odoo shell commands for the shared Compose project."""

    def __init__(
        self, config: dict, *, resolve_modules=resolve_release_modules, templates_cls=demo_template.DemoTemplates,
        progress=lambda: None,
    ):
        self.config = validate_config(config)
        self.progress = progress
        self.project = self.config['projectName']
        self.state_dir = Path(self.config['stateDir'])
        self.base = [
            'docker', 'compose', '--project-name', self.project,
            '--env-file', self.config['envFile'], '--file', self.config['composeFile'],
        ]
        self.resolve_modules = resolve_modules
        self.templates = templates_cls(self.base, self._template_run)
        self.current_container: str | None = None
        self.child: subprocess.Popen | None = None

    def _template_run(self, args: list[str], *, stdin: str = '', timeout: int = COMMAND_TIMEOUT_SECONDS) -> str:
        """Track any one-shot template-build container on ``self.current_container`` so ``cancel()`` kills it."""
        self.progress()
        container = None
        if 'run' in args and '--name' in args:
            idx = args.index('--name')
            if idx + 1 < len(args):
                container = args[idx + 1]
        previous = self.current_container
        if container is not None:
            self.current_container = container
        try:
            return self.command(args, stdin=stdin, timeout=timeout, stdout_only=True)
        finally:
            self.current_container = previous

    def command(self, args: list[str], *, stdin: str = '', timeout: int = COMMAND_TIMEOUT_SECONDS, stdout_only: bool = True) -> str:
        tail = bytearray()
        stderr = subprocess.DEVNULL if stdout_only else subprocess.STDOUT
        try:
            self.child = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr)
        except OSError:
            raise DemoEffectError('demo_command_failed') from None
        child = self.child

        def drain():
            while True:
                chunk = child.stdout.read(8192)
                if not chunk:
                    return
                tail.extend(chunk)
                if len(tail) > MAX_OUTPUT:
                    del tail[:-MAX_OUTPUT]

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()

        def feed():
            try:
                child.stdin.write(stdin.encode('utf-8'))
            except OSError:
                pass
            finally:
                with suppress(OSError):
                    child.stdin.close()

        writer = threading.Thread(target=feed, daemon=True)
        writer.start()
        try:
            child.wait(timeout=timeout)
            reader.join(timeout=5)
            writer.join(timeout=5)
            if child.returncode != 0 or reader.is_alive():
                raise DemoEffectError('demo_command_failed')
            return bytes(tail).decode('utf-8', errors='replace')
        except subprocess.TimeoutExpired:
            self.cancel()
            writer.join(timeout=5)
            raise DemoEffectError('demo_command_timeout') from None
        finally:
            with suppress(OSError):
                child.stdout.close()
            self.child = None

    def cancel(self) -> None:
        if self.current_container:
            for action in (['kill'], ['rm', '--force']):
                with suppress(OSError, subprocess.TimeoutExpired):
                    subprocess.run(
                        ['docker', *action, self.current_container],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=False,
                    )
        if self.child and self.child.poll() is None:
            with suppress(OSError):
                self.child.kill()
            with suppress(OSError, subprocess.TimeoutExpired):
                self.child.wait(timeout=10)

    def check_runtime_gate(self) -> None:
        gate = self.state_dir / GATE_NAME
        if gate.exists() or gate.is_symlink():
            raise DemoEffectError('runtime_busy')

    def psql_query(self, database: str, sql: str) -> str:
        role = session_role(database)
        return self.command(
            self.base + ['exec', '-T', '-e', 'PGCLIENTENCODING=UTF8', 'db', 'psql', '-U', role, '-d', database, *PSQL_FLAGS, '-c', sql],
            timeout=COMMAND_TIMEOUT_SECONDS, stdout_only=True,
        ).strip()

    def psql_admin(self, sql: str, *, timeout: int = COMMAND_TIMEOUT_SECONDS) -> None:
        self.command(
            self.base + ['exec', '-T', 'db', 'psql', '-U', POSTGRES_ADMIN_ROLE, '-d', 'postgres', '-v', 'ON_ERROR_STOP=1', '-q'],
            stdin=sql, timeout=timeout, stdout_only=True,
        )

    def database_exists(self, database: str) -> bool:
        validate_demo_database(database)
        result = self.psql_query('postgres', f'SELECT count(*) FROM pg_database WHERE datname = {literal(database)}')
        if result not in ('0', '1'):
            raise DemoEffectError('demo_command_failed')
        return result == '1'

    def database_allows_connections(self, database: str) -> str:
        """Returns '' when absent, 't' when open, 'f' when closed."""
        validate_demo_database(database)
        result = self.psql_query('postgres', f'SELECT datallowconn FROM pg_database WHERE datname = {literal(database)}')
        if result not in ('', 't', 'f'):
            raise DemoEffectError('demo_command_failed')
        return result

    def verify_is_demo_database(self, database: str) -> None:
        """Defense-in-depth guard: connect as the non-superuser ``odoo`` role and require ``is_demo = true``."""
        validate_demo_database(database)
        try:
            count = self.psql_query(database, DEMO_VERIFY_SQL)
        except DemoEffectError:
            raise DemoEffectError('demo_drop_refused_not_demo') from None
        if count != '1':
            raise DemoEffectError('demo_drop_refused_not_demo')

    def copy_filestore(self, template_name: str, database: str) -> None:
        script = tenant_template.copy_filestore_script(template_name, database)
        self.command(
            self.base + ['exec', '-T', 'odoo', '/opt/venv/bin/python', '-c', script],
            timeout=COMMAND_TIMEOUT_SECONDS, stdout_only=True,
        )

    def remove_filestore(self, database: str) -> dict:
        validate_demo_database(database)
        source = Path(tenant_drop_files.__file__).read_text(encoding='utf-8')
        payload = tenant_drop_files.filestore_payload(
            tenant_drop_files.CONTAINER_DATA_DIR, database, filestore_request_id(database), False,
        )
        raw = self.command(
            self.base + ['exec', '-T', 'odoo', '/opt/venv/bin/python', '-c', source],
            stdin=json.dumps(payload, separators=(',', ':')),
            timeout=FILES_TIMEOUT_SECONDS, stdout_only=True,
        )
        try:
            parsed = json.loads(raw)
        except ValueError:
            raise DemoEffectError('demo_command_failed') from None
        if not isinstance(parsed, dict) or 'refused' in parsed or parsed.get('state') not in ('absent', 'removed', 'resumed'):
            raise DemoEffectError('demo_command_failed')
        return parsed

    def ensure_demo_template(self, hex12: str) -> str:
        modules = self.resolve_modules()
        classifications = self.ensure_classifications_dir()
        prefix = f'{self.project}-effect-demo-tpl-{hex12}-{secrets.token_hex(4)}'
        with self.template_lock():
            # ``ensure`` looks for the sealed template first, so a caller that waited finds the finished one and never
            # drops the build of the caller that held the lock.
            try:
                template_name, _ = self.templates.ensure(
                    modules, project=self.project, classification_dir=classifications, container_prefix=prefix,
                    build_base=False,
                )
            except TemplateError:
                raise DemoEffectError('demo_template_failed') from None
        return template_name

    @contextmanager
    def template_lock(self):
        """One lazy template build at a time: both builds drop ``<name>_build`` first and seal it by name, so a second
        one would drop the first one's build and the first would then seal the second one's unseeded database."""
        try:
            path = no_symlink(self.state_dir / TEMPLATE_LOCK_NAME)
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        except (EffectError, OSError):
            raise DemoEffectError('runtime_invalid') from None
        try:
            deadline = time.monotonic() + demo_template.DEMO_BUILD_WORST_CASE_SECONDS
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError as error:
                    if error.errno not in (errno.EAGAIN, errno.EACCES):
                        raise DemoEffectError('runtime_invalid') from None
                if time.monotonic() >= deadline:
                    raise DemoEffectError('demo_template_failed')
                self.progress()
                time.sleep(TEMPLATE_LOCK_POLL_SECONDS)
            yield
        finally:
            os.close(fd)

    def ensure_classifications_dir(self) -> Path:
        entry = self.state_dir / 'classifications'
        if not entry.exists() and not entry.is_symlink():
            entry.mkdir(mode=0o755)
            entry.chmod(0o755)  # mkdir mode is masked by the systemd unit's UMask=0077
        try:
            no_symlink(entry)
        except EffectError:
            raise DemoEffectError('runtime_invalid') from None
        return entry

    def write_classification(self, database: str) -> Path:
        validate_demo_database(database)
        classifications = self.ensure_classifications_dir()
        target = classifications / f'{database}.json'
        if target.is_symlink():
            raise DemoEffectError('runtime_invalid')
        temporary = target.with_name(f'{target.name}.tmp.{secrets.token_hex(4)}')
        temporary.write_text(json.dumps(tenant_template.classification(database)), encoding='utf-8')
        temporary.chmod(0o644)
        os.replace(temporary, target)
        return target

    def remove_classification(self, database: str) -> None:
        validate_demo_database(database)
        classifications = self.state_dir / 'classifications'
        if classifications.is_symlink():
            raise DemoEffectError('runtime_invalid')
        if not classifications.exists():
            return
        try:
            tenant_drop_files.remove_file(classifications, f'{database}.json', False)
        except (tenant_drop_files.FileRefused, OSError):
            raise DemoEffectError('demo_command_failed') from None

    def run_odoo_shell(self, action: str, database: str, hex12: str, script: str, payload: dict) -> str:
        label = action.replace('_', '-')
        self.current_container = f'{self.project}-effect-demo-{label}-{hex12}-{secrets.token_hex(4)}'
        args = self.base + [
            'run', '--rm', '--no-deps', '-T', '--name', self.current_container,
            '-e', f'LIWAN_COMMERCIAL_CONFIG={tenant_template.CLASSIFICATION_MOUNT}/{database}.json',
            '--entrypoint', '/opt/venv/bin/python', 'odoo', '-c', build_bootstrap(script),
            '--odoo-root', '/opt/odoo', 'shell', '-c', '/etc/odoo/odoo.conf',
            '--addons-path=/opt/odoo/addons,/opt/liwan/addons,' + oca_addons.image_path(),
            '--data-dir=/var/lib/odoo',
            '-d', database, '--no-http', '--log-level=critical', '--log-handler=:CRITICAL',
        ]
        try:
            return self.command(
                args, stdin=json.dumps(payload, ensure_ascii=True), timeout=SHELL_TIMEOUT_SECONDS, stdout_only=True,
            )
        finally:
            self.current_container = None


class DemoEffect:
    """Implements the four demo lifecycle actions over an injectable runner."""

    def __init__(self, runner: ComposeRunner):
        self.runner = runner

    def clone(self, request: dict) -> dict:
        self.runner.check_runtime_gate()
        database, hex12 = validate_demo_database(request['database'])
        host = request['host']
        expires_at = request['expires_at']
        template_name = self.runner.ensure_demo_template(hex12)
        # Re-check after lazy template build: another lifecycle effect may have acquired runtime-gate in between.
        self.runner.check_runtime_gate()
        if self.runner.database_exists(database):
            raise DemoEffectError('demo_database_exists')
        self.runner.write_classification(database)
        payload = {
            'database': database,
            'host': host,
            'expires_at': expires_at,
            'identity_parameters': list(tenant_template.IDENTITY_PARAMETERS),
            'identity_record_tokens': [list(pair) for pair in tenant_template.IDENTITY_RECORD_TOKENS],
            'login': request.get('login'),
            'admin_name': request.get('admin_name'),
            'company_name': request.get('company_name'),
        }
        try:
            self.runner.psql_admin(
                demo_template.demo_clone_sql(template_name, database),
                timeout=tenant_template.CLONE_TIMEOUT_SECONDS,
            )
            self.runner.copy_filestore(template_name, database)
            stdout = self.runner.run_odoo_shell('clone', database, hex12, build_clone_script(), payload)
            return parse_clone_output(stdout, database, host, expires_at, expected_login=request.get('login'))
        except Exception:
            # A termination signal during the rollback would raise inside the suppress below and leave the database
            # behind while its filestore and classification are removed; effect_gate's SIGKILL still ends a stuck one.
            ignore_termination()
            with suppress(Exception):
                self.runner.psql_admin(tenant_template.drop_sql(database))
            with suppress(Exception):
                self.runner.remove_filestore(database)
            with suppress(Exception):
                self.runner.remove_classification(database)
            raise

    def rotate_credentials(self, request: dict) -> dict:
        self.runner.check_runtime_gate()
        database, hex12 = validate_demo_database(request['database'])
        if self.runner.database_allows_connections(database) != 't':
            raise DemoEffectError('demo_database_missing')
        stdout = self.runner.run_odoo_shell(
            'rotate_credentials', database, hex12, build_rotate_script(), {'database': database},
        )
        return parse_rotate_output(stdout, database)

    def extend(self, request: dict) -> dict:
        self.runner.check_runtime_gate()
        database, hex12 = validate_demo_database(request['database'])
        expires_at = request['expires_at']
        if self.runner.database_allows_connections(database) != 't':
            raise DemoEffectError('demo_database_missing')
        stdout = self.runner.run_odoo_shell(
            'extend', database, hex12, build_extend_script(), {'database': database, 'expires_at': expires_at},
        )
        return parse_extend_output(stdout, database, expires_at)

    def drop(self, request: dict) -> dict:
        self.runner.check_runtime_gate()
        database, _hex12 = validate_demo_database(request['database'])
        conn_state = self.runner.database_allows_connections(database)
        if conn_state == '':
            database_state = 'absent'
        else:
            if conn_state == 't':
                self.runner.verify_is_demo_database(database)
            self.runner.psql_admin(demo_drop_sql(database))
            if self.runner.database_exists(database):
                raise DemoEffectError('demo_command_failed')
            database_state = 'dropped'
        self.runner.remove_filestore(database)
        self.runner.remove_classification(database)
        return {'database': database, 'dropped': True, 'database_state': database_state}

    def run(self, request: dict) -> dict:
        action = request['action']
        return getattr(self, action)(request)


def execute(request: dict, runner: ComposeRunner | None = None) -> dict:
    validated = validate_request(request)
    effect = DemoEffect(runner or ComposeRunner(validated['config']))
    return effect.run(validated)


def classify_error(error: Exception) -> str:
    if isinstance(error, TemplateError):
        return 'demo_template_failed'
    code = str(error) if isinstance(error, EffectError) else ''
    return code if code in ERROR_CODES else 'demo_script_failed'


def main(stdin=None, stdout=None) -> int:
    out = stdout or sys.stdout
    previous_handlers = {}
    previous_mask = signal.pthread_sigmask(signal.SIG_BLOCK, ())
    runner = None
    try:
        raw = (stdin or sys.stdin).readline(MAX_OUTPUT + 1)
        if len(raw.encode('utf-8')) > MAX_OUTPUT:
            raise DemoEffectError('input_invalid')
        request = validate_request(json.loads(raw))
        runner = ComposeRunner(request['config'], progress=lambda: print(PROGRESS_LINE, file=out, flush=True))

        def terminate(_signum, _frame):
            # Block while switching every termination signal to SIG_IGN, then unblock immediately so subsequent
            # signals (effect_gate + systemd) are dropped right away instead of queuing while blocked on Linux.
            signal.pthread_sigmask(signal.SIG_BLOCK, TERMINATION_SIGNALS)
            for sig in TERMINATION_SIGNALS:
                signal.signal(sig, signal.SIG_IGN)
            signal.pthread_sigmask(signal.SIG_SETMASK, previous_mask)
            runner.cancel()
            raise DemoEffectError('authority_lost')

        for signum in TERMINATION_SIGNALS:
            previous_handlers[signum] = signal.signal(signum, terminate)
        payload = {'result': execute(request, runner)}
        status = 0
    except Exception as error:
        # Never disclose input, stdout, secrets, paths, or raw exception text.
        payload, status = {'error_code': classify_error(error)}, 1
    finally:
        # Unblock before restoring handlers: Linux queues blocked signals under SIG_IGN, so SIG_DFL first delivers them.
        signal.pthread_sigmask(signal.SIG_SETMASK, previous_mask)
        for signum, previous in previous_handlers.items():
            signal.signal(signum, previous)
    print(json.dumps(payload, separators=(',', ':')), file=out, flush=True)
    return status


if __name__ == '__main__':
    sys.exit(main())
