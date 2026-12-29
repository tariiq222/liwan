# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Opt-in scratch Compose first-create runner. JSON stdin/stdout, no shell.

Permanent reservations are never reclaimed automatically, even after lease
expiry. A controller grants every physical stage after fresh authoritative
claim validation. Interrupted attempts can only be independently observed.
"""
from __future__ import annotations
from contextlib import suppress
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import select
import signal
import subprocess
import sys
import threading
from uuid import uuid4

from deploy.backup.tenant_restore import AI_TENANT_SCHEMA
from deploy.backup.errors import NamedRefusalError
from deploy.release.tenant_postgres import ODOO_RUNTIME_ROLE, POSTGRES_ADMIN_ROLE
from deploy.release.tenant_template import AI_SETUP_TIMEOUT_SECONDS, BUILD_CONTAINER_SUFFIX, PASSWORD_CHECK_TIMEOUT_SECONDS, TenantTemplates, classification, identity_script, require_identity

from tools.liwan_cli.managed_verify import ERROR_CODES, VerificationError, build_policy_script, build_snapshot_script, parse_snapshot
from tools.shared_saas_lifecycle.catalog_source import CatalogSourceError, resolve_catalog_path
from tools.shared_saas_lifecycle.effect_schema import (
    FOUNDING_SKIPPABLE, ODOO_EFFECT_MAX_REQUEST, SchemaError, require_founding_execution,
)
from tools.liwan_cli.managed_credentials import build_credentials_script, parse_credentials
from tools.liwan_cli.managed_policy import POLICY_ERROR_CODES, PolicyError, parse_create_policy

from tools.catalog_check import TEST_ONLY_MODULES
from tools.liwan_cli.module_closure import REPO_ADDONS, install_closure

MODULE_ID = re.compile(r'(?:liwan|customer)_[a-z0-9_]+')
# The routed tenant host (`t<id>.<domain suffix>`), the same DNS name the routing registry accepts.
TENANT_HOST = re.compile(r'(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+')
MAX_OUTPUT = 65536
TENANT_DB_ROLE = ODOO_RUNTIME_ROLE  # db_user of the rendered Odoo config (deploy/stack/odoo.conf.template): the grantee, never the role that runs DDL
# System parameter that binds a tenant database to its control-plane tenant. The final deletion of a workspace
# refuses any database whose marker differs from the tenant it was asked to delete.
TENANT_MARKER_PARAMETER = 'liwan.control.tenant_id'
CONTROL_TENANT_ID = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')

class EffectError(ValueError):
    pass


# Usage observations and read-back snapshots: `<project>-effect-<attempt8>-<kind>-<hex>`.
OBSERVE_CONTAINER = re.compile(r'-effect-[a-f0-9]{8}-(?:observe|snapshot|read-admin)-[a-f0-9]+$')


def validate_database(value):
    if not isinstance(value, str) or not re.fullmatch(r'liwan_scratch_[a-f0-9]{32}', value):
        raise EffectError('database_invalid')
    return value


def validate_modules(value):
    """A non-empty list of distinct LiwanOS or customer addons shipped in this repository.

    Which modules a policy installs comes from the trusted catalog; this only refuses
    names that cannot be an addon of this release (including test-only addons), so a new application needs no edit.
    """
    if (not isinstance(value, list) or not value
            or not all(isinstance(name, str) for name in value) or len(set(value)) != len(value)
            or not all(MODULE_ID.fullmatch(name) and name not in TEST_ONLY_MODULES
                       and (REPO_ADDONS / name / '__manifest__.py').is_file() for name in value)):
        raise EffectError('modules_invalid')
    return value


def validate_host(value, domain_suffix):
    if (not isinstance(value, str) or not TENANT_HOST.fullmatch(value)
            or not value.endswith('.' + domain_suffix)):
        raise EffectError('host_invalid')
    return value


def require_new_target(database_exists, filestore_exists):
    if database_exists is not False or filestore_exists is not False:
        raise EffectError('existing_target_refused')


def no_symlink(path):
    path = Path(path)
    if not path.is_absolute() or path.resolve() != path:
        raise EffectError('runtime_path_invalid')
    for entry in [path, *path.parents]:
        if entry.is_symlink():
            raise EffectError('runtime_path_invalid')
    return path


def reserve(path, value):
    no_symlink(path)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except OSError:
        raise EffectError('resource_reserved') from None
    with os.fdopen(fd, 'w') as stream:
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
    parent = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


TERMINATION_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


def ignore_termination():
    for signum in TERMINATION_SIGNALS:
        signal.signal(signum, signal.SIG_IGN)


def install_termination_handler(runner):
    """The first termination signal cancels the running command and aborts the effect with `authority_lost`, so the
    cleanup on the way out runs (a backup or restore removes its private plaintext directory). Every later signal is
    ignored for the rest of the process, so that cleanup is not interrupted: systemd (KillMode=control-group) and the
    gate both signal the group, and a second SIGTERM would otherwise leave tenant plaintext behind."""
    def terminate(_signum, _frame):
        signal.pthread_sigmask(signal.SIG_BLOCK, TERMINATION_SIGNALS)
        ignore_termination()
        runner.cancel()
        raise EffectError('authority_lost')
    for signum in TERMINATION_SIGNALS:
        signal.signal(signum, terminate)


GATE_NAME = 'runtime-gate'


class RuntimeLock:
    """One live actor across admission, final cleanup and stopped-receipt persistence."""
    def __init__(self, root):
        self.path = no_symlink(Path(root)) / 'runtime-gate.lock'
        self.fd = None

    def acquire(self):
        no_symlink(self.path)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise EffectError('runtime_requires_intervention') from None
        self.fd = fd

    def release(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


class RuntimeGate:
    """Persistent project-wide ownership. Never reclaimed after unknown failure."""
    def __init__(self, root, identity):
        self.root = no_symlink(Path(root))
        self.path = self.root / GATE_NAME
        self.identity = identity
        self.lock = RuntimeLock(self.root)

    def acquire(self, admit=None):
        self.lock.acquire()
        try:
            if self.path.exists():
                raise EffectError('runtime_requires_intervention')
            if admit is not None:
                admit()
            self.path.mkdir(mode=0o700)
        except Exception as error:
            self.release_lock()
            if not isinstance(error, OSError):
                raise
            raise EffectError('runtime_requires_intervention') from None
        try:
            reserve(self.path / 'owner.json', self.identity)
            fd = os.open(self.root, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except Exception:
            self.release_lock()
            raise

    def release_lock(self):
        self.lock.release()

    def complete(self, *, release_lock=True):
        no_symlink(self.path)
        if not same_json(json.loads((self.path / 'owner.json').read_text()), self.identity):
            raise EffectError('runtime_ownership_lost')
        history = self.root / 'runtime-gate-history'
        history.mkdir(mode=0o700, exist_ok=True)
        no_symlink(history)
        destination = history / self.identity['attemptId']
        no_symlink(destination)
        if destination.exists():
            raise EffectError('runtime_completion_conflict')
        self.path.rename(destination)
        for directory in (history, self.root):
            fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        if release_lock:
            self.release_lock()


def utc_now():
    return datetime.now(timezone.utc)


def same_json(left, right):
    """JSON types are part of identity (Python otherwise equates True and 1)."""
    return json.dumps(left, sort_keys=True, separators=(',', ':')) == json.dumps(right, sort_keys=True, separators=(',', ':'))


def atomic_record(path, value):
    """Publish a fully fsynced immutable record; an interrupted write is never a receipt."""
    temporary = path.parent / ('.' + uuid4().hex)
    reserve(temporary, value)
    try:
        os.link(temporary, path, follow_symlinks=False)
    except OSError:
        raise EffectError('founding_execution_conflict') from None
    finally:
        temporary.unlink()
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def gate_owner(root):
    """The attempt that owns the project gate: ``None`` when there is none, ``'unknown'`` when it cannot be read.

    A gate left behind means an attempt never released the project; its occupant is the only one that may
    repair what it stopped, so a reader that cannot name the occupant treats it as somebody else's.
    """
    gate = no_symlink(Path(root)) / GATE_NAME
    if not gate.exists():
        return None
    no_symlink(gate)
    try:
        owner = json.loads((gate / 'owner.json').read_text())
    except (OSError, ValueError):
        return 'unknown'
    attempt = owner.get('attemptId') if isinstance(owner, dict) else None
    return attempt if isinstance(attempt, str) and attempt else 'unknown'


def require_founding_digest(request):
    """The job names the founding payload by its digest: both are there and agree, or neither is there."""
    # tenant_drop_effect imports this module, so its canonical digest is imported only when it is needed.
    from tools.shared_saas_lifecycle.tenant_drop_effect import canonical_plan_digest
    if request['action'] == 'observe' and 'founding' not in request and 'foundingSha256' in request['job']:
        try:
            require_founding_execution(request)
        except (SchemaError, KeyError, TypeError):
            raise EffectError('input_invalid') from None
        return
    if ('founding' in request) != ('foundingSha256' in request['job']):
        raise EffectError('input_invalid')
    if 'founding' not in request:
        return
    try:
        actual = canonical_plan_digest(request['founding'])
    except ValueError:  # text that is not valid Unicode has no canonical form
        raise EffectError('input_invalid') from None
    if actual != request['job']['foundingSha256']:
        raise EffectError('input_invalid')


def is_skipped_report(names):
    """The founding fields Odoo left out: distinct names of the fixed set, never a value."""
    return isinstance(names, list) and all(name in FOUNDING_SKIPPABLE for name in names) and len(set(names)) == len(names)


def verified_observation(request, verified):
    if not verified:
        return {'state': 'partial'}
    return {'state': 'present', 'binding': request['job']['binding'],
            'businessKey': request['businessKey'], 'payloadDigest': request['payloadDigest'], 'verified': True}


def password_step_script(database, credentials):
    """Probe the routed admin's password step without requesting or consuming a second factor."""
    auth = {'jsonrpc': '2.0', 'method': 'call', 'id': 1, 'params': {
        'db': database, 'login': credentials['login'], 'password': credentials['password'],
    }}
    values = f'database = {database!r}\npayload = {json.dumps(auth)!r}\n'
    return values + '''
import http.cookiejar
import json
import urllib.error
import urllib.request

root = 'http://127.0.0.1:8069'
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
login = urllib.request.Request(root + '/web/session/authenticate', data=payload.encode(),
                               headers={'Content-Type': 'application/json', 'Host': database})
verified = False
try:
    with opener.open(login, timeout=25) as response:
        result = json.load(response)
    if 'error' not in result and result.get('result') == {'uid': None}:
        channels = urllib.request.Request(root + '/api/v1/auth/channels', headers={'Host': database})
        with opener.open(channels, timeout=10) as response:
            options = json.load(response)
        verified = options.get('has_email') is True
except urllib.error.HTTPError as error:
    if error.code not in (401, 403):
        raise
    verified = False
print(json.dumps({'passwordStepVerified': verified}))
'''


