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
from dataclasses import dataclass, field, fields, replace
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import ValidationError

from pbx_agent.hours import BusinessHoursRow
from pbx_agent.ivr import IvrPromptRef, IvrRevisionConflict, IvrRow
from pbx_agent.routing import ExtensionRoutingRequest, ExtensionRoutingRow, RoutingRevisionConflict, validate_routing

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
    "INSERT INTO fs_extensions (tenant_id, extension, active, company_id) VALUES (%s, %s, %s, %s) "
    "ON CONFLICT (tenant_id, extension) DO UPDATE SET active = EXCLUDED.active, "
    "company_id = COALESCE(EXCLUDED.company_id, fs_extensions.company_id)"
)
UPSERT_SESSION_EXTENSION_SQL = (
    "INSERT INTO fs_extensions (tenant_id, extension, active, company_id) VALUES (%s, %s, TRUE, %s) "
    "ON CONFLICT (tenant_id, extension) DO UPDATE SET active=TRUE, company_id=EXCLUDED.company_id "
    "WHERE fs_extensions.company_id IS NULL OR fs_extensions.company_id=EXCLUDED.company_id"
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
    "auth_username, auth_password, outbound_format, caller_id, max_concurrent, active, is_default_outbound, company_id, "
    "gateway_reload_pending, gateway_token"
    ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, gen_random_uuid()) "
    "ON CONFLICT (tenant_id, line_id) DO UPDATE SET "
    "kind = EXCLUDED.kind, mode = EXCLUDED.mode, auth_method = EXCLUDED.auth_method, "
    "provider_host = EXCLUDED.provider_host, provider_port = EXCLUDED.provider_port, "
    "auth_username = EXCLUDED.auth_username, "
    "auth_password = COALESCE(EXCLUDED.auth_password, fs_lines.auth_password), "
    "outbound_format = EXCLUDED.outbound_format, caller_id = EXCLUDED.caller_id, "
    "max_concurrent = EXCLUDED.max_concurrent, active = EXCLUDED.active, "
    "is_default_outbound = EXCLUDED.is_default_outbound, company_id = EXCLUDED.company_id, "
    "gateway_reload_pending = EXCLUDED.gateway_reload_pending, gateway_token = EXCLUDED.gateway_token "
    "RETURNING gateway_token"
)
# Clears only the write whose token the caller holds: a later write of the line has replaced the token and owns the flag.
CLEAR_GATEWAY_RELOAD_PENDING_SQL = (
    "UPDATE fs_lines SET gateway_reload_pending = FALSE "
    "WHERE tenant_id = %s AND line_id = %s AND gateway_token = %s::uuid"
)
CLEAR_OTHER_DEFAULT_OUTBOUND_SQL = (
    "UPDATE fs_lines SET is_default_outbound = FALSE WHERE tenant_id = %s AND line_id <> %s "
    "AND company_id IS NOT DISTINCT FROM %s AND is_default_outbound = TRUE"
)
DELETE_LINE_SQL = "DELETE FROM fs_lines WHERE tenant_id = %s AND line_id = %s"
DELETE_LINE_ROUTES_SQL = "DELETE FROM fs_inbound_routes WHERE tenant_id = %s AND line_id = %s"
UPSERT_INBOUND_ROUTE_SQL = (
    "INSERT INTO fs_inbound_routes (tenant_id, did, line_id, target_type, target_ref, follow_business_hours) "
    "VALUES (%s, %s, %s, %s, %s, %s) "
    "ON CONFLICT (tenant_id, did) DO UPDATE SET "
    "line_id = EXCLUDED.line_id, target_type = EXCLUDED.target_type, target_ref = EXCLUDED.target_ref, "
    "follow_business_hours = EXCLUDED.follow_business_hours"
)

SELECT_LINE_SQL = (
    "SELECT tenant_id, line_id, kind, mode, auth_method, provider_host, provider_port, "
    "auth_username, auth_password, outbound_format, caller_id, max_concurrent, active, is_default_outbound, company_id "
    "FROM fs_lines WHERE tenant_id = %s AND line_id = %s"
)
# The extra last column is the durable "FreeSWITCH still has to reload this gateway" flag; ``_line_from_row`` ignores it.
SELECT_LINE_FOR_UPDATE_SQL = SELECT_LINE_SQL.replace(" FROM fs_lines", ", gateway_reload_pending FROM fs_lines") + " FOR UPDATE"
SELECT_LINE_ROUTES_SQL = (
    "SELECT did, target_type, target_ref, follow_business_hours FROM fs_inbound_routes WHERE tenant_id = %s AND line_id = %s ORDER BY did"
)
SELECT_ACTIVE_GATEWAYS_SQL = (
    "SELECT tenant_id, line_id, kind, mode, auth_method, provider_host, provider_port, "
    "auth_username, auth_password, outbound_format, caller_id, max_concurrent, active, is_default_outbound, company_id "
    "FROM fs_lines WHERE mode = 'a' AND active = TRUE ORDER BY tenant_id, line_id"
)
SELECT_DEFAULT_OUTBOUND_SQL = (
    "SELECT tenant_id, line_id, kind, mode, auth_method, provider_host, provider_port, "
    "auth_username, auth_password, outbound_format, caller_id, max_concurrent, active, is_default_outbound, company_id "
    "FROM fs_lines WHERE tenant_id = %s AND company_id IS NOT DISTINCT FROM %s "
    "AND active = TRUE AND is_default_outbound = TRUE "
    "ORDER BY line_id LIMIT 1"
)
SELECT_MODE_B_BY_USERNAME_SQL = (
    "SELECT tenant_id, line_id, kind, mode, auth_method, provider_host, provider_port, "
    "auth_username, auth_password, outbound_format, caller_id, max_concurrent, active, is_default_outbound, company_id "
    "FROM fs_lines WHERE tenant_id = %s AND mode = 'b' AND active = TRUE AND auth_username = %s "
    "ORDER BY line_id LIMIT 1"
)
SELECT_INBOUND_ROUTE_SQL = (
    "SELECT line_id, target_type, target_ref FROM fs_inbound_routes WHERE tenant_id = %s AND did = %s"
)
SELECT_INBOUND_BY_IP_DID_SQL = (
    "SELECT r.tenant_id, r.line_id, r.target_type, r.target_ref, t.static_ip "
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

UPSERT_QUEUE_SQL = (
    "INSERT INTO fs_queues ("
    "tenant_id, queue_id, name, number, strategy, max_wait_seconds, no_answer_retries, max_waiting_callers, "
    "hold_music, position_announcement, position_announcement_seconds, recording, no_answer_type, no_answer_target, active, company_id, "
    "callback_enabled, callback_delay_seconds, callback_prompt, callback_revision, callback_expires_at, wait_time_announcement"
    ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s) "
    "ON CONFLICT (tenant_id, queue_id) DO UPDATE SET "
    "name = EXCLUDED.name, number = EXCLUDED.number, strategy = EXCLUDED.strategy, "
    "max_wait_seconds = EXCLUDED.max_wait_seconds, no_answer_retries = EXCLUDED.no_answer_retries, "
    "max_waiting_callers = EXCLUDED.max_waiting_callers, hold_music = EXCLUDED.hold_music, "
    "position_announcement = EXCLUDED.position_announcement, "
    "position_announcement_seconds = EXCLUDED.position_announcement_seconds, recording = EXCLUDED.recording, "
    "no_answer_type = EXCLUDED.no_answer_type, no_answer_target = EXCLUDED.no_answer_target, active = EXCLUDED.active, "
    "company_id = EXCLUDED.company_id, callback_enabled = EXCLUDED.callback_enabled, "
    "callback_delay_seconds = EXCLUDED.callback_delay_seconds, callback_prompt = EXCLUDED.callback_prompt, "
    "callback_revision = EXCLUDED.callback_revision, callback_expires_at = EXCLUDED.callback_expires_at, "
    "wait_time_announcement = EXCLUDED.wait_time_announcement"
)
SELECT_QUEUES_SQL = (
    "SELECT tenant_id, queue_id, name, number, strategy, max_wait_seconds, no_answer_retries, max_waiting_callers, "
    "hold_music, position_announcement, position_announcement_seconds, recording, no_answer_type, no_answer_target, active, company_id, "
    "callback_enabled, callback_delay_seconds, callback_prompt, callback_revision, callback_expires_at, wait_time_announcement "
    "FROM fs_queues WHERE tenant_id = %s ORDER BY queue_id"
)
DELETE_QUEUE_SQL = "DELETE FROM fs_queues WHERE tenant_id = %s AND queue_id = %s"
INSERT_QUEUE_MEMBER_SQL = "INSERT INTO fs_queue_members (tenant_id, queue_id, extension, position) VALUES (%s, %s, %s, %s)"
SELECT_QUEUE_MEMBERS_SQL = (
    "SELECT queue_id, extension, position FROM fs_queue_members WHERE tenant_id = %s ORDER BY queue_id, position, extension"
)
DELETE_QUEUE_MEMBERS_SQL = "DELETE FROM fs_queue_members WHERE tenant_id = %s AND queue_id = %s"

