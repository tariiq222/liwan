-- Asterisk 22 PJSIP realtime tables for one company's telephony package (pbx-db / telephony_pbx).
-- Loaded once by Postgres on fresh volume initialization (/docker-entrypoint-initdb.d/01-schema.sql).
-- Yes/no columns use VARCHAR(8) rather than PostgreSQL enums so Asterisk res_config_pgsql writes
-- 'yes'/'no' cleanly without custom type coupling. ps_endpoints.auth is VARCHAR(200) to hold
-- comma-separated overlap auth IDs during per-session password rotation.

CREATE TABLE IF NOT EXISTS ps_aors (
    id VARCHAR(80) PRIMARY KEY,
    max_contacts INTEGER,
    remove_existing VARCHAR(8),
    default_expiration INTEGER,
    maximum_expiration INTEGER,
    minimum_expiration INTEGER,
    contact VARCHAR(512),
    qualify_frequency INTEGER
);

CREATE TABLE IF NOT EXISTS ps_auths (
    id VARCHAR(80) PRIMARY KEY,
    auth_type VARCHAR(40),
    username VARCHAR(80),
    password VARCHAR(128),
    realm VARCHAR(80),
    nonce_lifetime INTEGER
);

CREATE TABLE IF NOT EXISTS ps_endpoints (
    id VARCHAR(80) PRIMARY KEY,
    transport VARCHAR(64),
    aors VARCHAR(200),
    auth VARCHAR(200),
    outbound_auth VARCHAR(200),
    context VARCHAR(64),
    disallow VARCHAR(200),
    allow VARCHAR(200),
    direct_media VARCHAR(8),
    rtp_symmetric VARCHAR(8),
    force_rport VARCHAR(8),
    rewrite_contact VARCHAR(8),
    webrtc VARCHAR(8),
    dtls_auto_generate_cert VARCHAR(8),
    ice_support VARCHAR(8),
    media_encryption VARCHAR(40),
    use_avpf VARCHAR(8),
    media_use_received_transport VARCHAR(8),
    rtcp_mux VARCHAR(8),
    dtmf_mode VARCHAR(40),
    device_state_busy_at INTEGER,
    allow_transfer VARCHAR(8),
    from_user VARCHAR(80),
    from_domain VARCHAR(255),
    contact_user VARCHAR(80),
    callerid VARCHAR(128),
    identify_by VARCHAR(80),
    -- Read by the stock res_pjsip_mwi, whose load filters ps_endpoints by this column; no endpoint here has a mailbox.
    mailboxes TEXT
);

CREATE TABLE IF NOT EXISTS ps_endpoint_id_ips (
    id VARCHAR(80) PRIMARY KEY,
    endpoint VARCHAR(80) NOT NULL,
    match VARCHAR(255) NOT NULL
);

CREATE TABLE IF NOT EXISTS ps_registrations (
    id VARCHAR(80) PRIMARY KEY,
    transport VARCHAR(64),
    outbound_auth VARCHAR(80),
    server_uri VARCHAR(512),
    client_uri VARCHAR(512),
    contact_user VARCHAR(80),
    retry_interval INTEGER,
    forbidden_retry_interval INTEGER,
    expiration INTEGER,
    line VARCHAR(8),
    endpoint VARCHAR(80)
);

-- The company's recording policy: one row, written by pbx-agent when a manager saves the settings, read by the
-- dialplan through extconfig ([settings]) on every call. `id` is fixed so a push is always an update and the table
-- can never hold a second, contradicting policy. Seeded `off`, so a package whose policy was never set records
-- nothing; the dialplan treats an empty lookup the same way.
CREATE TABLE IF NOT EXISTS liwan_recording_config (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    policy TEXT NOT NULL CHECK (policy IN ('always', 'off')),
    announce BOOLEAN NOT NULL
);

INSERT INTO liwan_recording_config (id, policy, announce) VALUES (1, 'off', TRUE) ON CONFLICT (id) DO NOTHING;

-- Inbound DID-to-extension routing table populated by pbx-agent when lines are synced from Odoo.
CREATE TABLE IF NOT EXISTS liwan_inbound_routes (
    did VARCHAR(32) PRIMARY KEY,
    line_id INTEGER NOT NULL,
    target_extension VARCHAR(16) NOT NULL
);

-- Default outbound line configuration (single row, id = 1), written by pbx-agent and read by [dial-outbound].
CREATE TABLE IF NOT EXISTS liwan_outbound_config (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    endpoint VARCHAR(80) NOT NULL,
    caller_id VARCHAR(32),
    dial_prefix VARCHAR(16),
    max_concurrent INTEGER
);