def emit(value):
    # One write for the whole line: a progress line may come from a second thread.
    print(json.dumps(value, separators=(',', ':')) + '\n', end='', flush=True)


def permit(stage):
    emit({'permit': stage})
    ready, _, _ = select.select([sys.stdin], [], [], 35)
    if not ready or json.loads(sys.stdin.readline(1024)) != {'proceed': True}:
        raise EffectError('authority_lost')


class Runner:
    def __init__(self, request):
        self.request = request
        self.config = request['config']
        config = self.config
        if (set(config) != {'schemaVersion', 'projectName', 'composeFile', 'envFile', 'stateDir', 'domainSuffix'}
                or config['schemaVersion'] != 1
                or not re.fullmatch(r'liwan-(?:saas|shared)-[a-z0-9-]{3,48}', config['projectName'])):
            raise EffectError('runtime_invalid')
        for key in ('composeFile', 'envFile', 'stateDir'):
            no_symlink(config[key])
        self.database = validate_database(request['job']['binding']['database'])
        if request['job']['operation'] not in ('provision', 'backup', 'restore') or request['job']['binding']['filestore'] != self.database:
            raise EffectError('operation_unavailable')
        if request['job']['operation'] == 'provision':
            # Top level beside `host` and `companyName`: the provision job schema itself does not carry the control tenant.
            if not isinstance(request.get('controlTenantId'), str) or not CONTROL_TENANT_ID.fullmatch(request['controlTenantId']):
                raise EffectError('input_invalid')
            validate_modules(request['job']['policy']['modules'])
            validate_host(request.get('host'), config['domainSuffix'])
            if request['action'] != 'close_founding':
                require_founding_digest(request)
        if request.get('action') == 'close_founding' or (request.get('action') in ('apply', 'observe') and 'foundingSha256' in request['job'] and (request['action'] == 'apply' or 'founding' not in request)):
            try:
                require_founding_execution(request)
            except (SchemaError, KeyError, TypeError):
                raise EffectError('founding_execution_invalid') from None
        elif 'foundingExecution' in request:
            raise EffectError('founding_execution_invalid')
        self.root = Path(config['stateDir'])
        self.reservation = self.root / 'reservations' / (self.database + '.json')
        self.credential = self.root / 'credentials' / (self.database + '.json')
        self.classification = self.root / 'classifications' / (self.database + '.json')
        self.base = ['docker', 'compose', '--project-name', config['projectName'], '--env-file', config['envFile'], '--file', config['composeFile']]
        self.current_container = None
        self.child = None

    @property
    def founding_execution(self):
        return self.request.get('foundingExecution')

    def founding_database(self):
        return self.database

    def founding_paths(self):
        database = self.founding_database()
        directory = no_symlink(self.root / 'founding-executions')
        return directory, directory / (database + '.json'), directory / (database + '.stopped')

    def founding_pending_path(self):
        directory, _, _ = self.founding_paths()
        return no_symlink(directory / (self.founding_database() + '.pending'))

    def ensure_founding_directory(self, directory):
        if not directory.exists():
            directory.mkdir(mode=0o700)
            fd = os.open(self.root, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def founding_identity(self):
        return {'businessKey': self.request['businessKey'], 'foundingExecution': self.founding_execution}

    def founding_record(self, path):
        no_symlink(path)
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            raise EffectError('founding_execution_conflict') from None

    def bind_founding(self):
        if self.request['job']['operation'] == 'backup':
            return
        directory, admission, stopped = self.founding_paths()
        if self.founding_execution is None:
            if admission.exists() or stopped.exists() or self.founding_pending_path().exists():
                raise EffectError('founding_execution_conflict')
            return
        self.ensure_founding_directory(directory)
        identity = self.founding_identity()
        if stopped.exists():
            receipt = self.founding_record(stopped)
            if not same_json(receipt.get('foundingExecution'), self.founding_execution):
                raise EffectError('founding_execution_conflict')
            raise EffectError('founding_execution_stopped')
        # A durable admission is one shot, even if the process died before making a gate or a database.
        if admission.exists():
            raise EffectError('founding_execution_conflict')
        atomic_record(admission, identity)

    def require_founding_live(self):
        if self.founding_execution is None:
            return
        _, admission, stopped = self.founding_paths()
        if stopped.exists():
            raise EffectError('founding_execution_stopped')
        if admission.exists() and not same_json(self.founding_record(admission), self.founding_identity()):
            raise EffectError('founding_execution_conflict')
        deadline = self.founding_execution['grant']['deadline_at']
        if deadline is not None and utc_now() >= datetime.strptime(deadline, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc):
            raise EffectError('founding_execution_expired')

    def permit(self, stage):
        if self.founding_execution is None:
            return permit(stage)
        self.require_founding_live()
        emit({'permit': stage})
        ready, _, _ = select.select([sys.stdin], [], [], 35)
        if not ready:
            raise EffectError('authority_lost')
        try:
            response = json.loads(sys.stdin.readline(8193))
        except ValueError:
            raise EffectError('founding_execution_invalid') from None
        expected = {'proceed': True, 'foundingExecution': self.founding_execution}
        if not same_json(response, expected):
            raise EffectError('founding_execution_invalid')
        self.require_founding_live()

    def gate_identity(self):
        identity = {'attemptId': self.request['attemptId'], 'fence': self.request['fence'], 'digest': self.request['payloadDigest']}
        if self.founding_execution is not None:
            identity.update(self.founding_identity())
            # An older gate did not track delegated writers, so it cannot prove safe inactivity.
            identity['writeFenceVersion'] = 1
        return identity

    def close_founding(self):
        if self.founding_execution is None:
            raise EffectError('founding_execution_invalid')
        lock = RuntimeLock(self.root)
        lock.acquire()
        try:
            if self.founding_pending_path().exists():
                raise EffectError('runtime_requires_intervention')
            self.assert_no_effect_containers()
            gate = RuntimeGate(self.root, self.gate_identity())
            if gate.path.exists():
                owner = self.founding_record(gate.path / 'owner.json')
                if not same_json(owner, gate.identity):
                    raise EffectError('founding_execution_conflict')
            directory, admission, stopped = self.founding_paths()
            if admission.exists() and not same_json(self.founding_record(admission), self.founding_identity()):
                raise EffectError('founding_execution_conflict')
            self.ensure_founding_directory(directory)
            if not admission.exists():
                atomic_record(admission, self.founding_identity())
            if stopped.exists():
                receipt = self.founding_record(stopped)
                if (set(receipt) != {'closed', 'receipt_id', 'foundingExecution'} or receipt['closed'] is not True
                        or not isinstance(receipt['receipt_id'], str) or not CONTROL_TENANT_ID.fullmatch(receipt['receipt_id'])
                        or not same_json(receipt['foundingExecution'], self.founding_execution)):
                    raise EffectError('founding_execution_conflict')
            else:
                receipt = {'closed': True, 'receipt_id': str(uuid4()), 'foundingExecution': self.founding_execution}
                atomic_record(stopped, receipt)
            # Preserve the interrupted actor's evidence in history, never erase it or adopt another owner.
            if gate.path.exists():
                gate.complete()
            return receipt
        finally:
            lock.release()

    def write_command(self, args, **kwargs):
        """A successful synchronous command is the only automatic clearance of a delegated write.

        Killing a Compose client cannot prove an exec/server-side writer ended. Persist before command start,
        including before Popen, and leave uncertainty for manual reconciliation instead of issuing a stopped receipt.
        """
        if self.founding_execution is None:
            return self.command(args, **kwargs)
        if not getattr(self, '_owns_runtime', False):
            raise EffectError('runtime_ownership_lost')
        self.require_founding_live()
        directory, _, _ = self.founding_paths()
        pending = self.founding_pending_path()
        if pending.exists():
            raise EffectError('runtime_requires_intervention')
        reserve(pending, self.gate_identity())
        result = self.command(args, **kwargs)
        pending.unlink()
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return result

    def template_command(self, args, **kwargs):
        # The template API has three write forms: SQL on stdin, a filestore exec, and an Odoo run.
        # Its config/image lookups and psql -c queries only observe state; cleanup kill/rm only stops writers.
        tail = args[len(self.base):] if args[:len(self.base)] == self.base else []
        writes = (tail[:1] == ['run'] or (tail[:1] == ['exec']
                  and (bool(kwargs.get('stdin')) or tail[2:3] == ['odoo'])))
        run = self.write_command if writes else self.command
        return run(args, **kwargs)

    def command(self, args, *, stdin='', timeout=90, stdout_only=False):
        # Continuously drain into a bounded tail; installation logs cannot grow
        # Python memory or a temporary disk spool without limit.
        tail = bytearray()
        stderr = subprocess.DEVNULL if stdout_only else subprocess.STDOUT
        self.child = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr)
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
            # A client that never reads must not block the effect on the pipe (only the worker's deadline would
            # rescue it then): the write runs beside `wait(timeout)` and the child's exit status decides the outcome.
            try:
                child.stdin.write(stdin.encode())
            except OSError:
                pass  # the child exited or stopped reading; its return code reports the failure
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
                raise EffectError('runtime_command_failed')
            return bytes(tail).decode('utf-8', errors='replace')
        except subprocess.TimeoutExpired:
            self.cancel()
            writer.join(timeout=5)  # the killed child closes the pipe; the feeder then closes its write end
            raise EffectError('runtime_timeout') from None
        finally:
            child.stdout.close()
            self.child = None

    def cancel(self):
        # A Compose client exit is not proof its container stopped. Kill only the
        # deterministic per-attempt name, then remove it: `--rm` never removes a container that was created
        # but not started, which would stay in `Created` and pin its image. Reservations stay forever on any error.
        if self.current_container:
            for action in (['kill'], ['rm', '--force']):
                # Best effort: the container is usually gone already, and the error the caller reports must not change.
                with suppress(OSError, subprocess.TimeoutExpired):
                    subprocess.run(['docker', *action, self.current_container], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=False)
        if self.child and self.child.poll() is None:
            self.child.kill()
            self.child.wait(timeout=10)

    def preflight(self):
        """Validate the runtime and the request; return whether the rendered project runs the ai service."""
        config = json.loads(self.command(self.base + ['config', '--format', 'json']))
        if config.get('name') != self.config['projectName'] or not {'db', 'odoo'} <= set(config.get('services', {})):
            raise EffectError('foreign_project')
        # The `ai` service is in the rendered config only when the env file enables the ai profile.
        ai_enabled = 'ai' in config['services']
        ids = self.command(self.base + ['ps', '-q', 'db']).strip().splitlines()
        if len(ids) != 1 or not re.fullmatch(r'[a-f0-9]{12,64}', ids[0]):
            raise EffectError('database_service_unavailable')
        inspect = json.loads(self.command(['docker', 'inspect', ids[0]]))[0]
        labels = inspect.get('Config', {}).get('Labels', {})
        if labels.get('com.docker.compose.project') != self.config['projectName'] or labels.get('com.docker.compose.service') != 'db':
            raise EffectError('foreign_project')
        if self.request['job']['operation'] != 'provision':
            return ai_enabled
        # The first customer administrator counts against users.limit (the control
        # plane's admitsRequiredAdmin rule): refuse before any reservation or install.
        limit = self.request['job']['policy']['features'].get('users.limit')
        if limit is not None and (type(limit) is not int or limit < 1):
            raise EffectError('users_limit_admin_required')
        # Policy composition is checked against the shipped catalog bytes, in
        # addition to the signed immutable catalog selected by the server.
        try:
            catalog = resolve_catalog_path(self.request['job']['catalog']['sourceSha256'])
        except CatalogSourceError:
            raise
        policy = json.dumps(self.request['job']['policy']).encode()
        parse_create_policy(policy, catalog_path=catalog,
                            catalog_sha256='sha256:' + self.request['job']['catalog']['sourceSha256'], commercial_mode='saas')
        return ai_enabled

    def exists(self):
        sql = "SELECT count(*) FROM pg_database WHERE datname='" + self.database + "'"
        result = self.command(self.base + ['exec', '-T', 'db', 'psql', '-U', POSTGRES_ADMIN_ROLE, '-d', 'postgres', '-At', '-c', sql]).strip()
        if result not in ('0', '1'):
            raise EffectError('database_observation_invalid')
        return result == '1'

    def psql(self, sql, variables=()):
        # Admin statements run in database `postgres` only (c1b rule 1); the AI schema script reconnects to the
        # tenant database itself, pinned to pg_catalog.
        assignments = [argument for name, value in variables for argument in ('-v', name + '=' + value)]
        self.write_command(self.base + ['exec', '-T', 'db', 'psql', '-U', POSTGRES_ADMIN_ROLE, '-d', 'postgres', '-v', 'ON_ERROR_STOP=1', '-q', *assignments], stdin=sql)

    def template_modules(self):
        # Everything Odoo installs for the policy's modules: the closure the release builds its template from
        # (`tools/catalog_check.py --release-modules`), so both name the same template.
        return sorted(install_closure([REPO_ADDONS], self.request['job']['policy']['modules']))

    def clone_template(self):
        # The tenant database is a copy of the sealed template of this release and these modules
        # (deploy/release/tenant_template.py), closed to PUBLIC in the script that creates it; the filestore is
        # copied with it. The release builds the template ahead; one that is missing is built here by the same
        # code, so a tenant is never installed any other way. Any failure raises and the job fails.
        templates = TenantTemplates(self.base, self.template_command)
        self.current_container = self.config['projectName'] + '-effect-' + self.request['attemptId'][:8] + '-install'
        try:
            name, _built = templates.ensure(self.template_modules(), self.current_container, self.root / 'classifications')
        finally:
            self.current_container = None
        templates.clone(name, self.database)

    def prepare_ai_state(self, ai_enabled):
        # The AI role needs its grants and schema (a no-op without the role) and, when the deployment
        # runs the ai service, its tables: the runtime only validates them (`ai_state_uninitialized`).
        # The release control state comes first, once per deployment (for `ai_control_state_uninitialized`),
        # then the tenant state. All are idempotent and run before any tenant-specific step.
        self.psql(AI_TENANT_SCHEMA.read_text(), variables=[('tenant_db', self.database)])
        if not ai_enabled:
            return
        self.run_ai_initialization('control', '--initialize-control')
        self.run_ai_initialization('tenant', '--initialize-tenant', self.database)

    def run_ai_initialization(self, step, *arguments):
        self.current_container = self.config['projectName'] + '-effect-' + self.request['attemptId'][:8] + '-ai-' + step
        try:
            self.write_command(self.base + ['run', '--rm', '--no-deps', '-T', '--name', self.current_container,
                'ai', 'python', '-m', 'liwan_ai_service.store', *arguments], timeout=AI_SETUP_TIMEOUT_SECONDS)
        finally:
            self.current_container = None

    def filestore_exists(self):
        script = 'import json; from pathlib import Path; p=Path(' + repr('/var/lib/odoo/filestore/' + self.database) + '); print(json.dumps(p.exists() or p.is_symlink()))'
        value = json.loads(self.command(self.base + ['exec', '-T', 'odoo', '/opt/venv/bin/python', '-c', script]))
        if type(value) is not bool:
            raise EffectError('filestore_observation_invalid')
        return value

    def shell(self, script, stage, *, mutate=False):
        if mutate:
            self.permit(stage)
        attempt = self.request.get('attemptId') or self.request['job']['requestId']
        if not re.fullmatch(r'[a-f0-9-]{36}', attempt):
            raise EffectError('attempt_invalid')
        # Observation names use random suffixes and never collide with effects.
        suffix = stage if mutate else stage + '-' + secrets.token_hex(4)
        name = self.config['projectName'] + '-effect-' + attempt[:8] + '-' + suffix
        self.current_container = name
        args = self.base + ['run', '--rm', '--no-deps', '-T', '--name', name,
            '-e', 'LIWAN_COMMERCIAL_CONFIG=/run/liwan-runtime/classifications/' + self.database + '.json',
            '--entrypoint', '/usr/local/bin/liwan-odoo', 'odoo', 'shell', '-c', '/etc/odoo/odoo.conf',
            '-d', self.database, '--no-http']
        try:
            run = self.write_command if mutate else self.command
            return run(args, stdin=script, timeout=180)
        finally:
            self.current_container = None

    def assert_no_effect_containers(self, *, ignore_observe=False, ignore_attempt=None, code='runtime_writer_present'):
        rows = self.command(['docker', 'ps', '--filter', 'label=com.docker.compose.project=' + self.config['projectName'], '--format', '{{.Names}}']).splitlines()
        own = '-effect-' + ignore_attempt[:8] + '-' if ignore_attempt else None
        for name in rows:
            if name.endswith(BUILD_CONTAINER_SUFFIX):  # the release is installing a tenant template (deploy/release/tenant_template.py)
                raise EffectError(code)
            if '-effect-' not in name or (ignore_observe and OBSERVE_CONTAINER.search(name)):
                continue
            if own and own in name:
                continue
            raise EffectError(code)

    def apply_owned(self):
        self.permit('runtime')
        # Refuse a busy project BEFORE the gate exists: a refusal here has run no effect, so it
        # leaves nothing behind and the job can simply be retried once the other container ended.
        self.assert_no_effect_containers()
        gate = RuntimeGate(self.root, self.gate_identity())
        gate.acquire(self.bind_founding)
        self._owns_runtime = True
        try:
            self.require_founding_live()
            self.apply()
            self.permit('release')
            # The lock remains held through the last command and its cleanup.
            self.assert_no_effect_containers(ignore_observe=True, code='runtime_writer_after_effect')
            gate.complete(release_lock=False)
        finally:
            self.cancel()
            self._owns_runtime = False
            gate.release_lock()

    def apply(self):
        ai_enabled = self.preflight()
        if type(ai_enabled) is not bool:  # a preflight that did not decide must stop the job, never skip the AI state
            raise EffectError('runtime_invalid')
        self.permit('reserve')
        for name in ('reservations', 'credentials', 'classifications'):
            entry = self.root / name
            if not entry.exists():
                mode = 0o755 if name == 'classifications' else 0o700
                entry.mkdir(mode=mode)
                entry.chmod(mode)  # mkdir's mode is masked by the unit's UMask=0077
            no_symlink(entry)
        require_new_target(self.exists(), self.filestore_exists())
        reserve(self.reservation, {'requestId': self.request['job']['requestId'], 'digest': self.request['payloadDigest'],
            'attemptId': self.request['attemptId'], 'fence': self.request['fence'], 'state': 'reserved'})
        # Reservation first, credentials never overwritten; interruption remains
        # quarantined, not a reason to rotate an existing human password.
        secret = secrets.token_urlsafe(36)
        reserve(self.credential, {'login': self.request['admin']['login'], 'password': secret, 'database': self.database})
        reserve(self.classification, classification(self.database))
        self.classification.chmod(0o644)
        self.permit('install')
        self.clone_template()
        self.prepare_ai_state(ai_enabled)
        policy = self.request['job']['policy']
        # The copy still carries the template's `database.secret` and `database.uuid`: its own identity is the first
        # thing written, in the shell that then applies the policy, and a copy that kept either value stops here.
        applied = self.shell(identity_script() + build_policy_script(policy, self.database), 'policy', mutate=True)
        require_identity(applied)
        parse_snapshot(applied, policy, self.database)
        credentials_script = 'import os\nos.environ["LIWAN_ADMIN_PASSWORD"] = ' + repr(secret) + '\n' + build_credentials_script(self.database)
        parse_credentials(self.shell(credentials_script, 'password', mutate=True), self.database)
        output = self.shell(self.admin_script(secret, snapshot=False), 'admin', mutate=True)
        skipped = self.parse_admin(output, founding='founding' in self.request)
        report = {} if skipped is None else {'foundingSkipped': skipped}
        self.permit('complete')
        reserve(self.root / 'reservations' / (self.database + '.complete'),
                {'digest': self.request['payloadDigest'], 'attemptId': self.request['attemptId'], **report})
        emit({'result': {'applied': True, **report}})

    def admin_script(self, secret, *, snapshot):
        values = {'database': self.database, 'name': self.request['admin']['name'], 'login': self.request['admin']['login'],
                  'companyName': self.request['companyName'], 'host': self.request['host'],
                  'controlTenantId': self.request['controlTenantId'], 'markerParameter': TENANT_MARKER_PARAMETER}
        if 'foundingSha256' in self.request['job']:
            # A snapshot only learns that there is a team account to check: it carries no founding value.
            values['founded'] = True
            if not snapshot:
                values.update(founding=self.request['founding'], skippable=FOUNDING_SKIPPABLE)
        prefix = 'import json\nvalues = json.loads(' + repr(json.dumps(values)) + ')\nsecret = ' + repr(secret) + '\nsnapshot = ' + repr(snapshot) + '\n'
        return prefix + '''
result = {'verified': False}
def stored_password(user_id):
    # The ORM reads through this same cursor and would replace a result that is not fetched yet: fetch at once.
    env.cr.execute('SELECT password FROM res_users WHERE id=%s', [user_id])
    return env.cr.fetchone()[0]
try:
    from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
    if snapshot:
        env.cr.rollback()
        env.cr.execute('SET TRANSACTION READ ONLY')
        env.invalidate_all(flush=False)
    assert env.cr.dbname == values['database'] and env.su and env.uid == 1
    profile = env['liwan.tenant.profile'].search([], limit=2)
    assert len(profile) == 1 and profile.policy_revision == 1
    admin = env.ref('base.user_admin')
    assert admin.id != 1 and admin.active and admin.company_id == profile.root_company_id
    # Every application is installed; the applied policy decides the roles.
    keys = env['liwan.entitlement.service']._liwan_entitled_admin_roles()
    if not snapshot:
        assert admin.login == 'admin'
        admin._liwan_access_write({'login': values['login'], 'name': values['name'], 'email': values['login']}, 'access.users.update')
        profile.root_company_id.write({'name': values['companyName']})
        # Stock builds payment return/webhook and mail links from web.base.url: pin it to the routed host.
        profile.with_context(**{OPERATOR_CONTEXT: True})._liwan_set_public_origin(values['host'])
        # Binds this database to its control-plane tenant; idempotent for the same tenant, so a resumed run is safe.
        env['ir.config_parameter'].set_param(values['markerParameter'], values['controlTenantId'])
        for key in keys:
            role = env['liwan.access.role'].search([('key', '=', key)], limit=1)
            assert role
            assignment = env['liwan.access.assignment'].search([('user_id', '=', admin.id), ('role_id', '=', role.id), ('company_id', '=', profile.root_company_id.id)])
            if not assignment:
                env['liwan.access.assignment'].create({'user_id': admin.id, 'role_id': role.id, 'company_id': profile.root_company_id.id})
        # The stock liwan install seeds admin as vendor support. The first
        # administrator of a shared SaaS tenant is always the customer's own,
        # so it is counted against users.limit and is not vendor support.
        support = env.ref('liwan_core.group_vendor_support')
        admin._liwan_access_write({'group_ids': [(3, support.id, 0)]}, 'access.users.assign_roles')
        # Role creation above may have synced support's wildcard grants.
        # Re-derive permission groups from retained customer assignments;
        # the existing service preserves unrelated explicit groups.
        admin._liwan_sync_capability_groups()
        if 'founding' in values:
            founding, operator = values['founding'], {OPERATOR_CONTEXT: True}
            team = founding['supportAccount']
            account = profile.with_context(**operator)._liwan_ensure_support_account(team['name'], team['login'])
            assert account.login == team['login']
            skipped = sorted(set(env['liwan.tenant.founding'].with_context(**operator)._liwan_apply_founding(
                founding.get('profile', {}), founding.get('logo'))))
            assert set(skipped) <= set(values['skippable'])
        env.flush_all()
    service = env['liwan.entitlement.service']
    assert not admin.share and not admin.has_group('liwan_core.group_vendor_support')
    assert admin.id not in service._liwan_excluded_user_ids()
    # Removing support is not a quota claim, so check the applied limit here:
    # a tenant must not be born over its own users.limit.
    users = service._liwan_count_users()
    limit = service._liwan_limit_value('users.limit')
    assert users >= 1 and (limit is None or users <= limit)
    assert admin.login == values['login'] and admin.name == values['name'] and admin.email == values['login']
    assert profile.root_company_id.name == values['companyName']
    params = env['ir.config_parameter']
    assert params.get_param('web.base.url') == 'https://' + values['host'] and params.get_param('web.base.url.freeze')
    assert params.get_param(values['markerParameter']) == values['controlTenantId']
    assigned = env['liwan.access.assignment'].search([('user_id', '=', admin.id), ('company_id', '=', profile.root_company_id.id)]).mapped('role_id.key')
    assert set(keys) <= set(assigned)
    hashed = stored_password(admin.id)
    assert admin._crypt_context().verify(secret, hashed) and not admin._crypt_context().verify('admin', hashed)
    if values.get('founded'):
        # The team account: vendor support, outside the customer's seats, and without anything to sign in with.
        account = env.ref('liwan_platform.support_account')
        assert account.id not in (1, admin.id) and account.active and not account.share
        assert account.has_group('liwan_core.group_vendor_support')
        assert account.id in service._liwan_excluded_user_ids()
        assert not account.email and not stored_password(account.id)
    report = {'verified': True, 'uid': admin.id}
    if 'founding' in values:
        report['foundingSkipped'] = skipped
    if snapshot:
        env.cr.rollback()
    else:
        env.cr.commit()
        # The shared server may already cache this database's parameters: signal the pinned origin.
        env.registry.signal_changes()
    # Last: a commit, signal or rollback that failed must never read as verified.
    result = report
except Exception:
    env.cr.rollback()
finally:
    secret = None
print('LIWAN_SHARED_ADMIN:' + json.dumps(result))
'''

    def parse_admin(self, output, *, founding=False):
        """Refuse an unverified administrator; return the skipped founding names of an apply that carried a founding payload."""
        rows = [line[len('LIWAN_SHARED_ADMIN:'):] for line in output.splitlines() if line.startswith('LIWAN_SHARED_ADMIN:')]
        if len(rows) != 1:
            raise EffectError('admin_unverified')
        value = json.loads(rows[0])
        expected = {'verified', 'uid', 'foundingSkipped'} if founding else {'verified', 'uid'}
        if set(value) != expected or value['verified'] is not True or type(value['uid']) is not int or value['uid'] <= 1:
            raise EffectError('admin_unverified')
        if not founding:
            return None
        if not is_skipped_report(value['foundingSkipped']):
            raise EffectError('admin_unverified')
        return value['foundingSkipped']

    def observe(self):
        if (self.root / 'runtime-gate').exists():
            return {'state': 'unknown'}
        self.preflight()
        if not self.exists():
            return {'state': 'partial'} if self.reservation.exists() or self.filestore_exists() else {'state': 'absent'}
        if not self.reservation.exists():
            return {'state': 'partial'}
        completion = self.root / 'reservations' / (self.database + '.complete')
        if not completion.exists():
            return {'state': 'unknown'}
        no_symlink(completion)
        completed = json.loads(completion.read_text())
        if completed.get('digest') != self.request['payloadDigest']:
            return {'state': 'partial'}
        report = {}
        if 'foundingSha256' in self.request['job']:
            # The job digest covers the founding digest, so the file of a founded workspace always holds its report.
            if not is_skipped_report(completed.get('foundingSkipped')):
                return {'state': 'partial'}
            report = {'foundingSkipped': completed['foundingSkipped']}
        if 'foundingSha256' in self.request['job'] and 'founding' not in self.request:
            _, admission, stopped = self.founding_paths()
            if (not admission.exists() or stopped.exists() or self.founding_pending_path().exists()
                    or completed.get('attemptId') != self.founding_execution['binding']['attempt_id']
                    or not same_json(self.founding_record(admission), self.founding_identity())):
                return {'state': 'partial'}
        no_symlink(self.reservation)
        reservation = json.loads(self.reservation.read_text())
        if reservation.get('digest') != self.request['payloadDigest'] or reservation.get('requestId') != self.request['job']['requestId']:
            return {'state': 'partial'}
        if self.founding_execution is not None and reservation.get('attemptId') != self.founding_execution['binding']['attempt_id']:
            return {'state': 'partial'}
        # No evidence can activate a route while the original physical actor has
        # a running container. Lease expiry alone never grants this permission.
        prefix = self.config['projectName'] + '-effect-' + reservation['attemptId'][:8] + '-'
        running = self.command(['docker', 'ps', '--filter', 'name=' + prefix, '--format', '{{.Names}}']).strip()
        if running:
            return {'state': 'unknown'}
        no_symlink(self.credential)
        credentials = json.loads(self.credential.read_text())
        policy = self.request['job']['policy']
        snapshot = parse_snapshot(self.shell(build_snapshot_script(self.database), 'snapshot'), policy, self.database)
        if snapshot['policy_revision'] != 1:
            return {'state': 'partial'}
        self.parse_admin(self.shell(self.admin_script(credentials['password'], snapshot=True), 'read-admin'))
        # The shell pins the exact user and mailbox. The HTTP hop verifies that the stored password
        # establishes a usable pending session on the routed database without sending a code.
        result = json.loads(self.command(
            self.base + ['exec', '-T', 'odoo', '/opt/venv/bin/python', '-'],
            stdin=password_step_script(self.database, credentials), timeout=PASSWORD_CHECK_TIMEOUT_SECONDS,
        ))
        verified = result == {'passwordStepVerified': True}
        return {**verified_observation(self.request, verified), **(report if verified else {})}


