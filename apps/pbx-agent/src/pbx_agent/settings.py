"""Configuration read once from the environment and validated at start; a bad value stops the boot.

The two telephony keys arrive here already derived (telephony design 12.6): the root ``LIWAN_TELEPHONY_KEY``
never exists on a PBX host. No message in this module repeats a value, only the variable name, so a boot
failure cannot leak a key or a password through the container log.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from collections.abc import Mapping

HEX_KEY = re.compile(r"[0-9a-f]{64}")
DATABASE_NAME = re.compile(r"[a-z][a-z0-9_]{0,62}")
PUBLIC_HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?")
STUN_URL = re.compile(r"stuns?:\S+")
TURN_URL = re.compile(r"turns?:\S+")
PJSIP_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
KEYS_FILE_NAMES = ("events", "reverse")
TURN_SECRET_MIN_LENGTH = 32


class SettingsError(ValueError):
    """A missing or malformed variable. ``variable`` is the only part safe to report outside the logs."""

    def __init__(self, variable: str, message: str) -> None:
        super().__init__(message)
        self.variable = variable


@dataclass(frozen=True)
class Settings:
    """Everything the agent needs, and nothing read again after startup."""

    ari_url: str
    ari_username: str
    ari_password: str
    pbx_db_url: str
    database: str
    events_key: bytes
    reverse_key: bytes
    recordings_dir: Path
    recordings_min_free_bytes: int
    odoo_events_url: str
    listen_host: str
    listen_port: int
    queue_path: Path
    reconcile_seconds: int
    public_host: str
    cel_path: Path
    inbound_context: str
    line_endpoint: str | None
    # The browser side (design 4.1): the WebSocket the phone registers on, optional STUN/TURN URLs (with TURN REST
    # credentials minted per session from ``turn_secret``), and the session/overlap lifetimes.
    public_ws_url: str
    stun_url: str | None
    turn_url: str | None
    turn_secret: str | None
    session_seconds: int
    session_overlap_seconds: int
    # The PJSIP objects a browser endpoint is written with: the transport it registers on and the dialplan context it
    # lands in. They come from the package's own templates, so the route writes an endpoint that matches them.
    pjsip_transport: str
    pjsip_context: str
    # SIP connection details returned by GET /lines/info and PUT /lines/{line_id} (mode-b gateways and IP auth).
    sip_host: str = ""
    sip_port: int = 5060
    static_address: str | None = None

    def __post_init__(self) -> None:
        if not self.sip_host:
            object.__setattr__(self, "sip_host", self.public_host)

    def __repr__(self) -> str:
        """Never show a password or a key, including from an unexpected traceback."""
        return (
            f"Settings(database={self.database!r}, ari_url={self.ari_url!r}, "
            f"queue_path={str(self.queue_path)!r}, listen_port={self.listen_port})"
        )

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> Settings:
        keys_file = environ.get("PBX_KEYS_FILE", "").strip()
        direct = [name for name in ("PBX_EVENTS_KEY", "PBX_REVERSE_KEY") if environ.get(name, "").strip()]
        if keys_file and direct:
            msg = "PBX_KEYS_FILE cannot be combined with PBX_EVENTS_KEY or PBX_REVERSE_KEY"
            raise SettingsError("PBX_KEYS_FILE", msg)
        if keys_file:
            events_key, reverse_key = _keys_from_file(_read_path(environ, "PBX_KEYS_FILE"))
        elif len(direct) == 2:
            events_key = _key(environ, "PBX_EVENTS_KEY")
            reverse_key = _key(environ, "PBX_REVERSE_KEY")
        elif direct:
            missing = "PBX_REVERSE_KEY" if direct[0] == "PBX_EVENTS_KEY" else "PBX_EVENTS_KEY"
            msg = f"{missing} is required when the other derived key is set"
            raise SettingsError(missing, msg)
        else:
            msg = "the two derived keys are required: PBX_EVENTS_KEY and PBX_REVERSE_KEY, or PBX_KEYS_FILE"
            raise SettingsError("PBX_KEYS_FILE", msg)

        ari_url = _url(environ, "PBX_ARI_URL")
        ari_username = _required(environ, "PBX_ARI_USERNAME")
        ari_password = _required(environ, "PBX_ARI_PASSWORD")
        pbx_db_url = _postgres_url(environ, "PBX_DB_URL")
        database = _required(environ, "PBX_DATABASE")
        if not DATABASE_NAME.fullmatch(database):
            msg = "PBX_DATABASE must be a database name: a letter, then lowercase letters, digits or underscore"
            raise SettingsError("PBX_DATABASE", msg)

        # The recordings volume: Asterisk writes it, this container reads it and deletes from it on Odoo's request,
        # and /health reports its free space.
        recordings_dir = _read_path(environ, "PBX_RECORDINGS_DIR")
        if not recordings_dir.is_dir():
            msg = "PBX_RECORDINGS_DIR must be an existing directory"
            raise SettingsError("PBX_RECORDINGS_DIR", msg)

        queue_path = _read_path(environ, "PBX_QUEUE_PATH")
        if not queue_path.parent.is_dir():
            msg = "PBX_QUEUE_PATH must name a file in an existing directory"
            raise SettingsError("PBX_QUEUE_PATH", msg)

        public_host = _required(environ, "PBX_PUBLIC_HOST").lower()
        if not PUBLIC_HOST.fullmatch(public_host):
            msg = "PBX_PUBLIC_HOST must be a bare hostname: no scheme, port or path"
            raise SettingsError("PBX_PUBLIC_HOST", msg)

        session_seconds = _integer(environ, "PBX_SESSION_SECONDS", 120, 30, 120)
        session_overlap_seconds = _integer(environ, "PBX_SESSION_OVERLAP_SECONDS", 30, 0, 60)
        if session_overlap_seconds >= session_seconds:
            msg = "PBX_SESSION_OVERLAP_SECONDS must be less than PBX_SESSION_SECONDS"
            raise SettingsError("PBX_SESSION_OVERLAP_SECONDS", msg)

        stun_url = _stun_url(environ, "PBX_STUN_URL")
        turn_url, turn_secret = _turn_config(environ)
        sip_host = _optional_host(environ, "PBX_SIP_HOST") or public_host
        sip_port = _integer(environ, "PBX_SIP_PORT", 5060, 1, 65535)
        static_address = _optional_host(environ, "PBX_STATIC_ADDRESS")

        return cls(
            ari_url=ari_url,
            ari_username=ari_username,
            ari_password=ari_password,
            pbx_db_url=pbx_db_url,
            database=database,
            events_key=events_key,
            reverse_key=reverse_key,
            recordings_dir=recordings_dir,
            recordings_min_free_bytes=_integer(environ, "PBX_RECORDINGS_MIN_FREE_BYTES", 536870912, 0, 1 << 50),
            odoo_events_url=_url(environ, "PBX_ODOO_EVENTS_URL"),
            listen_host=environ.get("PBX_LISTEN_HOST", "").strip() or "0.0.0.0",
            listen_port=_integer(environ, "PBX_LISTEN_PORT", 8601, 1, 65535),
            queue_path=queue_path,
            reconcile_seconds=_integer(environ, "PBX_RECONCILE_SECONDS", 300, 30, 86400),
            public_host=public_host,
            cel_path=_read_path(environ, "PBX_CEL_PATH"),
            inbound_context=environ.get("PBX_INBOUND_CONTEXT", "").strip() or "from-trunk",
            line_endpoint=environ.get("PBX_LINE_ENDPOINT", "").strip() or None,
            public_ws_url=_websocket_url(environ, "PBX_PUBLIC_WS_URL", f"wss://{public_host}/ws"),
            stun_url=stun_url,
            turn_url=turn_url,
            turn_secret=turn_secret,
            session_seconds=session_seconds,
            session_overlap_seconds=session_overlap_seconds,
            pjsip_transport=_pjsip_name(environ, "PBX_PJSIP_TRANSPORT", "transport-ws"),
            pjsip_context=_pjsip_name(environ, "PBX_PJSIP_CONTEXT", "from-extension"),
            sip_host=sip_host,
            sip_port=sip_port,
            static_address=static_address,
        )


def _optional_host(environ: Mapping[str, str], name: str) -> str | None:
    value = environ.get(name, "").strip().lower()
    if not value:
        return None
    if not PUBLIC_HOST.fullmatch(value):
        msg = f"{name} must be a bare IPv4 address or hostname: no scheme, port or path"
        raise SettingsError(name, msg)
    return value


def _stun_url(environ: Mapping[str, str], name: str) -> str | None:
    value = environ.get(name, "").strip()
    if not value:
        return None
    if not STUN_URL.fullmatch(value):
        msg = f"{name} must start with stun: or stuns: and contain no whitespace"
        raise SettingsError(name, msg)
    return value


def _turn_config(environ: Mapping[str, str]) -> tuple[str | None, str | None]:
    turn_url = environ.get("PBX_TURN_URL", "").strip() or None
    if turn_url is not None and not TURN_URL.fullmatch(turn_url):
        msg = "PBX_TURN_URL must start with turn: or turns: and contain no whitespace"
        raise SettingsError("PBX_TURN_URL", msg)
    raw_secret = environ.get("PBX_TURN_SECRET", "")
    if raw_secret == "":
        if turn_url is not None:
            msg = "PBX_TURN_SECRET is required when PBX_TURN_URL is set"
            raise SettingsError("PBX_TURN_SECRET", msg)
        return turn_url, None
    if len(raw_secret) < TURN_SECRET_MIN_LENGTH or any(ch.isspace() for ch in raw_secret):
        msg = f"PBX_TURN_SECRET must be at least {TURN_SECRET_MIN_LENGTH} characters with no whitespace"
        raise SettingsError("PBX_TURN_SECRET", msg)
    return turn_url, raw_secret


def _pjsip_name(environ: Mapping[str, str], name: str, default: str) -> str:
    value = environ.get(name, "").strip() or default
    if not PJSIP_NAME.fullmatch(value):
        msg = f"{name} must be 1 to 64 letters, digits, dot, underscore or hyphen"
        raise SettingsError(name, msg)
    return value


def _required(environ: Mapping[str, str], name: str) -> str:
    value = environ.get(name, "").strip()
    if not value:
        msg = f"{name} is required"
        raise SettingsError(name, msg)
    return value


def _key(environ: Mapping[str, str], name: str) -> bytes:
    value = _required(environ, name)
    if not HEX_KEY.fullmatch(value):
        msg = f"{name} must be 64 hex characters (the derived telephony key)"
        raise SettingsError(name, msg)
    return bytes.fromhex(value)


def _integer(environ: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = low - 1
    if not low <= value <= high:
        msg = f"{name} must be an integer from {low} to {high}"
        raise SettingsError(name, msg)
    return value


def _read_path(environ: Mapping[str, str], name: str) -> Path:
    path = Path(_required(environ, name))
    if not path.is_absolute():
        msg = f"{name} must be an absolute path"
        raise SettingsError(name, msg)
    return path


def _websocket_url(environ: Mapping[str, str], name: str, default: str) -> str:
    """The browser's WebSocket endpoint: `ws` or `wss`, a host, and the `/ws` path the edge forwards."""
    value = environ.get(name, "").strip() or default
    parts = urlsplit(value)
    if (
        parts.scheme not in ("ws", "wss")
        or not parts.netloc
        or not parts.path
        or parts.query
        or parts.fragment
        or parts.username is not None
        or "@" in parts.netloc
    ):
        msg = f"{name} must be a ws:// or wss:// URL with a host and path, and no credentials, query or fragment"
        raise SettingsError(name, msg)
    return value


