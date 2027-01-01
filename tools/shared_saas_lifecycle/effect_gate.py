"""The only entry to the shared SaaS lifecycle effects (docker boundary).

The control-plane worker has no docker access. systemd starts this gate once per connection as the
`liwan-effect` account with the socket as stdin and stdout; a local stack or a test spawns it as a child with its
own stdio (a pipe or a socketpair) and gives it `--scope` itself. One wire protocol either way, JSON lines:

    in   line 1  {"effect": "<name>"}      name from EFFECTS
    in   line 2  the effect request, at most MAX_REQUEST bytes (LARGE_REQUESTS names the effect with a larger limit), without a
             `config` field, matching the effect's schema
             in effect_schema.py (known keys only, strict identifier patterns; refusal code `request_invalid`); an effect
             this instance's `--scope` does not serve is refused with `effect_scope_refused`
    in   later   lines the effect reads itself, such as {"proceed": true} (dropped by the `backup` instance, whose effect reads
             none); the peer keeps the connection open
    out  lines   the effect's own lines, relayed unchanged
    out  last    {"exit": <code>}          a socket carries no exit status

A real deletion (`is_real_deletion`) is refused unless the gate's own flag is set (`deletion_disabled`) and its own deletion ledger holds a
matching, matured entry for the tenant (`deletion_unarmed`, `deletion_binding_mismatch`, `deletion_arm_maturing`; `deletion_ledger.py`).
The gate reads `config` from the file named by its own LIWAN_SHARED_RUNTIME_CONFIG, so the worker never
chooses the compose file; the `backup` instance uses none of the files it names, so it reads and adds no `config`.
A refusal is `{"error_code": <code>}` followed by `{"exit": 2}`; it never echoes the request, the config or an
environment value. When the peer hangs up (stdin EOF before the effect finishes, or an output write fails) or the
gate gets SIGTERM, the effect's process group gets SIGTERM, then SIGKILL after the grace.
"""
from __future__ import annotations

import json
import os
import select
import signal
import stat
import subprocess
import sys
import threading
import time

from tools.shared_saas_lifecycle import deletion_ledger
from tools.shared_saas_lifecycle.effect_schema import ODOO_EFFECT_MAX_REQUEST, SchemaError, validate

EFFECTS = {name: 'tools.shared_saas_lifecycle.' + name for name in (
    'odoo_effect', 'odoo_backup', 'subscription_effect', 'admin_password_effect', 'tenant_status_effect', 'tenant_drop_effect',
    'tenant_storage_effect', 'tenant_telephony_effect', 'tenant_offsite_purge_effect', 'tenant_deletion_arm_effect', 'demo_effect',
    'tenant_backup_effect', 'provision_cleanup_effect')}

