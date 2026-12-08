"""Multi-tenant FreeSWITCH cell registry (design D2 2026-12-08, 11.2, 12.6).

Every tenant assigned to this cell has its own isolated FreeSWITCH domain, database name, public host,
derived HMAC key pair (events + reverse), SIP connection info, and noisy-neighbor quotas. The root
``LIWAN_TELEPHONY_KEY`` never exists on a cell host.

Both shared multi-tenant SaaS cells (``PBX_TENANTS_FILE`` JSON) and dedicated single-company cells
(``PBX_DATABASE`` + env vars for enterprise/government/``non_saas``) load into the exact same
``TenantRegistry`` code path with identical fail-closed indexing and duplicate rejection.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

HEX_KEY = re.compile(r"[0-9a-f]{64}")
DATABASE_NAME = re.compile(r"[a-z][a-z0-9_]{0,62}")
TENANT_ID = re.compile(r"[a-z][a-z0-9_-]{0,62}")
PUBLIC_HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?")
S3_REGION = re.compile(r"[a-z0-9-]+")
S3_BUCKET = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")
S3_PREFIX_SEGMENT = re.compile(r"[A-Za-z0-9_.-]+")
KEYS_FILE_NAMES = ("events", "reverse")

DEFAULT_SIP_PORT = 5060
DEFAULT_MAX_CONCURRENT_CALLS = 20
DEFAULT_MAX_OUTBOUND_PER_MINUTE = 30
DEFAULT_MAX_RECORDING_BYTES = 5 * 1024 * 1024 * 1024
DEFAULT_RECORDING_S3_PREFIX = "telephony/recordings"

_REQUIRED_RECORDING_S3_VARS = (
    "PBX_RECORDING_S3_ENDPOINT",
    "PBX_RECORDING_S3_REGION",
    "PBX_RECORDING_S3_BUCKET",
    "PBX_RECORDING_S3_ACCESS_KEY",
    "PBX_RECORDING_S3_SECRET_KEY",
)
_ALL_RECORDING_S3_VARS = (*_REQUIRED_RECORDING_S3_VARS, "PBX_RECORDING_S3_PREFIX")


class SettingsError(ValueError):
    """A missing or malformed configuration entry. ``variable`` is the only part safe to report outside the logs."""

    def __init__(self, variable: str, message: str) -> None:
        super().__init__(message)
        self.variable = variable


@dataclass(frozen=True)
class RecordingBucketConfig:
    """Per-tenant S3-compatible / OCI Object Storage bucket configuration for call recordings."""

    endpoint: str
    region: str
    bucket: str
    access_key: str
    secret_key: str
    prefix: str = DEFAULT_RECORDING_S3_PREFIX

    def __post_init__(self) -> None:
        endpoint = validate_s3_endpoint(self.endpoint, "PBX_RECORDING_S3_ENDPOINT")
        object.__setattr__(self, "endpoint", endpoint)

        region = validate_s3_region(self.region, "PBX_RECORDING_S3_REGION")
        object.__setattr__(self, "region", region)

        bucket = validate_s3_bucket(self.bucket, "PBX_RECORDING_S3_BUCKET")
        object.__setattr__(self, "bucket", bucket)

        access_key = validate_s3_credential(self.access_key, "PBX_RECORDING_S3_ACCESS_KEY")
        object.__setattr__(self, "access_key", access_key)

        secret_key = validate_s3_credential(self.secret_key, "PBX_RECORDING_S3_SECRET_KEY")
        object.__setattr__(self, "secret_key", secret_key)

        prefix = validate_s3_prefix(self.prefix, "PBX_RECORDING_S3_PREFIX")
        object.__setattr__(self, "prefix", prefix)

    def __repr__(self) -> str:
        """Never expose S3 access or secret keys in logs or tracebacks."""
        return (
            f"RecordingBucketConfig(endpoint={self.endpoint!r}, region={self.region!r}, "
            f"bucket={self.bucket!r}, prefix={self.prefix!r})"
        )


@dataclass(frozen=True)
class TenantConfig:
    """Immutable configuration of one company assigned to this FreeSWITCH cell."""

    tenant_id: str
    domain: str
    database: str
    public_host: str
    public_ws_url: str
    odoo_events_url: str
    events_key: bytes
    reverse_key: bytes
    sip_host: str = ""
    sip_port: int = DEFAULT_SIP_PORT
    static_address: str | None = None
    max_concurrent_calls: int = DEFAULT_MAX_CONCURRENT_CALLS
    max_outbound_per_minute: int = DEFAULT_MAX_OUTBOUND_PER_MINUTE
    max_recording_bytes: int = DEFAULT_MAX_RECORDING_BYTES
    international_calls: bool = False
    recording_storage: RecordingBucketConfig | None = None

    def __post_init__(self) -> None:
        tenant_id = self.tenant_id.strip().lower()
        if not TENANT_ID.fullmatch(tenant_id):
            msg = "tenant_id must start with a lowercase letter and use lowercase letters, digits, underscore or hyphen"
            raise SettingsError("PBX_TENANT_ID", msg)
        object.__setattr__(self, "tenant_id", tenant_id)

        if not DATABASE_NAME.fullmatch(self.database):
            msg = "database must be a database name: a letter, then lowercase letters, digits or underscore"
            raise SettingsError("PBX_DATABASE", msg)

        domain = self.domain.strip().lower()
        if not PUBLIC_HOST.fullmatch(domain):
            msg = "domain must be a bare hostname: no scheme, port or path"
            raise SettingsError("PBX_DOMAIN", msg)
        object.__setattr__(self, "domain", domain)

        public_host = self.public_host.strip().lower()
        if not PUBLIC_HOST.fullmatch(public_host):
            msg = "public_host must be a bare hostname: no scheme, port or path"
            raise SettingsError("PBX_PUBLIC_HOST", msg)
        object.__setattr__(self, "public_host", public_host)

        sip_host = (self.sip_host or public_host).strip().lower()
        if not PUBLIC_HOST.fullmatch(sip_host):
            msg = "sip_host must be a bare IPv4 address or hostname: no scheme, port or path"
            raise SettingsError("PBX_SIP_HOST", msg)
        object.__setattr__(self, "sip_host", sip_host)

        if self.static_address is not None:
            addr = self.static_address.strip().lower()
            if not addr:
                object.__setattr__(self, "static_address", None)
            elif not PUBLIC_HOST.fullmatch(addr):
                msg = "static_address must be a bare IPv4 address or hostname: no scheme, port or path"
                raise SettingsError("PBX_STATIC_ADDRESS", msg)
            else:
                object.__setattr__(self, "static_address", addr)

        if not isinstance(self.events_key, bytes) or len(self.events_key) != 32:
            raise SettingsError("PBX_EVENTS_KEY", "events_key must be 32 raw bytes")
        if not isinstance(self.reverse_key, bytes) or len(self.reverse_key) != 32:
            raise SettingsError("PBX_REVERSE_KEY", "reverse_key must be 32 raw bytes")

        if isinstance(self.sip_port, bool) or not 1 <= self.sip_port <= 65535:
            raise SettingsError("PBX_SIP_PORT", "sip_port must be an integer from 1 to 65535")
        if isinstance(self.max_concurrent_calls, bool) or not 1 <= self.max_concurrent_calls <= 10000:
            raise SettingsError("PBX_MAX_CONCURRENT_CALLS", "max_concurrent_calls must be from 1 to 10000")
        if isinstance(self.max_outbound_per_minute, bool) or not 1 <= self.max_outbound_per_minute <= 10000:
            raise SettingsError("PBX_MAX_OUTBOUND_PER_MINUTE", "max_outbound_per_minute must be from 1 to 10000")
        if isinstance(self.max_recording_bytes, bool) or not 0 <= self.max_recording_bytes <= (1 << 50):
            raise SettingsError("PBX_MAX_RECORDING_BYTES", "max_recording_bytes must be from 0 to 2^50")
        if self.recording_storage is not None and not isinstance(self.recording_storage, RecordingBucketConfig):
            raise SettingsError("PBX_RECORDING_S3_BUCKET", "recording_storage must be a RecordingBucketConfig")

    @property
    def context(self) -> str:
        """FreeSWITCH dialplan context strictly owned by this tenant."""
        return f"tenant_{self.tenant_id}"

    def gateway_name(self, line_id: int) -> str:
        """FreeSWITCH Sofia gateway name scoped strictly to this tenant and line."""
        return f"t_{self.tenant_id}_line_{line_id}"

    def __repr__(self) -> str:
        """Never expose derived keys in logs or tracebacks."""
        return (
            f"TenantConfig(tenant_id={self.tenant_id!r}, domain={self.domain!r}, "
            f"database={self.database!r}, public_host={self.public_host!r})"
        )


class TenantRegistry:
    """Strict, collision-free index of all tenants served by a FreeSWITCH cell."""

    def __init__(self, tenants: Sequence[TenantConfig]) -> None:
        if not tenants:
            raise SettingsError("PBX_TENANTS_FILE", "at least one tenant must be configured")
        by_tenant_id: dict[str, TenantConfig] = {}
        by_database: dict[str, TenantConfig] = {}
        by_domain: dict[str, TenantConfig] = {}
        by_public_host: dict[str, TenantConfig] = {}
        by_context: dict[str, TenantConfig] = {}
        by_bucket: dict[tuple[str, str], TenantConfig] = {}

        for tenant in tenants:
            if tenant.tenant_id in by_tenant_id:
                raise SettingsError("PBX_TENANTS_FILE", f"duplicate tenant_id: {tenant.tenant_id}")
            if tenant.database in by_database:
                raise SettingsError("PBX_TENANTS_FILE", f"duplicate database: {tenant.database}")
            if tenant.domain in by_domain:
                raise SettingsError("PBX_TENANTS_FILE", f"duplicate domain: {tenant.domain}")
            if tenant.public_host in by_public_host:
                raise SettingsError("PBX_TENANTS_FILE", f"duplicate public_host: {tenant.public_host}")
            if tenant.recording_storage is not None:
                bucket_key = (
                    tenant.recording_storage.endpoint.lower(),
                    tenant.recording_storage.bucket.lower(),
                )
                if bucket_key in by_bucket:
                    raise SettingsError(
                        "PBX_TENANTS_FILE",
                        f"duplicate recording bucket: {tenant.recording_storage.bucket}",
                    )
                by_bucket[bucket_key] = tenant
            by_tenant_id[tenant.tenant_id] = tenant
            by_database[tenant.database] = tenant
            by_domain[tenant.domain] = tenant
            by_public_host[tenant.public_host] = tenant
            by_context[tenant.context] = tenant

        self._tenants = tuple(tenants)
        self._by_tenant_id = by_tenant_id
        self._by_database = by_database
        self._by_domain = by_domain
        self._by_public_host = by_public_host
        self._by_context = by_context

    def by_database(self, database: str) -> TenantConfig | None:
        if not isinstance(database, str) or not database:
            return None
        return self._by_database.get(database)

    def by_domain(self, domain: str) -> TenantConfig | None:
        if not isinstance(domain, str) or not domain:
            return None
        return self._by_domain.get(domain.strip().lower())

    def by_public_host(self, host: str) -> TenantConfig | None:
        if not isinstance(host, str) or not host:
            return None
        clean = host.strip().lower()
        if ":" in clean:
            clean = clean.split(":", 1)[0]
        return self._by_public_host.get(clean)

    def by_tenant_id(self, tenant_id: str) -> TenantConfig | None:
        if not isinstance(tenant_id, str) or not tenant_id:
            return None
        return self._by_tenant_id.get(tenant_id.strip().lower())

    def by_context(self, context: str) -> TenantConfig | None:
        if not isinstance(context, str) or not context:
            return None
        return self._by_context.get(context.strip().lower())

    def all(self) -> tuple[TenantConfig, ...]:
        return self._tenants

    def __len__(self) -> int:
        return len(self._tenants)

    def __iter__(self) -> Iterator[TenantConfig]:
        return iter(self._tenants)

    def __repr__(self) -> str:
        ids = [t.tenant_id for t in self._tenants]
        return f"TenantRegistry(tenants={ids!r})"

    @classmethod
    def from_file(cls, path: Path) -> TenantRegistry:
        """Load a multi-tenant cell configuration JSON file (list of tenant dicts or ``{"tenants": [...]}``)."""
        try:
            raw_text = path.read_text(encoding="utf-8")
        except OSError:
            raise SettingsError("PBX_TENANTS_FILE", "PBX_TENANTS_FILE cannot be read") from None
        try:
            parsed = json.loads(raw_text)
        except ValueError:
            raise SettingsError("PBX_TENANTS_FILE", "PBX_TENANTS_FILE must contain valid JSON") from None

        entries = parsed.get("tenants") if isinstance(parsed, dict) else parsed
        if not isinstance(entries, list) or not entries:
            raise SettingsError("PBX_TENANTS_FILE", "PBX_TENANTS_FILE must contain a non-empty list of tenants")

        configs = [_tenant_from_dict(entry, index) for index, entry in enumerate(entries)]
        return cls(configs)

    @classmethod
    def from_single_env(cls, environ: Mapping[str, str]) -> TenantRegistry:
        """Build a one-tenant registry from single-company environment variables (dedicated / non_saas cell)."""
        events_key, reverse_key = _keys_from_env(environ)
        database = _required(environ, "PBX_DATABASE")
        if not DATABASE_NAME.fullmatch(database):
            msg = "PBX_DATABASE must be a database name: a letter, then lowercase letters, digits or underscore"
            raise SettingsError("PBX_DATABASE", msg)

        public_host = _required(environ, "PBX_PUBLIC_HOST").lower()
        if not PUBLIC_HOST.fullmatch(public_host):
            msg = "PBX_PUBLIC_HOST must be a bare hostname: no scheme, port or path"
            raise SettingsError("PBX_PUBLIC_HOST", msg)

        domain = (environ.get("PBX_DOMAIN", "").strip() or public_host).lower()
        if not PUBLIC_HOST.fullmatch(domain):
            msg = "PBX_DOMAIN must be a bare hostname: no scheme, port or path"
            raise SettingsError("PBX_DOMAIN", msg)

        tenant_id = (environ.get("PBX_TENANT_ID", "").strip() or database).lower()
        if not TENANT_ID.fullmatch(tenant_id):
            msg = "PBX_TENANT_ID must start with a lowercase letter and use lowercase letters, digits, underscore or hyphen"
            raise SettingsError("PBX_TENANT_ID", msg)

        odoo_events_url = validate_http_url(environ.get("PBX_ODOO_EVENTS_URL", ""), "PBX_ODOO_EVENTS_URL")
        public_ws_url = validate_websocket_url(
            environ.get("PBX_PUBLIC_WS_URL", "").strip() or f"wss://{public_host}/ws",
            "PBX_PUBLIC_WS_URL",
        )
        sip_host = _optional_host(environ, "PBX_SIP_HOST") or public_host
        sip_port = _integer(environ, "PBX_SIP_PORT", DEFAULT_SIP_PORT, 1, 65535)
        static_address = _optional_host(environ, "PBX_STATIC_ADDRESS")
        max_concurrent = _integer(
            environ,
            "PBX_MAX_CONCURRENT_CALLS",
            _integer(environ, "PBX_OUTBOUND_MAX_CALLS", DEFAULT_MAX_CONCURRENT_CALLS, 1, 10000),
            1,
            10000,
        )
        max_rate = _integer(
            environ,
            "PBX_MAX_OUTBOUND_PER_MINUTE",
            _integer(environ, "PBX_OUTBOUND_MAX_CALLS_PER_MINUTE", DEFAULT_MAX_OUTBOUND_PER_MINUTE, 1, 10000),
            1,
            10000,
        )
        max_rec_bytes = _integer(environ, "PBX_MAX_RECORDING_BYTES", DEFAULT_MAX_RECORDING_BYTES, 0, 1 << 50)
        international = parse_boolean(environ, "PBX_INTERNATIONAL_CALLS", default=False)
        recording_storage = _recording_storage_from_env(environ)

        return cls(
            [
                TenantConfig(
                    tenant_id=tenant_id,
                    domain=domain,
                    database=database,
                    public_host=public_host,
                    public_ws_url=public_ws_url,
                    odoo_events_url=odoo_events_url,
                    events_key=events_key,
                    reverse_key=reverse_key,
                    sip_host=sip_host,
                    sip_port=sip_port,
                    static_address=static_address,
                    max_concurrent_calls=max_concurrent,
                    max_outbound_per_minute=max_rate,
                    max_recording_bytes=max_rec_bytes,
                    international_calls=international,
                    recording_storage=recording_storage,
                )
            ]
        )

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> TenantRegistry:
        """Load either ``PBX_TENANTS_FILE`` (multi-tenant cell) or single-company env vars (single-tenant cell)."""
        tenants_file = environ.get("PBX_TENANTS_FILE", "").strip()
        single_vars = [
            name
            for name in (
                "PBX_DATABASE",
                "PBX_KEYS_FILE",
                "PBX_EVENTS_KEY",
                "PBX_REVERSE_KEY",
                *_ALL_RECORDING_S3_VARS,
            )
            if environ.get(name, "").strip()
        ]
        if tenants_file:
            if single_vars:
                msg = f"PBX_TENANTS_FILE cannot be combined with {single_vars[0]}"
                raise SettingsError("PBX_TENANTS_FILE", msg)
            path = Path(tenants_file)
            if not path.is_absolute():
                raise SettingsError("PBX_TENANTS_FILE", "PBX_TENANTS_FILE must be an absolute path")
            return cls.from_file(path)
        return cls.from_single_env(environ)


def _tenant_from_dict(entry: Any, index: int) -> TenantConfig:
    if not isinstance(entry, dict):
        raise SettingsError("PBX_TENANTS_FILE", f"tenant entry {index} must be a JSON object")
    prefix = f"PBX_TENANTS_FILE[{index}]"

    database = _dict_str(entry, "database", prefix)
    if not DATABASE_NAME.fullmatch(database):
        raise SettingsError(f"{prefix}.database", f"{prefix}.database must be a valid database name")

    public_host = _dict_str(entry, "public_host", prefix).lower()
    if not PUBLIC_HOST.fullmatch(public_host):
        raise SettingsError(f"{prefix}.public_host", f"{prefix}.public_host must be a bare hostname")

    raw_domain = entry.get("domain")
    domain = (raw_domain.strip() if isinstance(raw_domain, str) and raw_domain.strip() else public_host).lower()
    if not PUBLIC_HOST.fullmatch(domain):
        raise SettingsError(f"{prefix}.domain", f"{prefix}.domain must be a bare hostname")

    raw_tid = entry.get("tenant_id")
    tenant_id = (raw_tid.strip() if isinstance(raw_tid, str) and raw_tid.strip() else database).lower()
    if not TENANT_ID.fullmatch(tenant_id):
        raise SettingsError(f"{prefix}.tenant_id", f"{prefix}.tenant_id has an invalid format")

    odoo_events_url = validate_http_url(_dict_str(entry, "odoo_events_url", prefix), f"{prefix}.odoo_events_url")
    raw_ws = entry.get("public_ws_url")
    ws_text = raw_ws.strip() if isinstance(raw_ws, str) and raw_ws.strip() else f"wss://{public_host}/ws"
    public_ws_url = validate_websocket_url(ws_text, f"{prefix}.public_ws_url")

    events_key, reverse_key = _keys_from_dict(entry, prefix)

    raw_sip_host = entry.get("sip_host")
    sip_host = (raw_sip_host.strip() if isinstance(raw_sip_host, str) and raw_sip_host.strip() else public_host).lower()
    if not PUBLIC_HOST.fullmatch(sip_host):
        raise SettingsError(f"{prefix}.sip_host", f"{prefix}.sip_host must be a bare host or IPv4 address")

    sip_port = _dict_int(entry, "sip_port", DEFAULT_SIP_PORT, 1, 65535, prefix)
    raw_static = entry.get("static_address")
    static_address: str | None = None
    if raw_static is not None and raw_static != "":
        if not isinstance(raw_static, str) or not PUBLIC_HOST.fullmatch(raw_static.strip().lower()):
            raise SettingsError(f"{prefix}.static_address", f"{prefix}.static_address must be a bare host or IPv4 address")
        static_address = raw_static.strip().lower()

    max_concurrent = _dict_int(entry, "max_concurrent_calls", DEFAULT_MAX_CONCURRENT_CALLS, 1, 10000, prefix)
    max_rate = _dict_int(entry, "max_outbound_per_minute", DEFAULT_MAX_OUTBOUND_PER_MINUTE, 1, 10000, prefix)
    max_rec_bytes = _dict_int(entry, "max_recording_bytes", DEFAULT_MAX_RECORDING_BYTES, 0, 1 << 50, prefix)
    raw_intl = entry.get("international_calls", False)
    if not isinstance(raw_intl, bool):
        raise SettingsError(f"{prefix}.international_calls", f"{prefix}.international_calls must be a boolean")
    recording_storage = _recording_storage_from_dict(entry.get("recording_storage"), prefix)

    return TenantConfig(
        tenant_id=tenant_id,
        domain=domain,
        database=database,
        public_host=public_host,
        public_ws_url=public_ws_url,
        odoo_events_url=odoo_events_url,
        events_key=events_key,
        reverse_key=reverse_key,
        sip_host=sip_host,
        sip_port=sip_port,
        static_address=static_address,
        max_concurrent_calls=max_concurrent,
        max_outbound_per_minute=max_rate,
        max_recording_bytes=max_rec_bytes,
        international_calls=raw_intl,
        recording_storage=recording_storage,
    )


def _recording_storage_from_dict(raw: Any, prefix: str) -> RecordingBucketConfig | None:
    if raw is None:
        return None
    base = f"{prefix}.recording_storage"
    if not isinstance(raw, dict):
        raise SettingsError(base, f"{base} must be a JSON object")
    endpoint = validate_s3_endpoint(_dict_str(raw, "endpoint", base), f"{base}.endpoint")
    region = validate_s3_region(_dict_str(raw, "region", base), f"{base}.region")
    bucket = validate_s3_bucket(_dict_str(raw, "bucket", base), f"{base}.bucket")
    raw_access = raw.get("access_key")
    if not isinstance(raw_access, str):
        raise SettingsError(f"{base}.access_key", f"{base}.access_key is required")
    access_key = validate_s3_credential(raw_access, f"{base}.access_key")
    raw_secret = raw.get("secret_key")
    if not isinstance(raw_secret, str):
        raise SettingsError(f"{base}.secret_key", f"{base}.secret_key is required")
    secret_key = validate_s3_credential(raw_secret, f"{base}.secret_key")
    raw_prefix = raw.get("prefix")
    if raw_prefix is None:
        storage_prefix = DEFAULT_RECORDING_S3_PREFIX
    elif not isinstance(raw_prefix, str):
        raise SettingsError(f"{base}.prefix", f"{base}.prefix must be a string")
    else:
        storage_prefix = validate_s3_prefix(raw_prefix, f"{base}.prefix")
    return RecordingBucketConfig(
        endpoint=endpoint,
        region=region,
        bucket=bucket,
        access_key=access_key,
        secret_key=secret_key,
        prefix=storage_prefix,
    )


def _recording_storage_from_env(environ: Mapping[str, str]) -> RecordingBucketConfig | None:
    any_set = [name for name in _ALL_RECORDING_S3_VARS if environ.get(name, "").strip()]
    if not any_set:
        return None
    present = [name for name in _REQUIRED_RECORDING_S3_VARS if environ.get(name, "").strip()]
    if len(present) < len(_REQUIRED_RECORDING_S3_VARS):
        missing = next(name for name in _REQUIRED_RECORDING_S3_VARS if name not in present)
        raise SettingsError(missing, f"{missing} is required when recording object storage is configured")
    raw_prefix = environ.get("PBX_RECORDING_S3_PREFIX", "")
    storage_prefix = raw_prefix.strip() if raw_prefix.strip() else DEFAULT_RECORDING_S3_PREFIX
    return RecordingBucketConfig(
        endpoint=environ["PBX_RECORDING_S3_ENDPOINT"],
        region=environ["PBX_RECORDING_S3_REGION"],
        bucket=environ["PBX_RECORDING_S3_BUCKET"],
        access_key=environ["PBX_RECORDING_S3_ACCESS_KEY"],
        secret_key=environ["PBX_RECORDING_S3_SECRET_KEY"],
        prefix=storage_prefix,
    )


def _dict_str(entry: dict[str, Any], field: str, prefix: str) -> str:
    value = entry.get(field)
    if not isinstance(value, str) or not value.strip():
        raise SettingsError(f"{prefix}.{field}", f"{prefix}.{field} is required")
    return value.strip()


def _dict_int(entry: dict[str, Any], field: str, default: int, low: int, high: int, prefix: str) -> int:
    value = entry.get(field)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise SettingsError(f"{prefix}.{field}", f"{prefix}.{field} must be an integer from {low} to {high}")
    return value


def _keys_from_dict(entry: dict[str, Any], prefix: str) -> tuple[bytes, bytes]:
    keys_file = entry.get("keys_file")
    has_direct = bool(entry.get("events_key") or entry.get("reverse_key"))
    if keys_file and has_direct:
        raise SettingsError(f"{prefix}.keys_file", f"{prefix}.keys_file cannot be combined with direct keys")
    if keys_file:
        if not isinstance(keys_file, str) or not Path(keys_file).is_absolute():
            raise SettingsError(f"{prefix}.keys_file", f"{prefix}.keys_file must be an absolute path")
        return keys_from_file(Path(keys_file), variable=f"{prefix}.keys_file")
    raw_events = entry.get("events_key")
    raw_reverse = entry.get("reverse_key")
    if not isinstance(raw_events, str) or not HEX_KEY.fullmatch(raw_events.strip()):
        raise SettingsError(f"{prefix}.events_key", f"{prefix}.events_key must be 64 hex characters")
    if not isinstance(raw_reverse, str) or not HEX_KEY.fullmatch(raw_reverse.strip()):
        raise SettingsError(f"{prefix}.reverse_key", f"{prefix}.reverse_key must be 64 hex characters")
    return bytes.fromhex(raw_events.strip()), bytes.fromhex(raw_reverse.strip())


def _keys_from_env(environ: Mapping[str, str]) -> tuple[bytes, bytes]:
    keys_file = environ.get("PBX_KEYS_FILE", "").strip()
    direct = [name for name in ("PBX_EVENTS_KEY", "PBX_REVERSE_KEY") if environ.get(name, "").strip()]
    if keys_file and direct:
        msg = "PBX_KEYS_FILE cannot be combined with PBX_EVENTS_KEY or PBX_REVERSE_KEY"
        raise SettingsError("PBX_KEYS_FILE", msg)
    if keys_file:
        path = Path(keys_file)
        if not path.is_absolute():
            raise SettingsError("PBX_KEYS_FILE", "PBX_KEYS_FILE must be an absolute path")
        return keys_from_file(path, variable="PBX_KEYS_FILE")
    if len(direct) == 2:
        return _hex_key(environ, "PBX_EVENTS_KEY"), _hex_key(environ, "PBX_REVERSE_KEY")
    if direct:
        missing = "PBX_REVERSE_KEY" if direct[0] == "PBX_EVENTS_KEY" else "PBX_EVENTS_KEY"
        raise SettingsError(missing, f"{missing} is required when the other derived key is set")
    msg = "the two derived keys are required: PBX_EVENTS_KEY and PBX_REVERSE_KEY, or PBX_KEYS_FILE"
    raise SettingsError("PBX_KEYS_FILE", msg)


def keys_from_file(path: Path, *, variable: str = "PBX_KEYS_FILE") -> tuple[bytes, bytes]:
    """A two-line secret file: ``events=<64 hex>`` and ``reverse=<64 hex>``. On the cell host only these exist."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        raise SettingsError(variable, f"{variable} cannot be read") from None
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, separator, value = line.partition("=")
        name = name.strip()
        if not separator or name not in KEYS_FILE_NAMES:
            raise SettingsError(variable, f"{variable} lines must be events=<key> or reverse=<key>")
        values[name] = value.strip()
    missing = [name for name in KEYS_FILE_NAMES if name not in values]
    if missing:
        raise SettingsError(variable, f"{variable} is missing the " + " and ".join(missing) + " key")
    for name in KEYS_FILE_NAMES:
        if not HEX_KEY.fullmatch(values[name]):
            raise SettingsError(variable, f"{variable} {name} key must be 64 hex characters")
    return bytes.fromhex(values["events"]), bytes.fromhex(values["reverse"])


