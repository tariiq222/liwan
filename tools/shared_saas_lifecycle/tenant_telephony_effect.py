# Part of Odoo. See LICENSE file for full copyright and licensing details.
# ruff: noqa: BLE001, EM101, TRY301 -- an effect answers only with a code, and its last resort must catch everything
"""Tenant telephony effect: one company's FreeSWITCH cell assignment, its on/off state and the purge of its state in the cell.

The provisioning side of a company's telephony cell assignment (`deploy/telephony/`) is the assignment the control
plane decides: the target cell (`cellId`, `cellHost`), the company's isolated SIP domain (`domain`), and an optional
dedicated IPv4 address (`staticIp`) when the company uses an IP-auth SIP trunk or an Option C mode-b exception. Standard
SIP ports (5060/5061) and the cell's shared RTP range serve all companies in the cell — there is no per-company SIP port
or RTP block allocation. This effect only records that decision, so a later phase can render and move a tenant from it;
it starts no container, reaches no network and writes no FreeSWITCH configuration.

Operations, all idempotent:

- `ensure`: record the cell assignment it is given in `<tenant-telephony>/<tenantId>.json` and answer `active`/`verified`.
  A record of this company holding the same assignment is idempotent and left alone; anything else that occupies the
  target is refused with `existing_target_refused` and nothing is created: a differently assigned record of this
  company (moving a company between cells is a later phase, never a silent rewrite), a record naming another company,
  an unreadable record, another company's record holding the same SIP `domain` or `staticIp`, or a `staticIp` that is
  still quarantined after a previous company's `drop`. An existing target is never adopted.
- `verify`: re-read the company record and answer it (`active`/`verified`, or `suspended`/`suspended` while telephony is
  disabled), changing nothing.
- `suspend`: mark the company telephony-disabled, keeping every recorded value; `resume` marks it active again.
- `purge`: ask the telephony cell's agent to empty everything the company left in the cell (cell rows, queue rows, sessions, local
  recordings). It is the only operation that reaches the network: it calls `DELETE <agent>/internal/tenants/<tenantId>?database=<database>`
  with the cell's admin token, and the request always names the company's database (`database` is required). The agent address
  and the token (`LIWAN_TELEPHONY_AGENT_URL`, `LIWAN_TELEPHONY_ADMIN_TOKEN`) come from the gate's own environment and nowhere else;
  neither set answers `not_configured`, one without the other or a malformed value is `telephony_settings_invalid`. `dryRun`
  validates the settings and sends nothing (`would_purge`). The answer holds the agent's state and four counts, never a name.
- `drop`: remove the company record, quarantine any `staticIp` it held under
  `<tenant-telephony>/quarantined-ips/<ip>.json` (blocking reuse until an operator clears it after confirming the
  carrier removed it from its allowlist — design §12.4), and write `<tenant-telephony>/<tenantId>.dropped`; the answer
  is `removed`. A later `ensure` answers `authority_lost`, so a run claimed before the deletion cannot record a company
  back.

State is the only truth here: one JSON file per company under the effect-owned `tenant-telephony` state directory,
the dropped marker, and any static-IP quarantine records under `quarantined-ips/`, all written 0600 by the effect
account inside 0700 directories. Every operation runs under one advisory lock per company (`<tenantId>.lock`), so two
runs for one company never interleave; a `drop` that meets a run in flight answers `operation_in_progress` and is
retried. An `ensure` (and the quarantine+unlink step of `drop`) additionally takes the directory lock
(`.allocation.lock`) around its conflict scan and its write, so two companies can never record the same SIP domain or
static IP, and a dropped static IP has no unquarantined window. A record is written to a temporary sibling, forced to
disk and renamed over its name, so a crash mid-write leaves the previous record whole instead of a partial one that
every later `ensure` would refuse. A refusal is `{"error_code": ...}`: `request_invalid`, `existing_target_refused`,
`state_missing`, `state_invalid`, `operation_in_progress`, `authority_lost`, `runtime_invalid`, `runtime_path_invalid`,
`telephony_settings_invalid`, `telephony_purge_unreachable`, `telephony_purge_failed` or `script_failed`. Every file access goes through `odoo_effect.no_symlink`, so a link in the state directory is
refused, and the dropped marker and IP quarantine records are cleared only by an explicit operator action.
"""
from __future__ import annotations

