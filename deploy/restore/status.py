# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Which restored copies this host has, whose they are and what they came from. Nothing is changed and no lock is taken.

A copy may remain after its tenant is retired, unbound from this host or bound to another database. The state file still names
the tenant and its original database, which is how such an orphan is shown here and found by ``discard``. An unbound or rebound
tenant may still be served elsewhere; only the retired state describes deletion or deletion in progress.
"""
from __future__ import annotations

import subprocess
from dataclasses import asdict
from datetime import datetime
from typing import TYPE_CHECKING

from deploy.backup.errors import TenantUnboundError
from deploy.backup.manifest import as_utc, require_tenant
from deploy.restore.stack import Stack
from deploy.restore.workspace_copy import (
    CONTAINERS,
    DATABASE_PREFIX,
    FETCHING,
    PREPARING,
    STATUS_CONTAINER_MARK,
    WORK_DIRECTORY,
    CopyNames,
    CopyUnprovenError,
    WorkspaceCopy,
    copy_digests,
    read_copy_state,
    state_files,
    unclaimed_digests,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from pathlib import Path

    from deploy.restore.stack import RuntimeConfig
    from deploy.restore.workspace_copy import CopyState

    ReadBinding = Callable[[str], Mapping[str, object]]

# What the registry says about the tenant of a copy. Only the first one still works in the database the copy stands beside.
BOUND, RETIRED, UNBOUND, REBOUND = 'bound', 'retired', 'unbound', 'bound_to_another_database'
# The states of a copy that no state file says: there is none, or nothing proves that these commands made it.
NONE, UNPROVEN = 'none', 'unproven'


def published_binding(tenant: str, read_binding: ReadBinding) -> Mapping[str, object] | None:
    """What the registry binds the tenant to, None when it was read and does not bind it."""
    try:
        return read_binding(tenant)
    except TenantUnboundError:
        return None


def tenant_state(binding: Mapping[str, object] | None, live: str) -> str:
    if binding is None:
        return UNBOUND
    if binding['retired']:
        return RETIRED
    return BOUND if binding['database'] == live else REBOUND


def tenant_databases(tenant: str, state_dir: Path, binding: Mapping[str, object] | None) -> list[str]:
    """The live databases a copy of the tenant may belong to: those a state file names with it, then the bound one.

    A state file nobody can read is not among them: :func:`unclaimed_digests` names what could be anybody's.
    """
    found = [state.artifact.scope for state in readable_states(state_dir) if state.artifact.source == tenant]
    if binding is not None:
        found.append(str(binding['database']))
    return list(dict.fromkeys(found))


def readable_states(state_dir: Path) -> list[CopyState]:
    states = []
    for path in state_files(state_dir):
        try:
            state = read_copy_state(path)
        except CopyUnprovenError:
            continue  # shown as unproven by its digest
        if state is not None:
            states.append(state)
    return states


def workspace_status(
    runtime: RuntimeConfig,
    *,
    read_binding: ReadBinding,
    bound_databases: Callable[[], Iterable[str]],
    tenant: str | None = None,
    runner: Callable[..., object] = subprocess.run,
    now: datetime | None = None,
) -> dict[str, object]:
    """Every copy of ``tenant``, or of the host without one; a tenant without a copy is one entry whose state is ``none``.

    When the host has remains of a copy that could be anybody's, they are shown as ``unproven`` in place of that ``none``.
    """
    survey = _Survey(runtime, runner, read_binding, as_utc(now))
    if tenant is None:
        copies = survey.host(bound_databases())
    else:
        copies = survey.tenant(require_tenant(tenant))
    return {'checked_at': survey.now.isoformat(), 'copies': copies}


class _Survey:
    """One look at the host."""

    def __init__(self, runtime: RuntimeConfig, runner: Callable[..., object], read_binding: ReadBinding, now: datetime) -> None:
        self.runtime, self.read_binding, self.now = runtime, read_binding, now
        self.stack = Stack(runtime, runner, container_mark=STATUS_CONTAINER_MARK)

    def tenant(self, tenant: str) -> list[dict[str, object]]:
        databases = tenant_databases(tenant, self.runtime.state_dir, published_binding(tenant, self.read_binding))
        copies = [self.copy_of(live, tenant) for live in databases] or [_entry(tenant=tenant, tenant_state=UNBOUND, state=NONE)]
        if any(copy['state'] != NONE for copy in copies):
            return copies
        return [_unproven(digest) for digest in unclaimed_digests(self.runtime.state_dir)] or copies

    def host(self, bound: Iterable[str]) -> list[dict[str, object]]:
        databases = {CopyNames(live).digest: live for live in bound}
        databases.update((CopyNames(state.artifact.scope).digest, state.artifact.scope) for state in readable_states(self.runtime.state_dir))
        return [self.copy_of(databases[digest], None) if digest in databases else _unproven(digest)
                for digest in sorted(copy_digests(self.stack))]

    def copy_of(self, live: str, tenant: str | None) -> dict[str, object]:
        names = CopyNames(live)
        copy = WorkspaceCopy(names, self.stack, tenant=None)
        parts = copy.survey()
        status, refusal = parts.pop('status'), parts.pop('refusal')
        if refusal == CopyUnprovenError.CODE:
            state = UNPROVEN
        elif status == FETCHING or (status is None and (parts[CONTAINERS] or parts[WORK_DIRECTORY])):
            state = PREPARING
        else:
            state = status or NONE
        facts = {'database': live, 'copy': names.database, 'state': state, 'parts': parts}
        try:
            recorded = copy.read_state()
        except CopyUnprovenError:
            recorded = None
        if recorded is not None:
            tenant = recorded.artifact.source  # whose copy it is, also when another tenant is bound to its database now
            since = recorded.ready_at or recorded.started_at
            facts.update(source_backup=recorded.artifact.payload(), captured_at=recorded.artifact.ref.captured_at.isoformat(),
                         started_at=recorded.started_at, ready_at=recorded.ready_at, upgrade_required=recorded.upgrade_required and asdict(recorded.upgrade_required),
                         upgrade=recorded.upgrade and asdict(recorded.upgrade), upgraded=recorded.upgraded and asdict(recorded.upgraded),
                         age_seconds=(self.now - datetime.fromisoformat(since)).total_seconds())
        if tenant is not None:
            facts['tenant_state'] = tenant_state(published_binding(tenant, self.read_binding), live)
            facts['orphan'] = state != NONE and facts['tenant_state'] != BOUND
        return _entry(tenant=tenant, **facts)


def _unproven(digest: str) -> dict[str, object]:
    return _entry(copy=f'{DATABASE_PREFIX}{digest}', state=UNPROVEN)


def _entry(**facts: object) -> dict[str, object]:
    """One copy as ``status`` prints it: unknown facts are null; an orphan's tenant no longer uses this database here."""
    unknown = ('tenant', 'tenant_state', 'database', 'copy', 'source_backup', 'captured_at', 'started_at', 'ready_at', 'age_seconds',
               'upgrade_required', 'upgrade', 'upgraded', 'parts')
    return {**dict.fromkeys(unknown), 'orphan': False, **facts}