def validate_http_url(raw: str, name: str) -> str:
    value = raw.strip()
    if not value:
        raise SettingsError(name, f"{name} is required")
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


def validate_websocket_url(value: str, name: str) -> str:
    """The browser's WebSocket endpoint: ``ws`` or ``wss``, a host, and the ``/ws`` path the edge forwards."""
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


def _required(environ: Mapping[str, str], name: str) -> str:
    value = environ.get(name, "").strip()
    if not value:
        raise SettingsError(name, f"{name} is required")
    return value


def _hex_key(environ: Mapping[str, str], name: str) -> bytes:
    value = _required(environ, name)
    if not HEX_KEY.fullmatch(value):
        raise SettingsError(name, f"{name} must be 64 hex characters (the derived telephony key)")
    return bytes.fromhex(value)


def _optional_host(environ: Mapping[str, str], name: str) -> str | None:
    value = environ.get(name, "").strip().lower()
    if not value:
        return None
    if not PUBLIC_HOST.fullmatch(value):
        raise SettingsError(name, f"{name} must be a bare IPv4 address or hostname: no scheme, port or path")
    return value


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


def validate_s3_endpoint(raw: str, name: str) -> str:
    if not isinstance(raw, str):
        raise SettingsError(name, f"{name} is required")
    value = raw.strip()
    if not value:
        raise SettingsError(name, f"{name} is required")
    msg = f"{name} must be an http:// or https:// URL without credentials, query or fragment"
    if any(ch.isspace() for ch in value):
        raise SettingsError(name, msg)
    try:
        parts = urlsplit(value)
        _ = parts.port
    except ValueError:
        raise SettingsError(name, msg) from None
    if (
        parts.scheme not in ("http", "https")
        or not parts.netloc
        or not parts.hostname
        or parts.query
        or parts.fragment
        or parts.username is not None
        or parts.password is not None
        or "@" in parts.netloc
    ):
        raise SettingsError(name, msg)
    scheme = parts.scheme.lower()
    hostname = parts.hostname.lower()
    host_text = f"[{hostname}]" if ":" in hostname and not hostname.startswith("[") else hostname
    port = parts.port
    default_port = 443 if scheme == "https" else 80
    netloc = host_text if (port is None or port == default_port) else f"{host_text}:{port}"
    clean_path = parts.path.rstrip("/")
    return f"{scheme}://{netloc}{clean_path}"