MAX_REQUEST = 65536
LARGE_REQUESTS = {'odoo_effect': ODOO_EFFECT_MAX_REQUEST}
MAX_HEAD_LINE = 1024
MAX_CONFIG = 65536
HEAD_TIMEOUT = 30
# KILL_GRACE covers the longest cleanup of an effect that gets SIGTERM: odoo_effect's `cancel` (docker kill 15 s +
# child wait 10 s) and the restart of the shared odoo service a restore may have stopped (RESTART_TIMEOUT 30 s) = 55 s,
# so 60 s here; the unit's TimeoutStopSec (90 s) must stay above it. A backup stops no service and needs no restart.
KILL_GRACE = 60
# The longest an effect may write no line. Above the control-plane worker's own limit of 30 minutes, so this one decides only when the
# worker itself no longer does; an effect that moves reports progress, so no total time is needed.
SILENCE_LIMIT = 45 * 60
REFUSED_EXIT = 2
CONFIG_ENV = 'LIWAN_SHARED_RUNTIME_CONFIG'
DELETION_ENV = 'LIWAN_TENANT_DELETION_ENABLED'
LOCAL_SCOPE = 'local'
NETWORK_SCOPE = 'network'
BACKUP_SCOPE = 'backup'
SCOPES = (LOCAL_SCOPE, NETWORK_SCOPE, BACKUP_SCOPE)
# A gate gets its scope from its own command line (`--scope local|network|backup`), never from the environment: an `EnvironmentFile=`
# shared by two units would otherwise change both, and never from the type of its stdin (a spawned child's pipe is a socketpair).
# No argument is the `local` instance (the unit installed before the scopes existed is the docker unit, and `local` is the safe side:
# it refuses the two purges and the backup); an unknown value serves nothing. No mode serves every effect.
INVALID_SCOPE = 'invalid'
# The secrets of the two network purges. They belong to the network instance alone; the other instances refuse to run when they hold one.
NETWORK_ONLY_ENV = ('LIWAN_BACKUP_S3_PRUNE_ACCESS_KEY', 'LIWAN_BACKUP_S3_PRUNE_SECRET_KEY', 'LIWAN_TELEPHONY_AGENT_URL', 'LIWAN_TELEPHONY_ADMIN_TOKEN')
DROP_EFFECT = 'tenant_drop_effect'
STORAGE_EFFECT = 'tenant_storage_effect'
TELEPHONY_EFFECT = 'tenant_telephony_effect'
OFFSITE_EFFECT = 'tenant_offsite_purge_effect'
ARM_EFFECT = 'tenant_deletion_arm_effect'
BACKUP_EFFECT = 'tenant_backup_effect'
# The drop effect and the off-site purge have no operation that removes nothing. The other effects with an `operation` list the operations
# that remove nothing, and every other operation they accept is a deletion: an operation added to effect_schema.py is destructive until it
# is listed here on purpose (test_effect_gate.DestructiveClassificationTests keeps every effect and operation classified).
ALWAYS_DESTRUCTIVE = (DROP_EFFECT, OFFSITE_EFFECT)
SAFE_OPERATIONS = {STORAGE_EFFECT: ('ensure', 'verify', 'rotate'), TELEPHONY_EFFECT: ('ensure', 'verify', 'suspend', 'resume')}
# Every effect gets exactly these; the gate's other variables (the runtime config path, the deletion flag, secrets) stay behind
# unless EFFECT_ENV names them for one effect.
# LIWAN_BACKUP_KEYRING_DIR is the operator's backup keyring (a 0700 directory the effect account owns, one 0600 key
# file per key id) and LIWAN_BACKUP_KEY_ID names the key captures use: odoo_backup encrypts and decrypts every
# artifact file with them, and they are a path and an id, never the secret itself.
CHILD_ENV = ('PATH', 'HOME', 'LANG', 'LC_ALL', 'TMPDIR', 'DOCKER_HOST', 'DOCKER_CONFIG',
             'LIWAN_BACKUP_KEYRING_DIR', 'LIWAN_BACKUP_KEY_ID')
