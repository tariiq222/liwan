from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from liwan_ai_service.contracts import AI_STATE_VERSION, MODEL_NAME
from liwan_ai_service.tenancy import tenancy_from_env
from liwan_ai_service.tenant_config import Keyring

PLATFORM_PROVIDER_FILE = "AI_PLATFORM_PROVIDER_FILE"


class SettingsError(ValueError):
    """A bad or missing variable; ``variable`` is the only part safe to report outside the logs."""

    def __init__(self, variable: str, message: str) -> None:
        super().__init__(message)
        self.variable = variable


def bootstrap_retention_days(environ: Mapping[str, str]) -> int:
    """``AI_RUN_RETENTION_DAYS``: the window a newly bootstrapped tenant starts with (its administrator may change it)."""
    raw = environ.get("AI_RUN_RETENTION_DAYS", "30")
    try:
        days = int(raw)
    except ValueError:
        days = 0
    if not 1 <= days <= 365:  # the bounds of ai_tenant_config.retention_days
        msg = "AI_RUN_RETENTION_DAYS must be an integer from 1 to 365"
        raise SettingsError("AI_RUN_RETENTION_DAYS", msg)
    return days


EMBEDDING_PROVIDERS = ("openai", "ollama")  # openai covers any OpenAI-compatible endpoint (AI_EMBEDDING_BASE_URL)
EMBEDDING_VARIABLES = ("AI_EMBEDDING_MODEL", "AI_EMBEDDING_BASE_URL", "AI_EMBEDDING_API_KEY")


@dataclass(frozen=True)
class EmbeddingSettings:
    """The operator's embedding endpoint for knowledge retrieval; without it the knowledge search is unavailable."""

    provider: str
    model: str
    base_url: str | None = None
    api_key: str | None = None

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> EmbeddingSettings | None:
        provider = environ.get("AI_EMBEDDING_PROVIDER", "").strip()
        if not provider:
            stray = next((name for name in EMBEDDING_VARIABLES if environ.get(name, "").strip()), None)
            if stray is not None:  # a half-written configuration must stop the boot, not silently disable the search
                msg = f"AI_EMBEDDING_PROVIDER is required when {stray} is set"
                raise SettingsError("AI_EMBEDDING_PROVIDER", msg)
            return None
        if provider not in EMBEDDING_PROVIDERS:
            msg = f"AI_EMBEDDING_PROVIDER must be one of {', '.join(EMBEDDING_PROVIDERS)}, got {provider!r}"
            raise SettingsError("AI_EMBEDDING_PROVIDER", msg)
        model = environ.get("AI_EMBEDDING_MODEL", "").strip()
        if not re.fullmatch(MODEL_NAME, model):
            raise SettingsError("AI_EMBEDDING_MODEL", "AI_EMBEDDING_MODEL is required: 1 to 128 characters without control characters")
        base_url = environ.get("AI_EMBEDDING_BASE_URL", "").strip() or None
        if base_url is not None and not base_url.startswith(("http://", "https://")):
            raise SettingsError("AI_EMBEDDING_BASE_URL", "AI_EMBEDDING_BASE_URL must be an http(s) URL")
        api_key = environ.get("AI_EMBEDDING_API_KEY") or None
        if provider == "openai" and not api_key:
            raise SettingsError("AI_EMBEDDING_API_KEY", "AI_EMBEDDING_API_KEY is required for provider openai")
        return cls(provider=provider, model=model, base_url=base_url, api_key=api_key)


@dataclass(frozen=True)
class SentrySettings:
    """The operator's optional error-reporting endpoint (self-hosted Sentry); without a DSN nothing is imported or sent."""

    dsn: str
    environment: str | None = None

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> SentrySettings | None:
        dsn = environ.get("AI_SENTRY_DSN", "").strip()
        environment = environ.get("AI_SENTRY_ENVIRONMENT", "").strip() or None
        if not dsn:
            if environment is not None:  # a half-written configuration must stop the boot, like the embedding variables
                raise SettingsError("AI_SENTRY_DSN", "AI_SENTRY_DSN is required when AI_SENTRY_ENVIRONMENT is set")
            return None
        if not dsn.startswith(("http://", "https://")):
            raise SettingsError("AI_SENTRY_DSN", "AI_SENTRY_DSN must be an http(s) DSN")
        return cls(dsn=dsn, environment=environment)


MIN_SERVICE_TOKEN_LENGTH = 24
GENERATION_ID = re.compile(r"^[a-z][a-z0-9_-]{0,62}$")


def _dev_insecure(environ: Mapping[str, str]) -> bool:
    """``AI_DEV_INSECURE=true`` is the only way to run without a token, and it never touches real state."""
    if environ.get("AI_DEV_INSECURE", "") != "true":
        return False
    if environ.get("AI_ALLOW_MEMORY_STATE") != "true" or environ.get("AI_DATABASE_URL", "").strip():
        msg = "AI_DEV_INSECURE=true requires AI_ALLOW_MEMORY_STATE=true and no AI_DATABASE_URL"
        raise SettingsError("AI_DEV_INSECURE", msg)
    return True