import errno
import fcntl
import http.client
import ipaddress
import json
import os
import re
import signal
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager, suppress

from tools.shared_saas_lifecycle import odoo_effect
from tools.shared_saas_lifecycle.odoo_effect import MAX_OUTPUT, EffectError

OPERATIONS = ('ensure', 'verify', 'suspend', 'resume', 'drop', 'purge')
FAILURE_CODES = frozenset({'existing_target_refused', 'state_missing', 'state_invalid'})
PURGE_CODES = frozenset({'telephony_settings_invalid', 'telephony_purge_unreachable', 'telephony_purge_failed'})
EFFECT_CODES = frozenset({'request_invalid', 'operation_in_progress', 'authority_lost', 'runtime_invalid', 'runtime_path_invalid',
                          'script_failed'})
ERROR_CODES = FAILURE_CODES | PURGE_CODES | EFFECT_CODES
STATE_DIRECTORY = 'tenant-telephony'  # beside `reservations`, `tenant-storage`...: owned by the effect account (init-host.sh), 0700
QUARANTINED_IPS_DIRECTORY = 'quarantined-ips'  # dropped static IPs stay quarantined until an operator clears carrier allowlist
ALLOCATION_LOCK = '.allocation.lock'  # one `ensure` or static-IP `drop` at a time across companies: domains and static IPs are unique
STATE_SCHEMA_VERSION = 1
MAX_STATE = 4096
TENANT_ID = re.compile(r'[a-z][a-z0-9_-]{0,62}')
CELL_ID = re.compile(r'[a-z][a-z0-9-]{0,31}')
UUID = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')
HOST = re.compile(r'(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+')
DATABASE = re.compile(r'[a-z][a-z0-9_]{0,62}')
REQUEST_KEYS = {'schemaVersion', 'operation', 'tenantId', 'requestId', 'config'}
AGENT_URL_ENV = 'LIWAN_TELEPHONY_AGENT_URL'
AGENT_TOKEN_ENV = 'LIWAN_TELEPHONY_ADMIN_TOKEN'
AGENT_TOKEN_HEADER = 'x-liwan-pbx-admin-token'
AGENT_TOKEN_MIN_BYTES = 32
AGENT_TIMEOUT = 30
MAX_AGENT_REPLY = 4096
PURGE_PERMIT = 'purge-telephony'
PURGE_STATES = ('purged', 'absent')
PURGE_COUNTS = ('cell_rows_deleted', 'queue_rows_deleted', 'sessions_deleted', 'recordings_deleted')
REQUIRED_ALLOCATION_KEYS = frozenset({'cellId', 'cellHost', 'domain'})
OPTIONAL_ALLOCATION_KEYS = frozenset({'staticIp'})
ALLOCATION_KEYS = ('cellId', 'cellHost', 'domain', 'staticIp')
STATE_KEYS = {'schemaVersion', 'tenantId', *ALLOCATION_KEYS, 'enabled', 'recordedAt', 'requestId'}


def refuse(code):
    """A refusal carries only its code, never a value or a message."""
    raise EffectError(code)


def _static_ip_ok(value):
    """Optional dedicated IPv4 for IP-auth SIP trunks or Option C mode-b exceptions; never loopback or unspecified."""
    if value is None:
        return True
    if not isinstance(value, str) or not value:
        return False
    try:
        address = ipaddress.IPv4Address(value)
    except ValueError:
        return False
    return str(address) == value and not address.is_loopback and not address.is_unspecified


def _allocation_ok(value):
    if not isinstance(value, dict):
        return False
    keys = set(value)
    if not REQUIRED_ALLOCATION_KEYS <= keys <= REQUIRED_ALLOCATION_KEYS | OPTIONAL_ALLOCATION_KEYS:
        return False
    return (isinstance(value['cellId'], str) and CELL_ID.fullmatch(value['cellId']) is not None
            and isinstance(value['cellHost'], str) and HOST.fullmatch(value['cellHost']) is not None
            and isinstance(value['domain'], str) and HOST.fullmatch(value['domain']) is not None
            and _static_ip_ok(value.get('staticIp')))