# The per-database backup locks (deploy/backup/lock.py) of this account, which is no root party: a directory of its own under the
# state directory the gate has already checked, never a value the unit or the caller supplies. Only the `local` scope gets it: the
# network instance neither checks that directory (NETWORK_STATE_DIRS) nor can see it (its unit hides it), and the backup instance is
# root and locks where the scheduled backup does (EFFECT_ENV).
BACKUP_LOCK_DIR_ENV = 'LIWAN_BACKUP_LOCK_DIR'
BACKUP_LOCK_DIR_NAME = 'backup-locks'
# What only one effect may read from the gate's own environment (/etc/liwan/effect.env). The control-plane worker never holds these:
# the effect that uses them runs here, behind the deletion flag. The off-site purge gets the bucket, the prune key (the only key that
# can delete a completed object) and the drill store root; the telephony effect gets its cell agent's address and admin token. The
# on-demand backup gets what the scheduled capture reads from the same file (/etc/liwan/tenant-backup.env): the capture settings, the
# capture key, and the lock directory if the operator moved it, so both lock in one place. Never the prune key, a report directory or
# an alert channel.
EFFECT_ENV = {
    OFFSITE_EFFECT: ('LIWAN_BACKUP_S3_ENDPOINT', 'LIWAN_BACKUP_S3_REGION', 'LIWAN_BACKUP_S3_BUCKET',
                     'LIWAN_BACKUP_S3_PRUNE_ACCESS_KEY', 'LIWAN_BACKUP_S3_PRUNE_SECRET_KEY', 'LIWAN_TENANT_DELETION_OFFSITE_STORE_ROOT'),
    TELEPHONY_EFFECT: ('LIWAN_TELEPHONY_AGENT_URL', 'LIWAN_TELEPHONY_ADMIN_TOKEN'),
    ARM_EFFECT: deletion_ledger.SETTINGS_ENV,
    BACKUP_EFFECT: ('LIWAN_TENANT_REGISTRY_PATH', 'LIWAN_TENANT_BACKUP_WORK_ROOT', 'LIWAN_TENANT_BACKUP_DATA_DIR',
                    'LIWAN_TENANT_BACKUP_PG_DUMP', 'LIWAN_TENANT_BACKUP_PG_HOST', 'LIWAN_TENANT_BACKUP_PG_PORT',
                    'LIWAN_TENANT_BACKUP_PG_USER', 'LIWAN_TENANT_BACKUP_STORE_ROOT', 'LIWAN_TENANT_BACKUP_STORAGE_CONFIG', 'PGPASSFILE',
                    'LIWAN_BACKUP_S3_ENDPOINT', 'LIWAN_BACKUP_S3_REGION', 'LIWAN_BACKUP_S3_BUCKET',
                    'LIWAN_BACKUP_S3_ACCESS_KEY', 'LIWAN_BACKUP_S3_SECRET_KEY', BACKUP_LOCK_DIR_ENV),
}
DEFAULT_PATH = '/usr/bin:/bin'
EFFECT_STATE_DIRS = ('reservations', 'credentials', 'classifications', 'restore-effects', 'reconfigure',
                     'runtime-gate-history', 'tenant-storage', 'backups', 'tenant-telephony', deletion_ledger.LEDGER_DIRECTORY,
                     BACKUP_LOCK_DIR_NAME)
# The state directories the two network purges use: the telephony purge's lock directory and the off-site drill store root (both
# ReadWritePaths= of the network unit, which follows a link) and the deletion ledger, which that instance only reads. The trust rule
# checks them like the others (a missing one is fine).
NETWORK_STATE_DIRS = ('tenant-telephony', 'offsite-drill', deletion_ledger.LEDGER_DIRECTORY)


class Refusal(Exception):
    """A refusal carries only a non-secret code."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


class LineReader:
    """Reads lines from a descriptor and keeps the bytes after them, so the later lines reach the effect."""

    def __init__(self, fd, timeout):
        self.fd, self.timeout, self.buffer = fd, timeout, b''

    def line(self, limit):
        deadline = time.monotonic() + self.timeout
        while True:
            end = self.buffer.find(b'\n')
            if end >= 0:
                if end > limit:
                    raise Refusal('request_invalid')
                line, self.buffer = self.buffer[:end], self.buffer[end + 1:]
                return line
            if len(self.buffer) > limit:
                raise Refusal('request_invalid')
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.fd], [], [], remaining)[0]:
                raise Refusal('request_invalid')
            chunk = os.read(self.fd, MAX_REQUEST + 1)
            if not chunk:
                raise Refusal('request_invalid')
            self.buffer += chunk


def _loads(raw):
    """json.loads with every parse failure a refusal: bad UTF-8 and bad syntax (ValueError), nesting deeper than the
    interpreter allows (RecursionError) and exhausted memory. The input is already bounded by the effect's request limit."""
    try:
        return json.loads(raw)
    except (ValueError, RecursionError, MemoryError):
        raise Refusal('request_invalid') from None


def parse_effect(raw, effects):
    head = _loads(raw)
    if not isinstance(head, dict) or set(head) != {'effect'} or not isinstance(head['effect'], str):
        raise Refusal('request_invalid')
    if head['effect'] not in effects:
        raise Refusal('effect_unknown')
    return head['effect']


def parse_request(raw):
    request = _loads(raw)
    if not isinstance(request, dict):
        raise Refusal('request_invalid')
    if 'config' in request:
        raise Refusal('config_forbidden')
    return request


