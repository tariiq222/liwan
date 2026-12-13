"""Bounded recent human handling observations for approximate queue waiting times."""
from __future__ import annotations

import math
import threading
from collections import OrderedDict, deque

WINDOW_SECONDS = 1800
MAX_HANDLING_SECONDS = 7200
MAX_ACTIVE_CALLS = 4096
MAX_QUEUES = 256
MAX_SAMPLES = 64
MIN_SAMPLES = 3
MAX_PROMPT_MINUTES = 60


class WaitEstimates:
    """Volatile evidence only: a reconnect/restart starts cold rather than guessing missed conversations."""

    def __init__(self):
        self._lock = threading.Lock()
        self._active = OrderedDict()
        self._samples = OrderedDict()

    def bridged(self, tenant_id: str, queue_id: int, caller: str, *, now: float) -> None:
        with self._lock:
            self._active[caller] = (tenant_id, queue_id, now)
            while len(self._active) > MAX_ACTIVE_CALLS:
                self._active.popitem(last=False)

    def completed(self, caller: str, *, now: float) -> None:
        with self._lock:
            active = self._active.pop(caller, None)
            if active is None:
                return
            tenant_id, queue_id, started = active
            duration = now - started
            if not 0 < duration <= MAX_HANDLING_SECONDS:
                return
            key = (tenant_id, queue_id)
            samples = self._samples.setdefault(key, deque(maxlen=MAX_SAMPLES))
            samples.append((now, duration))
            self._samples.move_to_end(key)
            while len(self._samples) > MAX_QUEUES:
                self._samples.popitem(last=False)

    def clear(self, tenant_id: str | None = None) -> None:
        with self._lock:
            if tenant_id is None:
                self._active.clear()
                self._samples.clear()
            else:
                self._active = OrderedDict((caller, row) for caller, row in self._active.items() if row[0] != tenant_id)
                self._samples = OrderedDict((key, rows) for key, rows in self._samples.items() if key[0] != tenant_id)

    def minutes(self, tenant_id: str, queue_id: int, *, now: float, ahead: int, staff: int, busy: int,
                wrap_up_seconds: int, remaining_seconds: float) -> int | None:
        with self._lock:
            samples = self._samples.get((tenant_id, queue_id), ())
            recent = [duration for ended, duration in samples if 0 <= now - ended <= WINDOW_SECONDS]
        if len(recent) < MIN_SAMPLES or staff <= 0 or not 0 <= busy <= staff or ahead < 0 or staff - busy > ahead:
            return None
        # Each person ahead or occupied staff member consumes a handling+wrap-up share of reachable capacity.
        seconds = (sum(recent) / len(recent) + wrap_up_seconds) * (ahead + busy) / staff
        if seconds < 60 or seconds > MAX_PROMPT_MINUTES * 60 or seconds >= remaining_seconds:
            return None
        minutes = math.ceil(seconds / 60)
        return minutes if minutes * 60 <= remaining_seconds else None