# Non-secret refusal codes that may be reported; everything else is opaque.
REPORTABLE_CODES = frozenset(ERROR_CODES) | {
    'catalog_source_unavailable', 'catalog_source_ambiguous',
} | set(POLICY_ERROR_CODES)

WRITER_REFUSALS = frozenset({'runtime_writer_present', 'runtime_writer_after_effect'})
# What a restore stage writes to its stderr when it refuses on purpose; the only stderr text that reaches a result.
STREAM_REFUSALS = ('ai_password_missing', 'ai_data_without_role', 'ai_archive_unreadable', 'archive_limit', 'storage_insufficient')
# Refusals raised before any effect; non-secret and distinct for the operator.
PRE_EFFECT_REFUSALS = frozenset({'inventory_role_fenced'})
# A capture or restore that has no usable backup keyring or key: the artifact is encrypted, so without the key nothing
# is written or read. The operator must tell it apart from an unverified effect.
BACKUP_REFUSALS = frozenset({'backup_key_unavailable'})
# A stream larger than the workspace it came from, a disk without room for it, a stream that stopped moving, and a backup
# written by an earlier release: the operator must see which one refused.
LIMIT_REFUSALS = frozenset({'artifact_limit', 'archive_limit', 'storage_insufficient', 'artifact_stalled', 'backup_format_retired',
                  'object_storage_unsupported', 'stage_ceiling'})