def _normalize_allocation(value):
    return {'cellId': value['cellId'], 'cellHost': value['cellHost'],
            'domain': value['domain'], 'staticIp': value.get('staticIp')}


def validate_request(request):
    if (not isinstance(request, dict) or not REQUEST_KEYS <= set(request) <= REQUEST_KEYS | {'allocation', 'database', 'dryRun'}
            or not isinstance(request['config'], dict) or request['schemaVersion'] != STATE_SCHEMA_VERSION
            or request['operation'] not in OPERATIONS
            or not isinstance(request['tenantId'], str) or not TENANT_ID.fullmatch(request['tenantId'])
            or not isinstance(request['requestId'], str) or not UUID.fullmatch(request['requestId'])):
        refuse('request_invalid')
    # `ensure` records the allocation it is given, `purge` names the database it empties (and may be a dry run); every other
    # operation reads the record already there and carries nothing more.
    operation = request['operation']
    if operation == 'ensure':
        extra = {'allocation'} if _allocation_ok(request.get('allocation')) else None
    elif operation == 'purge':
        extra = ({'database'} if isinstance(request.get('database'), str) and DATABASE.fullmatch(request['database'])
                 and type(request.get('dryRun', False)) is bool else None)
    else:
        extra = set()
    if extra is None or set(request) - REQUEST_KEYS - {'dryRun'} != extra or ('dryRun' in request and operation != 'purge'):
        refuse('request_invalid')
    return request


# ---- one state directory, one lock and one record per company ------------------------------------------------------


def state_directory(state_dir):
    return odoo_effect.no_symlink(os.path.join(state_dir, STATE_DIRECTORY))


def state_file(state_dir, tenant_id):
    return odoo_effect.no_symlink(state_directory(state_dir) / (tenant_id + '.json'))


def dropped_marker(state_dir, tenant_id):
    """A finished `drop` leaves this marker: no `ensure` may record the company again until an operator clears it."""
    return odoo_effect.no_symlink(state_directory(state_dir) / (tenant_id + '.dropped'))


def quarantined_ips_directory(state_dir):
    """Static IPs released by `drop` live here until an operator confirms the carrier removed them from its allowlist."""
    return odoo_effect.no_symlink(state_directory(state_dir) / QUARANTINED_IPS_DIRECTORY)


def quarantined_ip_file(state_dir, static_ip):
    return odoo_effect.no_symlink(quarantined_ips_directory(state_dir) / (static_ip + '.json'))


@contextmanager
def _advisory_lock(state_dir, name, blocking):
    """One lock under the state directory, dropped by the kernel when the effect dies. A taken company lock answers
    `operation_in_progress`; the allocation lock waits instead, since it guards a scan and a write that must happen."""
    directory = state_directory(state_dir)
    try:
        directory.mkdir(mode=0o700, exist_ok=True)
    except OSError:
        raise EffectError('runtime_invalid') from None
    path = odoo_effect.no_symlink(directory / name)
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except OSError:
        raise EffectError('runtime_invalid') from None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno in (errno.EAGAIN, errno.EACCES) and not blocking:
                raise EffectError('operation_in_progress') from None
            raise EffectError('runtime_invalid') from None
        yield
    finally:
        os.close(fd)


@contextmanager
def tenant_lock(state_dir, tenant_id):
    """One operation per company at a time, across processes: an advisory lock the kernel drops when the effect dies."""
    with _advisory_lock(state_dir, tenant_id + '.lock', blocking=False):
        yield


@contextmanager
def allocation_lock(state_dir):
    """One `ensure` (or static-IP `drop`) at a time across companies: SIP domains and dedicated static IPs are unique
    across every record, so the conflict scan and the write it guards must not interleave with another company's. It
    waits rather than refusing with `operation_in_progress`, and the kernel releases it if the holder dies."""
    with _advisory_lock(state_dir, ALLOCATION_LOCK, blocking=True):
        yield