UPSERT_QUEUE_CONFIG_SQL = (
    "INSERT INTO fs_queue_config (tenant_id, ring_seconds, wrap_up_seconds, auto_unavailable_missed_calls) "
    "VALUES (%s, %s, %s, %s) "
    "ON CONFLICT (tenant_id) DO UPDATE SET ring_seconds = EXCLUDED.ring_seconds, "
    "wrap_up_seconds = EXCLUDED.wrap_up_seconds, "
    "auto_unavailable_missed_calls = EXCLUDED.auto_unavailable_missed_calls"
)
SELECT_QUEUE_CONFIG_SQL = (
    "SELECT tenant_id, ring_seconds, wrap_up_seconds, auto_unavailable_missed_calls "
    "FROM fs_queue_config WHERE tenant_id = %s"
)

UPSERT_AGENT_STATUS_SQL = (
    "INSERT INTO fs_agent_status (tenant_id, extension, status) VALUES (%s, %s, %s) "
    "ON CONFLICT (tenant_id, extension) DO UPDATE SET status = EXCLUDED.status"
)
SELECT_AGENT_STATUSES_SQL = "SELECT extension, status FROM fs_agent_status WHERE tenant_id = %s"
SELECT_AGENT_EXTENSIONS_SQL = (
    "SELECT extension FROM fs_extensions WHERE tenant_id = %s AND active = TRUE "
    "UNION SELECT extension FROM fs_queue_members WHERE tenant_id = %s "
    "UNION SELECT extension FROM fs_agent_status WHERE tenant_id = %s "
    "ORDER BY extension"
)

SELECT_TENANT_DATABASE_SQL = "SELECT database FROM cell_tenants WHERE tenant_id = %s"
SELECT_TENANT_ID_BY_DATABASE_SQL = "SELECT tenant_id FROM cell_tenants WHERE database = %s"
SELECT_TENANT_LINE_IDS_SQL = "SELECT line_id FROM fs_lines WHERE tenant_id = %s AND mode = 'a' ORDER BY line_id"
DELETE_TENANT_INBOUND_ROUTES_SQL = "DELETE FROM fs_inbound_routes WHERE tenant_id = %s"
DELETE_TENANT_LINES_SQL = "DELETE FROM fs_lines WHERE tenant_id = %s"
DELETE_TENANT_SESSIONS_SQL = "DELETE FROM fs_extension_sessions WHERE tenant_id = %s"
DELETE_TENANT_EXTENSIONS_SQL = "DELETE FROM fs_extensions WHERE tenant_id = %s"
DELETE_TENANT_RECORDING_CONFIG_SQL = "DELETE FROM fs_recording_config WHERE tenant_id = %s"
DELETE_TENANT_QUEUE_MEMBERS_SQL = "DELETE FROM fs_queue_members WHERE tenant_id = %s"
DELETE_TENANT_QUEUES_SQL = "DELETE FROM fs_queues WHERE tenant_id = %s"
DELETE_TENANT_QUEUE_CONFIG_SQL = "DELETE FROM fs_queue_config WHERE tenant_id = %s"
DELETE_TENANT_AGENT_STATUS_SQL = "DELETE FROM fs_agent_status WHERE tenant_id = %s"
DELETE_TENANT_SQL = "DELETE FROM cell_tenants WHERE tenant_id = %s"