# ---- trust rule ---------------------------------------------------------------------------------------------------


def _owned(info, euid):
    return info.st_uid in (0, euid)


def _group_other_writable(info):
    return bool(info.st_mode & (stat.S_IWGRP | stat.S_IWOTH))


def _stat(path, lstat):
    try:
        return lstat(path)
    except OSError:
        raise Refusal('runtime_untrusted') from None


def _ancestors(path):
    parts = path.split('/')[1:-1]
    return ['/'] + ['/' + '/'.join(parts[:i]) for i in range(1, len(parts) + 1)]


def check_file(path, euid, lstat=os.lstat):
    """A root-or-euid owned regular file under root-or-euid owned directories, none writable by group or other."""
    if not isinstance(path, str) or not path.startswith('/') or os.path.normpath(path) != path:
        raise Refusal('runtime_untrusted')
    for directory in _ancestors(path):
        info = _stat(directory, lstat)
        if not stat.S_ISDIR(info.st_mode) or not _owned(info, euid) or _group_other_writable(info):
            raise Refusal('runtime_untrusted')
    info = _stat(path, lstat)
    if not stat.S_ISREG(info.st_mode) or not _owned(info, euid) or _group_other_writable(info):
        raise Refusal('runtime_untrusted')


def check_state_dir(path, euid, lstat=os.lstat, subdirectories=EFFECT_STATE_DIRS, registry_checked=True):
    """Ancestors as for a file. The directory may be group-writable only with the sticky bit; its effect
    subdirectories, where they exist, belong to the gate's own account and are writable by it alone (group and
    other may read: `backups` is 0750 so the worker can read manifests, `classifications` 0755 for the containers).
    `restore-registry` and `demo-registry`, where they exist, must be real directories owned by the gate's account (group-writable for the worker)."""
    if not isinstance(path, str) or not path.startswith('/') or os.path.normpath(path) != path:
        raise Refusal('runtime_untrusted')
    for directory in _ancestors(path):
        info = _stat(directory, lstat)
        if not stat.S_ISDIR(info.st_mode) or not _owned(info, euid) or _group_other_writable(info):
            raise Refusal('runtime_untrusted')
    info = _stat(path, lstat)
    mode = info.st_mode
    if (not stat.S_ISDIR(mode) or not _owned(info, euid) or mode & stat.S_IWOTH
            or (mode & stat.S_IWGRP and not mode & stat.S_ISVTX)):
        raise Refusal('runtime_untrusted')
    for name in subdirectories:
        try:
            sub = lstat(path + '/' + name)
        except FileNotFoundError:
            continue
        except OSError:
            raise Refusal('runtime_untrusted') from None
        if not stat.S_ISDIR(sub.st_mode) or sub.st_uid != euid or _group_other_writable(sub):
            raise Refusal('runtime_untrusted')
    # restore-registry and demo-registry are bind-mounted into containers and the worker publishes files in them
    # (group-writable), so each must be a real directory owned by the gate's account: in the sticky state directory only
    # the owner of an entry (or the directory's owner) may rename or remove it, so a worker-owned one could be swapped
    # for a link dockerd would follow to a host directory of the worker's choosing.
    if not registry_checked:
        return
    for name in ('restore-registry', 'demo-registry'):
        try:
            registry = lstat(path + '/' + name)
        except FileNotFoundError:
            registry = None
        except OSError:
            raise Refusal('runtime_untrusted') from None
        if registry is not None and (not stat.S_ISDIR(registry.st_mode) or registry.st_uid != euid or registry.st_mode & stat.S_IWOTH):
            raise Refusal('runtime_untrusted')