def validate_s3_region(raw: str, name: str) -> str:
    if not isinstance(raw, str):
        raise SettingsError(name, f"{name} is required")
    value = raw.strip().lower()
    if not value or len(value) > 64 or not S3_REGION.fullmatch(value):
        raise SettingsError(name, f"{name} must contain only lowercase letters, digits and hyphens")
    return value


def validate_s3_bucket(raw: str, name: str) -> str:
    if not isinstance(raw, str):
        raise SettingsError(name, f"{name} is required")
    value = raw.strip().lower()
    if not value or ".." in value or not S3_BUCKET.fullmatch(value):
        raise SettingsError(name, f"{name} must be a valid 3-63 character S3 bucket name")
    return value


def validate_s3_credential(raw: str, name: str) -> str:
    if not isinstance(raw, str) or not raw or not raw.strip() or any(ch.isspace() for ch in raw):
        raise SettingsError(name, f"{name} must be a non-empty credential with no whitespace")
    return raw


def validate_s3_prefix(raw: str, name: str) -> str:
    if not isinstance(raw, str):
        raise SettingsError(name, f"{name} must be a string")
    value = raw.strip()
    if not value:
        return ""
    if value.startswith("/") or value.endswith("/"):
        raise SettingsError(name, f"{name} must not have a leading or trailing slash")
    for segment in value.split("/"):
        if not segment or segment in (".", "..") or not S3_PREFIX_SEGMENT.fullmatch(segment):
            raise SettingsError(name, f"{name} must be slash-separated safe segments without '..'")
    return value


def parse_boolean(environ: Mapping[str, str], name: str, *, default: bool) -> bool:
    raw = environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise SettingsError(name, f"{name} must be a boolean (true/false)")