UPSERT_BUSINESS_HOURS_SQL = (
    "INSERT INTO fs_business_hours (tenant_id, company_id, revision, policy) VALUES (%s, %s, %s, %s::jsonb) "
    "ON CONFLICT (tenant_id, company_id) DO UPDATE SET revision = EXCLUDED.revision, policy = EXCLUDED.policy "
    "WHERE fs_business_hours.revision < EXCLUDED.revision RETURNING tenant_id, company_id, revision, policy"
)
SELECT_BUSINESS_HOURS_SQL = "SELECT tenant_id, company_id, revision, policy FROM fs_business_hours WHERE tenant_id = %s AND company_id = %s"
SELECT_BUSINESS_HOURS_REVISION_SQL = "SELECT revision FROM fs_business_hours WHERE tenant_id = %s AND company_id = %s"
SELECT_EXTENSION_COMPANY_SQL = "SELECT active, company_id FROM fs_extensions WHERE tenant_id = %s AND extension = %s"
SELECT_HOURS_SCHEMA_COLUMNS_SQL = (
    "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = current_schema() "
    "AND table_name IN ('fs_lines', 'fs_extensions', 'fs_queues', 'fs_queue_tombstones', 'fs_inbound_routes', "
    "'fs_business_hours', 'fs_ivr', 'fs_extension_routing')"
)
HOURS_SCHEMA_UPGRADE = (
    ("fs_lines", "company_id", "ALTER TABLE fs_lines ADD COLUMN IF NOT EXISTS company_id INTEGER CHECK (company_id > 0)"),
    ("fs_lines", "gateway_reload_pending", "ALTER TABLE fs_lines ADD COLUMN IF NOT EXISTS gateway_reload_pending BOOLEAN NOT NULL DEFAULT FALSE"),
    ("fs_lines", "gateway_token", "ALTER TABLE fs_lines ADD COLUMN IF NOT EXISTS gateway_token UUID NOT NULL DEFAULT gen_random_uuid()"),
    ("fs_extensions", "company_id", "ALTER TABLE fs_extensions ADD COLUMN IF NOT EXISTS company_id INTEGER CHECK (company_id > 0)"),
    ("fs_queues", "company_id", "ALTER TABLE fs_queues ADD COLUMN IF NOT EXISTS company_id INTEGER CHECK (company_id > 0)"),
    ("fs_queues", "callback_enabled", "ALTER TABLE fs_queues ADD COLUMN IF NOT EXISTS callback_enabled BOOLEAN NOT NULL DEFAULT FALSE"),
    ("fs_queues", "callback_delay_seconds", "ALTER TABLE fs_queues ADD COLUMN IF NOT EXISTS callback_delay_seconds INTEGER NOT NULL DEFAULT 30 "
     "CHECK (callback_delay_seconds BETWEEN 15 AND 300)"),
    ("fs_queues", "callback_prompt", "ALTER TABLE fs_queues ADD COLUMN IF NOT EXISTS callback_prompt JSONB"),
    ("fs_queues", "callback_revision", "ALTER TABLE fs_queues ADD COLUMN IF NOT EXISTS callback_revision BIGINT NOT NULL DEFAULT 0 "
     "CHECK (callback_revision >= 0)"),
    ("fs_queues", "callback_expires_at", "ALTER TABLE fs_queues ADD COLUMN IF NOT EXISTS callback_expires_at BIGINT NOT NULL DEFAULT 0 "
     "CHECK (callback_expires_at >= 0)"),
    ("fs_queues", "wait_time_announcement", "ALTER TABLE fs_queues ADD COLUMN IF NOT EXISTS wait_time_announcement BOOLEAN NOT NULL DEFAULT FALSE"),
    ("fs_queue_tombstones", "tenant_id", "CREATE TABLE IF NOT EXISTS fs_queue_tombstones ("
     "tenant_id VARCHAR(64) NOT NULL REFERENCES cell_tenants(tenant_id) ON DELETE CASCADE, "
     "queue_id INTEGER NOT NULL, PRIMARY KEY (tenant_id, queue_id))"),
    ("fs_inbound_routes", "follow_business_hours", "ALTER TABLE fs_inbound_routes ADD COLUMN IF NOT EXISTS follow_business_hours BOOLEAN NOT NULL DEFAULT FALSE"),
    ("fs_business_hours", "tenant_id", "CREATE TABLE IF NOT EXISTS fs_business_hours ("
     "tenant_id VARCHAR(64) NOT NULL REFERENCES cell_tenants(tenant_id) ON DELETE CASCADE, "
     "company_id INTEGER NOT NULL CHECK (company_id > 0), revision BIGINT NOT NULL CHECK (revision > 0), "
     "policy JSONB NOT NULL, PRIMARY KEY (tenant_id, company_id))"),
    ("fs_ivr", "tenant_id", "CREATE TABLE IF NOT EXISTS fs_ivr ("
     "tenant_id VARCHAR(64) NOT NULL REFERENCES cell_tenants(tenant_id) ON DELETE CASCADE, "
     "company_id INTEGER NOT NULL CHECK (company_id > 0), revision BIGINT NOT NULL CHECK (revision > 0), "
     "policy JSONB NOT NULL, PRIMARY KEY (tenant_id, company_id))"),
    ("fs_extension_routing", "tenant_id", "CREATE TABLE IF NOT EXISTS fs_extension_routing ("
     "tenant_id VARCHAR(64) NOT NULL REFERENCES cell_tenants(tenant_id) ON DELETE CASCADE, "
     "extension VARCHAR(16) NOT NULL, company_id INTEGER NOT NULL CHECK (company_id > 0), "
     "revision BIGINT NOT NULL CHECK (revision > 0), policy JSONB NOT NULL, "
     "cleared BOOLEAN NOT NULL DEFAULT FALSE, PRIMARY KEY (tenant_id, extension))"),
)
# Indexes need their own probe: an index name present in ``pg_indexes`` means its statements already ran. The unique
# default-outbound index first removes duplicate defaults under a lock that only an upgrading agent ever takes.
SELECT_HOURS_SCHEMA_INDEXES_SQL = (
    "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() "
    "AND indexname IN ('idx_fs_lines_company_default', 'idx_fs_lines_caller_id', 'idx_fs_routes_did')"
)
HOURS_INDEX_UPGRADE = (
    ("idx_fs_lines_company_default", (
        "LOCK TABLE fs_lines IN SHARE ROW EXCLUSIVE MODE",
        "UPDATE fs_lines l SET is_default_outbound=FALSE WHERE l.active AND l.is_default_outbound AND EXISTS ("
        "SELECT 1 FROM fs_lines other WHERE other.tenant_id=l.tenant_id AND other.company_id IS NOT DISTINCT FROM l.company_id "
        "AND other.active AND other.is_default_outbound AND other.line_id<l.line_id)",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_fs_lines_company_default ON fs_lines (tenant_id, COALESCE(company_id,0)) "
        "WHERE active AND is_default_outbound",
    )),
    ("idx_fs_lines_caller_id", ("CREATE INDEX IF NOT EXISTS idx_fs_lines_caller_id ON fs_lines (caller_id)",)),
    ("idx_fs_routes_did", ("CREATE INDEX IF NOT EXISTS idx_fs_routes_did ON fs_inbound_routes (did)",)),
)

UPSERT_IVR_SQL = (
    "INSERT INTO fs_ivr (tenant_id, company_id, revision, policy) VALUES (%s, %s, %s, %s::jsonb) "
    "ON CONFLICT (tenant_id, company_id) DO UPDATE SET revision = EXCLUDED.revision, policy = EXCLUDED.policy "
    "WHERE fs_ivr.revision < EXCLUDED.revision RETURNING tenant_id, company_id, revision, policy"
)
SELECT_IVR_SQL = "SELECT tenant_id, company_id, revision, policy FROM fs_ivr WHERE tenant_id = %s AND company_id = %s"
SELECT_TENANT_IVR_SQL = "SELECT tenant_id, company_id, revision, policy FROM fs_ivr WHERE tenant_id = %s"


SELECT_OLD_ROUTE_COLUMN_SQL = (
    "SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() "
    "AND table_name = 'fs_inbound_routes' AND column_name = 'target_extension'"
)

UPGRADE_QUEUE_STRATEGIES_SQL = """
DO $upgrade$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'fs_queues'::regclass AND conname = 'fs_queues_strategy_check'
          AND pg_get_constraintdef(oid) LIKE '%''random''%'
          AND pg_get_constraintdef(oid) LIKE '%''fewest_calls''%'
    ) THEN
        PERFORM pg_advisory_xact_lock(hashtext('liwan.fs_queues.strategy'));
        -- Another agent may have completed the upgrade while this transaction waited.
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint
            WHERE conrelid = 'fs_queues'::regclass AND conname = 'fs_queues_strategy_check'
              AND pg_get_constraintdef(oid) LIKE '%''random''%'
              AND pg_get_constraintdef(oid) LIKE '%''fewest_calls''%'
        ) THEN
            ALTER TABLE fs_queues
                DROP CONSTRAINT IF EXISTS fs_queues_strategy_check,
                ADD CONSTRAINT fs_queues_strategy_check CHECK (
                    strategy IN ('ring_all', 'longest_idle', 'round_robin', 'sequential', 'random', 'fewest_calls')
                );
        END IF;
    END IF;
END
$upgrade$;
"""


class CellStoreError(RuntimeError):
    """A failed ``cell-db`` operation. Never includes the DSN, credentials or database error text."""


class SessionOwnershipConflict(CellStoreError):
    """Session issuance cannot move an existing extension to a different company."""


class QueueRevisionConflict(ValueError):
    """A stale, conflicting or deleted queue projection cannot replace current policy."""


class CellSchemaError(RuntimeError):
    """``cell-db`` was initialised with an older ``01-schema.sql``; the agent cannot run on it."""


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
    target_type: str
    target_ref: str
    follow_business_hours: bool = False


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
    company_id: int | None = None

    @property
    def gateway_name(self) -> str:
        return f"t_{self.tenant_id}_line_{self.line_id}"

    @property
    def gateway_signature(self) -> tuple[str, int, str, str | None, str | None] | None:
        """What FreeSWITCH is told about this line's trunk, or ``None`` when no gateway is rendered for it.

        It is the input of ``xml_curl._gateway_xml`` (proxy, registration, credentials) and of the trunk ACL node
        (provider host and authentication method), so a change here is the only reason to reload them.
        """
        if self.mode != "a" or not self.active or not self.provider_host:
            return None
        registers = self.auth_method == "credentials" and bool(self.auth_username)
        return (
            self.provider_host,
            self.provider_port,
            self.auth_method,
            self.auth_username if registers else None,
            self.auth_password if registers else None,
        )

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
class QueueMemberRow:
    extension: str
    position: int


