"""FreeSWITCH Event Socket Library (ESL) client and event listener (design D2 2026-12-08, 4.4-4.6).

Implemented purely with Python stdlib ``socket`` (no third-party ESL dependencies). Two seams keep FreeSWITCH
out of unit tests: ``EslClient`` takes a ``command(cmd) -> str`` callable, and ``EslTransport`` / ``EslListener``
take an injectable socket ``connect`` factory. The ESL password never appears in exceptions, logs or ``repr()``.
"""

from __future__ import annotations

import json
import logging
import re
import socket
import threading
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

if TYPE_CHECKING:
    from collections.abc import Callable

log = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 10.0
RECEIVE_TIMEOUT_SECONDS = 1.0
RECONNECT_MIN_SECONDS = 1
RECONNECT_MAX_SECONDS = 30
MAX_HEADER_BYTES = 64 * 1024
MAX_BODY_BYTES = 16 * 1024 * 1024
# Everything after ``CUSTOM`` is read as a subclass name, so it stays last.
SUBSCRIBED_EVENTS = (
    "CHANNEL_CREATE CHANNEL_ANSWER CHANNEL_BRIDGE CHANNEL_HANGUP_COMPLETE "
    "CUSTOM callcenter::info sofia::register sofia::unregister sofia::expire"
)

SAFE_TOKEN = re.compile(r"[A-Za-z0-9._:@-]+")
GATEWAY_STATE_LINE = re.compile(r"^\s*State\s+([A-Za-z0-9_/-]+)\s*$", re.MULTILINE | re.IGNORECASE)
GATEWAY_STATUS_LINE = re.compile(r"^\s*Status\s+([A-Za-z0-9_/-]+)\s*$", re.MULTILINE | re.IGNORECASE)
TOTAL_ITEMS_LINE = re.compile(r"Total items returned:\s*(\d+)", re.IGNORECASE)
# One per registration in a profile listing; ``Auth-User:`` does not start a line with ``User:``.
REGISTRATION_USER_LINE = re.compile(r"^User:[ \t]+([^@\s]+)@(\S+)", re.MULTILINE)

ONLINE_GATEWAY_STATES = frozenset({"REGED"})
OFFLINE_GATEWAY_STATES = frozenset({"NOREG", "FAIL_WAIT", "FAILED", "DOWN", "UNREGED", "TRYING", "REGISTER", "EXPIRED"})


class EslError(RuntimeError):
    """A failed ESL call. Never carries the ESL password or raw socket secrets."""


