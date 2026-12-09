"""Periodic reconciliation of FreeSWITCH ``mod_json_cdr`` files against the queue (design D2, 4.4, 4.6).

A call whose live ESL events were lost before reaching the queue is recovered once from its FreeSWITCH JSON
CDR file, scoped strictly by tenant domain / tenant id. Files written within ``LIVE_RACE_SETTLE_SECONDS``
wait one pass so the live ESL stream can mark the leg first and prevent duplicate events.
"""

from __future__ import annotations

import json
import logging
import time
from typing import TYPE_CHECKING, Any

from pbx_agent.events import cdr_call_event
from pbx_agent.recordings import handle_call_recording

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from pbx_agent.queue import EventQueue
    from pbx_agent.tenants import TenantConfig, TenantRegistry

log = logging.getLogger(__name__)

LIVE_RACE_SETTLE_SECONDS = 60


def _resolve_cdr_tenant(
    cdr: dict[str, Any],
    tenants: TenantRegistry,
    *,
    subdir_tenant: str | None = None,
) -> TenantConfig | None:
    """Resolve one FreeSWITCH JSON CDR strictly to its tenant; reject unknown or conflicting markers."""
    variables = cdr.get("variables")
    if not isinstance(variables, dict):
        return None

    matched_ids: set[str] = set()
    if subdir_tenant is not None:
        t = tenants.by_tenant_id(subdir_tenant)
        if t is None:
            return None
        matched_ids.add(t.tenant_id)

    raw_tid = str(variables.get("liwan_tenant_id") or "").strip()
    if raw_tid:
        t = tenants.by_tenant_id(raw_tid)
        if t is None:
            return None
        matched_ids.add(t.tenant_id)

    raw_domain = str(variables.get("domain_name") or "").strip()
    if raw_domain:
        t = tenants.by_domain(raw_domain)
        if t is None:
            return None
        matched_ids.add(t.tenant_id)

    context = _cdr_context(cdr)
    if context.lower().startswith("tenant_"):
        t = tenants.by_context(context)
        if t is None:
            return None
        matched_ids.add(t.tenant_id)

    if len(matched_ids) != 1:
        return None
    return tenants.by_tenant_id(next(iter(matched_ids)))


def _cdr_context(cdr: dict[str, Any]) -> str:
    callflow = cdr.get("callflow")
    first = callflow[0] if isinstance(callflow, list) and callflow else callflow
    if isinstance(first, dict):
        profile = first.get("caller_profile")
        if isinstance(profile, dict):
            ctx = profile.get("context")
            if isinstance(ctx, str):
                return ctx.strip()
    return ""


def _cdr_end_epoch(cdr: dict[str, Any]) -> float | None:
    variables = cdr.get("variables")
    if not isinstance(variables, dict):
        return None
    for key in ("end_uepoch", "end_epoch"):
        raw = variables.get(key)
        if raw is None or isinstance(raw, bool):
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if value <= 0:
            continue
        return value / 1_000_000.0 if value > 1_000_000_000_000 else value
    return None


class Reconciler:
    """One pass over FreeSWITCH JSON CDR files in ``cdr_dir`` scoped per tenant."""

    def __init__(
        self,
        queue: EventQueue,
        *,
        tenants: TenantRegistry,
        cdr_dir: Path | None,
        recordings_dir: Path,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._queue = queue
        self._tenants = tenants
        self._cdr_dir = cdr_dir
        self._recordings_dir = recordings_dir
        self._clock = clock

    def run_once(self) -> int:
        if self._cdr_dir is None or not self._cdr_dir.is_dir():
            return 0
        now = self._clock()
        moment = int(now)
        recovered = 0
        for path, subdir_tenant in self._iter_cdr_files():
            try:
                stat = path.stat()
            except OSError:
                continue
            if now - stat.st_mtime < LIVE_RACE_SETTLE_SECONDS:
                continue
            try:
                cdr = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(cdr, dict):
                continue
            end_epoch = _cdr_end_epoch(cdr)
            if end_epoch is not None and now - end_epoch < LIVE_RACE_SETTLE_SECONDS:
                continue
            tenant = _resolve_cdr_tenant(cdr, self._tenants, subdir_tenant=subdir_tenant)
            if tenant is None or self._queue.is_tenant_purged(tenant.tenant_id):
                continue
            payload = cdr_call_event(cdr, database=tenant.database, now=now)
            if payload is None:
                continue
            uniqueid = payload["call"]["uniqueid"]
            if self._queue.enqueue_for_leg(tenant.tenant_id, uniqueid, payload, now=moment) is not None:
                recovered += 1
                handle_call_recording(self._queue, self._recordings_dir, tenant, payload, now=now)
        return recovered

    def _iter_cdr_files(self) -> list[tuple[Path, str | None]]:
        assert self._cdr_dir is not None
        entries: list[tuple[Path, str | None]] = []
        try:
            items = sorted(self._cdr_dir.iterdir(), key=lambda p: p.name)
        except OSError:
            return entries
        for item in items:
            if item.is_symlink():
                continue
            if item.is_file() and item.name.endswith(".json"):
                entries.append((item, None))
            elif item.is_dir():
                try:
                    sub_items = sorted(item.iterdir(), key=lambda p: p.name)
                except OSError:
                    continue
                for sub in sub_items:
                    if not sub.is_symlink() and sub.is_file() and sub.name.endswith(".json"):
                        entries.append((sub, item.name))
        return entries
