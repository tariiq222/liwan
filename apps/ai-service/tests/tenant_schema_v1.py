"""The tenant schema exactly as the last release before schema versioning created it: version 1, no version marker.

Frozen on purpose. The service's CREATE statements move on with every schema step; this copy never changes, so the
upgrade tests always start from what a tenant of that release really holds.
"""
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg_pool import AsyncConnectionPool

STATEMENTS = (
    """
CREATE TABLE ai_runs (
    run_id TEXT PRIMARY KEY,
    user_ref TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    lease TEXT,
    pending_call_id TEXT,
    title TEXT,
    title_locked BOOLEAN NOT NULL DEFAULT false,
    archived_at TIMESTAMPTZ
)
""",
    "CREATE INDEX ai_runs_updated_at ON ai_runs (updated_at)",
    "CREATE INDEX ai_runs_owner_updated_at ON ai_runs (user_ref, updated_at DESC)",
    "CREATE TABLE ai_tenant_config (singleton BOOLEAN PRIMARY KEY DEFAULT true CHECK (singleton),"
    " retention_days INTEGER NOT NULL CHECK (retention_days BETWEEN 1 AND 365),"
    " key_provider TEXT, key_model TEXT, key_ciphertext BYTEA, key_id TEXT, key_last4 TEXT, key_updated_at TIMESTAMPTZ, key_base_url TEXT,"
    " leaver_retention_days INTEGER NOT NULL DEFAULT 30 CHECK (leaver_retention_days BETWEEN 0 AND 365),"
    " CHECK (num_nulls(key_provider, key_model, key_ciphertext, key_id, key_last4, key_updated_at) IN (0, 6)),"
    " CONSTRAINT ai_tenant_config_key_base_url_check CHECK (key_base_url IS NULL OR key_provider IS NOT NULL))",
    "INSERT INTO ai_tenant_config (retention_days) VALUES (30)",
    "CREATE TABLE ai_memory (id BIGSERIAL PRIMARY KEY,"
    " scope TEXT NOT NULL CHECK (scope IN ('user', 'company')), owner TEXT NOT NULL,"
    " content TEXT NOT NULL CHECK (char_length(content) BETWEEN 1 AND 300),"
    " status TEXT NOT NULL CHECK (status IN ('active', 'proposed', 'approved')), proposed_by TEXT,"
    " created_at TIMESTAMPTZ NOT NULL DEFAULT now(),"
    " CHECK ((scope = 'user') = (status = 'active')), CHECK ((status = 'proposed') = (proposed_by IS NOT NULL) OR status = 'approved'))",
    "CREATE INDEX ai_memory_scope_owner ON ai_memory (scope, owner, id)",
    "CREATE TABLE ai_outbox (id BIGSERIAL PRIMARY KEY,"
    " kind TEXT NOT NULL CHECK (kind IN ('user_deactivated', 'user_reactivated')),"
    " user_ref TEXT NOT NULL CHECK (user_ref ~ '^[1-9][0-9]{0,18}$'), created_at TIMESTAMPTZ NOT NULL DEFAULT now())",
    "CREATE TABLE ai_leavers (user_ref TEXT PRIMARY KEY, deactivated_at TIMESTAMPTZ NOT NULL,"
    " swept BOOLEAN NOT NULL DEFAULT false)",
    """
CREATE FUNCTION ai_knowledge_chunks_ok(chunks jsonb) RETURNS boolean LANGUAGE sql IMMUTABLE AS $check$
SELECT CASE WHEN jsonb_typeof(chunks) = 'array' THEN
    jsonb_array_length(chunks) BETWEEN 1 AND 20
    AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(chunks) AS chunk
                    WHERE jsonb_typeof(chunk) <> 'string' OR char_length(chunk #>> '{}') NOT BETWEEN 1 AND 2000)
ELSE false END
$check$
""",
    "CREATE TABLE ai_knowledge_queue (id BIGSERIAL PRIMARY KEY,"
    " kind TEXT NOT NULL CHECK (kind IN ('upsert', 'delete', 'reset')),"
    " model TEXT, res_id BIGINT, company_id BIGINT, chunks JSONB,"
    " created_at TIMESTAMPTZ NOT NULL DEFAULT now(),"
    " CHECK (kind <> 'reset' OR (model IS NULL AND res_id IS NULL AND chunks IS NULL)),"
    " CHECK (kind <> 'delete' OR (model IS NOT NULL AND res_id IS NOT NULL AND chunks IS NULL)),"
    " CHECK (kind <> 'upsert' OR (model IS NOT NULL AND res_id IS NOT NULL AND company_id IS NOT NULL"
    " AND chunks IS NOT NULL AND ai_knowledge_chunks_ok(chunks))))",
    "CREATE TABLE ai_knowledge_chunk (model TEXT NOT NULL, res_id BIGINT NOT NULL, company_id BIGINT NOT NULL,"
    " chunk_no INTEGER NOT NULL CHECK (chunk_no >= 0), embed_model TEXT NOT NULL, embedding vector NOT NULL,"
    " PRIMARY KEY (model, res_id, chunk_no))",
    "CREATE INDEX ai_knowledge_chunk_company ON ai_knowledge_chunk (company_id)",
    "CREATE TABLE ai_tenant_schema (singleton BOOLEAN PRIMARY KEY DEFAULT true CHECK (singleton),"
    " state_version TEXT NOT NULL, checkpoint_version INTEGER NOT NULL)",
)
INSERT_MARKER = "INSERT INTO ai_tenant_schema (state_version, checkpoint_version) VALUES ('1', %s)"


async def create_version_1_tenant(conninfo: str) -> None:
    """Build that release's finished tenant schema on a connection whose ``search_path`` is the empty tenant schema."""
    pool = AsyncConnectionPool(conninfo, min_size=1, max_size=2, kwargs={"autocommit": True, "prepare_threshold": 0}, open=False)
    await pool.open()
    try:
        await AsyncPostgresSaver(pool).setup()
        async with pool.connection() as conn, conn.transaction():
            for statement in STATEMENTS:
                await conn.execute(statement)
            await conn.execute(INSERT_MARKER, (len(AsyncPostgresSaver.MIGRATIONS) - 1,))
    finally:
        await pool.close()
