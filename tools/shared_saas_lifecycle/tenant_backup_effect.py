# Part of Odoo. See LICENSE file for full copyright and licensing details.
# ruff: noqa: BLE001, EM101, TRY301 -- an effect answers only with a code, and its last resort must catch everything
"""Tenant backup effect: the scheduled hourly capture of one workspace, run now.

It is the capture `deploy.backup.schedule` runs for a tenant every 30 minutes (the same command line, settings, store, class and locks), for
the one workspace the request names. The copy is an ordinary `hourly` one: the scheduled run prunes it by the same rule. The effect
prunes nothing, writes no schedule state or report, and never waits: a database a release holds or another capture copies is refused.

It runs only behind the effect gate's `backup` instance (`liwan-tenant-backup-now@.service`), which hands it the settings of the
scheduled backup without the prune key.

Request (`{"effect": "tenant_backup_effect"}` first): `{"schemaVersion": 1, "tenantId": <registry id>, "requestId": <uuid>}`. The gate
adds no `config`. Answer: `{"progress": true}` lines while the capture moves, then
`{"result": {"state": "captured", "capturedAt": <ISO 8601 UTC>}}` or `{"error_code": <code>}`, one of `ERROR_CODES`. No line names a
host, a path, a key, a bucket or a database.

A stop signal (the control plane closed the stream, or the unit is stopped) ends the capture and its upload. Everything the capture
stages lies in one directory of this effect under the schedule's work root, removed before and after every run, so the next run also
removes what a killed one left. That directory has one user at a time because the socket accepts one connection (`MaxConnections=1`).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import sys
from dataclasses import replace
from typing import TYPE_CHECKING

from deploy.backup import cli, schedule, watch
from deploy.backup.capture import CONTROL_PLANE_SOURCE, REGISTRY_TENANT_RE
from deploy.backup.errors import (
    BackupBusyError, BackupError, CaptureLimitError, ObjectStorageUnsupportedError, StageCeilingError, StageStalledError,
    StorageInsufficientError,
)
from deploy.backup.manifest import KIND_HOURLY
from tools.shared_saas_lifecycle.odoo_effect import MAX_OUTPUT, EffectError

if TYPE_CHECKING:
    from pathlib import Path

REQUEST_KEYS = {'schemaVersion', 'tenantId', 'requestId'}
REQUEST_ID_RE = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')
WORK_DIRECTORY = 'on-demand'
STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT)
BACKUP_FAILED = 'backup_failed'
# The refusals of a capture that have a word of their own, and the exit codes that say it without one.
REFUSAL_WORDS = frozenset(error.CODE for error in (
    BackupBusyError, CaptureLimitError, ObjectStorageUnsupportedError, StageCeilingError, StageStalledError, StorageInsufficientError))
EXIT_WORDS = {cli.EXIT_HELD: 'workspace_held', cli.EXIT_TRANSIENT: 'provider_unavailable'}
ERROR_CODES = REFUSAL_WORDS | {*EXIT_WORDS.values(), 'request_invalid', 'workspace_not_bound', 'workspace_retired', BACKUP_FAILED}


def validate_request(request):
    if (not isinstance(request, dict) or set(request) != REQUEST_KEYS or request['schemaVersion'] != 1
            or not isinstance(request['tenantId'], str) or not REGISTRY_TENANT_RE.fullmatch(request['tenantId'])
            or not isinstance(request['requestId'], str) or not REQUEST_ID_RE.fullmatch(request['requestId'])):
        raise EffectError('request_invalid')
    return request


def require_bound(tenant):
    """Refuse a workspace the published registry does not bind; the capture itself answers a retired one."""
    if tenant == CONTROL_PLANE_SOURCE:
        raise EffectError('workspace_not_bound')
    if tenant in cli.registry_tenants():
        return
    try:
        cli.registry_binding(tenant)
    except BackupError:  # the registry was just read, so what is missing is the binding
        raise EffectError('workspace_not_bound') from None


def outcome(code, report, tenant):
    """The effect's answer for the exit code and the JSON report of the capture command."""
    document = schedule.report_document(report)
    if code == cli.EXIT_OK:
        captured_at = schedule.capture_stamp(document, tenant, KIND_HOURLY)
        if captured_at is not None:
            return {'state': 'captured', 'capturedAt': captured_at.isoformat().replace('+00:00', 'Z')}
        raise EffectError('workspace_retired' if schedule.is_retired(document, tenant) else BACKUP_FAILED)
    word = document.get('reason')
    raise EffectError(word if word in REFUSAL_WORDS else EXIT_WORDS.get(code, BACKUP_FAILED))


def ignore_stop_signals():
    for signum in STOP_SIGNALS:
        signal.signal(signum, signal.SIG_IGN)


def stop(_signum, _frame):
    """The first stop signal ends the capture; a later one (systemd and the gate each send one) must not interrupt the clean-up."""
    ignore_stop_signals()
    raise schedule.RunTerminated


def remove_work(directory: Path):
    if os.path.lexists(directory):
        shutil.rmtree(directory)


def execute(request):
    tenant = validate_request(request)['tenantId']
    try:
        config = schedule.ScheduleConfig.from_environment(os.environ)
        require_bound(tenant)
        work_root = config.work_root / WORK_DIRECTORY
        remove_work(work_root)
        try:
            code, report = schedule.invoke_cli(replace(config, work_root=work_root).capture_arguments(tenant, KIND_HOURLY))
        finally:
            ignore_stop_signals()
            remove_work(work_root)
    except (BackupError, OSError):
        raise EffectError(BACKUP_FAILED) from None
    return outcome(code, report, tenant)


def main(stdin=None, stdout=None):
    out = stdout or sys.stdout

    def emit(value):
        print(json.dumps(value, separators=(',', ':')), file=out, flush=True)

    previous_handlers = {}
    try:
        raw = (stdin or sys.stdin).readline(MAX_OUTPUT + 1)
        if len(raw.encode('utf-8')) > MAX_OUTPUT:
            raise EffectError('request_invalid')
        try:
            request = json.loads(raw)
        except (ValueError, RecursionError):
            raise EffectError('request_invalid') from None
        for signum in STOP_SIGNALS:
            previous_handlers[signum] = signal.signal(signum, stop)
        watch.report_progress_to(lambda: emit({'progress': True}))
        result, status = {'result': execute(request)}, 0
    except EffectError as exc:
        code = str(exc)
        result, status = {'error_code': code if code in ERROR_CODES else BACKUP_FAILED}, 1
    except (Exception, schedule.RunTerminated):
        result, status = {'error_code': BACKUP_FAILED}, 1
    finally:
        for signum, previous in previous_handlers.items():
            signal.signal(signum, previous)
    emit(result)
    return status


if __name__ == '__main__':
    sys.exit(main())
