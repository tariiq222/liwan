"""The durable local multi-tenant event queue (design D2, 4.5, 4.6): one SQLite file, one row per event.

Every queued row, claimed call leg, and announced recording is explicitly scoped by ``tenant_id`` so the
delivery worker signs and posts each event strictly to that tenant's ``odoo_events_url`` with that tenant's
derived ``events_key``, and leg/recording deduplication never collides across tenants.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

from pbx_agent.signing import canonical_json

if TYPE_CHECKING:
    from pathlib import Path

ACKED_RETENTION_SECONDS = 24 * 60 * 60
LEG_RETENTION_SECONDS = 3 * 24 * 60 * 60

_CLAIM_LEG = "INSERT OR IGNORE INTO legs (tenant_id, leg_key, first_seen_at) VALUES (?, ?, ?)"
_CLAIM_RECORDING = "INSERT OR IGNORE INTO recordings (tenant_id, linkedid, announced_at) VALUES (?, ?, ?)"

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    tenant_id TEXT NOT NULL,
    body BLOB NOT NULL,
    created_at INTEGER NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at INTEGER NOT NULL,
    acknowledged_at INTEGER
);
CREATE INDEX IF NOT EXISTS events_due ON events (acknowledged_at, next_attempt_at);
CREATE TABLE IF NOT EXISTS legs (
    tenant_id TEXT NOT NULL,
    leg_key TEXT NOT NULL,
    first_seen_at INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, leg_key)
);
CREATE TABLE IF NOT EXISTS recordings (
    tenant_id TEXT NOT NULL,
    linkedid TEXT NOT NULL,
    announced_at INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, linkedid)
);
CREATE TABLE IF NOT EXISTS pending_uploads (
    tenant_id       TEXT NOT NULL,
    linkedid        TEXT NOT NULL,
    ended_payload   TEXT NOT NULL,
    attempts        INTEGER NOT NULL DEFAULT 0,
    next_attempt_at INTEGER NOT NULL,
    created_at      INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, linkedid)
);
CREATE INDEX IF NOT EXISTS pending_uploads_due ON pending_uploads (next_attempt_at);
CREATE TABLE IF NOT EXISTS purged_tenants (
    tenant_id TEXT PRIMARY KEY,
    purged_at INTEGER NOT NULL
);
"""


class PendingUpload(NamedTuple):
    """One finished call recording queued for upload to its tenant's object storage bucket."""

    tenant_id: str
    linkedid: str
    ended_payload: dict
    attempts: int


@dataclass(frozen=True)
class QueuedEvent:
    """One stored event, scoped to its tenant, exactly as it will be posted."""

    event_id: str
    tenant_id: str
    body: bytes
    attempts: int


