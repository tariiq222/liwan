-- Multi-tenant FreeSWITCH cell configuration schema (cell-db / telephony_cell).
-- Loaded once by PostgreSQL on fresh volume initialization (/docker-entrypoint-initdb.d/01-schema.sql).
-- Design D2 (2026-12-08): every row is strictly scoped to tenant_id (isolated SIP domain <-> Odoo database).
-- Call reconciliation uses mod_json_cdr files under /usr/local/freeswitch/log/json_cdr, not a cell-db table.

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
    PRIMARY KEY (tenant_id, line_id)
);

CREATE TABLE IF NOT EXISTS fs_inbound_routes (
    tenant_id VARCHAR(64) NOT NULL REFERENCES cell_tenants(tenant_id) ON DELETE CASCADE,
    did VARCHAR(32) NOT NULL,
    line_id INTEGER NOT NULL,
    target_extension VARCHAR(16) NOT NULL,
    PRIMARY KEY (tenant_id, did)
);

-- Per-tenant recording policy snapshot (design 4.4): read atomically by pbx-agent on mod_xml_curl dialplan requests.
-- Missing row or unreachable cell-db fails closed and records nothing.
CREATE TABLE IF NOT EXISTS fs_recording_config (
    tenant_id VARCHAR(64) PRIMARY KEY REFERENCES cell_tenants(tenant_id) ON DELETE CASCADE,
    policy TEXT NOT NULL CHECK (policy IN ('always', 'off')),
    announce BOOLEAN NOT NULL
);
