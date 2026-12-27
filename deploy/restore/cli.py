# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The command line that restores one workspace of a shared host: ``python3 -B -m deploy.restore <command>``.

``prepare`` builds a copy beside the live database, ``upgrade`` brings an older one to the release the host serves, ``status`` shows the
copies of the host, ``discard --copy`` removes one. None of them stops, restarts or recreates a service. A command is one entry of
:data:`COMMANDS`.

Exit codes: 0 the command did what it says, or had nothing to do; 2 refused, nothing was made or changed; 3 it failed, and the
live workspace is as it was (``upgrade``: ``copy_status`` says how the copy is); 4 it is done but its record could not be written, and
the JSON on stdout is the record; 75 try again later: a release or ``restore-original`` holds the database, a release is unfinished
or halted (``prepare``, ``upgrade``), another run makes, upgrades or removes this copy, or another ``prepare`` or ``upgrade`` runs on
the host. The answer is JSON on stdout; a refusal with a stable word (``errors.NamedRefusalError``) prints it as ``reason``. What a
reader has to know is one line each on stderr, never a traceback, a secret or the output of a command.
"""
from __future__ import annotations

import argparse
import os
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from deploy import s3_client
from deploy.backup import watch
from deploy.backup.cli import registry_binding, registry_databases, registry_path
from deploy.backup.errors import (
    BackupError,
    BackupHeldError,
    NamedRefusalError,
    ReleaseUnfinishedError,
    RestoreBusyError,
)
from deploy.backup.keyring import keyring_from_environment
from deploy.backup.manifest import require_tenant
from deploy.backup.recover import PinnedArtifact
from deploy.backup.store import build_store
from deploy.backup.tenant_storage import tenant_storage
from deploy.restore import discard, prepare, upgrade
from deploy.restore.record import json_bytes
from deploy.restore.stack import RestoreTerminated, load_runtime_config
from deploy.restore.status import workspace_status
from deploy.restore.workspace_copy import READY, UPGRADING

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

EXIT_OK = 0
EXIT_REFUSED = 2
EXIT_FAILED = 3
EXIT_RECORD_UNWRITTEN = 4
EXIT_HELD = 75
TRY_AGAIN_LATER = (RestoreBusyError, ReleaseUnfinishedError)


@dataclass(frozen=True)
class Command:
    help: str
    add_arguments: Callable[[argparse.ArgumentParser], None]
    run: Callable[[argparse.Namespace, Callable[..., object]], int]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='python3 -B -m deploy.restore', allow_abbrev=False,
                                     description='Restore one workspace of a shared host while every other one goes on.')
    commands = parser.add_subparsers(dest='command', required=True)
    for name, command in COMMANDS.items():
        subparser = commands.add_parser(name, help=command.help, description=command.help, allow_abbrev=False)
        subparser.add_argument('--runtime-config', required=True, type=Path, help='the shared-runtime.json of the stack')
        command.add_arguments(subparser)
    return parser


def main(argv: Sequence[str] | None = None, runner: Callable[..., object] = watch.run) -> int:
    """Run one command; ``runner`` is the process seam the tests replace."""
    args = build_parser().parse_args(argv)
    try:
        return COMMANDS[args.command].run(args, runner)
    except RestoreTerminated as error:
        _say(f'{args.command} was terminated by {error.signal_name}; no copy was made, changed or removed')
        return EXIT_FAILED
    except NamedRefusalError as error:
        _answer({'status': 'refused', 'reason': error.CODE})
        _say(error)
        return EXIT_HELD if isinstance(error, TRY_AGAIN_LATER) else EXIT_REFUSED
    except BackupHeldError as error:
        _say(error)
        return EXIT_HELD
    except (BackupError, s3_client.StorageError) as error:
        _say(error)
        return EXIT_REFUSED
    except Exception as error:  # noqa: BLE001 - the last handler: a traceback or the text of an unknown error may show a secret
        origin = traceback.extract_tb(error.__traceback__)[-1]
        _say(f'{args.command} failed on a defect: {type(error).__name__} at {Path(origin.filename).name}:{origin.lineno}')
        return EXIT_FAILED


def _answer(payload: Mapping[str, object]) -> None:
    sys.stdout.write(json_bytes(payload).decode())


def _say(message: object) -> None:
    """One line on stderr, whatever line breaks the message has."""
    sys.stderr.write(f'workspace_restore: {" ".join(str(message).split())}\n')


def _bound_databases() -> list[str]:
    return registry_databases(registry_path())


def _add_tenant(parser: argparse.ArgumentParser) -> None:
    parser.add_argument('--tenant', required=True, help='the registry tenant id')


def _add_audit(parser: argparse.ArgumentParser) -> None:
    parser.add_argument('--record', required=True, type=Path, help='a new absolute path for the audit record')
    parser.add_argument('--operator', required=True, help='who runs this, one line, kept in the record')
    parser.add_argument('--reason', required=True, help='why, one line, kept in the record')
    parser.add_argument('--dry-run', action='store_true', help='check and report; nothing is created, removed or written')


def _finished(record: Mapping[str, object], done: str) -> int:
    """Print the record of a run that may have changed something, and answer its exit code; ``done`` is its good status."""
    _answer(record)
    if not record['record_written']:
        _say('the record could not be written; the JSON on stdout is the record')
    if record['status'] != done:
        _say(f'failed at stage {record["failure"]["stage"]}: {record["failure"]["reason"]}')
        return EXIT_FAILED
    return EXIT_OK if record['record_written'] else EXIT_RECORD_UNWRITTEN


# -- prepare -----------------------------------------------------------------------------------------------------------------


def _prepare_arguments(parser: argparse.ArgumentParser) -> None:
    _add_tenant(parser)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument('--captured-at', help='the retention artifact captured at this stamp (YYYY-MM-DDTHHMMSSZ)')
    selection.add_argument('--artifact-ref', help='the authenticated reference JSON that `deploy.backup pin` printed')
    parser.add_argument('--store-root', type=Path, help='a filesystem store instead of a bucket')
    _add_audit(parser)


def _run_prepare(args: argparse.Namespace, runner: Callable[..., object]) -> int:
    tenant = require_tenant(args.tenant)
    binding = registry_binding(tenant)
    record = prepare.prepare_copy(
        prepare.PrepareRequest(
            tenant=tenant,
            binding=binding,
            runtime=load_runtime_config(args.runtime_config),
            record_path=args.record,
            operator=args.operator,
            reason=args.reason,
            artifact_ref=PinnedArtifact.from_json(args.artifact_ref) if args.artifact_ref is not None else None,
            captured_at=args.captured_at,
            attachment_storage=tenant_storage(tenant, str(binding['database']), os.environ),
            dry_run=args.dry_run,
        ),
        store=build_store(args.store_root, os.environ),
        keyring=keyring_from_environment(os.environ),
        read_binding=lambda: registry_binding(tenant),
        bound_databases=_bound_databases,
        runner=runner,
    )
    if record['status'] == prepare.DRY_RUN:
        _answer(record)
        refusal = record['earlier_copy']['refusal']
        if refusal is not None:
            _say(f'prepare would be refused: {refusal}')
        elif record['storage'] != prepare.STORAGE_SUFFICIENT:
            _say(f'{record["storage"]} as the disk is now: prepare first removes what an earlier run left, then asks again')
        return EXIT_OK if refusal is None else EXIT_REFUSED
    if record['rollback_incomplete']:
        _say('not everything this run made could be removed or confirmed: '
             f'{", ".join(record["rollback_incomplete"])}; see rollback_incomplete in the record')
    if record['report'] is not None and record['report']['unavailable']:
        _say(f'the rows could not be counted: {", ".join(record["report"]["unavailable"])}; see report in the record')
    return _finished(record, prepare.PREPARED)


# -- upgrade -----------------------------------------------------------------------------------------------------------------


def _upgrade_arguments(parser: argparse.ArgumentParser) -> None:
    _add_tenant(parser)
    _add_audit(parser)


def _run_upgrade(args: argparse.Namespace, runner: Callable[..., object]) -> int:
    tenant = require_tenant(args.tenant)
    record = upgrade.upgrade_copy(
        upgrade.UpgradeRequest(
            tenant=tenant,
            runtime=load_runtime_config(args.runtime_config),
            record_path=args.record,
            operator=args.operator,
            reason=args.reason,
            dry_run=args.dry_run,
        ),
        read_binding=lambda: registry_binding(tenant),
        bound_databases=_bound_databases,
        runner=runner,
    )
    if record['status'] in (upgrade.CURRENT, upgrade.DRY_RUN):
        _answer(record)
        if record['status'] == upgrade.CURRENT:
            _say(f'the served release has upgraded the copy of {tenant} already; nothing was changed')
        elif record['notice']:
            _say(record['notice'])
        return EXIT_OK
    if record['status'] == upgrade.REFUSED:
        _answer(record)
        if not record['record_written']:
            _say('the record could not be written; the JSON on stdout is the record')
        _say(f'refused: {record["failure"]["reason"]}. The AI service could not bring the AI state of the copy forward, and the copy is as it was')
        return EXIT_REFUSED
    if record['status'] == upgrade.UPGRADED and record['notice']:
        _say(record['notice'])
    if record['external_attachments']['removed']:
        _say(f'the upgrade removed {record["external_attachments"]["removed"]} attachment(s) kept in object storage; see external_attachments in the record')
    if record['status'] == upgrade.FAILED and record['copy_status'] == READY and all(record['checks'].values()):
        _say('the copy was upgraded and every check passed, but the last write is not sure to outlive a power loss: run upgrade again')
    if record['copy_status'] == UPGRADING:
        _say('the copy is half-upgraded and cannot be upgraded again: discard --copy, then prepare again')
    return _finished(record, upgrade.UPGRADED)


# -- status ------------------------------------------------------------------------------------------------------------------


def _status_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument('--tenant', help='only the copy of this tenant; default: every copy on the host')


def _run_status(args: argparse.Namespace, runner: Callable[..., object]) -> int:
    status = workspace_status(load_runtime_config(args.runtime_config), tenant=args.tenant, read_binding=registry_binding,
                              bound_databases=_bound_databases, runner=runner)
    _answer(status)
    for copy in status['copies']:
        if copy['orphan']:
            _say(f'orphan copy: tenant {copy["tenant"]} is gone ({copy["tenant_state"]}) and its copy {copy["copy"]} is still here; '
                 'remove it with discard --copy')
    return EXIT_OK


# -- discard -----------------------------------------------------------------------------------------------------------------


def _discard_arguments(parser: argparse.ArgumentParser) -> None:
    _add_tenant(parser)
    parser.add_argument('--copy', required=True, action='store_true', help='remove the copy that prepare made')
    _add_audit(parser)


def _run_discard(args: argparse.Namespace, runner: Callable[..., object]) -> int:
    record = discard.discard_copy(
        discard.DiscardRequest(
            tenant=args.tenant,
            runtime=load_runtime_config(args.runtime_config),
            record_path=args.record,
            operator=args.operator,
            reason=args.reason,
            dry_run=args.dry_run,
        ),
        read_binding=registry_binding,
        bound_databases=_bound_databases,
        runner=runner,
    )
    if record['status'] in (discard.DRY_RUN, discard.NO_COPY):
        _answer(record)
        if record['status'] == discard.NO_COPY:
            _say(f'tenant {record["tenant"]} has no copy on this host; nothing was changed')
        return EXIT_OK
    if record['not_removed']:
        _say(f'still there: {", ".join(record["not_removed"])}; run discard --copy again')
    return _finished(record, discard.DISCARDED)


COMMANDS = {
    'prepare': Command('build a copy of the workspace from a backup, beside its live database', _prepare_arguments, _run_prepare),
    'upgrade': Command('bring the copy of one workspace to the release this host serves', _upgrade_arguments, _run_upgrade),
    'status': Command('show the copies on this host, what they came from and whose they are', _status_arguments, _run_status),
    'discard': Command('remove the copy of one workspace', _discard_arguments, _run_discard),
}