def _write(path, value):
    """Write the whole record under its final name: the effect account owns it, and only it can read or replace it. The
    body goes to a temporary sibling, is forced to disk, then renamed over the record, so a crash mid-write leaves the
    previous record whole and no partial body ever refuses a later `ensure`."""
    body = json.dumps(value, separators=(',', ':')).encode()
    temporary = path.parent / ('.' + path.name + '.tmp')
    try:
        path.parent.mkdir(mode=0o700, exist_ok=True)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except OSError:
        raise EffectError('runtime_invalid') from None
    try:
        view = memoryview(body)
        while view:
            view = view[os.write(fd, view):]
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        os.replace(temporary, path)
    except OSError:
        with suppress(OSError):
            os.unlink(temporary)  # the record keeps its previous body; the leftover temporary is ours alone to remove
        raise EffectError('runtime_invalid') from None


def _shape_ok(value):
    return (isinstance(value, dict) and set(value) == STATE_KEYS and value['schemaVersion'] == STATE_SCHEMA_VERSION
            and isinstance(value['tenantId'], str) and TENANT_ID.fullmatch(value['tenantId']) is not None
            and _allocation_ok({key: value[key] for key in ALLOCATION_KEYS})
            and type(value['enabled']) is bool and type(value['recordedAt']) is int
            and isinstance(value['requestId'], str) and UUID.fullmatch(value['requestId']) is not None)


def read_state(path):
    """The company record, or None when there is none. A link, a directory or an unreadable body is `state_invalid`."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError:
        raise EffectError('runtime_invalid') from None
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_STATE:
        refuse('state_invalid')
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        raise EffectError('runtime_invalid') from None
    try:
        body = os.read(fd, MAX_STATE + 1)
    finally:
        os.close(fd)
    try:
        value = json.loads(body) if len(body) <= MAX_STATE else None
    except (ValueError, TypeError, RecursionError):
        value = None
    if not _shape_ok(value):
        refuse('state_invalid')
    return value


def _conflicts(record, allocation):
    """Another company holding the same SIP domain or the same dedicated static IP."""
    if record['domain'] == allocation['domain']:
        return True
    return allocation['staticIp'] is not None and record['staticIp'] == allocation['staticIp']


def _ip_quarantined(state_dir, static_ip):
    """True when a dropped company's static IP is still quarantined under `quarantined-ips/<ip>.json`."""
    if static_ip is None:
        return False
    path = quarantined_ip_file(state_dir, static_ip)
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        raise EffectError('runtime_invalid') from None
    return True


def _foreign_target(state_dir, tenant_id, allocation):
    """Another company's record this assignment would collide with: same domain or same static IP."""
    directory = state_directory(state_dir)
    try:
        entries = list(os.scandir(directory))
    except FileNotFoundError:
        return False
    except OSError:
        raise EffectError('runtime_invalid') from None
    for entry in entries:
        if not entry.name.endswith('.json') or entry.name == tenant_id + '.json' or not entry.is_file(follow_symlinks=False):
            continue
        try:
            record = read_state(odoo_effect.no_symlink(entry.path))
        except EffectError:
            continue  # another company's unreadable record proves nothing about this allocation: it is skipped, not trusted
        if record is not None and record['tenantId'] != tenant_id and _conflicts(record, allocation):
            return True
    return False


# ---- the telephony cell agent ---------------------------------------------------------------------------------------


def agent_settings(environ):
    """The agent's base address and admin token from the gate's environment, or None when neither is set (telephony is not
    deployed here). One without the other, a non-http(s) address with credentials, a query or a fragment, or a token that is short or
    holds whitespace is a misconfiguration and refuses."""
    raw, token = environ.get(AGENT_URL_ENV), environ.get(AGENT_TOKEN_ENV)
    if not raw and not token:
        return None
    try:
        parts = urllib.parse.urlsplit(raw or '')
        port = parts.port  # raises ValueError for a port that is not a number in range
    except ValueError:
        refuse('telephony_settings_invalid')
    if (parts.scheme not in ('http', 'https') or not parts.hostname or port == 0 or parts.username is not None or parts.password is not None
            or parts.query or parts.fragment or not token or re.search(r'\s', token) or len(token.encode()) < AGENT_TOKEN_MIN_BYTES):
        refuse('telephony_settings_invalid')
    return parts.scheme + '://' + parts.netloc + parts.path.rstrip('/'), token


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect from the agent is a failure, never a second request that would carry the admin token elsewhere."""

    def redirect_request(self, *_args, **_kwargs):
        return None


def agent_opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def _purge_evidence(raw):
    """The agent's reply as evidence (state and four counts), or `telephony_purge_failed` for any other shape."""
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        refuse('telephony_purge_failed')
    if (not isinstance(body, dict) or body.get('state') not in PURGE_STATES
            or any(type(body.get(name)) is not int or body[name] < 0 for name in PURGE_COUNTS)):
        refuse('telephony_purge_failed')
    return {'state': body['state'], **{name: body[name] for name in PURGE_COUNTS}}