def load_config(env, euid, lstat=os.lstat, scope=LOCAL_SCOPE):
    """The runtime config from the gate's own file, after the trust rule on every path the effect will use."""
    path = env.get(CONFIG_ENV)
    if not path:
        raise Refusal('runtime_unconfigured')
    check_file(path, euid, lstat)
    try:
        with open(path, 'rb') as handle:
            raw = handle.read(MAX_CONFIG + 1)
        config = json.loads(raw) if len(raw) <= MAX_CONFIG else None
    except (OSError, ValueError, RecursionError, MemoryError):
        raise Refusal('runtime_invalid') from None
    if not isinstance(config, dict) or not all(isinstance(config.get(key), str) for key in ('composeFile', 'envFile', 'stateDir')):
        raise Refusal('runtime_invalid')
    check_file(config['composeFile'], euid, lstat)
    check_file(config['envFile'], euid, lstat)
    if scope == NETWORK_SCOPE:
        # The network instance never touches the other state directories (its unit cannot see them), so the trust rule covers
        # only the ones it writes in.
        check_state_dir(config['stateDir'], euid, lstat, NETWORK_STATE_DIRS, registry_checked=False)
    else:
        check_state_dir(config['stateDir'], euid, lstat)
    return config


def check_request_schema(effect, request, validator=validate):
    """Allowed keys, exact types and strict identifier patterns per effect (effect_schema.py), before anything is started."""
    try:
        validator(effect, request)
    except SchemaError:
        raise Refusal('request_invalid') from None


def check_effect_scope(effect, request, scope, env):
    """Which effects this instance of the gate may serve, given by its own command line: the instance with the network (`network`)
    has no docker and serves only the two purges that need the network, the instance with the host's backup settings (`backup`)
    serves only the on-demand backup, and the instance with docker (`local`) serves everything else. Any other value refuses
    everything. The `local` and `backup` instances also refuse to run at all while their environment carries a (non-empty) secret
    of the network purges, the same test as the control-plane worker's own."""
    if scope in (LOCAL_SCOPE, BACKUP_SCOPE) and any(env.get(name) for name in NETWORK_ONLY_ENV):
        raise Refusal('network_secrets_present')
    if effect == BACKUP_EFFECT:
        serving = BACKUP_SCOPE
    elif effect == OFFSITE_EFFECT or (effect == TELEPHONY_EFFECT and request.get('operation') == 'purge'):
        serving = NETWORK_SCOPE
    else:
        serving = LOCAL_SCOPE
    if scope != serving:
        raise Refusal('effect_scope_refused')


def is_real_deletion(effect, request):
    """A request that removes something. The storage effect's `drop` removes a tenant's bucket and IAM resources, the telephony effect's
    `drop` removes the company's provisioning record and its `purge` empties the company's state in the telephony cell, the off-site
    purge deletes the tenant's backup objects and every stage of the drop effect belongs to the final deletion, so all of them are
    deletions. Dry runs never change anything."""
    if effect in SAFE_OPERATIONS:
        destructive = request.get('operation') not in SAFE_OPERATIONS[effect]
    else:
        destructive = effect in ALWAYS_DESTRUCTIVE
    return destructive and request.get('dryRun') is not True


def check_deletion_switch(effect, request, env):
    """A real deletion needs the flag in the gate's own unit; a compromised worker cannot supply it."""
    if is_real_deletion(effect, request) and env.get(DELETION_ENV) != 'true':
        raise Refusal('deletion_disabled')


def deletion_binding(effect, request):
    """What a real deletion request says about the deletion it belongs to, to compare with the tenant's armed entry: its tenant, and the
    database, the deletion request and the control tenant wherever it carries them. The storage effect's `requestId` is a storage claim
    id and the telephony `drop` has no deletion request id, so neither is bound; the off-site prefix is the tenant id the purge empties."""
    if effect == DROP_EFFECT:
        plan = request.get('plan') if isinstance(request.get('plan'), dict) else {}
        return {key: plan.get(key) for key in ('tenantId', 'requestId', 'controlTenantId', 'database')}
    if effect == OFFSITE_EFFECT:
        return {'tenantId': request.get('tenantId'), 'offsitePrefix': request.get('tenantId'), 'requestId': request.get('requestId')}
    binding = {'tenantId': request.get('tenantId')}
    if effect == STORAGE_EFFECT or (effect == TELEPHONY_EFFECT and request.get('operation') == 'purge'):
        binding['database'] = request.get('database')
    if effect == TELEPHONY_EFFECT and request.get('operation') == 'purge':
        binding['requestId'] = request.get('requestId')
    return binding


