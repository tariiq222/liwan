# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Which restored copies this host has, whose they are and what they came from. Nothing is changed and no lock is taken.

A copy outlives its tenant when the workspace is deleted after a finished ``prepare``: the deletion does not know the copy, and the
registry then marks the tenant retired or no longer binds it. The state file still names the tenant and its database, which is
how such an orphan is shown here and found by ``discard``.
"""
from __future__ import annotations

import subprocess
from datetime import datetime
from typing import TYPE_CHECKING

from deploy.backup.errors import TenantUnboundError
from deploy.backup.manifest import as_utc, require_tenant
from deploy.restore.stack import Stack
from deploy.restore.workspace_copy import (
    CONTAINERS,
    DATABASE_PREFIX,
    PREPARING,
    WORK_DIRECTORY,
    CopyNames,
    CopyUnprovenError,
    WorkspaceCopy,
    copy_digests,
    read_copy_state,
    state_files,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from pathlib import Path

    from deploy.restore.stack import RuntimeConfig

    ReadBinding = Callable[[str], Mapping[str, object]]

# What the registry says about the tenant of a copy. Only the first one still works in the database the copy stands beside.
BOUND, RETIRED, UNBOUND, REBOUND = 'bound', 'retired', 'unbound', 'bound_to_another_database'
# The states of a copy that no state file says: there is none, or nothing proves that these commands made it.
NONE, UNPROVEN = 'none', 'unproven'
SURVEY_CONTAINER_MARK = '-restore-status-'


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

    A state file that cannot be read may be the only trace of a tenant the registry does not bind: with nothing else found that
    is a :class:`CopyUnprovenError`, never the answer that there is no copy.
    """
    found, unreadable = [], None
    for path in state_files(state_dir):
        try:
            state = read_copy_state(path)
        except CopyUnprovenError as error:
            unreadable = error
            continue
        if state is not None and state.artifact.source == tenant:
            found.append(state.artifact.scope)
    if binding is not None:
        found.append(str(binding['database']))
    if not found and unreadable is not None:
        raise unreadable
    return list(dict.fromkeys(found))


def workspace_status(
    runtime: RuntimeConfig,
    *,
    read_binding: ReadBinding,
    bound_databases: Callable[[], Iterable[str]],
    tenant: str | None = None,
    runner: Callable[..., object] = subprocess.run,
    now: datetime | None = None,
) -> dict[str, object]:
    """Every copy of ``tenant``, or of the host without one; a tenant without a copy is one entry whose state is ``none``."""
    survey = _Survey(runtime, runner, read_binding, as_utc(now))
    if tenant is None:
        copies = survey.host(bound_databases())
    else:
        copies = survey.tenant(require_tenant(tenant))
    return {'checked_at': survey.now.isoformat(), 'copies': copies}


class _Survey:
    """One look at the host."""

    def __init__(self, runtime: RuntimeConfig, runner: Callable[..., object], read_binding: ReadBinding, now: datetime) -> None:
        self.runtime, self.runner, self.read_binding, self.now = runtime, runner, read_binding, now

    def tenant(self, tenant: str) -> list[dict[str, object]]:
        databases = tenant_databases(tenant, self.runtime.state_dir, published_binding(tenant, self.read_binding))
        return [self.copy_of(live, tenant) for live in databases] or [_entry(tenant=tenant, tenant_state=UNBOUND, state=NONE)]

    def host(self, bound: Iterable[str]) -> list[dict[str, object]]:
        databases = {CopyNames(live).digest: live for live in bound}
        for path in state_files(self.runtime.state_dir):
            try:
                state = read_copy_state(path)
            except CopyUnprovenError:
                continue  # shown below as unproven, by its digest
            if state is not None:
                databases[CopyNames(state.artifact.scope).digest] = state.artifact.scope
        digests = copy_digests(Stack(self.runtime, self.runner, container_mark=SURVEY_CONTAINER_MARK))
        return [self.copy_of(databases[digest], None) if digest in databases else _entry(copy=f'{DATABASE_PREFIX}{digest}', state=UNPROVEN)
                for digest in sorted(digests)]

    def copy_of(self, live: str, tenant: str | None) -> dict[str, object]:
        names = CopyNames(live)
        copy = WorkspaceCopy(names, Stack(self.runtime, self.runner, container_mark=names.container_mark))
        parts = copy.survey()
        status, refusal = parts.pop('status'), parts.pop('refusal')
        if refusal == CopyUnprovenError.CODE:
            state = UNPROVEN
        elif status is None and (parts[CONTAINERS] or parts[WORK_DIRECTORY]):
            state = PREPARING  # a run that is still fetching the artifact, or was killed there, has written no state yet
        else:
            state = status or NONE
        facts = {'database': live, 'copy': names.database, 'state': state, 'parts': parts}
        try:
            recorded = copy.read_state()
        except CopyUnprovenError:
            recorded = None
        if recorded is not None:
            tenant = tenant or recorded.artifact.source
            since = recorded.ready_at or recorded.started_at
            facts.update(source_backup=recorded.artifact.payload(), captured_at=recorded.artifact.ref.captured_at.isoformat(),
                         started_at=recorded.started_at, ready_at=recorded.ready_at, upgrade_required=recorded.upgrade_required,
                         age_seconds=(self.now - datetime.fromisoformat(since)).total_seconds())
        if tenant is not None:
            facts['tenant_state'] = tenant_state(published_binding(tenant, self.read_binding), live)
            facts['orphan'] = state != NONE and facts['tenant_state'] != BOUND
        return _entry(tenant=tenant, **facts)


def _entry(**facts: object) -> dict[str, object]:
    """One copy as ``status`` prints it: a fact nobody knows is null. ``orphan`` is a copy whose tenant is gone."""
    unknown = ('tenant', 'tenant_state', 'database', 'copy', 'source_backup', 'captured_at', 'started_at', 'ready_at', 'age_seconds',
               'upgrade_required', 'parts')
    return {**dict.fromkeys(unknown), 'orphan': False, **facts}