class EventQueue:
    """Thread-safe access to the SQLite queue; every operation is local and scoped by ``tenant_id``."""

    def __init__(self, path: Path) -> None:
        self._lock = threading.Lock()
        self._connection = sqlite3.connect(str(path), timeout=10, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        with self._lock:
            self._connection.execute("PRAGMA journal_mode=WAL")
            self._connection.execute("PRAGMA synchronous=FULL")
            self._connection.executescript(SCHEMA)
            self._connection.commit()

    def enqueue(self, tenant_id: str, payload: dict, *, now: int) -> str:
        """Store one event for ``tenant_id`` under a new ``event_id``; every retry posts these same bytes."""
        with self._lock, self._connection:
            return self._store(tenant_id, payload, now=now)

    def enqueue_for_leg(self, tenant_id: str, leg_key: str, payload: dict, *, now: int) -> str | None:
        """Store one event and claim ``(tenant_id, leg_key)`` atomically; ``None`` when already seen."""
        with self._lock, self._connection:
            if not self._claim(_CLAIM_LEG, tenant_id, leg_key, now=now):
                return None
            return self._store(tenant_id, payload, now=now)

    def enqueue_for_recording(self, tenant_id: str, linkedid: str, payload: dict, *, now: int) -> str | None:
        """Store one event and claim ``(tenant_id, linkedid)`` atomically; ``None`` when already announced."""
        with self._lock, self._connection:
            if not self._claim(_CLAIM_RECORDING, tenant_id, linkedid, now=now):
                return None
            return self._store(tenant_id, payload, now=now)

    def mark_leg(self, tenant_id: str, leg_key: str, *, now: int) -> None:
        """Remember a call leg the live stream already delivered, so CDR reconciliation leaves it alone."""
        with self._lock, self._connection:
            self._claim(_CLAIM_LEG, tenant_id, leg_key, now=now)

    def _claim(self, claim: str, tenant_id: str, key: str, *, now: int) -> bool:
        return self._connection.execute(claim, (tenant_id, key, now)).rowcount == 1

    def _store(self, tenant_id: str, payload: dict, *, now: int) -> str:
        event_id = str(uuid.uuid4())
        body = canonical_json({**payload, "event_id": event_id})
        self._connection.execute(
            "INSERT INTO events (event_id, tenant_id, body, created_at, next_attempt_at) VALUES (?, ?, ?, ?, ?)",
            (event_id, tenant_id, body, now, now),
        )
        return event_id

    def due(self, *, now: int, limit: int = 20) -> list[QueuedEvent]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT event_id, tenant_id, body, attempts FROM events "
                "WHERE acknowledged_at IS NULL AND next_attempt_at <= ? ORDER BY seq LIMIT ?",
                (now, limit),
            ).fetchall()
        return [QueuedEvent(row["event_id"], row["tenant_id"], row["body"], row["attempts"]) for row in rows]

    def acknowledge(self, event_id: str, *, now: int) -> None:
        with self._lock, self._connection:
            self._connection.execute(
                "UPDATE events SET acknowledged_at = ? WHERE event_id = ? AND acknowledged_at IS NULL",
                (now, event_id),
            )

    def retry(self, event_id: str, *, attempts: int, next_attempt_at: int) -> None:
        with self._lock, self._connection:
            self._connection.execute(
                "UPDATE events SET attempts = ?, next_attempt_at = ? WHERE event_id = ? AND acknowledged_at IS NULL",
                (attempts, next_attempt_at, event_id),
            )

    def depth(self) -> int:
        with self._lock:
            row = self._connection.execute("SELECT COUNT(*) FROM events WHERE acknowledged_at IS NULL").fetchone()
        return int(row[0])

    def enqueue_upload(self, tenant_id: str, linkedid: str, ended_payload: dict, *, now: int) -> bool:
        """Persist a pending recording upload for ``(tenant_id, linkedid)``; returns ``False`` if already queued."""
        serialized = canonical_json(ended_payload).decode("utf-8")
        with self._lock, self._connection:
            cursor = self._connection.execute(
                "INSERT OR IGNORE INTO pending_uploads "
                "(tenant_id, linkedid, ended_payload, attempts, next_attempt_at, created_at) "
                "VALUES (?, ?, ?, 0, ?, ?)",
                (tenant_id, linkedid, serialized, now, now),
            )
            return cursor.rowcount == 1

    def due_uploads(self, *, now: int, limit: int = 20) -> list[PendingUpload]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT tenant_id, linkedid, ended_payload, attempts FROM pending_uploads "
                "WHERE next_attempt_at <= ? ORDER BY created_at, tenant_id, linkedid LIMIT ?",
                (now, limit),
            ).fetchall()
        return [
            PendingUpload(
                row["tenant_id"],
                row["linkedid"],
                json.loads(row["ended_payload"]),
                int(row["attempts"]),
            )
            for row in rows
        ]

    def mark_upload_done(self, tenant_id: str, linkedid: str) -> None:
        with self._lock, self._connection:
            self._connection.execute(
                "DELETE FROM pending_uploads WHERE tenant_id = ? AND linkedid = ?",
                (tenant_id, linkedid),
            )

    def complete_upload(self, tenant_id: str, linkedid: str, payload: dict, *, now: int) -> bool:
        """Atomically consume the pending upload and queue the ``ready`` event; ``False`` if cancelled in flight."""
        with self._lock, self._connection:
            cursor = self._connection.execute(
                "DELETE FROM pending_uploads WHERE tenant_id = ? AND linkedid = ?",
                (tenant_id, linkedid),
            )
            if cursor.rowcount == 0:
                return False
            if self._claim(_CLAIM_RECORDING, tenant_id, linkedid, now=now):
                self._store(tenant_id, payload, now=now)
            return True

    def retry_upload(self, tenant_id: str, linkedid: str, *, now: int, delay: int) -> None:
        with self._lock, self._connection:
            self._connection.execute(
                "UPDATE pending_uploads SET attempts = attempts + 1, next_attempt_at = ? "
                "WHERE tenant_id = ? AND linkedid = ?",
                (int(now) + int(delay), tenant_id, linkedid),
            )

    def cancel_upload(self, tenant_id: str, linkedid: str) -> bool:
        with self._lock, self._connection:
            cursor = self._connection.execute(
                "DELETE FROM pending_uploads WHERE tenant_id = ? AND linkedid = ?",
                (tenant_id, linkedid),
            )
            return cursor.rowcount > 0

    def has_pending_upload(self, tenant_id: str, linkedid: str) -> bool:
        """Return ``True`` when ``(tenant_id, linkedid)`` is queued or in flight for object storage upload."""
        with self._lock:
            row = self._connection.execute(
                "SELECT 1 FROM pending_uploads WHERE tenant_id = ? AND linkedid = ?",
                (tenant_id, linkedid),
            ).fetchone()
        return row is not None

    def pending_upload_count(self) -> int:
        with self._lock:
            row = self._connection.execute("SELECT COUNT(*) FROM pending_uploads").fetchone()
        return int(row[0])

    def prune(self, *, now: int) -> tuple[int, int, int]:
        """Delete acknowledged events past their window, and call legs and announced recordings past the replay horizon."""
        with self._lock, self._connection:
            events = self._connection.execute(
                "DELETE FROM events WHERE acknowledged_at IS NOT NULL AND acknowledged_at < ?",
                (now - ACKED_RETENTION_SECONDS,),
            ).rowcount
            horizon = now - LEG_RETENTION_SECONDS
            legs = self._connection.execute("DELETE FROM legs WHERE first_seen_at < ?", (horizon,)).rowcount
            recordings = self._connection.execute("DELETE FROM recordings WHERE announced_at < ?", (horizon,)).rowcount
            return events, legs, recordings

    def mark_tenant_purged(self, tenant_id: str, *, now: int | None = None) -> None:
        """Persist a deletion tombstone for ``tenant_id`` so restarts and CDR reconciliation never resurrect it."""
        moment = int(time.time()) if now is None else int(now)
        with self._lock, self._connection:
            self._connection.execute(
                "INSERT OR IGNORE INTO purged_tenants (tenant_id, purged_at) VALUES (?, ?)",
                (tenant_id, moment),
            )

    def is_tenant_purged(self, tenant_id: str) -> bool:
        """Return ``True`` when ``tenant_id`` has been purged on this cell."""
        with self._lock:
            row = self._connection.execute(
                "SELECT 1 FROM purged_tenants WHERE tenant_id = ?",
                (tenant_id,),
            ).fetchone()
        return row is not None

    def purge_tenant(self, tenant_id: str, *, now: int | None = None) -> int:
        """Atomically record the purge tombstone and delete every queued event, leg, recording and pending upload."""
        moment = int(time.time()) if now is None else int(now)
        with self._lock, self._connection:
            self._connection.execute(
                "INSERT OR IGNORE INTO purged_tenants (tenant_id, purged_at) VALUES (?, ?)",
                (tenant_id, moment),
            )
            total = 0
            for table in ("events", "legs", "recordings", "pending_uploads"):
                rc = self._connection.execute(f"DELETE FROM {table} WHERE tenant_id = ?", (tenant_id,)).rowcount
                if rc > 0:
                    total += rc
            return total

    def close(self) -> None:
        with self._lock:
            self._connection.close()