def check_deletion_armed(effect, request, env, state_dir, euid, now):
    """A real deletion also needs the gate's own record that this tenant's deletion was armed (deletion_ledger.py), with the same
    bindings, long enough ago and not too long ago. Without it a request that names any tenant and database would run: the control-plane
    worker is not a root of trust. It runs after the flag, so a host with the flag off still answers `deletion_disabled` first."""
    if not is_real_deletion(effect, request):
        return
    binding = deletion_binding(effect, request)
    try:
        config = deletion_ledger.settings(env)
        entry = deletion_ledger.read(state_dir, binding['tenantId'], euid)
        deletion_ledger.check(entry, binding, now, config)
    except deletion_ledger.LedgerError as error:
        raise Refusal(error.code) from None


# ---- supervision --------------------------------------------------------------------------------------------------


def child_env(env, effect, state_dir, scope):
    out = {name: env[name] for name in CHILD_ENV + EFFECT_ENV.get(effect, ()) if env.get(name)}
    if scope == LOCAL_SCOPE:
        out[BACKUP_LOCK_DIR_ENV] = f'{state_dir}/{BACKUP_LOCK_DIR_NAME}'
    out.setdefault('PATH', DEFAULT_PATH)
    out['PYTHONUNBUFFERED'] = '1'
    return out


def child_argv(module):
    return [sys.executable, '-E', '-s', '-B', '-m', module]


def _write_all(fd, data):
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


def emit(fd, value):
    _write_all(fd, (json.dumps(value, separators=(',', ':')) + '\n').encode())


def exit_code(returncode):
    return returncode if returncode >= 0 else 128 + -returncode