FOUNDING_REFUSALS = frozenset({'founding_execution_invalid', 'founding_execution_expired',
                               'founding_execution_stopped', 'founding_execution_conflict'})


def classify_error(error):
    code = getattr(error, 'code', None)
    if isinstance(error, (VerificationError, CatalogSourceError)) and code in REPORTABLE_CODES:
        return code
    # Policy/catalog validation refusals carry stable safe codes only.
    if isinstance(error, PolicyError) and error.code in POLICY_ERROR_CODES:
        return error.code
    # Writer refusals are non-secret and the control plane tells them apart: only the
    # pre-gate one (nothing ran) may be retried.
    # A refusal of the backup package by its own name, raised outside a stage that turns it into an EffectError (the job's ceiling).
    if isinstance(error, NamedRefusalError) and error.CODE in LIMIT_REFUSALS:
        return error.CODE
    if isinstance(error, EffectError) and str(error) in WRITER_REFUSALS | PRE_EFFECT_REFUSALS | BACKUP_REFUSALS | LIMIT_REFUSALS | FOUNDING_REFUSALS | set(STREAM_REFUSALS):
        return str(error)
    return 'shared_effect_unverified'


def main():
    runner = None
    try:
        raw = sys.stdin.readline(ODOO_EFFECT_MAX_REQUEST + 1)
        if len(raw) > ODOO_EFFECT_MAX_REQUEST:
            raise EffectError('input_invalid')
        request = json.loads(raw)
        runner = Runner(request)
        install_termination_handler(runner)
        if request['action'] == 'observe':
            emit({'result': runner.observe()})
        elif request['action'] == 'apply':
            runner.apply_owned()
        elif request['action'] == 'close_founding':
            emit({'result': runner.close_founding()})
        else:
            raise EffectError('operation_unavailable')
    except Exception as error:
        # Never disclose input, secret, command output, paths or exception text.
        # Only a code from the explicit allowlist crosses the boundary.
        emit({'error_code': classify_error(error)})
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
