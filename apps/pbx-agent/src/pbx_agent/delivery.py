"""Multi-tenant delivery of queued events to Odoo (design D2, 4.5, 4.6).

Each queued row carries its ``tenant_id``; the delivery worker resolves that tenant from ``TenantRegistry``
and signs the stored bytes with THAT tenant's derived ``events_key`` before posting to THAT tenant's
``odoo_events_url``. A row whose tenant is not in the registry is never sent to another tenant.
"""

from __future__ import annotations

import logging
import time
import urllib.error
import urllib.request
from typing import TYPE_CHECKING

from pbx_agent.signing import event_headers

if TYPE_CHECKING:
    from collections.abc import Callable

    from pbx_agent.queue import EventQueue
    from pbx_agent.tenants import TenantRegistry

log = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 5
BACKOFF_BASE_SECONDS = 2
BACKOFF_MAX_SECONDS = 300
BATCH_SIZE = 20
WORKER_STALE_SECONDS = BATCH_SIZE * REQUEST_TIMEOUT_SECONDS + 60


def post_json(url: str, body: bytes, headers: dict[str, str], timeout: float) -> int:
    """One request; an HTTP error is a status, any other transport failure is an exception for the caller to retry."""
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", **headers},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status)
    except urllib.error.HTTPError as exc:
        return int(exc.code)


def backoff_seconds(attempts: int) -> int:
    """Exponential, capped: 2, 4, 8, ... 300 seconds after the first failure."""
    if attempts <= 0:
        return 0
    return min(BACKOFF_BASE_SECONDS * 2 ** (attempts - 1), BACKOFF_MAX_SECONDS)


class Delivery:
    """One pass over due rows across all tenants in the cell."""

    def __init__(
        self,
        queue: EventQueue,
        *,
        tenants: TenantRegistry,
        post: Callable[[str, bytes, dict[str, str], float], int] = post_json,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._queue = queue
        self._tenants = tenants
        self._post = post
        self._clock = clock
        self.last_success_at: float | None = None

    def run_once(self) -> int:
        delivered = 0
        for event in self._queue.due(now=int(self._clock()), limit=BATCH_SIZE):
            sent_at = int(self._clock())
            if self._queue.is_tenant_purged(event.tenant_id):
                self._queue.purge_tenant(event.tenant_id, now=sent_at)
                continue
            tenant = self._tenants.by_tenant_id(event.tenant_id)
            if tenant is None:
                attempts = event.attempts + 1
                self._queue.retry(
                    event.event_id,
                    attempts=attempts,
                    next_attempt_at=sent_at + backoff_seconds(attempts),
                )
                log.warning("event delivery deferred: unknown tenant %s", event.tenant_id)
                continue

            headers = event_headers(tenant.events_key, event.body, sent_at)
            try:
                status = self._post(tenant.odoo_events_url, event.body, headers, REQUEST_TIMEOUT_SECONDS)
            except Exception as exc:  # noqa: BLE001 — any transport failure retries the same row
                status = None
                log.warning("event delivery failed, retrying: %s", type(exc).__name__)
            if status is not None and 200 <= status < 300:
                self._queue.acknowledge(event.event_id, now=sent_at)
                self.last_success_at = sent_at
                delivered += 1
                continue
            attempts = event.attempts + 1
            next_attempt_at = sent_at + backoff_seconds(attempts)
            self._queue.retry(event.event_id, attempts=attempts, next_attempt_at=next_attempt_at)
            if status is not None:
                log.warning("event delivery answered %d, retry %d scheduled", status, attempts)
        return delivered
