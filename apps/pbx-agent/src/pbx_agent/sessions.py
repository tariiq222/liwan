"""Multi-tenant WebRTC SIP session lifecycle: password rotation with overlap, atomic cell-db writes, revocation and reaping.

Every session is strictly scoped by ``(tenant_id, extension)`` so two tenants sharing a FreeSWITCH cell can both
assign extension ``1001`` with completely independent locks, auth slots, passwords and expiry timers. Each session
allocates ``slot = secrets.token_hex(4)`` with ``auth_id = f"{ext}_{slot}"`` and ``auth_username = f"{ext}-{slot}"``,
keeping at most the immediately preceding live session during the overlap window.
"""

from __future__ import annotations

import logging
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from pbx_agent.cell_db import CellStore, CellStoreError
from pbx_agent.signing import turn_rest_credentials

if TYPE_CHECKING:
    from collections.abc import Callable

    from pbx_agent.settings import Settings
    from pbx_agent.tenants import TenantConfig

log = logging.getLogger(__name__)

SESSION_PASSWORD_BYTES = 18
SLOT_BYTES = 4
REAP_TICK_SECONDS = 5
REAP_STALE_SECONDS = 60

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    tenant_id TEXT NOT NULL,
    auth_id TEXT NOT NULL,
    extension TEXT NOT NULL,
    auth_username TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    PRIMARY KEY (tenant_id, auth_id)
);
CREATE INDEX IF NOT EXISTS sessions_tenant_ext_created ON sessions (tenant_id, extension, created_at);
"""


@dataclass(frozen=True)
class IssuedSession:
    """One minted browser registration session ready to return to Odoo."""

    ws_url: str
    extension: str
    auth_username: str
    password: str
    ice_servers: list[dict]
    expires_in_seconds: int


def ice_servers_for_session(
    *,
    extension: str,
    stun_url: str | None,
    turn_url: str | None,
    turn_secret: str | None,
    session_seconds: int,
    now: float,
) -> list[dict]:
    """Build the ICE server list for one session, minting fresh coturn REST credentials when TURN is configured."""
    servers: list[dict] = []
    if stun_url:
        servers.append({"urls": stun_url})
    if turn_url and turn_secret:
        username, credential = turn_rest_credentials(
            turn_secret,
            extension,
            session_seconds=session_seconds,
            now=now,
        )
        servers.append({"urls": turn_url, "username": username, "credential": credential})
    return servers


class SessionManager:
    """Tracks active WebRTC SIP sessions per ``(tenant_id, extension)`` in SQLite and writes ``cell-db`` rows."""

    def __init__(
        self,
        settings: Settings,
        store: CellStore,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._settings = settings
        self._store = store
        self._clock = clock
        self._db_lock = threading.Lock()
        self._locks_guard = threading.Lock()
        self._ext_locks: dict[tuple[str, str], threading.Lock] = {}
        self._connection = sqlite3.connect(str(settings.queue_path), timeout=10, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        with self._db_lock:
            self._connection.execute("PRAGMA journal_mode=WAL")
            self._connection.execute("PRAGMA synchronous=FULL")
            self._connection.executescript(SCHEMA)
            self._connection.commit()

    def _lock_for(self, tenant_id: str, extension: str) -> threading.Lock:
        key = (tenant_id, extension)
        with self._locks_guard:
            lock = self._ext_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._ext_locks[key] = lock
            return lock

    def _load_extension_rows(self, tenant_id: str, extension: str) -> list[sqlite3.Row]:
        with self._db_lock:
            return self._connection.execute(
                "SELECT tenant_id, auth_id, extension, auth_username, created_at, expires_at "
                "FROM sessions WHERE tenant_id = ? AND extension = ? ORDER BY created_at DESC, rowid DESC",
                (tenant_id, extension),
            ).fetchall()

    def _next_slot(self, tenant_id: str, extension: str, existing_ids: set[str]) -> tuple[str, str]:
        while True:
            slot = secrets.token_hex(SLOT_BYTES)
            auth_id = f"{tenant_id}_{extension}_{slot}"
            if auth_id not in existing_ids:
                return auth_id, f"{extension}-{slot}"

    def issue(self, tenant: TenantConfig, extension: str, *, company_id: int | None = None, now: float | None = None) -> IssuedSession:
        """Mint a new session for ``(tenant, extension)``, keeping at most one preceding live session for overlap."""
        tenant_id = tenant.tenant_id
        with self._lock_for(tenant_id, extension):
            moment = self._clock() if now is None else now
            rows = self._load_extension_rows(tenant_id, extension)
            existing_ids = {str(row["auth_id"]) for row in rows}
            auth_id, auth_username = self._next_slot(tenant_id, extension, existing_ids)
            password = secrets.token_urlsafe(SESSION_PASSWORD_BYTES)

            live = [row for row in rows if float(row["expires_at"]) > moment]
            expired = [row for row in rows if float(row["expires_at"]) <= moment]

            kept: list[tuple[str, float]] = []
            stale_ids: list[str] = []
            if self._settings.session_overlap_seconds > 0 and live:
                prev = live[0]
                overlap_until = min(float(prev["expires_at"]), moment + self._settings.session_overlap_seconds)
                kept.append((str(prev["auth_id"]), overlap_until))
                stale_ids.extend(str(row["auth_id"]) for row in live[1:])
                stale_ids.extend(str(row["auth_id"]) for row in expired)
            else:
                stale_ids.extend(str(row["auth_id"]) for row in live)
                stale_ids.extend(str(row["auth_id"]) for row in expired)

            # The session is recorded before its password reaches cell-db, so the reaper knows of every password the
            # cell may hold: a failure or a crash between the two writes never leaves one without an expiry.
            expires_at = moment + self._settings.session_seconds
            with self._db_lock, self._connection:
                self._connection.execute(
                    "INSERT INTO sessions (tenant_id, auth_id, extension, auth_username, created_at, expires_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (tenant_id, auth_id, extension, auth_username, moment, expires_at),
                )

            try:
                self._store.upsert_extension_session(
                    tenant_id,
                    extension=extension,
                    auth_id=auth_id,
                    auth_username=auth_username,
                    password=password,
                    expires_at=expires_at,
                    drop_auth_ids=stale_ids,
                    company_id=company_id,
                )
            except CellStoreError:
                # The commit may have reached cell-db all the same. Nobody was given this password, so its row stays
                # and is due at once: the reaper removes it from cell-db.
                with self._db_lock, self._connection:
                    self._connection.execute(
                        "UPDATE sessions SET expires_at = ? WHERE tenant_id = ? AND auth_id = ?",
                        (moment, tenant_id, auth_id),
                    )
                raise

            with self._db_lock, self._connection:
                for kept_id, overlap_until in kept:
                    self._connection.execute(
                        "UPDATE sessions SET expires_at = ? WHERE tenant_id = ? AND auth_id = ?",
                        (overlap_until, tenant_id, kept_id),
                    )
                for stale_id in stale_ids:
                    self._connection.execute(
                        "DELETE FROM sessions WHERE tenant_id = ? AND auth_id = ?",
                        (tenant_id, stale_id),
                    )

            ice_servers = ice_servers_for_session(
                extension=extension,
                stun_url=self._settings.stun_url,
                turn_url=self._settings.turn_url,
                turn_secret=self._settings.turn_secret,
                session_seconds=self._settings.session_seconds,
                now=moment,
            )
            return IssuedSession(
                ws_url=tenant.public_ws_url,
                extension=extension,
                auth_username=auth_username,
                password=password,
                ice_servers=ice_servers,
                expires_in_seconds=self._settings.session_seconds,
            )

    def revoke(self, tenant: TenantConfig, extension: str) -> None:
        """Delete all active sessions of ``(tenant, extension)`` from ``cell-db`` and SQLite."""
        tenant_id = tenant.tenant_id
        with self._lock_for(tenant_id, extension):
            self._store.revoke_extension_sessions(tenant_id, extension=extension, auth_ids=())
            with self._db_lock, self._connection:
                self._connection.execute(
                    "DELETE FROM sessions WHERE tenant_id = ? AND extension = ?",
                    (tenant_id, extension),
                )

    def reap(self, *, now: float | None = None) -> int:
        """Delete expired or past-overlap sessions from ``cell-db`` and SQLite across all tenants."""
        moment = self._clock() if now is None else now
        with self._db_lock:
            pairs = [
                (str(row["tenant_id"]), str(row["extension"]))
                for row in self._connection.execute(
                    "SELECT DISTINCT tenant_id, extension FROM sessions WHERE expires_at <= ?",
                    (moment,),
                ).fetchall()
            ]

        cleaned = 0
        for tenant_id, extension in pairs:
            with self._lock_for(tenant_id, extension):
                rows = self._load_extension_rows(tenant_id, extension)
                live = [row for row in rows if float(row["expires_at"]) > moment]
                expired = [row for row in rows if float(row["expires_at"]) <= moment]
                if not expired:
                    continue
                expired_ids = [str(row["auth_id"]) for row in expired]
                try:
                    self._store.revoke_extension_sessions(
                        tenant_id,
                        extension=extension,
                        auth_ids=expired_ids if live else (),
                    )
                except CellStoreError as exc:
                    log.warning("session reap for %s/%s deferred: %s", tenant_id, extension, type(exc).__name__)
                    continue

                with self._db_lock, self._connection:
                    for auth_id in expired_ids:
                        self._connection.execute(
                            "DELETE FROM sessions WHERE tenant_id = ? AND auth_id = ?",
                            (tenant_id, auth_id),
                        )
                cleaned += len(expired_ids)
        return cleaned

    def active_sessions(self, tenant_id: str, extension: str) -> list[dict]:
        """Snapshot of stored session rows for ``(tenant_id, extension)`` (newest first)."""
        return [dict(row) for row in self._load_extension_rows(tenant_id, extension)]

    def purge_tenant(self, tenant_id: str) -> int:
        """Delete every local SQLite session row belonging strictly to ``tenant_id``."""
        with self._db_lock, self._connection:
            rc = self._connection.execute("DELETE FROM sessions WHERE tenant_id = ?", (tenant_id,)).rowcount
            return rc if rc > 0 else 0

    def close(self) -> None:
        with self._db_lock:
            self._connection.close()
