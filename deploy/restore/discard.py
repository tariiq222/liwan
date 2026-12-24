# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Remove the restored copy of one tenant, also of a tenant whose workspace was deleted meanwhile, and nothing else.

What is removed is called by names that derive from the live database's (``CopyNames``), and is removed only with the proof
``WorkspaceCopy.remove`` asks for: neither a live database nor a kept one can be reached. No service is stopped, restarted or
recreated. A run that is killed is finished by the next one.

The run holds the live database shared, as ``prepare`` does: a release recreates the ``db`` service this run works in, so the two
exclude each other, also for a retired tenant, while captures go on.
"""
from __future__ import annotations

import socket
import subprocess
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from deploy.backup.errors import BackupError
from deploy.backup.lock import restore_lock, shared_hold
from deploy.backup.manifest import as_utc, require_tenant
from deploy.restore.record import (
    audit_facts,
    complete_record,
    failure_of,
    require_new_record,
    require_operator,
    require_reason,
    reserve_record,
)
from deploy.restore.stack import (
    RestoreStageError,
    Stack,
    ignore_termination,
    terminating_on_signal,
)
from deploy.restore.status import published_binding, tenant_databases, tenant_state
from deploy.restore.workspace_copy import CopyNames, WorkspaceCopy, require_unbound

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from datetime import datetime
    from pathlib import Path

    from deploy.restore.stack import RuntimeConfig
    from deploy.restore.status import ReadBinding
    from deploy.restore.workspace_copy import CopyState

STARTED, DISCARDED, FAILED, DRY_RUN, NO_COPY = 'started', 'discarded', 'failed', 'dry_run', 'no_copy'
REMOVE = 'remove'


@dataclass(frozen=True)
class DiscardRequest:
    """What the operator asked for: the tenant whose copy goes, and where the record of it goes."""

    tenant: str
    runtime: RuntimeConfig
    record_path: Path
    operator: str
    reason: str
    dry_run: bool = False

    def __post_init__(self) -> None:
        require_tenant(self.tenant)
        require_operator(self.operator)
        require_reason(self.reason)
        require_new_record(self.record_path)


def discard_copy(
    request: DiscardRequest,
    *,
    read_binding: ReadBinding,
    bound_databases: Callable[[], Iterable[str]],
    runner: Callable[..., object] = subprocess.run,
    now: datetime | None = None,
    clock: Callable[[], float] = time.monotonic,
    hostname: str | None = None,
) -> dict[str, object]:
    """Remove the copy and answer the audit record, whose ``status`` is ``discarded`` or ``failed``.

    ``no_copy`` (nothing there) and ``dry_run`` change nothing and write no record. ``not_removed`` names the parts of the copy
    that are still there; the next run removes them. Raises :class:`BackupError` for a refusal, with nothing changed: among
    them :class:`BackupHeldError` while a release or ``restore-original`` holds the live database, :class:`RestoreBusyError` while
    another run makes or removes this copy, and :class:`CopyUnprovenError` when nothing proves that the copy is one.
    """
    run = _Discard(request, as_utc(now), clock, hostname or socket.gethostname())
    binding = published_binding(request.tenant, read_binding)
    databases = tenant_databases(request.tenant, request.runtime.state_dir, binding)
    if not databases:
        return run.unchanged(NO_COPY)
    live = databases[0]
    names = CopyNames(live)
    require_unbound(names, bound_databases())
    run.facts.update(database=live, copy=names.database, tenant_state=tenant_state(binding, live))
    with restore_lock(live), shared_hold(live), terminating_on_signal():
        return run.run(WorkspaceCopy(names, Stack(request.runtime, runner, container_mark=names.container_mark)))


class _Discard:
    """One run and its record."""

    def __init__(self, request: DiscardRequest, started_at: datetime, clock: Callable[[], float], hostname: str) -> None:
        self.request, self.started_at, self.clock, self.hostname = request, started_at, clock, hostname
        self.began = clock()
        self.facts: dict[str, object] = {'database': None, 'copy': None, 'tenant_state': None, 'copy_status': None, 'artifact': None, 'found': None}

    def run(self, copy: WorkspaceCopy) -> dict[str, object]:
        state = copy.read_state()
        copy.require_own(state)
        found = copy.survey()
        del found['refusal']  # what would refuse a new copy; nothing refuses this one any more
        self.facts.update(copy_status=found.pop('status'), artifact=state and state.artifact.payload(), found=found)
        if state is None and not any(found.values()):
            return self.unchanged(NO_COPY)
        if self.request.dry_run:
            return self.unchanged(DRY_RUN)
        reserve_record(self.request.record_path, self._record(STARTED))
        ignore_termination()  # a removal that has begun goes on to its end and its record
        not_removed, failure = self.remove(copy, state)
        status = FAILED if failure else DISCARDED
        return complete_record(self.request.record_path, self._record(status, not_removed=not_removed, failure=failure))

    @staticmethod
    def remove(copy: WorkspaceCopy, state: CopyState | None) -> tuple[list[str], dict[str, str] | None]:
        try:
            not_removed = copy.remove(state)
        except (BackupError, OSError) as error:
            return [], failure_of(error)
        return not_removed, failure_of(RestoreStageError(REMOVE, 'incomplete')) if not_removed else None

    def unchanged(self, status: str) -> dict[str, object]:
        return {**self._record(status), 'record_written': False}

    def _record(self, status: str, *, not_removed: Iterable[str] = (), failure: dict[str, str] | None = None) -> dict[str, object]:
        """The audit record. It holds no secret, key or command output."""
        return {
            **audit_facts(operator=self.request.operator, reason=self.request.reason, hostname=self.hostname,
                          started_at=self.started_at, elapsed=self.clock() - self.began),
            'status': status,
            'tenant': self.request.tenant,
            **self.facts,
            'not_removed': list(not_removed),
            'failure': failure,
            'record_written': True,
        }