@dataclass(frozen=True)
class QueueRow:
    tenant_id: str
    queue_id: int
    name: str
    number: str
    strategy: str
    max_wait_seconds: int
    no_answer_retries: int
    max_waiting_callers: int
    hold_music: str
    position_announcement: bool
    position_announcement_seconds: int
    recording: str
    no_answer_type: str
    no_answer_target: str | None
    active: bool
    members: tuple[QueueMemberRow, ...] = ()
    company_id: int | None = None
    callback_enabled: bool = False
    callback_delay_seconds: int = 30
    callback_prompt: IvrPromptRef | None = None
    callback_revision: int = 0
    callback_expires_at: int = 0
    wait_time_announcement: bool = False


@dataclass(frozen=True)
class QueueConfigRow:
    tenant_id: str
    ring_seconds: int
    wrap_up_seconds: int
    auto_unavailable_missed_calls: int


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
    candidates: Sequence[tuple[str, int, str, str, str | None]],
    local_ip: str | Sequence[str] | None,
) -> tuple[str, int, str, str] | None:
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
        dedicated = [c for c in candidates if c[4] is not None and c[4].strip().lower() in local_ips]
        if dedicated:
            if len(dedicated) == 1:
                tid, lid, target_type, target_ref, _ip = dedicated[0]
                return (tid, lid, target_type, target_ref)
            return None
    if len(candidates) != 1:
        return None
    tid, lid, target_type, target_ref, _ip = candidates[0]
    return (tid, lid, target_type, target_ref)


class CellStore(Protocol):
    def upsert_extension_routing(self, routing: ExtensionRoutingRow) -> None: ...

    def get_extension_routing(self, tenant_id: str, *, extension: str) -> ExtensionRoutingRow | None: ...

    """Multi-tenant storage boundary for ``cell-db``."""

    def sync_tenants(self, tenants: Sequence[TenantConfig]) -> None: ...

    def upsert_ivr(self, ivr: IvrRow) -> tuple[bool, int]: ...

    def get_ivr(self, tenant_id: str, *, company_id: int) -> IvrRow | None: ...

    def list_ivr(self, tenant_id: str) -> tuple[IvrRow, ...]: ...

    def upsert_business_hours(self, hours: BusinessHoursRow) -> tuple[bool, int]: ...

    def get_business_hours(self, tenant_id: str, *, company_id: int) -> BusinessHoursRow | None: ...

    def destination_belongs_to_company(self, tenant_id: str, *, company_id: int, target_type: str, target: str) -> bool: ...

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
        company_id: int | None = None,
    ) -> None: ...

    def revoke_extension_sessions(
        self,
        tenant_id: str,
        *,
        extension: str,
        auth_ids: Sequence[str] = (),
    ) -> None: ...

    def set_extension_active(self, tenant_id: str, *, extension: str, active: bool, company_id: int | None = None) -> None: ...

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
        routes: Sequence[LineRouteRow],
        company_id: int | None = None,
    ) -> str | None:
        """Store the line; answer the write's token when FreeSWITCH still has to reload its gateway, else ``None``."""
        ...

    def clear_gateway_reload(self, tenant_id: str, *, line_id: int, token: str) -> None:
        """Clear the reload owed by the write that answered ``token``; a later write of the line keeps it owed."""
        ...

    def delete_line(self, tenant_id: str, *, line_id: int) -> None: ...

    def get_line(self, tenant_id: str, *, line_id: int) -> LineRow | None: ...

    def list_active_gateways(self) -> list[LineRow]: ...

    def get_default_outbound_line(self, tenant_id: str, *, company_id: int | None = None) -> LineRow | None: ...

    def get_extension_company(self, tenant_id: str, *, extension: str) -> int | None: ...

    def find_mode_b_line_by_username(self, tenant_id: str, auth_username: str) -> LineRow | None: ...

    def find_inbound_route(self, tenant_id: str, did: str) -> tuple[int, str, str] | None: ...

    def find_line_by_gateway_name(self, gw_name: str) -> LineRow | None: ...

    def find_inbound_by_ip_and_did(
        self,
        source_ip: str,
        did: str,
        *,
        local_ip: str | Sequence[str] | None = None,
    ) -> tuple[str, int, str, str] | None: ...

    def upsert_recording_config(self, tenant_id: str, *, policy: str, announce: bool) -> None: ...

    def get_recording_config(self, tenant_id: str) -> RecordingConfigRow | None: ...

    def upsert_queue(self, queue: QueueRow) -> None: ...

    def delete_queue(self, tenant_id: str, *, queue_id: int) -> None: ...

    def list_queues(self, tenant_id: str) -> list[QueueRow]: ...

    def get_queue(self, tenant_id: str, *, queue_id: int) -> QueueRow | None: ...

    def find_queue_by_number(self, tenant_id: str, number: str) -> QueueRow | None: ...

    def upsert_queue_config(
        self,
        tenant_id: str,
        *,
        ring_seconds: int,
        wrap_up_seconds: int,
        auto_unavailable_missed_calls: int,
    ) -> None: ...

    def get_queue_config(self, tenant_id: str) -> QueueConfigRow | None: ...

    def upsert_agent_status(self, tenant_id: str, *, extension: str, status: str) -> None: ...

    def list_agent_statuses(self, tenant_id: str) -> dict[str, str]: ...

    def list_agent_extensions(self, tenant_id: str) -> list[str]: ...

    def find_tenant_database(self, tenant_id: str) -> str | None: ...

    def find_tenant_id_by_database(self, database: str) -> str | None: ...

    def list_tenant_line_ids(self, tenant_id: str) -> tuple[int, ...]: ...

    def is_owned_phone(self, candidates: tuple[str, ...]) -> bool: ...

    def get_callback_policy(self, tenant_id: str, *, queue_id: int, line_id: int): ...

    def purge_tenant(self, tenant_id: str) -> TenantPurgeResult: ...

    def reachable(self) -> bool: ...

    def check_schema(self) -> None: ...

    def close(self) -> None: ...