def stop_group(child, grace):
    """SIGTERM to the whole process group, SIGKILL to it when anything is left after the grace."""
    def group_alive():
        child.poll()
        try:
            os.killpg(child.pid, 0)
        except (ProcessLookupError, PermissionError):  # PermissionError: the group just ended (seen on macOS)
            return False
        return True

    try:
        os.killpg(child.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass
    deadline = time.monotonic() + grace
    while group_alive() and time.monotonic() < deadline:
        time.sleep(0.02)
    if group_alive():
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    child.wait()


def relay(child, reader, in_fd, out_fd, stop, grace, silence, takes_input):
    """Two-way relay until the effect ends. Returns the effect's exit code, or None when the peer is gone. What the peer sends to an
    effect that takes no input after its request is read and dropped: a pipe nobody empties would block the relay for good."""
    child_in, child_out = child.stdin.fileno(), child.stdout.fileno()
    pending = b''
    peer_gone = silent = False
    heard = time.monotonic()

    def forward(data):
        if not takes_input:
            return
        try:
            _write_all(child_in, data)
        except OSError:
            pass  # the effect ended; its exit shows on stdout

    if reader.buffer:
        forward(reader.buffer)
        reader.buffer = b''
    watching = [in_fd, child_out]
    while child_out in watching and not stop.is_set() and not peer_gone and not silent:
        ready = select.select(watching, [], [], 0.1)[0]
        silent = time.monotonic() - heard >= silence
        if in_fd in ready:
            data = os.read(in_fd, 65536)
            if data:
                forward(data)
            else:
                peer_gone = True
        if child_out in ready:
            data = os.read(child_out, 65536)
            if not data:
                watching.remove(child_out)
                continue
            heard = time.monotonic()
            silent = False
            pending += data
            *lines, pending = pending.split(b'\n')
            try:
                for line in lines:
                    _write_all(out_fd, line + b'\n')
            except OSError:
                peer_gone = True
    if peer_gone or stop.is_set() or silent:
        stop_group(child, grace)
        if peer_gone:
            return None
        if silent:
            pending += b'\n' * bool(pending) + b'{"error_code":"shared_effect_timeout"}'
    return _finish(child, pending, out_fd)


def _finish(child, pending, out_fd):
    try:
        if pending:
            _write_all(out_fd, pending + b'\n')
        child.wait()
        emit(out_fd, {'exit': exit_code(child.returncode)})
    except OSError:
        pass
    return exit_code(child.returncode)


def run(in_fd, out_fd, env, *, grace=KILL_GRACE, **kwargs):
    """One connection. Returns the gate's exit code (the same code its last output line carries). Whatever goes wrong
    inside, the stream ends with `{"exit": n}`: an unexpected error stops the effect, answers `gate_internal` and never
    prints the error, its traceback or any request data."""
    state = {}
    try:
        return _run(state, in_fd, out_fd, env, grace=grace, **kwargs)
    except Exception:  # last resort: no traceback may carry request data
        child = state.get('child')
        if child is not None:
            try:
                stop_group(child, grace)
            except OSError:
                pass  # the group is already gone, or cannot be signalled: nothing is left for the gate to stop
            for stream in (child.stdin, child.stdout):
                try:
                    stream.close()
                except OSError:
                    pass  # a pipe the effect already closed
        try:
            emit(out_fd, {'error_code': 'gate_internal'})
            emit(out_fd, {'exit': REFUSED_EXIT})
        except OSError:
            pass  # the peer hung up; there is nobody to tell
        return REFUSED_EXIT


def _run(state, in_fd, out_fd, env, *, stop, scope, effects=EFFECTS, argv=child_argv, grace=KILL_GRACE, silence=SILENCE_LIMIT,
        head_timeout=HEAD_TIMEOUT, euid=None, lstat=os.lstat, validator=validate, clock=time.time):
    """The body of one connection; `state` records the effect process so `run` can stop it on an unexpected error."""
    euid = os.geteuid() if euid is None else euid
    reader = LineReader(in_fd, head_timeout)
    try:
        effect = parse_effect(reader.line(MAX_HEAD_LINE), effects)
        request = parse_request(reader.line(LARGE_REQUESTS.get(effect, MAX_REQUEST)))
        check_request_schema(effect, request, validator)
        check_effect_scope(effect, request, scope, env)
        check_deletion_switch(effect, request, env)
        state_dir = None
        if scope != BACKUP_SCOPE:  # its one effect reads the settings of the scheduled backup and nothing of the shared runtime
            request['config'] = load_config(env, euid, lstat, scope)
            state_dir = request['config']['stateDir']
            check_deletion_armed(effect, request, env, state_dir, euid, int(clock()))
        try:
            child = subprocess.Popen(argv(effects[effect]), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, env=child_env(env, effect, state_dir, scope),
                                     start_new_session=True)
        except OSError:
            raise Refusal('effect_start_failed') from None
        state['child'] = child
    except Refusal as refusal:
        try:
            emit(out_fd, {'error_code': refusal.code})
            emit(out_fd, {'exit': REFUSED_EXIT})
        except OSError:
            pass
        return REFUSED_EXIT
    try:
        child.stdin.write(json.dumps(request, separators=(',', ':')).encode() + b'\n')
        child.stdin.flush()
    except OSError:
        pass  # the effect ended before reading; its exit shows below
    code = relay(child, reader, in_fd, out_fd, stop, grace, silence, takes_input=scope != BACKUP_SCOPE)
    for stream in (child.stdin, child.stdout):
        try:
            stream.close()
        except OSError:
            pass
    return REFUSED_EXIT if code is None else code


def scope_from(argv):
    """The scope of this process: `--scope local|network|backup` gives it. No argument is `local` (a unit installed before the scopes
    existed has no argument and is the docker unit, and `local` refuses what the other two serve), whatever stdin is. Any other
    argument serves nothing."""
    if not argv:
        return LOCAL_SCOPE
    if len(argv) == 2 and argv[0] == '--scope' and argv[1] in SCOPES:
        return argv[1]
    return INVALID_SCOPE


def main(argv=None):
    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda _signum, _frame: stop.set())
    try:
        return run(0, 1, os.environ, stop=stop, scope=scope_from(sys.argv[1:] if argv is None else argv))
    except BaseException:  # the stream's last line is written by `run`; never a traceback
        return REFUSED_EXIT


if __name__ == '__main__':
    sys.exit(main())