# ---- the state machine ---------------------------------------------------------------------------------------------


class TenantTelephonyEffect:
    """`environ`, `opener` and `permit_fn` are seams for tests."""

    def __init__(self, state_dir, clock=time.time, environ=None, opener=None, permit_fn=odoo_effect.permit):
        self.state_dir, self.clock, self.permit = state_dir, clock, permit_fn
        self.environ = os.environ if environ is None else environ
        self.opener = opener or agent_opener()

    def run(self, request):
        if request['operation'] not in ('drop', 'purge') and dropped_marker(self.state_dir, request['tenantId']).exists():
            raise EffectError('authority_lost')
        return getattr(self, '_' + request['operation'])(request)

    def _answer(self, request, state, stage):
        return {'operation': request['operation'], 'tenantId': request['tenantId'], 'requestId': request['requestId'],
                'state': state, 'stage': stage}

    def _recorded(self, request):
        """The company record it may change; a missing one is `state_missing` and another company's is refused."""
        record = read_state(state_file(self.state_dir, request['tenantId']))
        if record is None:
            refuse('state_missing')
        if record['tenantId'] != request['tenantId']:
            refuse('existing_target_refused')
        return record

    def _ensure(self, request):
        # The directory lock covers the conflict scan and the write: another company's `ensure` cannot slip its own
        # record between them and hand this one a target that is already taken.
        with allocation_lock(self.state_dir):
            return self._ensure_locked(request)

    def _ensure_locked(self, request):
        path = state_file(self.state_dir, request['tenantId'])
        try:
            record = read_state(path)
        except EffectError as error:
            # A record whose content cannot be read cannot prove this target is the company's: nothing is created over it.
            if str(error) != 'state_invalid':
                raise
            raise EffectError('existing_target_refused') from None
        if record is not None and record['tenantId'] != request['tenantId']:
            refuse('existing_target_refused')
        allocation = _normalize_allocation(request['allocation'])
        if record is not None:
            if any(record[key] != allocation[key] for key in ALLOCATION_KEYS):
                refuse('existing_target_refused')  # a recorded cell assignment is never rewritten: moving it is a later phase
            return self._answer(request, 'active', 'verified') if record['enabled'] else self._answer(request, 'suspended', 'suspended')
        if _foreign_target(self.state_dir, request['tenantId'], allocation) or _ip_quarantined(self.state_dir, allocation['staticIp']):
            refuse('existing_target_refused')
        _write(path, {'schemaVersion': STATE_SCHEMA_VERSION, 'tenantId': request['tenantId'],
                      **allocation,
                      'enabled': True, 'recordedAt': int(self.clock()), 'requestId': request['requestId']})
        return self._answer(request, 'active', 'verified')

    def _verify(self, request):
        """Re-read the record and answer it: `active` when telephony is on, `suspended` while it is disabled."""
        record = self._recorded(request)
        return self._answer(request, 'active', 'verified') if record['enabled'] else self._answer(request, 'suspended', 'suspended')

    def _set_enabled(self, request, enabled):
        record = self._recorded(request)
        if record['enabled'] != enabled:
            _write(state_file(self.state_dir, request['tenantId']), {**record, 'enabled': enabled})
        return self._answer(request, 'active' if enabled else 'suspended', 'verified' if enabled else 'suspended')

    def _suspend(self, request):
        return self._set_enabled(request, False)

    def _resume(self, request):
        return self._set_enabled(request, True)

    def _drop(self, request):
        """Remove the company record, quarantine any static IP it held, and write the marker while the company lock is
        still held: an interrupted run leaves either the record (and repeats) or the marker (and refuses), never a
        record that a later `ensure` would revive and never an unquarantined window for a dropped static IP."""
        path = state_file(self.state_dir, request['tenantId'])
        record = read_state(path)
        if record is not None and record['tenantId'] != request['tenantId']:
            refuse('existing_target_refused')
        if record is not None:
            with allocation_lock(self.state_dir):
                if record['staticIp'] is not None:
                    _write(quarantined_ip_file(self.state_dir, record['staticIp']),
                           {'schemaVersion': STATE_SCHEMA_VERSION, 'staticIp': record['staticIp'],
                            'tenantId': request['tenantId'], 'requestId': request['requestId'],
                            'quarantinedAt': int(self.clock())})
                try:
                    os.unlink(path)
                except OSError:
                    raise EffectError('runtime_invalid') from None
        _write(dropped_marker(self.state_dir, request['tenantId']),
               {'requestId': request['requestId'], 'droppedAt': int(self.clock())})
        return self._answer(request, 'removed', 'resources_removed')

    def _purge(self, request):
        """Empty the company's state in the telephony cell through its agent. Nothing configured is `not_configured`; a dry run
        validates the settings and sends nothing; a real purge asks the control plane's permit once, right before the request."""
        settings = agent_settings(self.environ)
        if settings is None:
            return {'state': 'not_configured'}
        if request.get('dryRun') is True:
            return {'state': 'would_purge'}
        base, token = settings
        self.permit(PURGE_PERMIT)
        url = '{}/internal/tenants/{}?database={}'.format(base, urllib.parse.quote(request['tenantId'], safe=''),
                                                           urllib.parse.quote(request['database'], safe=''))
        try:
            with self.opener.open(urllib.request.Request(url, method='DELETE', headers={AGENT_TOKEN_HEADER: token}),
                                  timeout=AGENT_TIMEOUT) as reply:
                status, raw = reply.status, reply.read(MAX_AGENT_REPLY + 1)
        except urllib.error.HTTPError as error:
            error.close()
            refuse('telephony_purge_failed')
        except (OSError, http.client.HTTPException):  # URLError, a refused connection and a timeout are OSErrors
            refuse('telephony_purge_unreachable')
        if status != 200 or len(raw) > MAX_AGENT_REPLY:
            refuse('telephony_purge_failed')
        return _purge_evidence(raw)


