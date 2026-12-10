"""Turning one live FreeSWITCH ESL event into tenant-scoped queued rows (design D2, 4.4, 4.5).

Every ESL event is resolved STRICTLY to one tenant via its FreeSWITCH domain / context / tenant header:
unknown domains and conflicting tenant markers are dropped immediately and never guessed. Live calls
are tracked per ``(tenant_id, linkedid)`` so retention protection and recording-ready announcements are
completely isolated across tenants sharing the same cell.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING, Any, NamedTuple

from pbx_agent.events import esl_call_event, esl_linkedid
from pbx_agent.recordings import handle_call_recording

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from pbx_agent.queue import EventQueue
    from pbx_agent.tenants import TenantConfig, TenantRegistry

log = logging.getLogger(__name__)

LIVE_LEG_WINDOW_SECONDS = 12 * 60 * 60


def resolve_event_tenant(event: dict[str, Any], tenants: TenantRegistry) -> TenantConfig | None:
    """Resolve one ESL event strictly from authoritative server-set markers; fail closed on absence or conflict.

    Never reads untrusted SIP request headers (``variable_sip_req_host`` / ``variable_sip_from_host``), so
    unauthenticated SIP scanners targeting a tenant hostname in ``public`` cannot inject events into any tenant.
    """
    matched_ids: set[str] = set()

    for tid_header in ("variable_liwan_tenant_id", "variable_accountcode"):
        raw_tid = (event.get(tid_header) or "").strip()
        if raw_tid:
            t = tenants.by_tenant_id(raw_tid)
            if t is None:
                return None
            matched_ids.add(t.tenant_id)

    raw_ctx = (event.get("Caller-Context") or "").strip()
    if raw_ctx.lower().startswith("tenant_"):
        t = tenants.by_context(raw_ctx)
        if t is None:
            return None
        matched_ids.add(t.tenant_id)

    for domain_header in ("variable_domain_name", "variable_dialed_domain"):
        raw_domain = (event.get(domain_header) or "").strip()
        if raw_domain:
            t = tenants.by_domain(raw_domain)
            if t is None:
                return None
            matched_ids.add(t.tenant_id)

    presence = (event.get("Channel-Presence-ID") or "").strip()
    if "@" in presence:
        pres_domain = presence.rsplit("@", 1)[1].strip()
        if pres_domain:
            t = tenants.by_domain(pres_domain)
            if t is None:
                return None
            matched_ids.add(t.tenant_id)

    if len(matched_ids) != 1:
        return None
    return tenants.by_tenant_id(next(iter(matched_ids)))


class EslIngest:
    """The live ESL stream's writer into the multi-tenant queue."""

    def __init__(
        self,
        queue: EventQueue,
        *,
        tenants: TenantRegistry,
        recordings_dir: Path,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._queue = queue
        self._tenants = tenants
        self._recordings_dir = recordings_dir
        self._live = _LiveLegs(clock=clock)

    def handle(self, event: dict[str, Any], *, now: float) -> None:
        """Route one ESL event strictly by tenant domain, track live legs, and announce recordings on hangup."""
        tenant = resolve_event_tenant(event, self._tenants)
        if tenant is None or self._queue.is_tenant_purged(tenant.tenant_id):
            return
        linkedid = esl_linkedid(event)
        if linkedid is not None:
            self._live.observed(tenant.tenant_id, linkedid, now=now)
        payload = esl_call_event(event, database=tenant.database, now=now)
        if payload is None:
            return
        call = payload["call"]
        if call["state"] != "ringing":
            # A leg keeps the call it started in: FreeSWITCH can hang up a bridged leg under that leg's own UUID.
            call["linkedid"] = self._live.call_of(tenant.tenant_id, call["uniqueid"]) or call["linkedid"]
        moment = int(now)
        self._queue.enqueue(tenant.tenant_id, payload, now=moment)
        if call["state"] == "ringing":
            self._live.started(tenant.tenant_id, call["linkedid"], call["uniqueid"], now=now)
        elif call["state"] == "ended":
            self._queue.mark_leg(tenant.tenant_id, call["uniqueid"], now=moment)
            if self._live.ended(tenant.tenant_id, call["linkedid"], call["uniqueid"]):
                handle_call_recording(self._queue, self._recordings_dir, tenant, payload, now=now)

    def live_call(self, tenant_id: str, linkedid: str) -> bool:
        """Whether the stream proved a leg of ``(tenant_id, linkedid)`` active within the 12-hour window."""
        return self._live.live(tenant_id, linkedid)

    def stream_connected(self) -> None:
        """Forget every leg when the ESL stream (re)connects."""
        self._live.clear()

    def purge_tenant(self, tenant_id: str) -> int:
        """Forget every tracked live leg belonging strictly to ``tenant_id``."""
        return self._live.clear_tenant(tenant_id)


class _Call(NamedTuple):
    legs: frozenset[str]
    last_seen: float


class _LiveLegs:
    """The active legs of each ``(tenant_id, linkedid)`` observed on the ESL stream."""

    def __init__(self, *, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._live: dict[tuple[str, str], _Call] = {}

    def started(self, tenant_id: str, linkedid: str, uniqueid: str, *, now: float) -> None:
        key = (tenant_id, linkedid)
        with self._lock:
            call = self._live.get(key)
            legs = frozenset() if call is None else call.legs
            self._live[key] = _Call(legs=legs | {uniqueid}, last_seen=now)

    def call_of(self, tenant_id: str, uniqueid: str) -> str | None:
        """The ``linkedid`` the active leg ``uniqueid`` started in."""
        with self._lock:
            return next(
                (linkedid for (owner, linkedid), call in self._live.items() if owner == tenant_id and uniqueid in call.legs),
                None,
            )

    def observed(self, tenant_id: str, linkedid: str, *, now: float) -> None:
        key = (tenant_id, linkedid)
        with self._lock:
            call = self._live.get(key)
            if call is not None:
                self._live[key] = _Call(legs=call.legs, last_seen=now)

    def ended(self, tenant_id: str, linkedid: str, uniqueid: str) -> bool:
        """Drop one leg; ``True`` when the call has no active leg left."""
        key = (tenant_id, linkedid)
        with self._lock:
            call = self._live.get(key)
            if call is not None and call.legs - {uniqueid}:
                self._live[key] = _Call(legs=call.legs - {uniqueid}, last_seen=call.last_seen)
                return False
            self._live.pop(key, None)
            return True

    def live(self, tenant_id: str, linkedid: str) -> bool:
        key = (tenant_id, linkedid)
        with self._lock:
            call = self._live.get(key)
            if call is None:
                return False
            idle = self._clock() - call.last_seen
            if idle < LIVE_LEG_WINDOW_SECONDS:
                return True
            del self._live[key]
        log.info("live leg expired: tenant %s call %s last observed %d seconds ago", tenant_id, linkedid, int(idle))
        return False

    def clear(self) -> None:
        with self._lock:
            self._live.clear()

    def clear_tenant(self, tenant_id: str) -> int:
        with self._lock:
            keys = [key for key in self._live if key[0] == tenant_id]
            for key in keys:
                del self._live[key]
            return len(keys)