def _postgres_url(environ: Mapping[str, str], name: str) -> str:
    """PostgreSQL DSN for pbx-db: ``postgresql://`` or ``postgres://`` with host, database name and no whitespace."""
    raw = environ.get(name, "")
    if not raw or not raw.strip():
        msg = f"{name} is required"
        raise SettingsError(name, msg)
    msg = f"{name} must be a postgresql:// or postgres:// URL with a host, database name and no whitespace"
    if any(ch.isspace() for ch in raw):
        raise SettingsError(name, msg)
    try:
        parts = urlsplit(raw)
        _ = parts.port
    except ValueError:
        raise SettingsError(name, msg) from None
    if (
        parts.scheme not in ("postgresql", "postgres")
        or not parts.hostname
        or not parts.path.strip("/")
        or parts.fragment
    ):
        raise SettingsError(name, msg)
    return raw


def _url(environ: Mapping[str, str], name: str) -> str:
    value = _required(environ, name)
    parts = urlsplit(value)
    if (
        parts.scheme not in ("http", "https")
        or not parts.netloc
        or not parts.path
        or parts.query
        or parts.fragment
        or parts.username is not None
        or "@" in parts.netloc
    ):
        msg = f"{name} must be an http(s) URL with a path, no credentials, query or fragment"
        raise SettingsError(name, msg)
    return value.rstrip("/")


def _keys_from_file(path: Path) -> tuple[bytes, bytes]:
    """A two-line secret file: ``events=<64 hex>`` and ``reverse=<64 hex>``. On the PBX host only these exist."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        msg = "PBX_KEYS_FILE cannot be read"
        raise SettingsError("PBX_KEYS_FILE", msg) from None
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, separator, value = line.partition("=")
        name = name.strip()
        if not separator or name not in KEYS_FILE_NAMES:
            msg = "PBX_KEYS_FILE lines must be events=<key> or reverse=<key>"
            raise SettingsError("PBX_KEYS_FILE", msg)
        values[name] = value.strip()
    missing = [name for name in KEYS_FILE_NAMES if name not in values]
    if missing:
        msg = "PBX_KEYS_FILE is missing the " + " and ".join(missing) + " key"
        raise SettingsError("PBX_KEYS_FILE", msg)
    for name in KEYS_FILE_NAMES:
        if not HEX_KEY.fullmatch(values[name]):
            msg = f"PBX_KEYS_FILE {name} key must be 64 hex characters"
            raise SettingsError("PBX_KEYS_FILE", msg)
    return bytes.fromhex(values["events"]), bytes.fromhex(values["reverse"])
