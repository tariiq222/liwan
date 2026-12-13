-- Multi-tenant FreeSWITCH cell configuration schema (cell-db / telephony_cell).
-- Loaded once by PostgreSQL on fresh volume initialization (/docker-entrypoint-initdb.d/01-schema.sql).
-- Design D2 (2026-12-08): every row is strictly scoped to tenant_id (isolated SIP domain <-> Odoo database).
-- Call reconciliation uses mod_json_cdr files under /var/log/freeswitch/json_cdr, not a cell-db table.

CREATE TABLE IF NOT EXISTS cell_tenants (
    tenant_id VARCHAR(64) PRIMARY KEY,
    domain VARCHAR(253) UNIQUE NOT NULL,
    database VARCHAR(64) UNIQUE NOT NULL,
    public_host VARCHAR(253) UNIQUE NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    max_concurrent_calls INTEGER NOT NULL DEFAULT 10,
    max_outbound_per_minute INTEGER NOT NULL DEFAULT 5,
    max_recording_bytes BIGINT NOT NULL DEFAULT 1073741824,
    static_ip VARCHAR(64)
);

CREATE TABLE IF NOT EXISTS fs_extensions (
    tenant_id VARCHAR(64) NOT NULL REFERENCES cell_tenants(tenant_id) ON DELETE CASCADE,
    extension VARCHAR(16) NOT NULL,
    company_id INTEGER CHECK (company_id > 0),
    active BOOLEAN NOT NULL DEFAULT TRUE,
    PRIMARY KEY (tenant_id, extension)
);

CREATE TABLE IF NOT EXISTS fs_extension_sessions (
    auth_id VARCHAR(96) NOT NULL,
    tenant_id VARCHAR(64) NOT NULL REFERENCES cell_tenants(tenant_id) ON DELETE CASCADE,
    extension VARCHAR(16) NOT NULL,
    auth_username VARCHAR(96) NOT NULL,
    password VARCHAR(128) NOT NULL,
    expires_at BIGINT NOT NULL,
    PRIMARY KEY (tenant_id, auth_id)
);

CREATE INDEX IF NOT EXISTS idx_fs_extension_sessions_tenant_ext
    ON fs_extension_sessions (tenant_id, extension);

CREATE TABLE IF NOT EXISTS fs_lines (
    tenant_id VARCHAR(64) NOT NULL REFERENCES cell_tenants(tenant_id) ON DELETE CASCADE,
    line_id INTEGER NOT NULL,
    company_id INTEGER CHECK (company_id > 0),
    kind VARCHAR(32) NOT NULL,
    mode VARCHAR(4) NOT NULL,
    auth_method VARCHAR(32) NOT NULL,
    provider_host VARCHAR(253),
    provider_port INTEGER NOT NULL DEFAULT 5060,
    auth_username VARCHAR(80),
    auth_password VARCHAR(128),
    outbound_format VARCHAR(16),
    caller_id VARCHAR(32),
    max_concurrent INTEGER NOT NULL DEFAULT 1,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    is_default_outbound BOOLEAN NOT NULL DEFAULT FALSE,
    gateway_reload_pending BOOLEAN NOT NULL DEFAULT FALSE,
    gateway_token UUID NOT NULL DEFAULT gen_random_uuid(),
    PRIMARY KEY (tenant_id, line_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_fs_lines_company_default
    ON fs_lines (tenant_id, COALESCE(company_id,0)) WHERE active AND is_default_outbound;

CREATE TABLE IF NOT EXISTS fs_inbound_routes (
    tenant_id VARCHAR(64) NOT NULL REFERENCES cell_tenants(tenant_id) ON DELETE CASCADE,
    did VARCHAR(32) NOT NULL,
    line_id INTEGER NOT NULL,
    target_type VARCHAR(16) NOT NULL CHECK (target_type IN ('extension', 'queue')),
    target_ref VARCHAR(32) NOT NULL,
    follow_business_hours BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (tenant_id, did)
);

CREATE INDEX IF NOT EXISTS idx_fs_routes_did ON fs_inbound_routes (did);
CREATE INDEX IF NOT EXISTS idx_fs_lines_caller_id ON fs_lines (caller_id);

-- Per-tenant recording policy snapshot (design 4.4): read atomically by pbx-agent on mod_xml_curl dialplan requests.
-- Missing row or unreachable cell-db fails closed and records nothing.
CREATE TABLE IF NOT EXISTS fs_recording_config (
    tenant_id VARCHAR(64) PRIMARY KEY REFERENCES cell_tenants(tenant_id) ON DELETE CASCADE,
    policy TEXT NOT NULL CHECK (policy IN ('always', 'off')),
    announce BOOLEAN NOT NULL
);

-- Call-center queues mirrored from Odoo. Queue ids and extension numbers are unique only within a tenant.
CREATE TABLE IF NOT EXISTS fs_queues (
    tenant_id VARCHAR(64) NOT NULL REFERENCES cell_tenants(tenant_id) ON DELETE CASCADE,
    queue_id INTEGER NOT NULL,
    company_id INTEGER CHECK (company_id > 0),
    name VARCHAR(80) NOT NULL,
    number VARCHAR(10) NOT NULL,
    strategy VARCHAR(16) NOT NULL CHECK (strategy IN ('ring_all', 'longest_idle', 'round_robin', 'sequential', 'random', 'fewest_calls')),
    max_wait_seconds INTEGER NOT NULL,
    callback_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    callback_delay_seconds INTEGER NOT NULL DEFAULT 30 CHECK (callback_delay_seconds BETWEEN 15 AND 300),
    callback_prompt JSONB,
    callback_revision BIGINT NOT NULL DEFAULT 0 CHECK (callback_revision >= 0),
    callback_expires_at BIGINT NOT NULL DEFAULT 0 CHECK (callback_expires_at >= 0),
    no_answer_retries INTEGER NOT NULL,
    max_waiting_callers INTEGER NOT NULL,
    hold_music VARCHAR(16) NOT NULL CHECK (hold_music IN ('default', 'ringback', 'silence')),
    position_announcement BOOLEAN NOT NULL,
    wait_time_announcement BOOLEAN NOT NULL DEFAULT FALSE,
    position_announcement_seconds INTEGER NOT NULL,
    recording VARCHAR(16) NOT NULL CHECK (recording IN ('policy', 'never')),
    no_answer_type VARCHAR(16) NOT NULL
        CHECK (no_answer_type IN ('extension', 'queue', 'announcement', 'external', 'hangup')),
    no_answer_target VARCHAR(32),
    active BOOLEAN NOT NULL,
    PRIMARY KEY (tenant_id, queue_id),
    CHECK ((no_answer_type = 'hangup') = (no_answer_target IS NULL))
);

CREATE TABLE IF NOT EXISTS fs_queue_tombstones (
    tenant_id VARCHAR(64) NOT NULL REFERENCES cell_tenants(tenant_id) ON DELETE CASCADE,
    queue_id INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, queue_id)
);

CREATE INDEX IF NOT EXISTS idx_fs_queues_tenant_number
    ON fs_queues (tenant_id, number);

CREATE TABLE IF NOT EXISTS fs_queue_members (
    tenant_id VARCHAR(64) NOT NULL,
    queue_id INTEGER NOT NULL,
    extension VARCHAR(16) NOT NULL,
    position INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, queue_id, extension),
    FOREIGN KEY (tenant_id, queue_id) REFERENCES fs_queues(tenant_id, queue_id) ON DELETE CASCADE
);

