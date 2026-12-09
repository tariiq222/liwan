"""Multi-tenant FreeSWITCH cell store (``cell-db``, design D2 2026-12-08, 4.4, 4.6).

Every tenant-scoped query requires ``tenant_id`` and constrains PostgreSQL reads/writes strictly with
``WHERE tenant_id = %s``. ``psycopg`` is imported lazily inside ``PostgresCellStore`` so pure-Python unit
tests run without a PostgreSQL driver installed. No DSN, password or driver error message ever appears in
logs, exceptions or ``repr()``.

A thread-safe per-tenant in-memory snapshot cache mirrors writes and successful reads so ``mod_xml_curl``
remains resilient during transient ``cell-db`` hiccups for routing/directory lookups, while recording policy
reads (``get_recording_config``) ALWAYS fail closed on database unavailability per design §4.4.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from pbx_agent.tenants import TenantConfig

log = logging.getLogger(__name__)

CONNECT_TIMEOUT_SECONDS = 5
MAX_IDLE_CONNECTIONS = 4
GATEWAY_NAME_RE = re.compile(r"^t_([a-z][a-z0-9_-]{0,62})_line_([1-9][0-9]*)$")

UPSERT_TENANT_SQL = (
    "INSERT INTO cell_tenants ("
    "tenant_id, domain, database, public_host, active, "
    "max_concurrent_calls, max_outbound_per_minute, max_recording_bytes, static_ip"
    ") VALUES (%s, %s, %s, %s, TRUE, %s, %s, %s, %s) "
    "ON CONFLICT (tenant_id) DO UPDATE SET "
    "domain = EXCLUDED.domain, database = EXCLUDED.database, public_host = EXCLUDED.public_host, "
    "active = TRUE, max_concurrent_calls = EXCLUDED.max_concurrent_calls, "
    "max_outbound_per_minute = EXCLUDED.max_outbound_per_minute, "
    "max_recording_bytes = EXCLUDED.max_recording_bytes, static_ip = EXCLUDED.static_ip"
)

UPSERT_EXTENSION_SQL = (
    "INSERT INTO fs_extensions (tenant_id, extension, active) VALUES (%s, %s, %s) "
    "ON CONFLICT (tenant_id, extension) DO UPDATE SET active = EXCLUDED.active"
)
SELECT_EXTENSION_ACTIVE_SQL = "SELECT active FROM fs_extensions WHERE tenant_id = %s AND extension = %s"

UPSERT_SESSION_SQL = (
    "INSERT INTO fs_extension_sessions (tenant_id, auth_id, extension, auth_username, password, expires_at) "
    "VALUES (%s, %s, %s, %s, %s, %s) "
    "ON CONFLICT (tenant_id, auth_id) DO UPDATE SET "
    "extension = EXCLUDED.extension, auth_username = EXCLUDED.auth_username, "
    "password = EXCLUDED.password, expires_at = EXCLUDED.expires_at"
)
DELETE_SESSION_BY_AUTH_SQL = "DELETE FROM fs_extension_sessions WHERE tenant_id = %s AND extension = %s AND auth_id = %s"
DELETE_ALL_SESSIONS_FOR_EXT_SQL = "DELETE FROM fs_extension_sessions WHERE tenant_id = %s AND extension = %s"
SELECT_ACTIVE_SESSIONS_BASE_SQL = (
    "SELECT tenant_id, extension, auth_id, auth_username, password, expires_at "
    "FROM fs_extension_sessions WHERE tenant_id = %s AND expires_at > %s"
)

UPSERT_LINE_SQL = (
    "INSERT INTO fs_lines ("
    "tenant_id, line_id, kind, mode, auth_method, provider_host, provider_port, "
    "auth_username, auth_password, outbound_format, caller_id, max_concurrent, active, is_default_outbound"
    ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
    "ON CONFLICT (tenant_id, line_id) DO UPDATE SET "
    "kind = EXCLUDED.kind, mode = EXCLUDED.mode, auth_method = EXCLUDED.auth_method, "
    "provider_host = EXCLUDED.provider_host, provider_port = EXCLUDED.provider_port, "
    "auth_username = EXCLUDED.auth_username, "
    "auth_password = COALESCE(EXCLUDED.auth_password, fs_lines.auth_password), "
    "outbound_format = EXCLUDED.outbound_format, caller_id = EXCLUDED.caller_id, "
    "max_concurrent = EXCLUDED.max_concurrent, active = EXCLUDED.active, "
    "is_default_outbound = EXCLUDED.is_default_outbound"
)
CLEAR_OTHER_DEFAULT_OUTBOUND_SQL = (
    "UPDATE fs_lines SET is_default_outbound = FALSE WHERE tenant_id = %s AND line_id <> %s AND is_default_outbound = TRUE"
)
DELETE_LINE_SQL = "DELETE FROM fs_lines WHERE tenant_id = %s AND line_id = %s"
DELETE_LINE_ROUTES_SQL = "DELETE FROM fs_inbound_routes WHERE tenant_id = %s AND line_id = %s"
UPSERT_INBOUND_ROUTE_SQL = (
    "INSERT INTO fs_inbound_routes (tenant_id, did, line_id, target_extension) VALUES (%s, %s, %s, %s) "
    "ON CONFLICT (tenant_id, did) DO UPDATE SET "
    "line_id = EXCLUDED.line_id, target_extension = EXCLUDED.target_extension"
)

SELECT_LINE_SQL = (
    "SELECT tenant_id, line_id, kind, mode, auth_method, provider_host, provider_port, "
    "auth_username, auth_password, outbound_format, caller_id, max_concurrent, active, is_default_outbound "
    "FROM fs_lines WHERE tenant_id = %s AND line_id = %s"
)
SELECT_LINE_ROUTES_SQL = (
    "SELECT did, target_extension FROM fs_inbound_routes WHERE tenant_id = %s AND line_id = %s ORDER BY did"
)
SELECT_ACTIVE_GATEWAYS_SQL = (
    "SELECT tenant_id, line_id, kind, mode, auth_method, provider_host, provider_port, "
    "auth_username, auth_password, outbound_format, caller_id, max_concurrent, active, is_default_outbound "
    "FROM fs_lines WHERE mode = 'a' AND active = TRUE ORDER BY tenant_id, line_id"
)
SELECT_DEFAULT_OUTBOUND_SQL = (
    "SELECT tenant_id, line_id, kind, mode, auth_method, provider_host, provider_port, "
    "auth_username, auth_password, outbound_format, caller_id, max_concurrent, active, is_default_outbound "
    "FROM fs_lines WHERE tenant_id = %s AND active = TRUE AND is_default_outbound = TRUE "
    "ORDER BY line_id LIMIT 1"
)
SELECT_MODE_B_BY_USERNAME_SQL = (
    "SELECT tenant_id, line_id, kind, mode, auth_method, provider_host, provider_port, "
    "auth_username, auth_password, outbound_format, caller_id, max_concurrent, active, is_default_outbound "
    "FROM fs_lines WHERE tenant_id = %s AND mode = 'b' AND active = TRUE AND auth_username = %s "
    "ORDER BY line_id LIMIT 1"
)
SELECT_INBOUND_ROUTE_SQL = (
    "SELECT line_id, target_extension FROM fs_inbound_routes WHERE tenant_id = %s AND did = %s"
)
SELECT_INBOUND_BY_IP_DID_SQL = (
    "SELECT r.tenant_id, r.line_id, r.target_extension, t.static_ip "
    "FROM fs_inbound_routes r "
    "JOIN fs_lines l ON l.tenant_id = r.tenant_id AND l.line_id = r.line_id "
    "JOIN cell_tenants t ON t.tenant_id = r.tenant_id "
    "WHERE t.active = TRUE AND l.active = TRUE AND l.mode = 'a' AND l.auth_method = 'ip' "
    "AND LOWER(l.provider_host) = LOWER(%s) AND r.did = %s"
)

UPSERT_RECORDING_CONFIG_SQL = (
    "INSERT INTO fs_recording_config (tenant_id, policy, announce) VALUES (%s, %s, %s) "
    "ON CONFLICT (tenant_id) DO UPDATE SET policy = EXCLUDED.policy, announce = EXCLUDED.announce"
)
SELECT_RECORDING_CONFIG_SQL = "SELECT tenant_id, policy, announce FROM fs_recording_config WHERE tenant_id = %s"

SELECT_TENANT_DATABASE_SQL = "SELECT database FROM cell_tenants WHERE tenant_id = %s"
SELECT_TENANT_ID_BY_DATABASE_SQL = "SELECT tenant_id FROM cell_tenants WHERE database = %s"
SELECT_TENANT_LINE_IDS_SQL = "SELECT line_id FROM fs_lines WHERE tenant_id = %s AND mode = 'a' ORDER BY line_id"
DELETE_TENANT_INBOUND_ROUTES_SQL = "DELETE FROM fs_inbound_routes WHERE tenant_id = %s"
DELETE_TENANT_LINES_SQL = "DELETE FROM fs_lines WHERE tenant_id = %s"
DELETE_TENANT_SESSIONS_SQL = "DELETE FROM fs_extension_sessions WHERE tenant_id = %s"
DELETE_TENANT_EXTENSIONS_SQL = "DELETE FROM fs_extensions WHERE tenant_id = %s"
DELETE_TENANT_RECORDING_CONFIG_SQL = "DELETE FROM fs_recording_config WHERE tenant_id = %s"
DELETE_TENANT_SQL = "DELETE FROM cell_tenants WHERE tenant_id = %s"


class CellStoreError(RuntimeError):
    """A failed ``cell-db`` operation. Never includes the DSN, credentials or database error text."""


@dataclass(frozen=True)
class ExtensionSessionRow:
    tenant_id: str
    extension: str
    auth_id: str
    auth_username: str
    password: str
    expires_at: float

    def __repr__(self) -> str:
        return (
            f"ExtensionSessionRow(tenant_id={self.tenant_id!r}, extension={self.extension!r}, "
            f"auth_id={self.auth_id!r}, auth_username={self.auth_username!r})"
        )


@dataclass(frozen=True)
class LineRouteRow:
    did: str
    target_extension: str


@dataclass(frozen=True)
class LineRow:
    tenant_id: str
    line_id: int
    kind: str
    mode: str
    auth_method: str
    provider_host: str | None
    provider_port: int
    auth_username: str | None
    auth_password: str | None
    outbound_format: str | None
    caller_id: str | None
    max_concurrent: int
    active: bool
    is_default_outbound: bool
    routes: tuple[LineRouteRow, ...] = ()

    @property
    def gateway_name(self) -> str:
        return f"t_{self.tenant_id}_line_{self.line_id}"

    def __repr__(self) -> str:
        return (
            f"LineRow(tenant_id={self.tenant_id!r}, line_id={self.line_id}, mode={self.mode!r}, "
            f"auth_method={self.auth_method!r}, active={self.active})"
        )


@dataclass(frozen=True)
class RecordingConfigRow:
    tenant_id: str
    policy: str
    announce: bool | None


@dataclass(frozen=True)
class TenantPurgeResult:
    """Counts and line IDs removed when purging a deleted tenant from ``cell-db``."""

    existed: bool
    line_ids: tuple[int, ...] = ()
    rows_deleted: int = 0


def parse_gateway_name(gw_name: str) -> tuple[str, int] | None:
    """Parse ``t_{tenant_id}_line_{line_id}`` into ``(tenant_id, line_id)`` or ``None``."""
    if not isinstance(gw_name, str):
        return None
    match = GATEWAY_NAME_RE.fullmatch(gw_name.strip())
    if not match:
        return None
    return match.group(1), int(match.group(2))


def _select_ip_did_match(
    candidates: Sequence[tuple[str, int, str, str | None]],
    local_ip: str | Sequence[str] | None,
) -> tuple[str, int, str] | None:
    """Disambiguate IP-auth inbound matches using dedicated tenant ``static_ip`` when present; fail closed otherwise."""
    if not candidates:
        return None
    local_ips: set[str] = set()
    if isinstance(local_ip, str):
        if local_ip.strip():
            local_ips.add(local_ip.strip().lower())
    elif local_ip is not None:
        for item in local_ip:
            if isinstance(item, str) and item.strip():
                local_ips.add(item.strip().lower())
    if local_ips:
        dedicated = [c for c in candidates if c[3] is not None and c[3].strip().lower() in local_ips]
        if dedicated:
            if len(dedicated) == 1:
                tid, lid, ext, _ip = dedicated[0]
                return (tid, lid, ext)
            return None
    if len(candidates) != 1:
        return None
    tid, lid, ext, _ip = candidates[0]
    return (tid, lid, ext)


class CellStore(Protocol):
    """Multi-tenant storage boundary for ``cell-db``."""

    def sync_tenants(self, tenants: Sequence[TenantConfig]) -> None: ...

    def upsert_extension_session(
        self,
        tenant_id: str,
        *,
        extension: str,
        auth_id: str,
        auth_username: str,
        password: str,
        expires_at: float,
        drop_auth_ids: Sequence[str] = (),
    ) -> None: ...

    def revoke_extension_sessions(
        self,
        tenant_id: str,
        *,
        extension: str,
        auth_ids: Sequence[str] = (),
    ) -> None: ...

    def set_extension_active(self, tenant_id: str, *, extension: str, active: bool) -> None: ...

    def is_extension_active(self, tenant_id: str, *, extension: str) -> bool: ...

    def list_active_sessions(
        self,
        tenant_id: str,
        *,
        extension: str | None = None,
        auth_username: str | None = None,
        now: float | None = None,
    ) -> list[ExtensionSessionRow]: ...

    def upsert_line(
        self,
        tenant_id: str,
        *,
        line_id: int,
        kind: str,
        mode: str,
        auth_method: str,
        provider_host: str | None,
        provider_port: int,
        auth_username: str | None,
        auth_password: str | None,
        outbound_format: str | None,
        caller_id: str | None,
        max_concurrent: int,
        active: bool,
        is_default_outbound: bool,
        routes: Sequence[tuple[str, str]],
    ) -> None: ...

    def delete_line(self, tenant_id: str, *, line_id: int) -> None: ...

    def get_line(self, tenant_id: str, *, line_id: int) -> LineRow | None: ...

    def list_active_gateways(self) -> list[LineRow]: ...

    def get_default_outbound_line(self, tenant_id: str) -> LineRow | None: ...

    def find_mode_b_line_by_username(self, tenant_id: str, auth_username: str) -> LineRow | None: ...

    def find_inbound_route(self, tenant_id: str, did: str) -> tuple[int, str] | None: ...

    def find_line_by_gateway_name(self, gw_name: str) -> LineRow | None: ...

    def find_inbound_by_ip_and_did(
        self,
        source_ip: str,
        did: str,
        *,
        local_ip: str | Sequence[str] | None = None,
    ) -> tuple[str, int, str] | None: ...

    def upsert_recording_config(self, tenant_id: str, *, policy: str, announce: bool) -> None: ...

    def get_recording_config(self, tenant_id: str) -> RecordingConfigRow | None: ...

    def find_tenant_database(self, tenant_id: str) -> str | None: ...

    def find_tenant_id_by_database(self, database: str) -> str | None: ...

    def list_tenant_line_ids(self, tenant_id: str) -> tuple[int, ...]: ...

    def purge_tenant(self, tenant_id: str) -> TenantPurgeResult: ...

    def reachable(self) -> bool: ...

    def close(self) -> None: ...


@dataclass
class _TenantSnapshot:
    static_ip: str | None = None
    extensions: dict[str, bool] = field(default_factory=dict)
    sessions: dict[str, ExtensionSessionRow] = field(default_factory=dict)
    lines: dict[int, LineRow] = field(default_factory=dict)
    inbound_routes: dict[str, tuple[int, str]] = field(default_factory=dict)
    recording_config: RecordingConfigRow | None = None


class PostgresCellStore:
    """Atomic multi-tenant PostgreSQL store with thread-safe per-tenant snapshot cache for ``mod_xml_curl``."""

    def __init__(
        self,
        dsn: str,
        *,
        connect_timeout: int = CONNECT_TIMEOUT_SECONDS,
        connect: Callable[..., Any] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._dsn = dsn
        self._timeout = connect_timeout
        self._connect = connect
        self._clock = clock
        self._cache_lock = threading.Lock()
        self._cache: dict[str, _TenantSnapshot] = {}
        self._idle_lock = threading.Lock()
        self._idle: list[Any] = []
        self._closed = False

    def __repr__(self) -> str:
        """Never expose the DSN or embedded password."""
        return f"PostgresCellStore(connect_timeout={self._timeout})"

    def _tenant_cache(self, tenant_id: str) -> _TenantSnapshot:
        snap = self._cache.get(tenant_id)
        if snap is None:
            snap = _TenantSnapshot()
            self._cache[tenant_id] = snap
        return snap

    def _run(self, action: Callable[[Any], Any], *, write: bool) -> Any:
        error_types: tuple[type[BaseException], ...] = (OSError,)
        connect_fn = self._connect
        try:
            import psycopg  # noqa: PLC0415
        except ImportError as exc:
            if connect_fn is None:
                log.warning("cell database driver unavailable: %s", type(exc).__name__)
                raise CellStoreError("cell database operation failed") from None
        else:
            error_types = (psycopg.Error, OSError)
            if connect_fn is None:
                connect_fn = psycopg.connect

        try:
            with self._idle_lock:
                reused = self._idle.pop() if self._idle else None
            if reused is not None:
                try:
                    return self._exec_on(reused, action, write=write)
                except error_types as exc:
                    # The server may have dropped the connection while idle. Every query and write here is
                    # idempotent (SELECT, upsert, update or delete), so one retry on a fresh connection is safe.
                    log.info("cell database connection replaced: %s", type(exc).__name__)
            return self._exec_on(connect_fn(self._dsn, connect_timeout=self._timeout), action, write=write)
        except error_types as exc:
            log.warning("cell database %s failed: %s", "write" if write else "read", type(exc).__name__)
            raise CellStoreError("cell database operation failed") from None

    def _exec_on(self, conn: Any, action: Callable[[Any], Any], *, write: bool) -> Any:
        """Run ``action`` in one transaction on ``conn``, returning it to the idle pool only when it succeeds."""
        ok = False
        try:
            with conn.transaction():
                result = action(conn)
            ok = True
            return result
        finally:
            with self._idle_lock:
                keep = not self._closed and ok and len(self._idle) < MAX_IDLE_CONNECTIONS
                if keep:
                    self._idle.append(conn)
            if not keep:
                _close_conn(conn)

    def close(self) -> None:
        """Mark the store closed and close all idle pooled ``cell-db`` connections."""
        with self._idle_lock:
            self._closed = True
            idle, self._idle = self._idle, []
        for conn in idle:
            _close_conn(conn)

    def reachable(self) -> bool:
        try:
            self._run(lambda conn: conn.execute("SELECT 1").fetchone(), write=False)
        except CellStoreError:
            return False
        return True

    def sync_tenants(self, tenants: Sequence[TenantConfig]) -> None:
        def write(conn: Any) -> None:
            for tenant in tenants:
                conn.execute(
                    UPSERT_TENANT_SQL,
                    (
                        tenant.tenant_id,
                        tenant.domain,
                        tenant.database,
                        tenant.public_host,
                        tenant.max_concurrent_calls,
                        tenant.max_outbound_per_minute,
                        tenant.max_recording_bytes,
                        tenant.static_address,
                    ),
                )

        self._run(write, write=True)
        with self._cache_lock:
            for tenant in tenants:
                self._tenant_cache(tenant.tenant_id).static_ip = tenant.static_address

    def upsert_extension_session(
        self,
        tenant_id: str,
        *,
        extension: str,
        auth_id: str,
        auth_username: str,
        password: str,
        expires_at: float,
        drop_auth_ids: Sequence[str] = (),
    ) -> None:
        def write(conn: Any) -> None:
            conn.execute(UPSERT_EXTENSION_SQL, (tenant_id, extension, True))
            conn.execute(UPSERT_SESSION_SQL, (tenant_id, auth_id, extension, auth_username, password, int(expires_at)))
            for dropped in drop_auth_ids:
                conn.execute(DELETE_SESSION_BY_AUTH_SQL, (tenant_id, extension, dropped))

        self._run(write, write=True)
        row = ExtensionSessionRow(
            tenant_id=tenant_id,
            extension=extension,
            auth_id=auth_id,
            auth_username=auth_username,
            password=password,
            expires_at=expires_at,
        )
        with self._cache_lock:
            snap = self._tenant_cache(tenant_id)
            snap.extensions[extension] = True
            snap.sessions[auth_id] = row
            for dropped in drop_auth_ids:
                snap.sessions.pop(dropped, None)

    def revoke_extension_sessions(
        self,
        tenant_id: str,
        *,
        extension: str,
        auth_ids: Sequence[str] = (),
    ) -> None:
        def write(conn: Any) -> None:
            if auth_ids:
                for auth_id in auth_ids:
                    conn.execute(DELETE_SESSION_BY_AUTH_SQL, (tenant_id, extension, auth_id))
            else:
                conn.execute(DELETE_ALL_SESSIONS_FOR_EXT_SQL, (tenant_id, extension))

        self._run(write, write=True)
        with self._cache_lock:
            snap = self._tenant_cache(tenant_id)
            if auth_ids:
                for auth_id in auth_ids:
                    snap.sessions.pop(auth_id, None)
            else:
                for key in [k for k, v in snap.sessions.items() if v.extension == extension]:
                    del snap.sessions[key]

    def set_extension_active(self, tenant_id: str, *, extension: str, active: bool) -> None:
        def write(conn: Any) -> None:
            conn.execute(UPSERT_EXTENSION_SQL, (tenant_id, extension, active))

        self._run(write, write=True)
        with self._cache_lock:
            snap = self._tenant_cache(tenant_id)
            snap.extensions[extension] = active

    def is_extension_active(self, tenant_id: str, *, extension: str) -> bool:
        try:
            row = self._run(
                lambda conn: conn.execute(SELECT_EXTENSION_ACTIVE_SQL, (tenant_id, extension)).fetchone(),
                write=False,
            )
        except CellStoreError:
            with self._cache_lock:
                snap = self._cache.get(tenant_id)
                if snap is None:
                    return False
                if extension in snap.extensions:
                    return snap.extensions[extension]
                return any(s.extension == extension for s in snap.sessions.values())
        active = bool(row[0]) if row is not None else False
        with self._cache_lock:
            self._tenant_cache(tenant_id).extensions[extension] = active
        return active

    def list_active_sessions(
        self,
        tenant_id: str,
        *,
        extension: str | None = None,
        auth_username: str | None = None,
        now: float | None = None,
    ) -> list[ExtensionSessionRow]:
        moment = self._clock() if now is None else now
        sql = SELECT_ACTIVE_SESSIONS_BASE_SQL
        params: list[Any] = [tenant_id, moment]
        if extension is not None:
            sql += " AND extension = %s"
            params.append(extension)
        if auth_username is not None:
            sql += " AND auth_username = %s"
            params.append(auth_username)
        sql += " ORDER BY expires_at DESC"

        try:
            rows = self._run(lambda conn: conn.execute(sql, tuple(params)).fetchall(), write=False)
        except CellStoreError:
            with self._cache_lock:
                snap = self._cache.get(tenant_id)
                if snap is None:
                    return []
                results = [
                    s
                    for s in snap.sessions.values()
                    if s.expires_at > moment
                    and (extension is None or s.extension == extension)
                    and (auth_username is None or s.auth_username == auth_username)
                ]
                results.sort(key=lambda item: item.expires_at, reverse=True)
                return results

        parsed = [_session_from_row(r) for r in rows]
        with self._cache_lock:
            snap = self._tenant_cache(tenant_id)
            for item in parsed:
                snap.sessions[item.auth_id] = item
        return parsed

    def upsert_line(
        self,
        tenant_id: str,
        *,
        line_id: int,
        kind: str,
        mode: str,
        auth_method: str,
        provider_host: str | None,
        provider_port: int,
        auth_username: str | None,
        auth_password: str | None,
        outbound_format: str | None,
        caller_id: str | None,
        max_concurrent: int,
        active: bool,
        is_default_outbound: bool,
        routes: Sequence[tuple[str, str]],
    ) -> None:
        effective_default = bool(active and is_default_outbound)

        def write(conn: Any) -> None:
            if effective_default:
                conn.execute(CLEAR_OTHER_DEFAULT_OUTBOUND_SQL, (tenant_id, line_id))
            conn.execute(
                UPSERT_LINE_SQL,
                (
                    tenant_id,
                    line_id,
                    kind,
                    mode,
                    auth_method,
                    provider_host,
                    provider_port,
                    auth_username,
                    auth_password,
                    outbound_format,
                    caller_id,
                    max_concurrent,
                    active,
                    effective_default,
                ),
            )
            conn.execute(DELETE_LINE_ROUTES_SQL, (tenant_id, line_id))
            if active:
                for did, ext in routes:
                    conn.execute(UPSERT_INBOUND_ROUTE_SQL, (tenant_id, did, line_id, ext))

        self._run(write, write=True)
        with self._cache_lock:
            snap = self._tenant_cache(tenant_id)
            existing = snap.lines.get(line_id)
            kept_password = auth_password if auth_password is not None else (existing.auth_password if existing else None)
            if effective_default:
                for other_id, other_line in list(snap.lines.items()):
                    if other_id != line_id and other_line.is_default_outbound:
                        snap.lines[other_id] = _replace_default(other_line, False)
            route_rows = tuple(LineRouteRow(did=did, target_extension=ext) for did, ext in routes) if active else ()
            snap.lines[line_id] = LineRow(
                tenant_id=tenant_id,
                line_id=line_id,
                kind=kind,
                mode=mode,
                auth_method=auth_method,
                provider_host=provider_host,
                provider_port=provider_port,
                auth_username=auth_username,
                auth_password=kept_password,
                outbound_format=outbound_format,
                caller_id=caller_id,
                max_concurrent=max_concurrent,
                active=active,
                is_default_outbound=effective_default,
                routes=route_rows,
            )
            for did in [k for k, v in snap.inbound_routes.items() if v[0] == line_id]:
                del snap.inbound_routes[did]
            if active:
                for did, ext in routes:
                    snap.inbound_routes[did] = (line_id, ext)

    def delete_line(self, tenant_id: str, *, line_id: int) -> None:
        def write(conn: Any) -> None:
            conn.execute(DELETE_LINE_ROUTES_SQL, (tenant_id, line_id))
            conn.execute(DELETE_LINE_SQL, (tenant_id, line_id))

        self._run(write, write=True)
        with self._cache_lock:
            snap = self._tenant_cache(tenant_id)
            snap.lines.pop(line_id, None)
            for did in [k for k, v in snap.inbound_routes.items() if v[0] == line_id]:
                del snap.inbound_routes[did]

    def get_line(self, tenant_id: str, *, line_id: int) -> LineRow | None:
        def read(conn: Any) -> LineRow | None:
            row = conn.execute(SELECT_LINE_SQL, (tenant_id, line_id)).fetchone()
            if row is None:
                return None
            route_rows = conn.execute(SELECT_LINE_ROUTES_SQL, (tenant_id, line_id)).fetchall()
            return _line_from_row(row, route_rows)

        try:
            line = self._run(read, write=False)
        except CellStoreError:
            with self._cache_lock:
                snap = self._cache.get(tenant_id)
                return None if snap is None else snap.lines.get(line_id)
        with self._cache_lock:
            snap = self._tenant_cache(tenant_id)
            if line is None:
                snap.lines.pop(line_id, None)
            else:
                snap.lines[line_id] = line
        return line

    def list_active_gateways(self) -> list[LineRow]:
        try:
            rows = self._run(lambda conn: conn.execute(SELECT_ACTIVE_GATEWAYS_SQL).fetchall(), write=False)
        except CellStoreError:
            with self._cache_lock:
                cached = [
                    line
                    for snap in self._cache.values()
                    for line in snap.lines.values()
                    if line.mode == "a" and line.active
                ]
                cached.sort(key=lambda item: (item.tenant_id, item.line_id))
                return cached
        lines = [_line_from_row(r, ()) for r in rows]
        with self._cache_lock:
            for line in lines:
                self._tenant_cache(line.tenant_id).lines[line.line_id] = line
        return lines

    def get_default_outbound_line(self, tenant_id: str) -> LineRow | None:
        try:
            row = self._run(lambda conn: conn.execute(SELECT_DEFAULT_OUTBOUND_SQL, (tenant_id,)).fetchone(), write=False)
        except CellStoreError:
            with self._cache_lock:
                snap = self._cache.get(tenant_id)
                if snap is None:
                    return None
                matches = [line for line in snap.lines.values() if line.active and line.is_default_outbound]
                matches.sort(key=lambda item: item.line_id)
                return matches[0] if matches else None
        if row is None:
            with self._cache_lock:
                snap = self._tenant_cache(tenant_id)
                for lid, cached_line in list(snap.lines.items()):
                    if cached_line.is_default_outbound:
                        snap.lines[lid] = _replace_default(cached_line, False)
            return None
        line = _line_from_row(row, ())
        with self._cache_lock:
            self._tenant_cache(tenant_id).lines[line.line_id] = line
        return line

    def find_mode_b_line_by_username(self, tenant_id: str, auth_username: str) -> LineRow | None:
        try:
            row = self._run(
                lambda conn: conn.execute(SELECT_MODE_B_BY_USERNAME_SQL, (tenant_id, auth_username)).fetchone(),
                write=False,
            )
        except CellStoreError:
            with self._cache_lock:
                snap = self._cache.get(tenant_id)
                if snap is None:
                    return None
                matches = [
                    line
                    for line in snap.lines.values()
                    if line.mode == "b" and line.active and line.auth_username == auth_username
                ]
                matches.sort(key=lambda item: item.line_id)
                return matches[0] if matches else None
        if row is None:
            with self._cache_lock:
                snap = self._tenant_cache(tenant_id)
                for lid in [
                    k
                    for k, v in snap.lines.items()
                    if v.mode == "b" and v.auth_username == auth_username
                ]:
                    del snap.lines[lid]
            return None
        line = _line_from_row(row, ())
        with self._cache_lock:
            self._tenant_cache(tenant_id).lines[line.line_id] = line
        return line

    def find_inbound_route(self, tenant_id: str, did: str) -> tuple[int, str] | None:
        try:
            row = self._run(lambda conn: conn.execute(SELECT_INBOUND_ROUTE_SQL, (tenant_id, did)).fetchone(), write=False)
        except CellStoreError:
            with self._cache_lock:
                snap = self._cache.get(tenant_id)
                return None if snap is None else snap.inbound_routes.get(did)
        if row is None:
            with self._cache_lock:
                self._tenant_cache(tenant_id).inbound_routes.pop(did, None)
            return None
        result = (int(row[0]), str(row[1]))
        with self._cache_lock:
            self._tenant_cache(tenant_id).inbound_routes[did] = result
        return result

    def find_line_by_gateway_name(self, gw_name: str) -> LineRow | None:
        parsed = parse_gateway_name(gw_name)
        if parsed is None:
            return None
        tenant_id, line_id = parsed
        return self.get_line(tenant_id, line_id=line_id)

    def find_inbound_by_ip_and_did(
        self,
        source_ip: str,
        did: str,
        *,
        local_ip: str | Sequence[str] | None = None,
    ) -> tuple[str, int, str] | None:
        ip_clean = source_ip.strip().lower()
        if not ip_clean or not did:
            return None
        try:
            rows = self._run(
                lambda conn: conn.execute(SELECT_INBOUND_BY_IP_DID_SQL, (ip_clean, did)).fetchall(),
                write=False,
            )
        except CellStoreError:
            with self._cache_lock:
                candidates: list[tuple[str, int, str, str | None]] = []
                for tenant_id, snap in self._cache.items():
                    route = snap.inbound_routes.get(did)
                    if route is None:
                        continue
                    line = snap.lines.get(route[0])
                    if (
                        line is not None
                        and line.active
                        and line.mode == "a"
                        and line.auth_method == "ip"
                        and (line.provider_host or "").lower() == ip_clean
                    ):
                        candidates.append((tenant_id, route[0], route[1], snap.static_ip))
                return _select_ip_did_match(candidates, local_ip)

        candidates = [
            (str(r[0]), int(r[1]), str(r[2]), None if len(r) < 4 or r[3] is None else str(r[3]))
            for r in rows
        ]
        return _select_ip_did_match(candidates, local_ip)

    def upsert_recording_config(self, tenant_id: str, *, policy: str, announce: bool) -> None:
        def write(conn: Any) -> None:
            conn.execute(UPSERT_RECORDING_CONFIG_SQL, (tenant_id, policy, announce))

        self._run(write, write=True)
        with self._cache_lock:
            self._tenant_cache(tenant_id).recording_config = RecordingConfigRow(
                tenant_id=tenant_id, policy=policy, announce=announce
            )

    def get_recording_config(self, tenant_id: str) -> RecordingConfigRow | None:
        """Read recording policy strictly from ``cell-db``; fail closed (``None``) on any DB error (design §4.4)."""
        try:
            row = self._run(
                lambda conn: conn.execute(SELECT_RECORDING_CONFIG_SQL, (tenant_id,)).fetchone(),
                write=False,
            )
        except CellStoreError:
            return None
        if row is None:
            with self._cache_lock:
                self._tenant_cache(tenant_id).recording_config = None
            return None
        cfg = RecordingConfigRow(tenant_id=str(row[0]), policy=str(row[1]), announce=row[2])
        with self._cache_lock:
            self._tenant_cache(tenant_id).recording_config = cfg
        return cfg

    def find_tenant_database(self, tenant_id: str) -> str | None:
        """Read ``database`` for ``tenant_id`` strictly from ``cell-db`` (fail closed on DB errors)."""
        row = self._run(
            lambda conn: conn.execute(SELECT_TENANT_DATABASE_SQL, (tenant_id,)).fetchone(),
            write=False,
        )
        return None if row is None else str(row[0])

    def find_tenant_id_by_database(self, database: str) -> str | None:
        """Read ``tenant_id`` for ``database`` strictly from ``cell-db`` (fail closed on DB errors)."""
        row = self._run(
            lambda conn: conn.execute(SELECT_TENANT_ID_BY_DATABASE_SQL, (database,)).fetchone(),
            write=False,
        )
        return None if row is None else str(row[0])

    def list_tenant_line_ids(self, tenant_id: str) -> tuple[int, ...]:
        """List all ``line_id`` values of ``tenant_id`` strictly from ``cell-db`` (fail closed on DB errors)."""
        rows = self._run(
            lambda conn: conn.execute(SELECT_TENANT_LINE_IDS_SQL, (tenant_id,)).fetchall(),
            write=False,
        )
        return tuple(int(r[0]) for r in rows)

    def purge_tenant(self, tenant_id: str) -> TenantPurgeResult:
        """Atomically delete every ``cell-db`` row belonging strictly to ``tenant_id`` and evict its cache."""

        def write(conn: Any) -> TenantPurgeResult:
            line_rows = conn.execute(SELECT_TENANT_LINE_IDS_SQL, (tenant_id,)).fetchall()
            line_ids = tuple(int(r[0]) for r in line_rows)
            deleted = 0
            for sql in (
                DELETE_TENANT_INBOUND_ROUTES_SQL,
                DELETE_TENANT_LINES_SQL,
                DELETE_TENANT_SESSIONS_SQL,
                DELETE_TENANT_EXTENSIONS_SQL,
                DELETE_TENANT_RECORDING_CONFIG_SQL,
            ):
                cur = conn.execute(sql, (tenant_id,))
                rc = getattr(cur, "rowcount", 0)
                if isinstance(rc, int) and rc > 0:
                    deleted += rc
            tenant_cur = conn.execute(DELETE_TENANT_SQL, (tenant_id,))
            tenant_rc = getattr(tenant_cur, "rowcount", 0)
            if isinstance(tenant_rc, int) and tenant_rc > 0:
                deleted += tenant_rc
            existed = (isinstance(tenant_rc, int) and tenant_rc > 0) or deleted > 0
            return TenantPurgeResult(existed=existed, line_ids=line_ids, rows_deleted=deleted)

        result = self._run(write, write=True)
        with self._cache_lock:
            self._cache.pop(tenant_id, None)
        return result


def _close_conn(conn: Any) -> None:
    try:
        closer = getattr(conn, "close", None)
        if callable(closer):
            closer()
        else:
            exiter = getattr(conn, "__exit__", None)
            if callable(exiter):
                exiter(None, None, None)
    except Exception as exc:  # noqa: BLE001 — one close error must never prevent closing remaining connections
        log.warning("cell database connection close failed: %s", type(exc).__name__)


def _session_from_row(row: Any) -> ExtensionSessionRow:
    return ExtensionSessionRow(
        tenant_id=str(row[0]),
        extension=str(row[1]),
        auth_id=str(row[2]),
        auth_username=str(row[3]),
        password=str(row[4]),
        expires_at=float(row[5]),
    )


def _line_from_row(row: Any, route_rows: Sequence[Any]) -> LineRow:
    return LineRow(
        tenant_id=str(row[0]),
        line_id=int(row[1]),
        kind=str(row[2]),
        mode=str(row[3]),
        auth_method=str(row[4]),
        provider_host=None if row[5] is None else str(row[5]),
        provider_port=int(row[6]),
        auth_username=None if row[7] is None else str(row[7]),
        auth_password=None if row[8] is None else str(row[8]),
        outbound_format=None if row[9] is None else str(row[9]),
        caller_id=None if row[10] is None else str(row[10]),
        max_concurrent=int(row[11]),
        active=bool(row[12]),
        is_default_outbound=bool(row[13]),
        routes=tuple(LineRouteRow(did=str(r[0]), target_extension=str(r[1])) for r in route_rows),
    )


def _replace_default(line: LineRow, is_default: bool) -> LineRow:
    return LineRow(
        tenant_id=line.tenant_id,
        line_id=line.line_id,
        kind=line.kind,
        mode=line.mode,
        auth_method=line.auth_method,
        provider_host=line.provider_host,
        provider_port=line.provider_port,
        auth_username=line.auth_username,
        auth_password=line.auth_password,
        outbound_format=line.outbound_format,
        caller_id=line.caller_id,
        max_concurrent=line.max_concurrent,
        active=line.active,
        is_default_outbound=is_default,
        routes=line.routes,
    )