# ---- entry point ---------------------------------------------------------------------------------------------------


def execute(request, clock=time.time, **seams):
    validate_request(request)
    effect = TenantTelephonyEffect(request['config']['stateDir'], clock, **seams)
    try:
        with tenant_lock(request['config']['stateDir'], request['tenantId']):
            return effect.run(request)
    except EffectError as exc:
        code = str(exc)
        raise EffectError(code if code in ERROR_CODES else 'script_failed') from None
    except Exception:
        raise EffectError('script_failed') from None


def main(stdin=None, stdout=None):
    out = stdout or sys.stdout
    previous_handlers = {}
    try:
        raw = (stdin or sys.stdin).readline(MAX_OUTPUT + 1)
        if len(raw.encode('utf-8')) > MAX_OUTPUT:
            raise EffectError('request_invalid')
        try:
            request = validate_request(json.loads(raw))
        except (ValueError, RecursionError):
            raise EffectError('request_invalid') from None

        def terminate(_signum, _frame):
            raise EffectError('authority_lost')

        for signum in (signal.SIGTERM, signal.SIGINT):
            previous_handlers[signum] = signal.signal(signum, terminate)
        result = {'result': execute(request)}
        status = 0
    except EffectError as exc:
        code = str(exc)
        result, status = {'error_code': code if code in ERROR_CODES else 'script_failed'}, 1
    except Exception:
        result, status = {'error_code': 'script_failed'}, 1
    finally:
        for signum, previous in previous_handlers.items():
            signal.signal(signum, previous)
    print(json.dumps(result, separators=(',', ':')), file=out, flush=True)
    return status


if __name__ == '__main__':
    sys.exit(main())
