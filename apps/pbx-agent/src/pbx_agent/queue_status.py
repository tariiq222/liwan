"""Short-lived, sanitized queue snapshots. Request handling never waits on FreeSWITCH.

Only queues explicitly requested by a signed Odoo request are polled. A separate worker has
one ESL connection at a time and a bounded sweep; it cannot delay callcenter actions.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from pbx_agent.callcenter import AGENT_EXTENSION, queue_name, split_table
from pbx_agent.cell_db import CellStoreError
from pbx_agent.esl import EslError

if TYPE_CHECKING:
    from collections.abc import Callable

    from pbx_agent.cell_db import CellStore
    from pbx_agent.esl import EslClient
    from pbx_agent.tenants import TenantConfig

MAX_QUEUES = 50
FRESH_SECONDS = 30
REFRESH_SECONDS = 5
INTEREST_SECONDS = 60
SWEEP_LIMIT = 4
MAX_MEMBERS = 1000
MAX_REPLY_BYTES = 1024 * 1024


@dataclass
class _Snapshot:
    tenant: TenantConfig
    queue_id: int
    requested: float
    attempted: float = 0
    measured: float | None = None
    state: str = 'warming'
    waiting: list[int] | None = None
    active: list[dict] | None = None


def _seconds(raw: str, now: float, *, optional: bool = False) -> int | None:
    if optional and raw in ('', '0'):
        return None
    if not raw.isascii() or not raw.isdigit() or not 0 < int(raw) <= now:
        raise ValueError('invalid queue timestamp')
    return int(now - int(raw))


def _members(reply: str, tenant: TenantConfig, queue_id: int, now: float) -> tuple[list[int], list[dict]]:
    """FreeSWITCH 1.10.12 returns just +OK for a genuinely empty queue."""
    if len(reply) > MAX_REPLY_BYTES:
        raise ValueError('oversized queue snapshot')
    lines = reply.strip().splitlines()
    if not lines or lines[-1] != '+OK':
        raise ValueError('incomplete queue snapshot')
    if lines == ['+OK']:
        return [], []
    header, rows = split_table(reply)
    required = {'queue', 'session_uuid', 'joined_epoch', 'bridge_epoch', 'serving_agent', 'state'}
    if not required.issubset(header) or len(set(header)) != len(header) or len(lines) > MAX_MEMBERS + 2:
        raise ValueError('invalid queue columns')
    if len(rows) != len(lines) - 2:
        raise ValueError('invalid queue row')
    waiting, active = [], []
    seen = set()
    for values in rows:
        if len(values) != len(header):
            raise ValueError('invalid queue row')
        row = dict(zip(header, values))
        if row['queue'] != queue_name(tenant, queue_id):
            raise ValueError('unexpected queue member')
        state = row['state']
        # FreeSWITCH retains abandoned members with no live session UUID.
        if state == 'Abandoned':
            continue
        if not row['session_uuid'] or row['session_uuid'] in seen:
            raise ValueError('unexpected queue member')
        seen.add(row['session_uuid'])
        if state in ('Waiting', 'Trying'):
            waiting.append(_seconds(row['joined_epoch'], now))
        elif state == 'Answered':
            seconds = _seconds(row['bridge_epoch'], now, optional=True)
            extension, _, domain = row['serving_agent'].partition('@')
            active.append({
                'extension': extension if domain == tenant.domain and AGENT_EXTENSION.fullmatch(extension) else None,
                'seconds': seconds,
            })
        else:
            raise ValueError('unknown queue state')
    return sorted(waiting, reverse=True), active


class QueueStatus:
    def __init__(self, store: CellStore, esl: EslClient, *, clock: Callable[[], float] = time.time):
        self._store, self._esl, self._clock = store, esl, clock
        self._lock = threading.Lock()
        self._refresh_lock = threading.Lock()
        self._snapshots: dict[tuple[str, int], _Snapshot] = {}
        self._cell: dict[str, str] = {}

    def read(self, tenant: TenantConfig, queue_ids: list[int]) -> dict:
        if len(queue_ids) > MAX_QUEUES or len(set(queue_ids)) != len(queue_ids):
            raise ValueError('queue limit or duplicate')
        # One tenant-local read. A cached configuration during an outage grants no fresh status.
        allowed = {row.queue_id for row in self._store.list_queues(tenant.tenant_id) if row.active and row.tenant_id == tenant.tenant_id}
        if not set(queue_ids).issubset(allowed):
            raise ValueError('unknown queue')
        now = self._clock()
        rows = []
        with self._lock:
            for queue_id in queue_ids:
                key = (tenant.tenant_id, queue_id)
                snap = self._snapshots.get(key)
                if snap is None or snap.tenant != tenant:
                    snap = self._snapshots[key] = _Snapshot(tenant, queue_id, now)
                snap.requested = now
                state = snap.state
                if state == 'ready' and (snap.measured is None or not 0 <= now - snap.measured <= FRESH_SECONDS):
                    state = 'stale'
                rows.append({
                    'queue_id': queue_id, 'state': state, 'measured_at': snap.measured,
                    'waiting_seconds': snap.waiting if state in ('ready', 'stale') else None,
                    'active': snap.active if state in ('ready', 'stale') else None,
                })
            cell = self._cell.get(tenant.tenant_id, 'unknown')
            if not rows or not all(row['state'] == 'ready' for row in rows):
                cell = 'unavailable' if any(row['state'] == 'unavailable' for row in rows) else 'unknown'
        return {'queues': rows, 'cell_state': cell}

    def forget(self, tenant_id: str) -> None:
        """A purged/reprovisioned tenant never inherits a preceding incarnation's status."""
        with self._lock:
            self._snapshots = {key: value for key, value in self._snapshots.items() if key[0] != tenant_id}
            self._cell.pop(tenant_id, None)

    def refresh(self) -> None:
        """At most four probes per sweep; expired requests disappear, oldest due goes first."""
        if not self._refresh_lock.acquire(blocking=False):
            return
        try:
            now = self._clock()
            with self._lock:
                self._snapshots = {key: value for key, value in self._snapshots.items()
                                   if now - value.requested <= INTEREST_SECONDS}
                due = sorted((snap for snap in self._snapshots.values()
                              if now - snap.attempted >= REFRESH_SECONDS), key=lambda snap: snap.attempted)[:SWEEP_LIMIT]
            for snap in due:
                waiting, active = None, None
                state, cell = 'unavailable', 'unavailable'
                try:
                    if not self._store.reachable():
                        raise CellStoreError('cell unavailable')
                    queue = self._store.get_queue(snap.tenant.tenant_id, queue_id=snap.queue_id)
                    if queue is None or queue.tenant_id != snap.tenant.tenant_id or not queue.active:
                        raise CellStoreError('queue unavailable')
                    reply = self._esl.run(f'callcenter_config queue list members {queue_name(snap.tenant, snap.queue_id)}')
                    measured = self._clock()
                    waiting, active = _members(reply, snap.tenant, snap.queue_id, measured)
                    state, cell = 'ready', 'ready'
                except (CellStoreError, EslError, ValueError):
                    measured = snap.measured
                with self._lock:
                    snap.state, snap.waiting, snap.active = state, waiting, active
                    snap.attempted, snap.measured = self._clock(), measured
                    self._cell[snap.tenant.tenant_id] = cell
        finally:
            self._refresh_lock.release()