class ConnectionState:
    """Thread-safe view of the ESL event stream for the health endpoint."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._connected = False

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._connected

    def set(self, connected: bool) -> None:
        with self._lock:
            self._connected = connected


class _EslStream:
    """Buffered byte reader over a connected ESL socket for header + Content-Length framing."""

    def __init__(self, sock: Any) -> None:
        self._sock = sock
        self._buf = bytearray()

    def _recv_chunk(
        self,
        *,
        idle_ok: bool,
        deadline: float | None,
        stop: threading.Event | None,
    ) -> bytes:
        while True:
            try:
                chunk = self._sock.recv(4096)
            except socket.timeout:
                if idle_ok and not self._buf:
                    raise
                if stop is not None and stop.is_set():
                    raise EslError("ESL listener stopped mid-frame") from None
                if deadline is not None and time.monotonic() >= deadline:
                    raise EslError("ESL mid-frame read timed out") from None
                continue
            if not chunk:
                raise EslError("ESL connection closed")
            return chunk

    def read_headers(
        self,
        *,
        idle_timeout_ok: bool = False,
        stop: threading.Event | None = None,
        frame_timeout: float = REQUEST_TIMEOUT_SECONDS,
    ) -> tuple[dict[str, str], float]:
        deadline: float | None = None
        while True:
            idx = self._buf.find(b"\n\n")
            if idx != -1:
                raw = bytes(self._buf[:idx])
                del self._buf[: idx + 2]
                effective_deadline = deadline if deadline is not None else time.monotonic() + frame_timeout
                return _parse_headers(raw.decode("utf-8", "replace")), effective_deadline
            if len(self._buf) > MAX_HEADER_BYTES:
                raise EslError("ESL header block too large")
            at_boundary = idle_timeout_ok and not self._buf
            if not at_boundary and deadline is None:
                deadline = time.monotonic() + frame_timeout
            chunk = self._recv_chunk(idle_ok=at_boundary, deadline=deadline, stop=stop)
            self._buf.extend(chunk)
            if deadline is None:
                deadline = time.monotonic() + frame_timeout

    def read_exact(
        self,
        length: int,
        *,
        deadline: float,
        stop: threading.Event | None = None,
    ) -> bytes:
        if length < 0 or length > MAX_BODY_BYTES:
            raise EslError("ESL Content-Length out of bounds")
        while len(self._buf) < length:
            self._buf.extend(self._recv_chunk(idle_ok=False, deadline=deadline, stop=stop))
        data = bytes(self._buf[:length])
        del self._buf[:length]
        return data

    def read_frame(
        self,
        *,
        idle_timeout_ok: bool = False,
        stop: threading.Event | None = None,
        frame_timeout: float = REQUEST_TIMEOUT_SECONDS,
    ) -> tuple[dict[str, str], str]:
        headers, deadline = self.read_headers(
            idle_timeout_ok=idle_timeout_ok,
            stop=stop,
            frame_timeout=frame_timeout,
        )
        raw_len = headers.get("Content-Length")
        body = ""
        if raw_len is not None:
            try:
                length = int(raw_len)
            except ValueError:
                raise EslError("ESL malformed Content-Length") from None
            body = self.read_exact(length, deadline=deadline, stop=stop).decode("utf-8", "replace")
        return headers, body


def _parse_headers(text: str) -> dict[str, str]:
    headers: dict[str, str] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        headers[key.strip()] = value.strip()
    return headers


def parse_esl_event(raw: str) -> dict[str, str]:
    """Parse one FreeSWITCH ``text/event-plain`` body into a ``dict[str, str]`` with URL-unquoted values."""
    event: dict[str, str] = {}
    for line in raw.splitlines():
        if not line:
            break
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        event[key.strip()] = unquote(value.strip())
    return event


def _authenticate(sock: Any, stream: _EslStream, password: str) -> None:
    headers, _ = stream.read_frame()
    if headers.get("Content-Type") != "auth/request":
        raise EslError("ESL did not send auth/request")
    sock.sendall(f"auth {password}\n\n".encode())
    reply_headers, _ = stream.read_frame()
    reply_text = reply_headers.get("Reply-Text", "")
    if not reply_text.startswith("+OK"):
        raise EslError("ESL authentication rejected")


def _default_connect(address: tuple[str, int], timeout: float) -> socket.socket:
    return socket.create_connection(address, timeout=timeout)


def _require_safe_token(value: str, name: str) -> str:
    if not isinstance(value, str) or not SAFE_TOKEN.fullmatch(value):
        raise EslError(f"invalid ESL parameter: {name}")
    return value


def _require_argument(value: str, name: str) -> str:
    """One command argument: a value with whitespace would be read as several."""
    if not value or any(ch.isspace() for ch in value):
        raise EslError(f"invalid ESL parameter: {name}")
    return value


class EslTransport:
    """One-shot TCP ESL API command transport: connect, authenticate, run ``api <cmd>``, read framed reply."""

    def __init__(
        self,
        host: str,
        port: int,
        password: str,
        *,
        timeout: float = REQUEST_TIMEOUT_SECONDS,
        connect: Callable[[tuple[str, int], float], Any] | None = None,
    ) -> None:
        self._host = host
        self._port = port
        self._password = password
        self._timeout = timeout
        self._connect = connect or _default_connect

    def __repr__(self) -> str:
        return f"EslTransport(host={self._host!r}, port={self._port})"

    def __call__(self, cmd: str) -> str:
        if not isinstance(cmd, str) or not cmd.strip() or "\n" in cmd or "\r" in cmd:
            raise EslError("invalid ESL command")
        try:
            with self._connect((self._host, self._port), self._timeout) as sock:
                sock.settimeout(self._timeout)
                stream = _EslStream(sock)
                _authenticate(sock, stream, self._password)
                sock.sendall(f"api {cmd}\n\n".encode())
                headers, body = stream.read_frame(frame_timeout=self._timeout)
                if headers.get("Content-Type") not in ("api/response", "command/reply"):
                    raise EslError("unexpected ESL reply type")
                return body
        except EslError:
            raise
        except OSError as exc:
            raise EslError(f"ESL command failed: {type(exc).__name__}") from None


class EslClient:
    """The narrow FreeSWITCH ESL API surface the cell agent uses."""

    def __init__(self, command: Callable[[str], str]) -> None:
        self._command = command

    def run(self, cmd: str) -> str:
        """Run one API command and return its reply; ``-ERR`` raises ``EslError``."""
        reply = self._command(cmd).strip()
        if reply.startswith("-ERR"):
            raise EslError(f"ESL command rejected: {cmd.split(' ', 1)[0]}")
        return reply

    def module_loaded(self, module: str) -> bool:
        return self.run(f"module_exists {_require_safe_token(module, 'module')}") == "true"

    def load_module(self, module: str) -> None:
        self.run(f"load {_require_safe_token(module, 'module')}")

    def set_channel_var(self, channel_uuid: str, name: str, value: str) -> None:
        safe_uuid = _require_safe_token(channel_uuid, "channel_uuid")
        self.run(f"uuid_setvar {safe_uuid} {_require_safe_token(name, 'name')} {_require_safe_token(value, 'value')}")

    def transfer(self, channel_uuid: str, destination: str, context: str) -> None:
        """``uuid_transfer``: send a live channel to ``destination`` in an XML dialplan context."""
        safe_uuid = _require_safe_token(channel_uuid, "channel_uuid")
        safe_destination = _require_safe_token(destination, "destination")
        self.run(f"uuid_transfer {safe_uuid} {safe_destination} XML {_require_safe_token(context, 'context')}")

    def broadcast(self, channel_uuid: str, path: str, legs: str) -> None:
        """``uuid_broadcast``: play a sound file into a live call (``aleg``, ``bleg`` or ``both``)."""
        safe_uuid = _require_safe_token(channel_uuid, "channel_uuid")
        self.run(f"uuid_broadcast {safe_uuid} {_require_argument(path, 'path')} {_require_safe_token(legs, 'legs')}")

    def execute_extension(self, channel_uuid: str, destination: str, context: str) -> None:
        """Queue a fixed private extension as one event-locked application on the channel."""
        safe_uuid = _require_safe_token(channel_uuid, "channel_uuid")
        safe_destination = _require_safe_token(destination, "destination")
        safe_context = _require_safe_token(context, "context")
        self.run(f"uuid_broadcast {safe_uuid} 'execute_extension::{safe_destination} XML {safe_context}' aleg")

    def originate_callback_member(self, tenant, row, token: str) -> None:
        """One local loopback reservation, with fixed dialplan and immutable channel-bound continuity."""
        for value in (tenant.domain, tenant.context, tenant.tenant_id, row.source_uuid, row.anchor_uuid, token):
            _require_safe_token(value, "callback identity")
        # Alternate variable delimiter leaves loopback_export's comma list intact.
        variables = {
            "origination_uuid": row.anchor_uuid,
            "originate_timeout": "8",
            "loopback_bowout": "false",
            "liwan_callback_id": row.source_uuid,
            "liwan_callback_token": token,
            "liwan_callback_internal": "true",
            "liwan_auto_answered": "true",
            "domain_name": tenant.domain,
            "liwan_tenant_id": tenant.tenant_id,
            "accountcode": tenant.tenant_id,
            "loopback_export": "liwan_callback_id,liwan_callback_token,liwan_callback_internal,domain_name,liwan_tenant_id,accountcode",
        }
        arguments = "{^^|" + "|".join(key + "=" + value for key, value in variables.items()) + "}"
        self.run(f"bgapi originate {arguments}loopback/liwan_callback_member/{tenant.context} &park()")

    def sound_available(self, path: str) -> bool:
        """Whether FreeSWITCH can play ``path``: playing a missing file still answers ``+OK``, so it is asked first.

        A stream URI (``tone_stream://``) names no file. Any ESL error answers ``False``.
        """
        if "://" in path:
            return True
        try:
            return self.run(f"file_exists {_require_argument(path, 'path')}") == "true"
        except EslError:
            return False

    def start_recording(self, channel_uuid: str, path: str) -> None:
        safe_uuid = _require_safe_token(channel_uuid, "channel_uuid")
        self.run(f"uuid_record {safe_uuid} start {_require_argument(path, 'path')}")

    def reachable(self) -> bool:
        """``status``: health probe. Any ESL error or ``-ERR`` reply answers ``False``."""
        try:
            reply = self._command("status")
        except EslError:
            return False
        text = reply.strip()
        if not text or text.startswith("-ERR"):
            return False
        return "UP" in text or "FreeSWITCH" in text

    def gateway_state(self, tenant_id: str, line_id: int, *, auth_method: str = "credentials") -> str | None:
        """``sofia status gateway t_{tenant_id}_line_{line_id}`` -> ``online`` / ``offline`` / ``unknown`` / ``None``."""
        gw = _require_safe_token(f"t_{tenant_id}_line_{line_id}", "gateway")
        try:
            reply = self._command(f"sofia status gateway {gw}")
        except EslError:
            return None
        text = reply.strip()
        if not text or text.startswith("-ERR") or "Invalid Gateway" in text:
            return None
        match = GATEWAY_STATE_LINE.search(text)
        if not match:
            return "unknown"
        raw_state = match.group(1).upper()
        status_match = GATEWAY_STATUS_LINE.search(text)
        raw_status = status_match.group(1).upper() if status_match else ""
        if auth_method == "ip" and raw_state == "NOREG":
            return "online" if raw_status == "UP" else "offline"
        if raw_state in ONLINE_GATEWAY_STATES:
            return "online"
        if raw_state in OFFLINE_GATEWAY_STATES:
            return "offline"
        return "unknown"

    def user_registered(self, domain: str, username: str, *, profile: str = "internal") -> bool:
        """``sofia status profile {profile} user {username}@{domain}``: ``True`` when at least one registration exists."""
        safe_profile = _require_safe_token(profile, "profile")
        safe_user = _require_safe_token(username, "username")
        safe_domain = _require_safe_token(domain.lower(), "domain")
        target = f"{safe_user}@{safe_domain}"
        try:
            reply = self._command(f"sofia status profile {safe_profile} user {target}")
        except EslError:
            return False
        text = reply.strip()
        if not text or text.startswith("-ERR"):
            return False
        match = TOTAL_ITEMS_LINE.search(text)
        if match:
            return int(match.group(1)) > 0
        return f"User:\t{target}" in text or f"User: {target}" in text or (target in text and "Contact:" in text)

    def registered_users(self, *, profile: str = "internal") -> set[str]:
        """``sofia status profile {profile} reg``: the ``user@domain`` of every registration, in one reply.

        The reply covers every tenant, so a caller matches the whole ``user@domain``. Raises ``EslError`` when the
        switch does not answer with a listing: unknown is never "nobody is registered".
        """
        reply = self.run(f"sofia status profile {_require_safe_token(profile, 'profile')} reg")
        if not TOTAL_ITEMS_LINE.search(reply):
            raise EslError("ESL registration listing unreadable")
        return {f"{user}@{domain.lower()}" for user, domain in REGISTRATION_USER_LINE.findall(reply)}

    def rescan_external(self) -> bool:
        """``sofia profile external rescan``: best-effort reload of external gateways."""
        try:
            reply = self._command("sofia profile external rescan")
        except EslError:
            return False
        return not reply.strip().startswith("-ERR")

    def reload_acl(self) -> bool:
        """``reloadacl``: reload FreeSWITCH ACL lists (e.g. ``liwan_ip_trunks``) from ``mod_xml_curl``."""
        try:
            reply = self._command("reloadacl")
        except EslError:
            return False
        return not reply.strip().startswith("-ERR")

    def kill_gateway(self, tenant_id: str, line_id: int) -> bool:
        """``sofia profile external killgw t_{tenant_id}_line_{line_id}``: remove a tenant's gateway from Sofia.

        Idempotent: treats already-absent gateway replies (``no such gateway`` / ``invalid gateway``) as ``True``
        so retries and inactive gateways never deadlock cleanup, while returning ``False`` on ``EslError`` or other
        ``-ERR`` replies.
        """
        gw = _require_safe_token(f"t_{tenant_id}_line_{line_id}", "gateway")
        try:
            reply = self._command(f"sofia profile external killgw {gw}")
        except EslError:
            return False
        text = reply.strip()
        if not text.startswith("-ERR"):
            return True
        lower = text.lower()
        return "no such gateway" in lower or "invalid gateway" in lower

    def channels_by_call(self, domain: str, *, tenant_id: str | None = None) -> dict[str, list[str]]:
        """Live channels grouped by call UUID, filtered STRICTLY to ``domain`` / ``tenant_id`` (including ``accountcode``).

        Raises ``EslError`` when FreeSWITCH cannot return valid JSON channel data so a caller never claims
        recordings stopped when it could not see live channels.
        """
        target_domain = _require_safe_token(domain.strip().lower(), "domain")
        target_tenant_id = _require_safe_token(tenant_id.strip().lower(), "tenant_id") if tenant_id else None
        target_context = f"tenant_{target_tenant_id}" if target_tenant_id else None
        raw = self._command("show channels as json")
        if raw.strip().startswith("-ERR"):
            raise EslError("ESL show channels failed")
        try:
            parsed = json.loads(raw)
        except ValueError:
            raise EslError("ESL show channels returned invalid JSON") from None
        if not isinstance(parsed, dict):
            raise EslError("ESL show channels returned non-object JSON")
        rows = parsed.get("rows")
        if rows is None:
            if parsed.get("row_count") == 0:
                return {}
            raise EslError("ESL show channels missing rows")
        if not isinstance(rows, list):
            raise EslError("ESL show channels rows must be a list")

        channels: dict[str, list[str]] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            uuid = row.get("uuid")
            if not isinstance(uuid, str) or not uuid:
                continue
            if not _channel_matches_tenant(row, target_domain, target_context, target_tenant_id):
                continue
            call_uuid = row.get("call_uuid") or uuid
            if isinstance(call_uuid, str) and call_uuid:
                channels.setdefault(call_uuid, []).append(uuid)
        return channels

    def stop_recording(self, channel_uuid: str) -> bool:
        """``uuid_record {channel_uuid} stop all``: stop recording on one channel.

        Returns ``True`` on ``+OK``, ``False`` when the channel already hung up, and raises ``EslError`` otherwise.
        """
        safe_uuid = _require_safe_token(channel_uuid, "channel_uuid")
        reply = self._command(f"uuid_record {safe_uuid} stop all").strip()
        if reply.startswith("+OK"):
            return True
        lower = reply.lower()
        if "no such channel" in lower or "cannot locate session" in lower:
            return False
        raise EslError("ESL uuid_record stop failed")


def _channel_matches_tenant(
    row: dict[str, Any],
    target_domain: str,
    target_context: str | None,
    target_tenant_id: str | None,
) -> bool:
    """Fail-closed check that a ``show channels as json`` row belongs strictly to this tenant."""
    matched = False

    accountcode = row.get("accountcode")
    if isinstance(accountcode, str) and accountcode.strip():
        if target_tenant_id is None or accountcode.strip().lower() != target_tenant_id:
            return False
        matched = True

    for field in ("domain", "domain_name"):
        val = row.get(field)
        if isinstance(val, str) and val.strip():
            if val.strip().lower() != target_domain:
                return False
            matched = True

    presence = row.get("presence_id")
    if isinstance(presence, str) and "@" in presence:
        pres_domain = presence.rsplit("@", 1)[1].strip().lower()
        if pres_domain != target_domain:
            return False
        matched = True

    for field in ("context", "initial_context"):
        ctx = row.get(field)
        if isinstance(ctx, str) and ctx.strip().lower().startswith("tenant_"):
            if target_context is None or ctx.strip().lower() != target_context:
                return False
            matched = True

    return matched


class EslListener:
    """Long-lived FreeSWITCH ESL event subscriber with exponential backoff reconnect."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        password: str,
        on_event: Callable[[dict[str, str]], None],
        state: ConnectionState,
        connect: Callable[[tuple[str, int], float], Any] | None = None,
        on_connect: Callable[[], None] | None = None,
        frame_timeout: float = REQUEST_TIMEOUT_SECONDS,
    ) -> None:
        self._host = host
        self._port = port
        self._password = password
        self._on_event = on_event
        self._state = state
        self._connect = connect or _default_connect
        self._on_connect = on_connect
        self._frame_timeout = frame_timeout

    def __repr__(self) -> str:
        return f"EslListener(host={self._host!r}, port={self._port})"

    def run_forever(self, stop: threading.Event) -> None:
        delay = RECONNECT_MIN_SECONDS
        while not stop.is_set():
            try:
                self._session(stop)
                delay = RECONNECT_MIN_SECONDS
            except Exception as exc:  # noqa: BLE001 — any transport failure restarts the ESL stream
                self._state.set(False)
                log.warning("ESL event stream lost: %s", type(exc).__name__)
            if stop.wait(delay):
                return
            delay = min(delay * 2, RECONNECT_MAX_SECONDS)

    def _session(self, stop: threading.Event) -> None:
        with self._connect((self._host, self._port), REQUEST_TIMEOUT_SECONDS) as sock:
            sock.settimeout(REQUEST_TIMEOUT_SECONDS)
            stream = _EslStream(sock)
            _authenticate(sock, stream, self._password)
            sock.sendall(f"event plain {SUBSCRIBED_EVENTS}\n\n".encode())
            reply_headers, _ = stream.read_frame(frame_timeout=self._frame_timeout)
            if not reply_headers.get("Reply-Text", "").startswith("+OK"):
                raise EslError("ESL event subscription rejected")
            sock.settimeout(RECEIVE_TIMEOUT_SECONDS)
            self._state.set(True)
            if self._on_connect is not None:
                self._on_connect()
            while not stop.is_set():
                try:
                    headers, body = stream.read_frame(
                        idle_timeout_ok=True,
                        stop=stop,
                        frame_timeout=self._frame_timeout,
                    )
                except socket.timeout:
                    continue
                content_type = headers.get("Content-Type", "")
                if content_type == "text/disconnect-notice":
                    break
                if content_type != "text/event-plain":
                    continue
                self._dispatch(body)
        self._state.set(False)

    def _dispatch(self, body: str) -> None:
        event = parse_esl_event(body)
        if not event or "Event-Name" not in event:
            return
        try:
            self._on_event(event)
        except Exception as exc:  # noqa: BLE001 — one unreadable event must not end the stream
            log.warning("ESL event dropped: %s", type(exc).__name__)
