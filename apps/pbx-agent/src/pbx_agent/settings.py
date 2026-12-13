"""Configuration read once from the environment and validated at start; a bad value stops the boot.

This agent serves one FreeSWITCH cell (design D2 2026-12-08): either a multi-tenant SaaS cell via
``PBX_TENANTS_FILE`` or a dedicated single-company cell via ``PBX_DATABASE`` and its sibling variables.
The root ``LIWAN_TELEPHONY_KEY`` never exists on a cell host. No message in this module repeats a secret
value, only the variable name, so a boot failure cannot leak a key, DSN or password through container logs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from pbx_agent.tenants import (
    DATABASE_NAME,
    HEX_KEY,
    KEYS_FILE_NAMES,
    PUBLIC_HOST,
    TENANT_ID,
    RecordingBucketConfig,
    SettingsError,
    TenantConfig,
    TenantRegistry,
    parse_boolean,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

STUN_URL = re.compile(r"stuns?:\S+")
TURN_URL = re.compile(r"turns?:\S+")
CELL_ID = re.compile(r"[a-z][a-z0-9-]{0,31}")
TURN_SECRET_MIN_LENGTH = 32
ADMIN_TOKEN_MIN_LENGTH = 32

DEFAULT_CELL_ID = "cell-1"
DEFAULT_ESL_PORT = 8021
DEFAULT_SIP_PORT = 5060
DEFAULT_TLS_PORT = 5061
DEFAULT_SIP_TLS = False
DEFAULT_SIP_TLS_CERT_DIR = "/etc/freeswitch-tls"
DEFAULT_WS_PORT = 5066
DEFAULT_LISTEN_HOST = "0.0.0.0"
DEFAULT_LISTEN_PORT = 8601
DEFAULT_RECORDINGS_MIN_FREE_BYTES = 536870912
DEFAULT_RECONCILE_SECONDS = 300
DEFAULT_SESSION_SECONDS = 120
DEFAULT_SESSION_OVERLAP_SECONDS = 30
DEFAULT_OUTBOUND_MAX_CALLS_PER_EXTENSION = 2
DEFAULT_OUTBOUND_MAX_SECONDS = 7200
DEFAULT_RECORDING_ANNOUNCE_SOUND = "/usr/share/freeswitch/sounds/liwan/call-recorded.wav"
DEFAULT_UNAVAILABLE_SOUND = "tone_stream://%(400,200,400,450);loops=3"

__all__ = [
    "ADMIN_TOKEN_MIN_LENGTH",
    "CELL_ID",
    "DATABASE_NAME",
    "DEFAULT_SIP_TLS",
    "DEFAULT_SIP_TLS_CERT_DIR",
    "HEX_KEY",
    "KEYS_FILE_NAMES",
    "PUBLIC_HOST",
    "STUN_URL",
    "TENANT_ID",
    "TURN_SECRET_MIN_LENGTH",
    "TURN_URL",
    "RecordingBucketConfig",
    "Settings",
    "SettingsError",
    "TenantConfig",
    "TenantRegistry",
]


@dataclass(frozen=True)
class Settings:
    """Everything the FreeSWITCH cell agent needs, validated once at startup."""

    esl_host: str
    esl_port: int
    esl_password: str
    xml_curl_secret: str
    cell_db_url: str
    tenants: TenantRegistry
    recordings_dir: Path
    recordings_min_free_bytes: int
    queue_path: Path
    reconcile_seconds: int
    listen_host: str
    listen_port: int
    stun_url: str | None
    turn_url: str | None
    turn_secret: str | None
    session_seconds: int
    session_overlap_seconds: int
    cell_id: str = DEFAULT_CELL_ID
    cdr_dir: Path | None = None
    outbound_max_calls_per_extension: int = DEFAULT_OUTBOUND_MAX_CALLS_PER_EXTENSION
    outbound_max_seconds: int = DEFAULT_OUTBOUND_MAX_SECONDS
    recording_announce_sound: str = DEFAULT_RECORDING_ANNOUNCE_SOUND
    unavailable_sound: str = DEFAULT_UNAVAILABLE_SOUND
    sip_port: int = DEFAULT_SIP_PORT
    tls_port: int = DEFAULT_TLS_PORT
    sip_tls: bool = DEFAULT_SIP_TLS
    sip_tls_cert_dir: str = DEFAULT_SIP_TLS_CERT_DIR
    ws_port: int = DEFAULT_WS_PORT
    static_address: str | None = None
    admin_token: str | None = None

    @property
    def ivr_media_dir(self) -> Path:
        """Dedicated shared media volume; FreeSWITCH receives this directory read-only."""
        return self.queue_path.parent / "ivr-media"

    @property
    def callback_media_dir(self) -> Path:
        """Isolated callback prompts shared read-only with FreeSWITCH."""
        return self.queue_path.parent / "callback-media"

    def __repr__(self) -> str:
        """Never show a password, secret, DSN or key, including from an unexpected traceback."""
        return (
            f"Settings(cell_id={self.cell_id!r}, esl_host={self.esl_host!r}, esl_port={self.esl_port}, "
            f"tenants={len(self.tenants)}, queue_path={str(self.queue_path)!r}, listen_port={self.listen_port})"
        )

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> Settings:
        cell_id = (environ.get("PBX_CELL_ID", "").strip() or DEFAULT_CELL_ID).lower()
        if not CELL_ID.fullmatch(cell_id):
            raise SettingsError("PBX_CELL_ID", "PBX_CELL_ID must be 1 to 32 lowercase letters, digits or hyphens starting with a letter")

        esl_host = _required(environ, "PBX_ESL_HOST").lower()
        if not PUBLIC_HOST.fullmatch(esl_host):
            raise SettingsError("PBX_ESL_HOST", "PBX_ESL_HOST must be a bare host or IPv4 address")
        esl_port = _integer(environ, "PBX_ESL_PORT", DEFAULT_ESL_PORT, 1, 65535)
        esl_password = _secret(environ, "PBX_ESL_PASSWORD")
        xml_curl_secret = _secret(environ, "PBX_XML_CURL_SECRET")
        cell_db_url = _postgres_url(environ, "PBX_CELL_DB_URL")

        tenants = TenantRegistry.from_env(environ)

        recordings_dir = _read_path(environ, "PBX_RECORDINGS_DIR")
        if not recordings_dir.is_dir():
            raise SettingsError("PBX_RECORDINGS_DIR", "PBX_RECORDINGS_DIR must be an existing directory")

        queue_path = _read_path(environ, "PBX_QUEUE_PATH")
        if not queue_path.parent.is_dir():
            raise SettingsError("PBX_QUEUE_PATH", "PBX_QUEUE_PATH must name a file in an existing directory")

        cdr_dir: Path | None = None
        if environ.get("PBX_CDR_DIR", "").strip():
            cdr_dir = _read_path(environ, "PBX_CDR_DIR")

        session_seconds = _integer(environ, "PBX_SESSION_SECONDS", DEFAULT_SESSION_SECONDS, 30, 120)
        session_overlap_seconds = _integer(environ, "PBX_SESSION_OVERLAP_SECONDS", DEFAULT_SESSION_OVERLAP_SECONDS, 0, 60)
        if session_overlap_seconds >= session_seconds:
            msg = "PBX_SESSION_OVERLAP_SECONDS must be less than PBX_SESSION_SECONDS"
            raise SettingsError("PBX_SESSION_OVERLAP_SECONDS", msg)

        stun_url = _stun_url(environ, "PBX_STUN_URL")
        turn_url, turn_secret = _turn_config(environ)
        admin_token = _optional_admin_token(environ, "PBX_ADMIN_TOKEN")

        return cls(
            cell_id=cell_id,
            esl_host=esl_host,
            esl_port=esl_port,
            esl_password=esl_password,
            xml_curl_secret=xml_curl_secret,
            cell_db_url=cell_db_url,
            tenants=tenants,
            recordings_dir=recordings_dir,
            recordings_min_free_bytes=_integer(
                environ, "PBX_RECORDINGS_MIN_FREE_BYTES", DEFAULT_RECORDINGS_MIN_FREE_BYTES, 0, 1 << 50
            ),
            queue_path=queue_path,
            reconcile_seconds=_integer(environ, "PBX_RECONCILE_SECONDS", DEFAULT_RECONCILE_SECONDS, 30, 86400),
            cdr_dir=cdr_dir,
            listen_host=environ.get("PBX_LISTEN_HOST", "").strip() or DEFAULT_LISTEN_HOST,
            listen_port=_integer(environ, "PBX_LISTEN_PORT", DEFAULT_LISTEN_PORT, 1, 65535),
            stun_url=stun_url,
            turn_url=turn_url,
            turn_secret=turn_secret,
            session_seconds=session_seconds,
            session_overlap_seconds=session_overlap_seconds,
            outbound_max_calls_per_extension=_integer(
                environ,
                "PBX_OUTBOUND_MAX_CALLS_PER_EXTENSION",
                DEFAULT_OUTBOUND_MAX_CALLS_PER_EXTENSION,
                1,
                100,
            ),
            outbound_max_seconds=_integer(
                environ, "PBX_OUTBOUND_MAX_SECONDS", DEFAULT_OUTBOUND_MAX_SECONDS, 60, 86400
            ),
            recording_announce_sound=_sound(environ, "PBX_RECORDING_ANNOUNCE_SOUND", DEFAULT_RECORDING_ANNOUNCE_SOUND),
            unavailable_sound=_sound(environ, "PBX_UNAVAILABLE_SOUND", DEFAULT_UNAVAILABLE_SOUND),
            sip_port=_integer(environ, "PBX_SIP_PORT", DEFAULT_SIP_PORT, 1, 65535),
            tls_port=_integer(environ, "PBX_TLS_PORT", DEFAULT_TLS_PORT, 1, 65535),
            sip_tls=parse_boolean(environ, "PBX_SIP_TLS", default=DEFAULT_SIP_TLS),
            sip_tls_cert_dir=_cert_dir(environ, "PBX_SIP_TLS_CERT_DIR", DEFAULT_SIP_TLS_CERT_DIR),
            ws_port=_integer(environ, "PBX_WS_PORT", DEFAULT_WS_PORT, 1, 65535),
            static_address=_optional_host(environ, "PBX_STATIC_ADDRESS"),
            admin_token=admin_token,
        )


def _optional_admin_token(environ: Mapping[str, str], name: str) -> str | None:
    raw = environ.get(name, "")
    if raw == "":
        return None
    if len(raw) < ADMIN_TOKEN_MIN_LENGTH or any(ch.isspace() for ch in raw):
        msg = f"{name} must be at least {ADMIN_TOKEN_MIN_LENGTH} characters with no whitespace"
        raise SettingsError(name, msg)
    return raw


def _optional_host(environ: Mapping[str, str], name: str) -> str | None:
    value = environ.get(name, "").strip().lower()
    if not value:
        return None
    if not PUBLIC_HOST.fullmatch(value):
        raise SettingsError(name, f"{name} must be a bare IPv4 address or hostname: no scheme, port or path")
    return value


def _required(environ: Mapping[str, str], name: str) -> str:
    value = environ.get(name, "").strip()
    if not value:
        raise SettingsError(name, f"{name} is required")
    return value


def _secret(environ: Mapping[str, str], name: str) -> str:
    value = environ.get(name, "")
    if not value or not value.strip():
        raise SettingsError(name, f"{name} is required")
    if any(ch.isspace() for ch in value):
        raise SettingsError(name, f"{name} must not contain whitespace")
    return value


def _sound(environ: Mapping[str, str], name: str, default: str) -> str:
    raw = environ.get(name, "").strip() or default
    if any(ch in raw for ch in ("\r", "\n")):
        raise SettingsError(name, f"{name} must be a single line")
    return raw


def _cert_dir(environ: Mapping[str, str], name: str, default: str) -> str:
    raw = environ.get(name, "").strip() or default
    if any(ch in raw for ch in ("\r", "\n")) or not Path(raw).is_absolute():
        raise SettingsError(name, f"{name} must be an absolute single-line path")
    return raw


def _stun_url(environ: Mapping[str, str], name: str) -> str | None:
    value = environ.get(name, "").strip()
    if not value:
        return None
    if not STUN_URL.fullmatch(value):
        raise SettingsError(name, f"{name} must start with stun: or stuns: and contain no whitespace")
    return value


def _turn_config(environ: Mapping[str, str]) -> tuple[str | None, str | None]:
    turn_url = environ.get("PBX_TURN_URL", "").strip() or None
    if turn_url is not None and not TURN_URL.fullmatch(turn_url):
        raise SettingsError("PBX_TURN_URL", "PBX_TURN_URL must start with turn: or turns: and contain no whitespace")
    raw_secret = environ.get("PBX_TURN_SECRET", "")
    if raw_secret == "":
        if turn_url is not None:
            raise SettingsError("PBX_TURN_SECRET", "PBX_TURN_SECRET is required when PBX_TURN_URL is set")
        return turn_url, None
    if len(raw_secret) < TURN_SECRET_MIN_LENGTH or any(ch.isspace() for ch in raw_secret):
        msg = f"PBX_TURN_SECRET must be at least {TURN_SECRET_MIN_LENGTH} characters with no whitespace"
        raise SettingsError("PBX_TURN_SECRET", msg)
    return turn_url, raw_secret


def _integer(environ: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = low - 1
    if not low <= value <= high:
        raise SettingsError(name, f"{name} must be an integer from {low} to {high}")
    return value


def _read_path(environ: Mapping[str, str], name: str) -> Path:
    path = Path(_required(environ, name))
    if not path.is_absolute():
        raise SettingsError(name, f"{name} must be an absolute path")
    return path


def _postgres_url(environ: Mapping[str, str], name: str) -> str:
    """PostgreSQL DSN for cell-db: ``postgresql://`` or ``postgres://`` with host, database name and no whitespace."""
    raw = environ.get(name, "")
    if not raw or not raw.strip():
        raise SettingsError(name, f"{name} is required")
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
