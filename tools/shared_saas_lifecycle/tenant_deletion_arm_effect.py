# ruff: noqa: BLE001, EM101, TRY301 -- an effect answers only with a code, and its last resort must catch everything
"""Tenant deletion arm effect: the gate records, in its own state directory, that one tenant's deletion may now run.

Every real destructive deletion effect is refused by the gate unless the deletion ledger (`deletion_ledger.py`) holds a matching, matured
entry for the tenant. This effect writes, removes and reads that entry. It runs only in the `local` gate (the network gate refuses it with
`effect_scope_refused`), needs no permit and works with the deletion flag off: arming deletes nothing.

Request (`{"effect": "tenant_deletion_arm_effect"}` first, then, with the gate's `config` added; every key below is required):

- `{"schemaVersion": 1, "operation": "arm", "tenantId", "requestId", "controlTenantId", "database", "offsitePrefix"}` writes the entry with
  the gate's own clock and answers `{"state": "armed" | "already_armed", "armedAt", "matureAt", "expiresAt"}` (epoch seconds). The same
  request again changes nothing (`already_armed`); another `requestId` or other bindings for the tenant replace the entry and restart the
  clock. Arming a tenant beyond `LIWAN_TENANT_DELETION_MAX_ARMED` live entries is `deletion_arm_limit`.
- `{"schemaVersion": 1, "operation": "disarm", "tenantId", "requestId"}` removes the tenant's entry when it belongs to that request and
  answers `{"state": "disarmed" | "absent"}`; another request's entry is left alone (`absent`).
- `{"schemaVersion": 1, "operation": "status", <the arm keys>}` changes nothing and answers what the gate would decide for a real deletion
  request with these bindings: `{"state": "unarmed" | "mismatch" | "maturing" | "armed"}` plus `armedAt`, `matureAt` and `expiresAt` for a
  live entry. `unarmed` is no entry or a dead one (past its TTL), `mismatch` an entry that differs from the request in a bound key,
  `maturing` an entry whose delay has not passed.

A refusal is `{"error_code": ...}`: `request_invalid`, `deletion_arm_limit`, `deletion_arm_settings_invalid` (a malformed setting),
`runtime_untrusted` (a ledger entry or name that is not the gate's own), `runtime_invalid`, `runtime_path_invalid`, `authority_lost` (the
gate stopped the effect) or `script_failed`.
"""
from __future__ import annotations

import json
import os
import signal
import sys
import time

from tools.shared_saas_lifecycle import deletion_ledger as ledger
from tools.shared_saas_lifecycle.odoo_effect import MAX_OUTPUT, EffectError

OPERATIONS = ('arm', 'disarm', 'status')
SCHEMA_VERSION = 1
ARM_KEYS = {'schemaVersion', 'operation', 'tenantId', 'requestId', 'controlTenantId', 'database', 'offsitePrefix', 'config'}
DISARM_KEYS = {'schemaVersion', 'operation', 'tenantId', 'requestId', 'config'}
BINDING_KEYS = ('tenantId', 'requestId', 'controlTenantId', 'database', 'offsitePrefix')
STATUS_STATES = {'deletion_unarmed': 'unarmed', 'deletion_binding_mismatch': 'mismatch', 'deletion_arm_maturing': 'maturing'}
ERROR_CODES = frozenset({'request_invalid', 'deletion_arm_limit', 'deletion_arm_settings_invalid', 'runtime_untrusted', 'runtime_invalid',
                         'runtime_path_invalid', 'authority_lost', 'script_failed'})


def refuse(code):
    """A refusal carries only its code, never a value or a message."""
    raise EffectError(code)


def _text(request, key, pattern):
    return isinstance(request.get(key), str) and pattern.fullmatch(request[key]) is not None


def validate_request(request):
    if (not isinstance(request, dict) or not isinstance(request.get('config'), dict) or request.get('schemaVersion') != SCHEMA_VERSION
            or request.get('operation') not in OPERATIONS
            or set(request) != (DISARM_KEYS if request['operation'] == 'disarm' else ARM_KEYS)
            or not _text(request, 'tenantId', ledger.TENANT_ID) or not _text(request, 'requestId', ledger.UUID)
            or (request['operation'] != 'disarm' and not (_text(request, 'controlTenantId', ledger.UUID) and _text(request, 'database', ledger.DATABASE)
                                                           and _text(request, 'offsitePrefix', ledger.TENANT_ID)))):
        refuse('request_invalid')
    return request


def _binding(request):
    return {key: request[key] for key in BINDING_KEYS}


def _times(entry, config):
    return {'armedAt': entry['armedAt'], 'matureAt': ledger.mature_at(entry, config), 'expiresAt': ledger.expires_at(entry, config)}


def _arm(request, state_dir, config, now):
    euid = os.geteuid()
    binding = _binding(request)
    with ledger.locked(state_dir):
        current = ledger.read(state_dir, request['tenantId'], euid)
        if current is not None and ledger.is_live(current, now, config) and all(current[key] == value for key, value in binding.items()):
            return {'state': 'already_armed', **_times(current, config)}
        live = 0
        for entry in ledger.read_all(state_dir, euid):
            if ledger.is_live(entry, now, config):
                live += entry['tenantId'] != request['tenantId']
            else:
                ledger.remove(state_dir, entry['tenantId'])
        if live >= config.max_armed:
            refuse('deletion_arm_limit')
        entry = ledger.new_entry(binding, now)
        ledger.write(state_dir, entry)
    return {'state': 'armed', **_times(entry, config)}


def _disarm(request, state_dir):
    with ledger.locked(state_dir):
        current = ledger.read(state_dir, request['tenantId'], os.geteuid())
        if current is None or current['requestId'] != request['requestId']:
            return {'state': 'absent'}
        ledger.remove(state_dir, request['tenantId'])
    return {'state': 'disarmed'}


def _status(request, state_dir, config, now):
    entry = ledger.read(state_dir, request['tenantId'], os.geteuid())
    try:
        ledger.check(entry, _binding(request), now, config)
    except ledger.LedgerError as error:
        state = STATUS_STATES.get(error.code)
        if state is None:
            raise
        live = entry is not None and ledger.is_live(entry, now, config)
        return {'state': state, **(_times(entry, config) if live else {})}
    return {'state': 'armed', **_times(entry, config)}


def execute(request, clock=time.time, environ=None):
    """`clock` and `environ` are seams for tests."""
    validate_request(request)
    state_dir = request['config']['stateDir']
    try:
        config = ledger.settings(os.environ if environ is None else environ)
        now = int(clock())
        if request['operation'] == 'arm':
            return _arm(request, state_dir, config, now)
        if request['operation'] == 'disarm':
            return _disarm(request, state_dir)
        return _status(request, state_dir, config, now)
    except ledger.LedgerError as error:
        raise EffectError(error.code) from None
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