-- Tenant-level agent timers: mod_callcenter holds one value per agent, not per queue.
CREATE TABLE IF NOT EXISTS fs_queue_config (
    tenant_id VARCHAR(64) PRIMARY KEY REFERENCES cell_tenants(tenant_id) ON DELETE CASCADE,
    ring_seconds INTEGER NOT NULL,
    wrap_up_seconds INTEGER NOT NULL,
    auto_unavailable_missed_calls INTEGER NOT NULL
);

-- The status each agent asked for; device registration is not stored.
CREATE TABLE IF NOT EXISTS fs_agent_status (
    tenant_id VARCHAR(64) NOT NULL REFERENCES cell_tenants(tenant_id) ON DELETE CASCADE,
    extension VARCHAR(16) NOT NULL,
    status VARCHAR(16) NOT NULL CHECK (status IN ('available', 'break', 'offline')),
    PRIMARY KEY (tenant_id, extension)
);

-- One validated company schedule per tenant; revision guards out-of-order signed updates.
CREATE TABLE IF NOT EXISTS fs_business_hours (
    tenant_id VARCHAR(64) NOT NULL REFERENCES cell_tenants(tenant_id) ON DELETE CASCADE,
    company_id INTEGER NOT NULL CHECK (company_id > 0),
    revision BIGINT NOT NULL CHECK (revision > 0),
    policy JSONB NOT NULL,
    PRIMARY KEY (tenant_id, company_id)
);

-- Immutable validated company IVR activation; media contains only tenant-local content digest references.
CREATE TABLE IF NOT EXISTS fs_ivr (
    tenant_id VARCHAR(64) NOT NULL REFERENCES cell_tenants(tenant_id) ON DELETE CASCADE,
    company_id INTEGER NOT NULL CHECK (company_id > 0),
    revision BIGINT NOT NULL CHECK (revision > 0),
    policy JSONB NOT NULL,
    PRIMARY KEY (tenant_id, company_id)
);

-- Revision tombstones prevent a former assignment replaying its personal policy.
CREATE TABLE IF NOT EXISTS fs_extension_routing (
    tenant_id VARCHAR(64) NOT NULL REFERENCES cell_tenants(tenant_id) ON DELETE CASCADE,
    extension VARCHAR(16) NOT NULL,
    company_id INTEGER NOT NULL CHECK (company_id > 0),
    revision BIGINT NOT NULL CHECK (revision > 0),
    policy JSONB NOT NULL,
    cleared BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (tenant_id, extension)
);