@dataclass
class _TenantSnapshot:
    static_ip: str | None = None
    extensions: dict[str, bool] = field(default_factory=dict)
    extension_companies: dict[str, int] = field(default_factory=dict)
    business_hours: dict[int, BusinessHoursRow] = field(default_factory=dict)
    ivr: dict[int, IvrRow] = field(default_factory=dict)
    routing: dict[str, ExtensionRoutingRow | None] = field(default_factory=dict)
    routing_lock: Any = field(default_factory=threading.RLock, repr=False)
    sessions: dict[str, ExtensionSessionRow] = field(default_factory=dict)
    lines: dict[int, LineRow] = field(default_factory=dict)
    inbound_routes: dict[str, tuple[int, str, str]] = field(default_factory=dict)
    recording_config: RecordingConfigRow | None = None
    queues: dict[int, QueueRow] = field(default_factory=dict)
    queue_config: QueueConfigRow | None = None
    agent_statuses: dict[str, str] = field(default_factory=dict)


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
        self._line_write_lock = threading.Lock()

    def __repr__(self) -> str:
        """Never expose the DSN or embedded password."""
        return f"PostgresCellStore(connect_timeout={self._timeout})"

    def _tenant_cache(self, tenant_id: str) -> _TenantSnapshot:
        snap = self._cache.get(tenant_id)
        if snap is None:
            snap = _TenantSnapshot()
            self._cache[tenant_id] = snap
        return snap

    def _routing_lock_for(self, tenant_id: str):
        """One reentrant lock per tenant; eviction on purge also releases its lock."""
        with self._cache_lock:
            return self._tenant_cache(tenant_id).routing_lock

    def _cache_line_metadata(self, line: LineRow) -> LineRow:
        """A gateway/directory metadata read must preserve the last validated DID routing snapshot."""
        with self._cache_lock:
            snap = self._tenant_cache(line.tenant_id)
            current = snap.lines.get(line.line_id)
            if current is not None:
                line = replace(line, routes=current.routes)
            snap.lines[line.line_id] = line
        return line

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

    def check_schema(self) -> None:
        """Refuse retired routes, expand queue strategies and apply the repeatable hours, IVR and routing upgrades."""
        if self._run(lambda conn: conn.execute(SELECT_OLD_ROUTE_COLUMN_SQL).fetchone(), write=False) is not None:
            raise CellSchemaError(
                "cell-db has the old schema (column fs_inbound_routes.target_extension): recreate the cell-db volume "
                "as described in deploy/telephony/README.md"
            )
        self._run(lambda conn: conn.execute(UPGRADE_QUEUE_STRATEGIES_SQL), write=True)

        def missing_upgrades(conn: Any) -> list[str]:
            columns = set(conn.execute(SELECT_HOURS_SCHEMA_COLUMNS_SQL).fetchall())
            indexes = {row[0] for row in conn.execute(SELECT_HOURS_SCHEMA_INDEXES_SQL).fetchall()}
            statements = [statement for table, column, statement in HOURS_SCHEMA_UPGRADE if (table, column) not in columns]
            for index, index_statements in HOURS_INDEX_UPGRADE:
                if index not in indexes:
                    statements.extend(index_statements)
            return statements

        def upgrade(conn: Any) -> None:
            if not missing_upgrades(conn):
                return
            # Serialize first-time upgrades and re-read after waiting for another agent's transaction.
            conn.execute("SELECT pg_advisory_xact_lock(hashtext('liwan.fs_business_hours.schema'))")
            for statement in missing_upgrades(conn):
                conn.execute(statement)

        self._run(upgrade, write=True)

    def upsert_extension_routing(self, routing: ExtensionRoutingRow) -> None:
        with self._routing_lock_for(routing.tenant_id):
            from psycopg.types.json import Jsonb

            policy = routing.policy.model_dump(exclude={"company_id", "revision"})

            def write(conn):
                # Serialize tenant policy graph updates so concurrent settings cannot create a cycle.
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (routing.tenant_id,))
                current = conn.execute("SELECT revision, policy, cleared, company_id FROM fs_extension_routing "
                                       "WHERE tenant_id=%s AND extension=%s FOR UPDATE",
                                       (routing.tenant_id, routing.extension)).fetchone()
                if current is not None and routing.revision <= current[0]:
                    if current[0] == routing.revision and not current[2] and current[3] == routing.company_id and current[1] == policy:
                        return
                    raise RoutingRevisionConflict("routing revision has been superseded or changed")
                validate_routing(self, routing)
                conn.execute("INSERT INTO fs_extension_routing (tenant_id,extension,company_id,revision,policy,cleared) "
                             "VALUES (%s,%s,%s,%s,%s,FALSE) "
                             "ON CONFLICT (tenant_id,extension) DO UPDATE SET company_id=EXCLUDED.company_id, "
                             "revision=EXCLUDED.revision,policy=EXCLUDED.policy,cleared=FALSE",
                             (routing.tenant_id, routing.extension, routing.company_id, routing.revision, Jsonb(policy)))
            self._run(write, write=True)
            with self._cache_lock:
                self._tenant_cache(routing.tenant_id).routing[routing.extension] = routing

    def get_extension_routing(self, tenant_id: str, *, extension: str) -> ExtensionRoutingRow | None:
        with self._routing_lock_for(tenant_id):
            try:
                row = self._run(lambda conn: conn.execute(
                    "SELECT r.company_id,r.revision,r.policy FROM fs_extension_routing r JOIN fs_extensions e USING (tenant_id,extension) "
                    "WHERE r.tenant_id=%s AND r.extension=%s AND NOT r.cleared AND e.active AND e.company_id=r.company_id",
                    (tenant_id, extension)).fetchone(), write=False)
                routing = None if row is None else ExtensionRoutingRequest.model_validate(
                    {**row[2], "company_id": row[0], "revision": row[1]}).snapshot(tenant_id, extension)
            except CellStoreError:
                with self._cache_lock:
                    return self._tenant_cache(tenant_id).routing.get(extension)
            with self._cache_lock:
                self._tenant_cache(tenant_id).routing[extension] = routing
            return routing

    def upsert_ivr(self, ivr: IvrRow) -> tuple[bool, int]:
        def write(conn: Any):
            row = conn.execute(UPSERT_IVR_SQL, (ivr.tenant_id, ivr.company_id, ivr.revision,
                               ivr.model_dump_json(exclude={"tenant_id", "company_id", "revision"}))).fetchone()
            if row is not None:
                return _ivr_from_row(row), True
            stored = conn.execute(SELECT_IVR_SQL, (ivr.tenant_id, ivr.company_id)).fetchone()
            if stored is None:
                raise CellStoreError("cell database operation failed")
            current = _ivr_from_row(stored)
            if current.revision == ivr.revision and current != ivr:
                raise IvrRevisionConflict("activation revision has different content")
            return current, False
        saved, applied = self._run(write, write=True)
        with self._cache_lock:
            snapshots = self._tenant_cache(saved.tenant_id).ivr
            current = snapshots.get(saved.company_id)
            if current is None or saved.revision >= current.revision:
                snapshots[saved.company_id] = saved
        return applied, saved.revision

    def get_ivr(self, tenant_id: str, *, company_id: int) -> IvrRow | None:
        try:
            row = self._run(lambda conn: conn.execute(SELECT_IVR_SQL, (tenant_id, company_id)).fetchone(), write=False)
        except CellStoreError:
            with self._cache_lock:
                cached = self._cache.get(tenant_id)
                return None if cached is None else cached.ivr.get(company_id)
        try:
            snapshot = None if row is None else _ivr_from_row(row)
        except (ValidationError, TypeError, ValueError):
            log.warning("invalid IVR snapshot for tenant %s company %s", tenant_id, company_id)
            with self._cache_lock:
                cached = self._cache.get(tenant_id)
                return None if cached is None else cached.ivr.get(company_id)
        with self._cache_lock:
            snapshots = self._tenant_cache(tenant_id).ivr
            current = snapshots.get(company_id)
            if snapshot is None:
                snapshots.pop(company_id, None)
            elif current is None or snapshot.revision >= current.revision:
                snapshots[company_id] = snapshot
            else:
                snapshot = current
        return snapshot

    def list_ivr(self, tenant_id: str) -> tuple[IvrRow, ...]:
        rows = self._run(lambda conn: conn.execute(SELECT_TENANT_IVR_SQL, (tenant_id,)).fetchall(), write=False)
        return tuple(_ivr_from_row(row) for row in rows)

    def upsert_business_hours(self, hours: BusinessHoursRow) -> tuple[bool, int]:
        """Store ``hours`` when its revision is greater; answer ``(applied, revision now stored)``."""
        def write(conn: Any) -> tuple[BusinessHoursRow | None, int]:
            row = conn.execute(UPSERT_BUSINESS_HOURS_SQL, (hours.tenant_id, hours.company_id, hours.revision,
                               hours.model_dump_json(exclude={"tenant_id", "company_id", "revision"}))).fetchone()
            if row is not None:
                saved = _hours_from_row(row)
                return saved, saved.revision
            stored = conn.execute(SELECT_BUSINESS_HOURS_REVISION_SQL, (hours.tenant_id, hours.company_id)).fetchone()
            if stored is None:
                raise CellStoreError("cell database operation failed")
            return None, int(stored[0])
        saved, revision = self._run(write, write=True)
        if saved is not None:
            with self._cache_lock:
                snap = self._tenant_cache(saved.tenant_id)
                current = snap.business_hours.get(saved.company_id)
                if current is None or saved.revision > current.revision:
                    snap.business_hours[saved.company_id] = saved
        return saved is not None, revision

    def get_business_hours(self, tenant_id: str, *, company_id: int) -> BusinessHoursRow | None:
        try:
            row = self._run(lambda conn: conn.execute(SELECT_BUSINESS_HOURS_SQL, (tenant_id, company_id)).fetchone(), write=False)
        except CellStoreError:
            with self._cache_lock:
                snap = self._cache.get(tenant_id)
                return None if snap is None else snap.business_hours.get(company_id)
        try:
            hours = _hours_from_row(row) if row is not None else None
        except (ValidationError, TypeError, ValueError):
            log.warning("invalid business-hours snapshot for tenant %s company %s", tenant_id, company_id)
            hours = None
        with self._cache_lock:
            snap = self._tenant_cache(tenant_id)
            if hours is None:
                snap.business_hours.pop(company_id, None)
            else:
                current = snap.business_hours.get(company_id)
                if current is None or hours.revision >= current.revision:
                    snap.business_hours[company_id] = hours
                else:
                    hours = current
        return hours

    def destination_belongs_to_company(self, tenant_id: str, *, company_id: int, target_type: str, target: str) -> bool:
        if target_type == "queue":
            queue = self.get_queue(tenant_id, queue_id=int(target))
            return queue is not None and queue.active and queue.company_id == company_id
        try:
            row = self._run(lambda conn: conn.execute(SELECT_EXTENSION_COMPANY_SQL, (tenant_id, target)).fetchone(), write=False)
        except CellStoreError:
            with self._cache_lock:
                snap = self._cache.get(tenant_id)
                return snap is not None and snap.extensions.get(target, False) and snap.extension_companies.get(target) == company_id
        with self._cache_lock:
            snap = self._tenant_cache(tenant_id)
            snap.extensions[target] = row is not None and bool(row[0])
            if row is None or row[1] is None:
                snap.extension_companies.pop(target, None)
            else:
                snap.extension_companies[target] = int(row[1])
        return row is not None and bool(row[0]) and row[1] == company_id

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
        company_id: int | None = None,
    ) -> None:
        with self._routing_lock_for(tenant_id):
            def write(conn: Any) -> None:
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (tenant_id,))
                if company_id is None:
                    conn.execute(UPSERT_EXTENSION_SQL, (tenant_id, extension, True, None))
                elif conn.execute(UPSERT_SESSION_EXTENSION_SQL, (tenant_id, extension, company_id)).rowcount != 1:
                    raise SessionOwnershipConflict("extension company ownership differs")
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
                if company_id is not None:
                    snap.extension_companies[extension] = company_id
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

    def set_extension_active(self, tenant_id: str, *, extension: str, active: bool, company_id: int | None = None) -> None:
        with self._routing_lock_for(tenant_id):
            def write(conn: Any) -> None:
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (tenant_id,))
                conn.execute("UPDATE fs_extension_routing SET cleared=TRUE WHERE tenant_id=%s AND extension=%s "
                             "AND (NOT %s OR (%s::integer IS NOT NULL AND company_id<>%s))", (tenant_id, extension, active, company_id, company_id))
                conn.execute(UPSERT_EXTENSION_SQL, (tenant_id, extension, active, company_id))

            self._run(write, write=True)
            with self._cache_lock:
                snap = self._tenant_cache(tenant_id)
                if not active or (company_id is not None and snap.extension_companies.get(extension) != company_id):
                    snap.routing[extension] = None
                snap.extensions[extension] = active
                if company_id is not None:
                    snap.extension_companies[extension] = company_id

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
        routes: Sequence[LineRouteRow],
        company_id: int | None = None,
    ) -> str | None:
        """Store the line; answer the write's token when FreeSWITCH still has to reload its trunk gateway and ACL entry.

        The durable ``gateway_reload_pending`` flag is set in the same transaction as the write when the rendered
        gateway changed (a new rendered gateway, a changed one, or one that stops being rendered) and kept until
        ``clear_gateway_reload``, so a reload that failed is still owed on the next call. Every write replaces the line's
        random ``gateway_token`` and answers it, so a slow reload of an earlier write cannot clear the flag a later write
        set (comparing the gateway columns instead would clear it when the row returns to the reloaded values).
        """
        with self._line_write_lock:
            effective_default = bool(active and is_default_outbound)

            def write(conn: Any) -> tuple[str | None, LineRow]:
                # Serialize defaults even for two previously absent rows; the DB uniqueness index is the final guard.
                conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s), -1)", (tenant_id,))
                existing_row = conn.execute(SELECT_LINE_FOR_UPDATE_SQL, (tenant_id, line_id)).fetchone()
                existing = _line_from_row(existing_row, ()) if existing_row is not None else None
                line = LineRow(
                    tenant_id=tenant_id,
                    line_id=line_id,
                    kind=kind,
                    mode=mode,
                    auth_method=auth_method,
                    provider_host=provider_host,
                    provider_port=provider_port,
                    auth_username=auth_username,
                    auth_password=auth_password if auth_password is not None else (existing.auth_password if existing else None),
                    outbound_format=outbound_format,
                    caller_id=caller_id,
                    max_concurrent=max_concurrent,
                    active=active,
                    is_default_outbound=effective_default,
                    routes=tuple(routes) if active else (),
                    company_id=company_id,
                )
                before = existing.gateway_signature if existing is not None else None
                pending = (existing_row is not None and bool(existing_row[15])) or before != line.gateway_signature
                if effective_default:
                    conn.execute(CLEAR_OTHER_DEFAULT_OUTBOUND_SQL, (tenant_id, line_id, company_id))
                token = conn.execute(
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
                        company_id,
                        pending,
                    ),
                ).fetchone()[0]
                conn.execute(DELETE_LINE_ROUTES_SQL, (tenant_id, line_id))
                if active:
                    for route in routes:
                        conn.execute(UPSERT_INBOUND_ROUTE_SQL, (
                            tenant_id, route.did, line_id, route.target_type, route.target_ref, route.follow_business_hours,
                        ))
                return (str(token) if pending else None), line

            reload_token, line = self._run(write, write=True)
            with self._cache_lock:
                snap = self._tenant_cache(tenant_id)
                if effective_default:
                    for other_id, other_line in list(snap.lines.items()):
                        if other_id != line_id and other_line.company_id == company_id and other_line.is_default_outbound:
                            snap.lines[other_id] = _replace_default(other_line, False)
                snap.lines[line_id] = line
                for did in [k for k, v in snap.inbound_routes.items() if v[0] == line_id]:
                    del snap.inbound_routes[did]
                if active:
                    for route in routes:
                        snap.inbound_routes[route.did] = (line_id, route.target_type, route.target_ref)
            return reload_token

    def clear_gateway_reload(self, tenant_id: str, *, line_id: int, token: str) -> None:
        self._run(lambda conn: conn.execute(CLEAR_GATEWAY_RELOAD_PENDING_SQL, (tenant_id, line_id, token)), write=True)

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
        return [self._cache_line_metadata(_line_from_row(row, ())) for row in rows]

    def get_default_outbound_line(self, tenant_id: str, *, company_id: int | None = None) -> LineRow | None:
        try:
            row = self._run(lambda conn: conn.execute(SELECT_DEFAULT_OUTBOUND_SQL, (tenant_id, company_id)).fetchone(), write=False)
        except CellStoreError:
            with self._cache_lock:
                snap = self._cache.get(tenant_id)
                if snap is None:
                    return None
                matches = [line for line in snap.lines.values()
                           if line.active and line.is_default_outbound and line.company_id == company_id]
                matches.sort(key=lambda item: item.line_id)
                return matches[0] if matches else None
        if row is None:
            with self._cache_lock:
                snap = self._tenant_cache(tenant_id)
                for lid, cached_line in list(snap.lines.items()):
                    if cached_line.is_default_outbound and cached_line.company_id == company_id:
                        snap.lines[lid] = _replace_default(cached_line, False)
            return None
        selected = self._cache_line_metadata(_line_from_row(row, ()))
        with self._cache_lock:
            snap = self._tenant_cache(tenant_id)
            for line_id, other in list(snap.lines.items()):
                if line_id != selected.line_id and other.company_id == company_id and other.is_default_outbound:
                    snap.lines[line_id] = _replace_default(other, False)
        return selected

    def get_extension_company(self, tenant_id: str, *, extension: str) -> int | None:
        """Resolve company from the authenticated extension, preserving only that tenant's offline cache."""
        try:
            row = self._run(lambda conn: conn.execute(SELECT_EXTENSION_COMPANY_SQL, (tenant_id, extension)).fetchone(), write=False)
        except CellStoreError:
            with self._cache_lock:
                snap = self._cache.get(tenant_id)
                return None if snap is None else snap.extension_companies.get(extension)
        company = None if row is None or not row[0] or row[1] is None else int(row[1])
        with self._cache_lock:
            snap = self._tenant_cache(tenant_id)
            if company is None:
                snap.extension_companies.pop(extension, None)
            else:
                snap.extension_companies[extension] = company
        return company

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
        return self._cache_line_metadata(_line_from_row(row, ()))

    def find_inbound_route(self, tenant_id: str, did: str) -> tuple[int, str, str] | None:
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
        result = (int(row[0]), str(row[1]), str(row[2]))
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
    ) -> tuple[str, int, str, str] | None:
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
                candidates: list[tuple[str, int, str, str, str | None]] = []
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
                        candidates.append((tenant_id, *route, snap.static_ip))
                return _select_ip_did_match(candidates, local_ip)

        candidates = [
            (str(r[0]), int(r[1]), str(r[2]), str(r[3]), None if r[4] is None else str(r[4]))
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

    def upsert_queue(self, queue: QueueRow) -> None:
        """Write a queue and replace its whole member list in one transaction."""

        def write(conn: Any) -> None:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s), %s)", (queue.tenant_id, queue.queue_id))
            if conn.execute("SELECT 1 FROM fs_queue_tombstones WHERE tenant_id = %s AND queue_id = %s",
                            (queue.tenant_id, queue.queue_id)).fetchone() is not None:
                raise QueueRevisionConflict("queue was deleted")
            current = conn.execute(SELECT_QUEUES_SQL.replace("ORDER BY queue_id", "AND queue_id = %s"),
                                   (queue.tenant_id, queue.queue_id)).fetchone()
            if current is not None:
                members = conn.execute(SELECT_QUEUE_MEMBERS_SQL, (queue.tenant_id,)).fetchall()
                current = _queue_from_row(current, [QueueMemberRow(str(item[1]), int(item[2]))
                                                    for item in members if int(item[0]) == queue.queue_id])
                if queue.callback_revision < current.callback_revision:
                    raise QueueRevisionConflict("stale queue revision")
                if queue.callback_revision == current.callback_revision and queue.callback_revision > 0:
                    if queue != current:
                        raise QueueRevisionConflict("queue revision content differs")
                    return
            conn.execute(
                UPSERT_QUEUE_SQL,
                (
                    queue.tenant_id,
                    queue.queue_id,
                    queue.name,
                    queue.number,
                    queue.strategy,
                    queue.max_wait_seconds,
                    queue.no_answer_retries,
                    queue.max_waiting_callers,
                    queue.hold_music,
                    queue.position_announcement,
                    queue.position_announcement_seconds,
                    queue.recording,
                    queue.no_answer_type,
                    queue.no_answer_target,
                    queue.active,
                    queue.company_id,
                    queue.callback_enabled,
                    queue.callback_delay_seconds,
                    None if queue.callback_prompt is None else queue.callback_prompt.model_dump_json(),
                    queue.callback_revision,
                    queue.callback_expires_at,
                    queue.wait_time_announcement,
                ),
            )
            conn.execute(DELETE_QUEUE_MEMBERS_SQL, (queue.tenant_id, queue.queue_id))
            for member in queue.members:
                conn.execute(INSERT_QUEUE_MEMBER_SQL, (queue.tenant_id, queue.queue_id, member.extension, member.position))

        self._run(write, write=True)
        with self._cache_lock:
            self._tenant_cache(queue.tenant_id).queues[queue.queue_id] = queue

    def delete_queue(self, tenant_id: str, *, queue_id: int) -> None:
        def write(conn: Any) -> None:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s), %s)", (tenant_id, queue_id))
            conn.execute("INSERT INTO fs_queue_tombstones (tenant_id,queue_id) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                         (tenant_id, queue_id))
            conn.execute(DELETE_QUEUE_MEMBERS_SQL, (tenant_id, queue_id))
            conn.execute(DELETE_QUEUE_SQL, (tenant_id, queue_id))

        self._run(write, write=True)
        with self._cache_lock:
            self._tenant_cache(tenant_id).queues.pop(queue_id, None)

    def list_queues(self, tenant_id: str) -> list[QueueRow]:
        """All queues of ``tenant_id`` with their members in ring order, ordered by ``queue_id``."""

        def read(conn: Any) -> list[QueueRow]:
            members: dict[int, list[QueueMemberRow]] = {}
            for row in conn.execute(SELECT_QUEUE_MEMBERS_SQL, (tenant_id,)).fetchall():
                members.setdefault(int(row[0]), []).append(QueueMemberRow(extension=str(row[1]), position=int(row[2])))
            rows = conn.execute(SELECT_QUEUES_SQL, (tenant_id,)).fetchall()
            return [_queue_from_row(row, members.get(int(row[1]), ())) for row in rows]

        try:
            queues = self._run(read, write=False)
        except CellStoreError:
            with self._cache_lock:
                snap = self._cache.get(tenant_id)
                return [] if snap is None else [snap.queues[key] for key in sorted(snap.queues)]
        with self._cache_lock:
            self._tenant_cache(tenant_id).queues = {queue.queue_id: queue for queue in queues}
        return queues

    def get_queue(self, tenant_id: str, *, queue_id: int) -> QueueRow | None:
        return next((queue for queue in self.list_queues(tenant_id) if queue.queue_id == queue_id), None)

    def find_queue_by_number(self, tenant_id: str, number: str) -> QueueRow | None:
        return next((queue for queue in self.list_queues(tenant_id) if queue.number == number), None)

    def upsert_queue_config(
        self,
        tenant_id: str,
        *,
        ring_seconds: int,
        wrap_up_seconds: int,
        auto_unavailable_missed_calls: int,
    ) -> None:
        def write(conn: Any) -> None:
            conn.execute(UPSERT_QUEUE_CONFIG_SQL, (tenant_id, ring_seconds, wrap_up_seconds, auto_unavailable_missed_calls))

        self._run(write, write=True)
        with self._cache_lock:
            self._tenant_cache(tenant_id).queue_config = QueueConfigRow(
                tenant_id=tenant_id,
                ring_seconds=ring_seconds,
                wrap_up_seconds=wrap_up_seconds,
                auto_unavailable_missed_calls=auto_unavailable_missed_calls,
            )

    def get_queue_config(self, tenant_id: str) -> QueueConfigRow | None:
        try:
            row = self._run(lambda conn: conn.execute(SELECT_QUEUE_CONFIG_SQL, (tenant_id,)).fetchone(), write=False)
        except CellStoreError:
            with self._cache_lock:
                snap = self._cache.get(tenant_id)
                return None if snap is None else snap.queue_config
        config = (
            None
            if row is None
            else QueueConfigRow(
                tenant_id=str(row[0]),
                ring_seconds=int(row[1]),
                wrap_up_seconds=int(row[2]),
                auto_unavailable_missed_calls=int(row[3]),
            )
        )
        with self._cache_lock:
            self._tenant_cache(tenant_id).queue_config = config
        return config

    def upsert_agent_status(self, tenant_id: str, *, extension: str, status: str) -> None:
        def write(conn: Any) -> None:
            conn.execute(UPSERT_AGENT_STATUS_SQL, (tenant_id, extension, status))

        self._run(write, write=True)
        with self._cache_lock:
            self._tenant_cache(tenant_id).agent_statuses[extension] = status

    def list_agent_statuses(self, tenant_id: str) -> dict[str, str]:
        """The requested status of each agent of ``tenant_id``, keyed by extension number."""
        try:
            rows = self._run(lambda conn: conn.execute(SELECT_AGENT_STATUSES_SQL, (tenant_id,)).fetchall(), write=False)
        except CellStoreError:
            with self._cache_lock:
                snap = self._cache.get(tenant_id)
                return {} if snap is None else dict(snap.agent_statuses)
        statuses = {str(row[0]): str(row[1]) for row in rows}
        with self._cache_lock:
            self._tenant_cache(tenant_id).agent_statuses = dict(statuses)
        return statuses

    def list_agent_extensions(self, tenant_id: str) -> list[str]:
        """Active extensions, queue members and agents with a status, strictly from ``cell-db`` (fail closed)."""
        rows = self._run(
            lambda conn: conn.execute(SELECT_AGENT_EXTENSIONS_SQL, (tenant_id, tenant_id, tenant_id)).fetchall(),
            write=False,
        )
        return [str(row[0]) for row in rows]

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

    def get_callback_policy(self, tenant_id: str, *, queue_id: int, line_id: int):
        """One strict PostgreSQL statement/snapshot, without ordinary routing's offline cache fallback."""
        statement = (
            "SELECT row_to_json(q), row_to_json(i), row_to_json(o), "
            "COALESCE((SELECT json_agg(json_build_object('extension',m.extension,'position',m.position) "
            "ORDER BY m.position,m.extension) FROM fs_queue_members m WHERE m.tenant_id=q.tenant_id AND m.queue_id=q.queue_id),'[]') "
            "FROM fs_queues q JOIN fs_lines i ON i.tenant_id=q.tenant_id AND i.line_id=%s "
            "JOIN LATERAL (SELECT * FROM fs_lines l WHERE l.tenant_id=q.tenant_id "
            "AND l.company_id IS NOT DISTINCT FROM q.company_id "
            "AND l.active=TRUE AND l.is_default_outbound=TRUE ORDER BY l.line_id LIMIT 1) o ON TRUE "
            "WHERE q.tenant_id=%s AND q.queue_id=%s"
        )
        row = self._run(lambda conn: conn.execute(statement, (line_id, tenant_id, queue_id)).fetchone(), write=False)
        if row is None:
            return None
        config = dict(row[0])
        config["callback_prompt"] = None if config["callback_prompt"] is None else IvrPromptRef.model_validate(config["callback_prompt"])
        config["members"] = tuple(QueueMemberRow(**member) for member in row[3])
        line_fields = {item.name for item in fields(LineRow)}
        return (QueueRow(**config), LineRow(**{key: value for key, value in row[1].items() if key in line_fields}),
                LineRow(**{key: value for key, value in row[2].items() if key in line_fields}))

    def is_owned_phone(self, candidates: tuple[str, ...]) -> bool:
        """Indexed boolean self-routing guard; never returns another tenant's line data or uses a stale cache."""
        row = self._run(lambda conn: conn.execute(
            "SELECT EXISTS(SELECT 1 FROM fs_inbound_routes WHERE did = ANY(%s) "
            "UNION ALL SELECT 1 FROM fs_lines WHERE caller_id = ANY(%s))",
            (list(candidates), list(candidates))).fetchone(), write=False)
        return bool(row[0])

    def list_tenant_line_ids(self, tenant_id: str) -> tuple[int, ...]:
        """List all ``line_id`` values of ``tenant_id`` strictly from ``cell-db`` (fail closed on DB errors)."""
        rows = self._run(
            lambda conn: conn.execute(SELECT_TENANT_LINE_IDS_SQL, (tenant_id,)).fetchall(),
            write=False,
        )
        return tuple(int(r[0]) for r in rows)

    def purge_tenant(self, tenant_id: str) -> TenantPurgeResult:
        """Atomically delete every ``cell-db`` row belonging strictly to ``tenant_id`` and evict its cache."""
        with self._routing_lock_for(tenant_id):

            def write(conn: Any) -> TenantPurgeResult:
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (tenant_id,))
                line_rows = conn.execute(SELECT_TENANT_LINE_IDS_SQL, (tenant_id,)).fetchall()
                line_ids = tuple(int(r[0]) for r in line_rows)
                deleted = 0
                for sql in (
                    "DELETE FROM fs_ivr WHERE tenant_id = %s",
                    "DELETE FROM fs_extension_routing WHERE tenant_id = %s",
                    "DELETE FROM fs_queue_tombstones WHERE tenant_id = %s",
                    DELETE_TENANT_INBOUND_ROUTES_SQL,
                    DELETE_TENANT_LINES_SQL,
                    DELETE_TENANT_SESSIONS_SQL,
                    DELETE_TENANT_EXTENSIONS_SQL,
                    DELETE_TENANT_RECORDING_CONFIG_SQL,
                    DELETE_TENANT_QUEUE_MEMBERS_SQL,
                    DELETE_TENANT_QUEUES_SQL,
                    DELETE_TENANT_QUEUE_CONFIG_SQL,
                    DELETE_TENANT_AGENT_STATUS_SQL,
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


def _ivr_from_row(row: Any) -> IvrRow:
    return IvrRow.model_validate({**row[3], "tenant_id": row[0], "company_id": row[1], "revision": row[2]})


def _hours_from_row(row: Any) -> BusinessHoursRow:
    return BusinessHoursRow.model_validate({**row[3], "tenant_id": row[0], "company_id": row[1], "revision": row[2]})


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
        company_id=None if row[14] is None else int(row[14]),
        routes=tuple(LineRouteRow(did=str(r[0]), target_type=str(r[1]), target_ref=str(r[2]), follow_business_hours=bool(r[3])) for r in route_rows),
    )


def _queue_from_row(row: Any, members: Sequence[QueueMemberRow]) -> QueueRow:
    return QueueRow(
        tenant_id=str(row[0]),
        queue_id=int(row[1]),
        name=str(row[2]),
        number=str(row[3]),
        strategy=str(row[4]),
        max_wait_seconds=int(row[5]),
        no_answer_retries=int(row[6]),
        max_waiting_callers=int(row[7]),
        hold_music=str(row[8]),
        position_announcement=bool(row[9]),
        position_announcement_seconds=int(row[10]),
        recording=str(row[11]),
        no_answer_type=str(row[12]),
        no_answer_target=None if row[13] is None else str(row[13]),
        active=bool(row[14]),
        members=tuple(members),
        company_id=None if row[15] is None else int(row[15]),
        callback_enabled=bool(row[16]),
        callback_delay_seconds=int(row[17]),
        callback_prompt=None if row[18] is None else IvrPromptRef.model_validate(row[18]),
        callback_revision=int(row[19]),
        callback_expires_at=int(row[20]),
        wait_time_announcement=bool(row[21]),
    )


def _replace_default(line: LineRow, is_default: bool) -> LineRow:
    return replace(line, is_default_outbound=is_default)
