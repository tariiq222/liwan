"""Direct atomic PostgreSQL writer for Asterisk 22 realtime tables (pbx-db).

Asterisk 22's ``res_config_pgsql.so`` reads ``ps_auths``, ``ps_aors``, ``ps_endpoints`` and the dialplan's
``liwan_recording_config`` row live from ``pbx-db``, making ``pbx-agent`` the sole writer. Writing directly inside one
PostgreSQL transaction avoids Asterisk 22's unquoted ``100rel`` identifier bug in ARI dynamic config pushes and
guarantees all-or-nothing updates without best-effort multi-step rollbacks. A few idle connections are kept and
reused, so a registration does not pay for a new one.

``psycopg`` is imported lazily inside ``PostgresPbxStore`` methods so pure-Python unit tests run without a
PostgreSQL driver installed on the host. No DSN, password or driver error message ever appears in logs,
exceptions or ``repr()``.
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

log = logging.getLogger(__name__)

CONNECT_TIMEOUT_SECONDS = 5
MAX_IDLE_CONNECTIONS = 4

UPSERT_AUTH_SQL = (
    "INSERT INTO ps_auths (id, auth_type, username, password) "
    "VALUES (%s, 'userpass', %s, %s) "
    "ON CONFLICT (id) DO UPDATE SET "
    "auth_type = 'userpass', "
    "username = EXCLUDED.username, "
    "password = EXCLUDED.password"
)

UPSERT_AOR_SQL = (
    "INSERT INTO ps_aors (id, max_contacts, remove_existing, default_expiration, maximum_expiration) "
    "VALUES (%s, 1, 'yes', %s, %s) "
    "ON CONFLICT (id) DO UPDATE SET "
    "max_contacts = 1, "
    "remove_existing = 'yes', "
    "default_expiration = EXCLUDED.default_expiration, "
    "maximum_expiration = EXCLUDED.maximum_expiration"
)

# G.711 only: the pinned Asterisk image has no opus translator, so an opus browser leg would record an empty WAV and
# bridge to the ulaw trunk without audio. A peer that offers no G.711 is refused instead of recorded empty.
UPSERT_ENDPOINT_SQL = (
    "INSERT INTO ps_endpoints ("
    "id, transport, aors, auth, context, disallow, allow, direct_media, webrtc, "
    "rtp_symmetric, force_rport, rewrite_contact, from_domain, dtmf_mode, "
    "device_state_busy_at, allow_transfer, callerid"
    ") VALUES ("
    "%s, %s, %s, %s, %s, 'all', 'ulaw,alaw', 'no', 'yes', "
    "'yes', 'yes', 'yes', %s, 'rfc4733', 1, 'yes', %s"
    ") ON CONFLICT (id) DO UPDATE SET "
    "transport = EXCLUDED.transport, "
    "aors = EXCLUDED.aors, "
    "auth = EXCLUDED.auth, "
    "context = EXCLUDED.context, "
    "disallow = EXCLUDED.disallow, "
    "allow = EXCLUDED.allow, "
    "direct_media = EXCLUDED.direct_media, "
    "webrtc = EXCLUDED.webrtc, "
    "rtp_symmetric = EXCLUDED.rtp_symmetric, "
    "force_rport = EXCLUDED.force_rport, "
    "rewrite_contact = EXCLUDED.rewrite_contact, "
    "from_domain = EXCLUDED.from_domain, "
    "dtmf_mode = EXCLUDED.dtmf_mode, "
    "device_state_busy_at = EXCLUDED.device_state_busy_at, "
    "allow_transfer = EXCLUDED.allow_transfer, "
    "callerid = EXCLUDED.callerid"
)

UPDATE_ENDPOINT_AUTH_SQL = "UPDATE ps_endpoints SET auth = %s WHERE id = %s"
UPDATE_AUTH_USERNAME_SQL = "UPDATE ps_auths SET username = %s WHERE id = %s"
DELETE_ENDPOINT_SQL = "DELETE FROM ps_endpoints WHERE id = %s"
DELETE_AOR_SQL = "DELETE FROM ps_aors WHERE id = %s"
DELETE_AUTH_SQL = "DELETE FROM ps_auths WHERE id = %s"
DELETE_ORPHAN_AUTHS_SQL = "DELETE FROM ps_auths WHERE id LIKE %s ESCAPE '\\'"

UPSERT_LINE_AOR_STATIC_SQL = (
    "INSERT INTO ps_aors ("
    "id, max_contacts, remove_existing, default_expiration, maximum_expiration, contact, qualify_frequency"
    ") VALUES (%s, NULL, NULL, NULL, NULL, %s, 60) "
    "ON CONFLICT (id) DO UPDATE SET "
    "max_contacts = NULL, "
    "remove_existing = NULL, "
    "default_expiration = NULL, "
    "maximum_expiration = NULL, "
    "contact = EXCLUDED.contact, "
    "qualify_frequency = EXCLUDED.qualify_frequency"
)

UPSERT_LINE_AOR_DYNAMIC_SQL = (
    "INSERT INTO ps_aors ("
    "id, max_contacts, remove_existing, default_expiration, maximum_expiration, contact, qualify_frequency"
    ") VALUES (%s, 1, 'yes', 120, 120, NULL, NULL) "
    "ON CONFLICT (id) DO UPDATE SET "
    "max_contacts = 1, "
    "remove_existing = 'yes', "
    "default_expiration = 120, "
    "maximum_expiration = 120, "
    "contact = NULL, "
    "qualify_frequency = NULL"
)

UPSERT_LINE_ENDPOINT_SQL = (
    "INSERT INTO ps_endpoints ("
    "id, transport, aors, auth, outbound_auth, context, disallow, allow, "
    "direct_media, rtp_symmetric, force_rport, rewrite_contact, webrtc, "
    "from_user, from_domain, identify_by, dtmf_mode, allow_transfer"
    ") VALUES ("
    "%s, 'transport-udp', %s, %s, %s, 'from-trunk', 'all', 'ulaw,alaw', "
    "'no', 'yes', 'yes', 'yes', 'no', "
    "%s, %s, %s, %s, %s"
    ") ON CONFLICT (id) DO UPDATE SET "
    "transport = EXCLUDED.transport, "
    "aors = EXCLUDED.aors, "
    "auth = EXCLUDED.auth, "
    "outbound_auth = EXCLUDED.outbound_auth, "
    "context = EXCLUDED.context, "
    "disallow = EXCLUDED.disallow, "
    "allow = EXCLUDED.allow, "
    "direct_media = EXCLUDED.direct_media, "
    "rtp_symmetric = EXCLUDED.rtp_symmetric, "
    "force_rport = EXCLUDED.force_rport, "
    "rewrite_contact = EXCLUDED.rewrite_contact, "
    "webrtc = EXCLUDED.webrtc, "
    "from_user = EXCLUDED.from_user, "
    "from_domain = EXCLUDED.from_domain, "
    "identify_by = EXCLUDED.identify_by, "
    "dtmf_mode = EXCLUDED.dtmf_mode, "
    "allow_transfer = EXCLUDED.allow_transfer"
)

UPSERT_IDENTIFY_SQL = (
    "INSERT INTO ps_endpoint_id_ips (id, endpoint, match) VALUES (%s, %s, %s) "
    "ON CONFLICT (id) DO UPDATE SET "
    "endpoint = EXCLUDED.endpoint, "
    "match = EXCLUDED.match"
)
DELETE_IDENTIFY_SQL = "DELETE FROM ps_endpoint_id_ips WHERE id = %s"

UPSERT_REGISTRATION_SQL = (
    "INSERT INTO ps_registrations ("
    "id, transport, outbound_auth, server_uri, client_uri, contact_user, "
    "retry_interval, forbidden_retry_interval, expiration, line, endpoint"
    ") VALUES ("
    "%s, 'transport-udp', %s, %s, %s, %s, 60, 600, 600, 'yes', %s"
    ") ON CONFLICT (id) DO UPDATE SET "
    "transport = EXCLUDED.transport, "
    "outbound_auth = EXCLUDED.outbound_auth, "
    "server_uri = EXCLUDED.server_uri, "
    "client_uri = EXCLUDED.client_uri, "
    "contact_user = EXCLUDED.contact_user, "
    "retry_interval = EXCLUDED.retry_interval, "
    "forbidden_retry_interval = EXCLUDED.forbidden_retry_interval, "
    "expiration = EXCLUDED.expiration, "
    "line = EXCLUDED.line, "
    "endpoint = EXCLUDED.endpoint"
)
DELETE_REGISTRATION_SQL = "DELETE FROM ps_registrations WHERE id = %s"

DELETE_INBOUND_ROUTES_SQL = "DELETE FROM liwan_inbound_routes WHERE line_id = %s"
UPSERT_INBOUND_ROUTE_SQL = (
    "INSERT INTO liwan_inbound_routes (did, line_id, target_extension) VALUES (%s, %s, %s) "
    "ON CONFLICT (did) DO UPDATE SET "
    "line_id = EXCLUDED.line_id, "
    "target_extension = EXCLUDED.target_extension"
)

UPSERT_OUTBOUND_CONFIG_SQL = (
    "INSERT INTO liwan_outbound_config (id, endpoint, caller_id, dial_prefix, max_concurrent) "
    "VALUES (1, %s, %s, %s, %s) "
    "ON CONFLICT (id) DO UPDATE SET "
    "endpoint = EXCLUDED.endpoint, "
    "caller_id = EXCLUDED.caller_id, "
    "dial_prefix = EXCLUDED.dial_prefix, "
    "max_concurrent = EXCLUDED.max_concurrent"
)
DELETE_OUTBOUND_CONFIG_SQL = "DELETE FROM liwan_outbound_config WHERE id = 1 AND endpoint = %s"

# The dialplan's recording policy is one row everything reads through realtime: a fixed id makes every push an update,
# so the table never holds a second, contradicting policy.
UPSERT_RECORDING_CONFIG_SQL = (
    "INSERT INTO liwan_recording_config (id, policy, announce) VALUES (1, %s, %s) "
    "ON CONFLICT (id) DO UPDATE SET "
    "policy = EXCLUDED.policy, "
    "announce = EXCLUDED.announce"
)


class PbxStoreError(RuntimeError):
    """A failed pbx-db write. Never includes the DSN, credentials or database error text."""


class PbxStore(Protocol):
    """Storage boundary for Asterisk PJSIP realtime rows and the dialplan's recording policy row."""

    def upsert_extension_session(
        self,
        *,
        extension: str,
        auth_id: str,
        auth_username: str,
        password: str,
        auth_ids: Sequence[str],
        session_seconds: int,
        transport: str,
        context: str,
        from_domain: str,
        drop_auth_ids: Sequence[str] = (),
    ) -> None: ...

    def update_endpoint_auths(
        self,
        *,
        extension: str,
        auth_ids: Sequence[str],
        drop_auth_ids: Sequence[str],
    ) -> None: ...

    def delete_extension(
        self,
        *,
        extension: str,
        auth_ids: Sequence[str],
    ) -> None: ...

    def upsert_recording_config(self, *, policy: str, announce: bool) -> None: ...

    def upsert_line(
        self,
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
        sip_host: str,
        routes: Sequence[tuple[str, str]],
    ) -> None: ...

    def delete_line(self, *, line_id: int) -> None: ...

    def close(self) -> None: ...