def _service_token(environ: Mapping[str, str], *, dev_insecure: bool) -> str | None:
    token = environ.get("AI_SERVICE_TOKEN") or None
    if token is None:
        if not dev_insecure:
            msg = (
                "AI_SERVICE_TOKEN is required "
                f"(at least {MIN_SERVICE_TOKEN_LENGTH} characters; set AI_DEV_INSECURE=true only for local development)"
            )
            raise SettingsError("AI_SERVICE_TOKEN", msg)
        return None
    if len(token) < MIN_SERVICE_TOKEN_LENGTH:
        msg = f"AI_SERVICE_TOKEN must be at least {MIN_SERVICE_TOKEN_LENGTH} characters"
        raise SettingsError("AI_SERVICE_TOKEN", msg)
    return token


@dataclass(frozen=True)
class CleanupSettings:
    """What the retention job needs: the database only; each tenant's window is in its own ``ai_tenant_config``."""

    database_url: str

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> CleanupSettings:
        database_url = environ.get("AI_DATABASE_URL", "").strip()
        if not database_url:
            msg = "AI_DATABASE_URL is required"
            raise SettingsError("AI_DATABASE_URL", msg)
        return cls(database_url=database_url)


@dataclass(frozen=True)
class Settings:
    platform_provider_file: str  # where the platform provider is read from (platform_provider.py); never an environment variable
    database_url: str | None
    default_timeout_seconds: int
    service_token: str | None = None
    openrouter_referer: str | None = None
    openrouter_title: str | None = None
    state_version: str = AI_STATE_VERSION
    generation_id: str | None = None
    keyring: Keyring | None = None  # encrypts tenant provider keys; None leaves the tenant-key mode unavailable
    tenancy_mode: str = "dedicated"
    tenant_database: str | None = None
    tenant_registry_path: str | None = None
    demo_registry_path: str | None = None  # shared mode, optional: where demo workspaces are published (tenancy.py); None: no demo is served
    embedding: EmbeddingSettings | None = None  # knowledge retrieval (spec 2026-11-04 §6.3); None leaves it unavailable
    sentry: SentrySettings | None = None  # error reporting (error_reporting.py); None: the SDK is never imported
    tenant_egress_dir: str | None = None  # where each tenant key's host is published for ai-egress (tenant_egress.py); None: no proxy

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> Settings:
        state_version = environ.get("AI_STATE_VERSION", AI_STATE_VERSION)
        if state_version != AI_STATE_VERSION:
            raise SettingsError("AI_STATE_VERSION", "AI_STATE_VERSION is incompatible with this runtime")
        generation_id = environ.get("AI_GENERATION_ID")
        if generation_id is not None and not GENERATION_ID.fullmatch(generation_id):
            raise SettingsError("AI_GENERATION_ID", "AI_GENERATION_ID must be a stable generation identifier")
        platform_provider_file = environ.get(PLATFORM_PROVIDER_FILE, "").strip()
        if not platform_provider_file:
            msg = f"{PLATFORM_PROVIDER_FILE} is required: the JSON file that names the platform provider"
            raise SettingsError(PLATFORM_PROVIDER_FILE, msg)
        dev_insecure = _dev_insecure(environ)
        database_url = environ.get("AI_DATABASE_URL", "").strip() or None
        if database_url is None and environ.get("AI_ALLOW_MEMORY_STATE") != "true":
            msg = "AI_DATABASE_URL is required (set AI_ALLOW_MEMORY_STATE=true only for local development)"
            raise SettingsError("AI_DATABASE_URL", msg)
        tenancy_mode, tenant_database, tenant_registry_path, demo_registry_path = tenancy_from_env(environ)
        return cls(
            platform_provider_file=platform_provider_file,
            database_url=database_url,
            default_timeout_seconds=int(environ.get("AI_DEFAULT_TIMEOUT_SECONDS", "120")),
            service_token=_service_token(environ, dev_insecure=dev_insecure),
            openrouter_referer=environ.get("AI_OPENROUTER_REFERER") or None,
            openrouter_title=environ.get("AI_OPENROUTER_TITLE") or None,
            state_version=state_version,
            tenancy_mode=tenancy_mode,
            tenant_database=tenant_database,
            tenant_registry_path=tenant_registry_path,
            demo_registry_path=demo_registry_path,
            generation_id=generation_id,
            keyring=Keyring.from_env(environ),
            embedding=EmbeddingSettings.from_env(environ),
            sentry=SentrySettings.from_env(environ),
            tenant_egress_dir=environ.get("AI_TENANT_EGRESS_DIR", "").strip() or None,
        )
