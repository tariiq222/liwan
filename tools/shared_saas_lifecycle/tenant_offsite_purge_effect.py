# Part of Odoo. See LICENSE file for full copyright and licensing details.
# ruff: noqa: BLE001, EM101, TRY301 -- an effect answers only with a code, and its last resort must catch everything
"""Tenant off-site purge effect: delete every backup object of one retired tenant from the off-site bucket.

The final deletion of a workspace ends with this stage (`docs/operations/tenant-deletion-effects.md`, "Off-site backups"). It is the
backup package's own purge (`deploy.backup.capture.purge_tenant`): list the `<tenant id>/` prefix, delete what is listed, wait
`settleSeconds`, delete what landed meanwhile, then list once more and refuse unless the prefix is empty. That short wait does not cover a
capture that was already running when access was stopped: the control plane calls the purge only once those are over (25 hours).

It runs only behind the effect gate, which refuses a real purge unless the flag in the gate's own unit is set, and which is the only
process that holds the bucket and the separate prune key (the only key that can delete a completed object):
`LIWAN_BACKUP_S3_ENDPOINT`, `_REGION`, `_BUCKET`, `LIWAN_BACKUP_S3_PRUNE_ACCESS_KEY` and `_PRUNE_SECRET_KEY`, or
`LIWAN_TENANT_DELETION_OFFSITE_STORE_ROOT` for a filesystem store in an acceptance drill. The control plane's worker holds none of them.

Request (`{"effect": "tenant_offsite_purge_effect"}` first, then, with the gate's `config` added):
`{"action": "purge", "tenantId": <registry id>, "requestId": <the deletion request's uuid>, "settleSeconds": <0..3600>, "dryRun": <bool, optional>}`.
The `requestId` is only what the gate compares with the tenant's armed deletion entry; the purge itself does not use it.

A real purge asks the control plane for the permit `purge-offsite` once, before the first deletion (`odoo_effect.permit`: the control
plane re-checks that it still owns the request). A dry run asks for none and changes nothing: it validates the tenant id and that the
bucket settings are complete, then makes ONE read-only listing request with the prune key (a prefix no object has, under the tenant's own), so
the control plane's preflight proves the key and the network path before anything is committed; with a drill store root it checks that the
root is a writable directory instead. It answers `{"state": "would_purge"}`. A purge answers
`{"state": "empty", "first_pass_deleted", "second_pass_deleted", "delete_errors", "remaining"}`: counts only, never a key. A refusal is
`{"error_code": ...}`: `request_invalid`, `offsite_not_empty` (the prefix still held objects after the second pass, for example
younger than the bucket's retention rule: run it again later), `offsite_purge_failed`, `authority_lost` (the control plane lost the
request, or the gate stopped the effect) or `script_failed`. A dry run adds `offsite_unreachable` (the probe request failed: a missing
egress allowance, a refused key, a wrong bucket) and `offsite_store_unwritable` (the drill store root is not a writable directory).
"""
from __future__ import annotations

import json
import os
import re
import signal
import sys
from pathlib import Path

from deploy import s3_client
from deploy.backup.capture import CONTROL_PLANE_SOURCE, REGISTRY_TENANT_RE, purge_tenant
from deploy.backup.errors import BackupError, PurgeIncompleteError
from deploy.backup.store import build_store
from tools.shared_saas_lifecycle.odoo_effect import MAX_OUTPUT, EffectError, permit

STORE_ROOT_ENV = 'LIWAN_TENANT_DELETION_OFFSITE_STORE_ROOT'
PURGE_PERMIT = 'purge-offsite'
MAX_SETTLE_SECONDS = 3600
REQUEST_KEYS = {'action', 'tenantId', 'requestId', 'settleSeconds', 'config'}
REQUEST_ID_RE = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')
PROBE_NAME = '.preflight-probe'  # no object is named like this, so the listing is one empty page
ERROR_CODES = frozenset({'request_invalid', 'offsite_not_empty', 'offsite_purge_failed', 'offsite_unreachable', 'offsite_store_unwritable',
                         'authority_lost', 'script_failed'})


def validate_request(request):
    if (not isinstance(request, dict) or not REQUEST_KEYS <= set(request) <= REQUEST_KEYS | {'dryRun'}
            or request['action'] != 'purge' or not isinstance(request['config'], dict)
            or not isinstance(request['tenantId'], str) or not REGISTRY_TENANT_RE.fullmatch(request['tenantId'])
            or request['tenantId'] == CONTROL_PLANE_SOURCE
            or not isinstance(request['requestId'], str) or not REQUEST_ID_RE.fullmatch(request['requestId'])
            or type(request['settleSeconds']) is not int or not 0 <= request['settleSeconds'] <= MAX_SETTLE_SECONDS
            or type(request.get('dryRun', False)) is not bool):
        raise EffectError('request_invalid')
    return request


def _store_root(environ):
    root = environ.get(STORE_ROOT_ENV)
    return Path(root) if root else None


def _dry_run(request, environ, root):
    """Everything a real purge needs and nothing it changes: a writable drill root, or complete prune settings and one read-only request."""
    if root is not None:
        if not (root.is_dir() and os.access(root, os.W_OK | os.X_OK)):
            raise EffectError('offsite_store_unwritable')
        return
    store = build_store(None, environ, deleting=True)  # complete settings with the prune key, or a refusal
    try:
        store.list(f"{request['tenantId']}/{PROBE_NAME}")
    except (BackupError, s3_client.StorageError, OSError):
        raise EffectError('offsite_unreachable') from None


def execute(request, environ=None, permit_fn=permit, sleep=None):
    """Purge the tenant's prefix. `environ`, `permit_fn` and `sleep` are seams for tests."""
    environ = os.environ if environ is None else environ
    validate_request(request)
    root = _store_root(environ)
    try:
        if request.get('dryRun') is True:
            _dry_run(request, environ, root)
            return {'state': 'would_purge'}
        permit_fn(PURGE_PERMIT)
        store = build_store(root, environ, deleting=True)
        kwargs = {} if sleep is None else {'sleep': sleep}
        report = purge_tenant(store, request['tenantId'], request['settleSeconds'], **kwargs)
    except PurgeIncompleteError:
        raise EffectError('offsite_not_empty') from None
    except (BackupError, s3_client.StorageError, OSError):
        raise EffectError('offsite_purge_failed') from None
    return {'state': 'empty', 'first_pass_deleted': report.first_pass_deleted, 'second_pass_deleted': report.second_pass_deleted,
            'delete_errors': report.delete_errors, 'remaining': report.remaining}


def main(stdin=None, stdout=None):
    out = stdout or sys.stdout
    previous_handlers = {}
    try:
        raw = (stdin or sys.stdin).readline(MAX_OUTPUT + 1)
        if len(raw.encode('utf-8')) > MAX_OUTPUT:
            raise EffectError('request_invalid')
        try:
            request = json.loads(raw)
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