def _escape_like_prefix(value: str) -> str:
    """Escape SQL LIKE wildcards in an extension prefix for ``ESCAPE '\\'``."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class PostgresPbxStore:
    """Atomic PostgreSQL writer for ``ps_auths``, ``ps_aors``, ``ps_endpoints`` and ``liwan_recording_config``."""

    def __init__(
        self,
        dsn: str,
        *,
        connect_timeout: int = CONNECT_TIMEOUT_SECONDS,
        connect: Callable[..., Any] | None = None,
    ) -> None:
        self._dsn = dsn
        self._timeout = connect_timeout
        self._connect = connect
        self._idle: list[Any] = []
        self._idle_lock = threading.Lock()

    def __repr__(self) -> str:
        """Never expose the DSN or its embedded password."""
        return f"PostgresPbxStore(connect_timeout={self._timeout})"

    def _execute_transaction(self, action: Callable[[Any], None]) -> None:
        error_types: tuple[type[BaseException], ...] = (OSError,)
        connect_fn = self._connect
        try:
            # Lazy import so pure-Python tests run without psycopg installed.
            import psycopg
        except ImportError as exc:
            if connect_fn is None:
                log.warning("pbx database driver unavailable: %s", type(exc).__name__)
                raise PbxStoreError("pbx database write failed") from None
        else:
            error_types = (psycopg.Error, OSError)
            if connect_fn is None:
                connect_fn = psycopg.connect

        try:
            with self._idle_lock:
                reused = self._idle.pop() if self._idle else None
            if reused is not None:
                try:
                    self._commit_on(reused, action)
                    return
                except error_types as exc:
                    # The server may have dropped the connection while it sat idle. Every write here is an upsert, an
                    # update or a delete, so one repeat on a fresh connection is safe.
                    log.info("pbx database connection replaced: %s", type(exc).__name__)
            self._commit_on(connect_fn(self._dsn, connect_timeout=self._timeout), action)
        except error_types as exc:
            # Log only the exception class name; driver messages can carry connection details.
            log.warning("pbx database write failed: %s", type(exc).__name__)
            raise PbxStoreError("pbx database write failed") from None

    def _commit_on(self, conn: Any, action: Callable[[Any], None]) -> None:
        """Run ``action`` in one transaction on ``conn``, which is kept only when the transaction committed."""
        committed = False
        try:
            with conn.transaction():
                action(conn)
            committed = True
        finally:
            with self._idle_lock:
                keep = committed and len(self._idle) < MAX_IDLE_CONNECTIONS
                if keep:
                    self._idle.append(conn)
            if not keep:
                conn.close()

    def close(self) -> None:
        """Close the idle connections."""
        with self._idle_lock:
            idle, self._idle = self._idle, []
        for conn in idle:
            conn.close()

    def upsert_extension_session(
        self,
        *,
        extension: str,
        auth_id: str,
        auth_username: str,
        password: str,
        auth_ids: Sequence[str],
        session_seconds: int,
        transport: str,
        context: str,
        from_domain: str,
        drop_auth_ids: Sequence[str] = (),
    ) -> None:
        """Atomically upsert ``ps_auths``, ``ps_aors`` and ``ps_endpoints`` and drop any stale auths."""
        auth_csv = ",".join(auth_ids)
        callerid = f"Extension {extension} <{extension}>"

        def write(conn: Any) -> None:
            conn.execute(UPSERT_AUTH_SQL, (auth_id, auth_username, password))
            conn.execute(UPSERT_AOR_SQL, (extension, session_seconds, session_seconds))
            conn.execute(
                UPSERT_ENDPOINT_SQL,
                (extension, transport, extension, auth_csv, context, from_domain, callerid),
            )
            for dropped_id in drop_auth_ids:
                conn.execute(DELETE_AUTH_SQL, (dropped_id,))

        self._execute_transaction(write)

    def update_endpoint_auths(
        self,
        *,
        extension: str,
        auth_ids: Sequence[str],
        drop_auth_ids: Sequence[str],
    ) -> None:
        """Atomically narrow ``ps_endpoints.auth`` and delete expired overlap auth rows."""
        auth_csv = ",".join(auth_ids)

        def write(conn: Any) -> None:
            conn.execute(UPDATE_ENDPOINT_AUTH_SQL, (auth_csv, extension))
            for dropped_id in drop_auth_ids:
                conn.execute(DELETE_AUTH_SQL, (dropped_id,))

        self._execute_transaction(write)

    def delete_extension(
        self,
        *,
        extension: str,
        auth_ids: Sequence[str],
    ) -> None:
        """Atomically delete an extension's endpoint, AOR, known auths and any orphan ``<ext>_%`` auths."""
        orphan_pattern = f"{_escape_like_prefix(extension)}\\_%"

        def write(conn: Any) -> None:
            conn.execute(DELETE_ENDPOINT_SQL, (extension,))
            conn.execute(DELETE_AOR_SQL, (extension,))
            for auth_id in auth_ids:
                conn.execute(DELETE_AUTH_SQL, (auth_id,))
            conn.execute(DELETE_ORPHAN_AUTHS_SQL, (orphan_pattern,))

        self._execute_transaction(write)

    def upsert_recording_config(self, *, policy: str, announce: bool) -> None:
        """Write the company's recording policy into the one row the dialplan reads through realtime."""

        def write(conn: Any) -> None:
            conn.execute(UPSERT_RECORDING_CONFIG_SQL, (policy, announce))

        self._execute_transaction(write)

    @staticmethod
    def _delete_line_rows(conn: Any, line_id: int) -> None:
        endpoint = f"line_{line_id}"
        auth_id = f"line_{line_id}_auth"
        aor_id = f"line_{line_id}"
        reg_id = f"line_{line_id}_reg"
        identify_id = f"line_{line_id}_id"
        conn.execute(DELETE_IDENTIFY_SQL, (identify_id,))
        conn.execute(DELETE_REGISTRATION_SQL, (reg_id,))
        conn.execute(DELETE_ENDPOINT_SQL, (endpoint,))
        conn.execute(DELETE_AOR_SQL, (aor_id,))
        conn.execute(DELETE_AUTH_SQL, (auth_id,))
        conn.execute(DELETE_INBOUND_ROUTES_SQL, (line_id,))
        conn.execute(DELETE_OUTBOUND_CONFIG_SQL, (endpoint,))

    def upsert_line(
        self,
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
        sip_host: str,
        routes: Sequence[tuple[str, str]],
    ) -> None:
        """Atomically sync one telephony line's PJSIP objects, inbound DID routes and default outbound config."""
        del kind  # validated at the HTTP boundary; Asterisk PJSIP layout is driven by mode and auth_method
        endpoint = f"line_{line_id}"
        auth_id = f"line_{line_id}_auth"
        aor_id = f"line_{line_id}"
        reg_id = f"line_{line_id}_reg"
        identify_id = f"line_{line_id}_id"

        def write(conn: Any) -> None:
            if not active:
                self._delete_line_rows(conn, line_id)
                return

            if mode == "a" and auth_method == "credentials":
                if auth_password is not None:
                    conn.execute(UPSERT_AUTH_SQL, (auth_id, auth_username, auth_password))
                elif auth_username is not None:
                    conn.execute(UPDATE_AUTH_USERNAME_SQL, (auth_username, auth_id))
                if provider_host:
                    conn.execute(UPSERT_LINE_AOR_STATIC_SQL, (aor_id, f"sip:{provider_host}:{provider_port}"))
                else:
                    conn.execute(DELETE_AOR_SQL, (aor_id,))
                conn.execute(
                    UPSERT_LINE_ENDPOINT_SQL,
                    (endpoint, aor_id, None, auth_id, auth_username, provider_host, "ip", None, None),
                )
                if provider_host:
                    conn.execute(UPSERT_IDENTIFY_SQL, (identify_id, endpoint, provider_host))
                else:
                    conn.execute(DELETE_IDENTIFY_SQL, (identify_id,))
                if provider_host and auth_username:
                    server_uri = f"sip:{provider_host}:{provider_port}"
                    client_uri = f"sip:{auth_username}@{provider_host}:{provider_port}"
                    conn.execute(
                        UPSERT_REGISTRATION_SQL,
                        (reg_id, auth_id, server_uri, client_uri, caller_id or auth_username, endpoint),
                    )
                else:
                    conn.execute(DELETE_REGISTRATION_SQL, (reg_id,))
            elif mode == "a" and auth_method == "ip":
                conn.execute(DELETE_REGISTRATION_SQL, (reg_id,))
                conn.execute(DELETE_AUTH_SQL, (auth_id,))
                if provider_host:
                    conn.execute(UPSERT_LINE_AOR_STATIC_SQL, (aor_id, f"sip:{provider_host}:{provider_port}"))
                else:
                    conn.execute(DELETE_AOR_SQL, (aor_id,))
                conn.execute(
                    UPSERT_LINE_ENDPOINT_SQL,
                    (endpoint, aor_id, None, None, None, provider_host, "ip", None, None),
                )
                if provider_host:
                    conn.execute(UPSERT_IDENTIFY_SQL, (identify_id, endpoint, provider_host))
                else:
                    conn.execute(DELETE_IDENTIFY_SQL, (identify_id,))
            else:
                conn.execute(DELETE_REGISTRATION_SQL, (reg_id,))
                conn.execute(DELETE_IDENTIFY_SQL, (identify_id,))
                if auth_password is not None:
                    conn.execute(UPSERT_AUTH_SQL, (auth_id, auth_username or endpoint, auth_password))
                conn.execute(UPSERT_LINE_AOR_DYNAMIC_SQL, (aor_id,))
                conn.execute(
                    UPSERT_LINE_ENDPOINT_SQL,
                    (endpoint, aor_id, auth_id, None, None, sip_host, None, "rfc4733", "yes"),
                )

            conn.execute(DELETE_INBOUND_ROUTES_SQL, (line_id,))
            for did, ext in routes:
                conn.execute(UPSERT_INBOUND_ROUTE_SQL, (did, line_id, ext))

            if is_default_outbound:
                conn.execute(UPSERT_OUTBOUND_CONFIG_SQL, (endpoint, caller_id, outbound_format, max_concurrent))
            else:
                conn.execute(DELETE_OUTBOUND_CONFIG_SQL, (endpoint,))

        self._execute_transaction(write)

    def delete_line(self, *, line_id: int) -> None:
        """Atomically remove all PJSIP rows, inbound routes and outbound config belonging to ``line_id``."""

        def write(conn: Any) -> None:
            self._delete_line_rows(conn, line_id)

        self._execute_transaction(write)
