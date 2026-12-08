"""Run ownership and status beside the LangGraph checkpoints, inside one tenant database.

Memory for development/tests, Postgres in production. Release control state (the deployment identity and generation
draining) is not here: it holds no tenant content and lives in ``control.py``. This module also owns the operator
bootstrap of a tenant database's ``liwan_ai`` schema; the runtime only validates it.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol

from liwan_ai_service.contracts import AI_STATE_VERSION
from liwan_ai_service.control import StateCompatibilityError
from liwan_ai_service.knowledge import CREATE_KNOWLEDGE, KNOWLEDGE_TABLES, grant_knowledge_queue, require_vector
from liwan_ai_service.memory import CREATE_MEMORY, MEMORY_TABLES, grant_outbox
from liwan_ai_service.tenant_config import DEFAULT_RETENTION_DAYS

ACTIVE = ("running", "executing")  # a process holds the run: only its lease settles it
EXECUTING = "executing"  # a claimed write: it may already have run, so a stale one is never re-entered by claim or resume
DRAIN_ACTIVE = (*ACTIVE, "waiting_tool")  # the BFF is still answering an automatic read between two service streams
TENANT_LOCK = (184732, 2)  # operator-only session lock: serializes the tenant bootstrap and upgrade across processes


def is_stale(record: RunRecord, stale_after_seconds: float) -> bool:
    return record.updated_at < datetime.now(UTC) - timedelta(seconds=stale_after_seconds)


def new_lease() -> str:
    return secrets.token_hex(16)


@dataclass
class RunRecord:
    run_id: str
    user_ref: str
    status: str = "running"
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    lease: str | None = None
    pending_call_id: str | None = None
    title: str | None = None
    title_locked: bool = False  # true once the user renamed the conversation: the AI never overwrites it
    archived_at: datetime | None = None


class RunStore(Protocol):
    async def activity(self) -> dict[str, int]:
        """This tenant's active leases, including unresolved claimed writes; never age them out for retirement."""
        ...
    async def create(self, run_id: str, user_ref: str, title: str | None = None) -> RunRecord | None:
        """Start the run ``run_id`` (chosen by the caller); None when a run with that id already exists."""
        ...
    async def get(self, run_id: str) -> RunRecord | None: ...
    async def list_for_owner(self, user_ref: str, limit: int = 50, *, archived: bool = False) -> list[RunRecord]:
        """The owner's active runs (or, with ``archived``, only the archived ones), most recently updated first; never another user's."""
        ...
    async def set_generated_title(self, run_id: str, title: str) -> bool:
        """Title the run unless the user renamed it; True when the title was written. Touches neither the status nor the lease."""
        ...
    async def update_meta(self, run_id: str, *, title: str | None = None, archived: bool | None = None) -> RunRecord | None:
        """Apply a user's rename (which locks the title) and/or archive flag; returns the run, or None when it is gone.

        Touches neither the status, the lease nor ``updated_at``: archiving a run that is still executing leaves it settle normally.
        """
        ...
    async def acquire(
        self, run_id: str, allowed: tuple[str, ...], *, stale_after_seconds: float, pending_call_id: str | None = None, to_status: str = "running",
        takeover: tuple[str, ...] = ("running",),
    ) -> str | None:
        """Atomically move the run to ``to_status`` ('running', or 'executing' for a claim) and return its new lease, or None.

        A run in one of ``allowed`` qualifies (for a resume or claim only while ``pending_call_id`` is still its pending call), except an
        'executing' run not updated for ``stale_after_seconds``: its write may already have run, so only a caller that lists 'executing'
        in ``takeover`` (a new user message, which settles the unknown result) can take it. A run in ``takeover`` not updated for
        ``stale_after_seconds`` (its process is gone) qualifies too; the caller decides from the checkpoint what a stale run may do.
        """
        ...
    async def finish(self, run_id: str, status: str, lease: str | None, pending_call_id: str | None = None) -> None:
        """Record the settled status (and the pending call of a waiting run); only the lease holder of a 'running' or 'executing' run changes it."""
        ...
    async def delete_runs_of(self, user_ref: str) -> list[str]:
        """Every run of one user, with its checkpoints: a leaver's conversations once their retention has passed."""
        ...
    async def delete_older_than(self, days: int) -> list[str]:
        """Delete runs (and checkpoints) not updated for ``days`` days (at least 1); returns their ids."""
        ...


def _require_window(days: int) -> None:
    if days < 1:
        msg = "retention window must be at least 1 day"
        raise ValueError(msg)


class MemoryRunStore:
    def __init__(self) -> None:
        self.records: dict[str, RunRecord] = {}
        self._lock = asyncio.Lock()

    async def activity(self) -> dict[str, int]:
        return {status: sum(record.status == status for record in self.records.values()) for status in DRAIN_ACTIVE}

    async def create(self, run_id: str, user_ref: str, title: str | None = None) -> RunRecord | None:
        if run_id in self.records:
            return None
        record = RunRecord(run_id, user_ref, lease=new_lease(), title=title)
        self.records[run_id] = record
        return record

    async def get(self, run_id: str) -> RunRecord | None:
        return self.records.get(run_id)

    async def list_for_owner(self, user_ref: str, limit: int = 50, *, archived: bool = False) -> list[RunRecord]:
        owned = [
            record for record in self.records.values()
            if record.user_ref == user_ref and (record.archived_at is not None) == archived
        ]
        return sorted(owned, key=lambda record: record.updated_at, reverse=True)[:limit]

    async def set_generated_title(self, run_id: str, title: str) -> bool:
        record = self.records.get(run_id)
        if record is None or record.title_locked:
            return False
        record.title = title
        return True

    async def update_meta(self, run_id: str, *, title: str | None = None, archived: bool | None = None) -> RunRecord | None:
        record = self.records.get(run_id)
        if record is None:
            return None
        if title is not None:
            record.title, record.title_locked = title, True
        if archived is not None:
            record.archived_at = (record.archived_at or datetime.now(UTC)) if archived else None
        return record

    async def acquire(
        self, run_id: str, allowed: tuple[str, ...], *, stale_after_seconds: float, pending_call_id: str | None = None, to_status: str = "running",
        takeover: tuple[str, ...] = ("running",),
    ) -> str | None:
        async with self._lock:
            record = self.records.get(run_id)
            if record is None:
                return None
            stale = is_stale(record, stale_after_seconds)
            allowed_now = record.status in allowed and (pending_call_id is None or record.pending_call_id == pending_call_id)
            if record.status == EXECUTING and stale:
                allowed_now = False
            if not (allowed_now or (stale and record.status in takeover)):
                return None
            record.status, record.updated_at, record.lease = to_status, datetime.now(UTC), new_lease()
            return record.lease

    async def finish(self, run_id: str, status: str, lease: str | None, pending_call_id: str | None = None) -> None:
        async with self._lock:
            record = self.records.get(run_id)
            if record is not None and record.status in ACTIVE and record.lease == lease:
                record.status, record.pending_call_id, record.updated_at = status, pending_call_id, datetime.now(UTC)

    async def delete_runs_of(self, user_ref: str) -> list[str]:
        gone = [run_id for run_id, record in self.records.items() if record.user_ref == user_ref]
        for run_id in gone:
            del self.records[run_id]
        return gone

    async def delete_older_than(self, days: int) -> list[str]:
        _require_window(days)
        cutoff = datetime.now(UTC) - timedelta(days=days)
        gone = [run_id for run_id, record in self.records.items() if record.updated_at < cutoff]
        for run_id in gone:
            del self.records[run_id]
        return gone


CREATE_RUNS = (
    """
CREATE TABLE IF NOT EXISTS ai_runs (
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
    "CREATE INDEX IF NOT EXISTS ai_runs_updated_at ON ai_runs (updated_at)",
    "CREATE INDEX IF NOT EXISTS ai_runs_owner_updated_at ON ai_runs (user_ref, updated_at DESC)",
)
CREATE_TENANT_SCHEMA = (
    # The tenant's own AI configuration (tenant_config.py): the run retention window, and its provider key encrypted
    # with pgcrypto. The key columns are all set or all empty; ``key_base_url`` is the generic provider's endpoint, set only with a key.
    "CREATE TABLE IF NOT EXISTS ai_tenant_config (singleton BOOLEAN PRIMARY KEY DEFAULT true CHECK (singleton),"
    " retention_days INTEGER NOT NULL CHECK (retention_days BETWEEN 1 AND 365),"
    " key_provider TEXT, key_model TEXT, key_ciphertext BYTEA, key_id TEXT, key_last4 TEXT, key_updated_at TIMESTAMPTZ, key_base_url TEXT,"
    " leaver_retention_days INTEGER NOT NULL DEFAULT 30 CHECK (leaver_retention_days BETWEEN 0 AND 365),"
    " CHECK (num_nulls(key_provider, key_model, key_ciphertext, key_id, key_last4, key_updated_at) IN (0, 6)),"
    " CONSTRAINT ai_tenant_config_key_base_url_check CHECK (key_base_url IS NULL OR key_provider IS NOT NULL))",
    "INSERT INTO ai_tenant_config (retention_days) VALUES (%(retention_days)s) ON CONFLICT (singleton) DO NOTHING",
    "CREATE TABLE ai_tenant_schema (singleton BOOLEAN PRIMARY KEY DEFAULT true CHECK (singleton),"
    " state_version TEXT NOT NULL, checkpoint_version INTEGER NOT NULL, schema_version INTEGER NOT NULL)",
)
INSERT_TENANT_SCHEMA = "INSERT INTO ai_tenant_schema (state_version, checkpoint_version, schema_version) VALUES (%s, %s, %s)"
# Version 1 is the tenant schema as the release before versioning created it: every table of that release, and no
# ``schema_version`` column. The CREATE statements always describe the current version; a schema created by an older
# release reaches it through SCHEMA_STEPS.
BASELINE_SCHEMA_VERSION = 1
# The forward steps in order, each a tuple of SQL statements: the step at index ``i`` brings version ``i + 1`` to
# ``i + 2``. A change to the CREATE statements lands together with the step that makes the same change to an existing schema.
SCHEMA_STEPS: tuple[tuple[str, ...], ...] = ()
LABEL_BASELINE = (
    f"ALTER TABLE ai_tenant_schema ADD COLUMN schema_version INTEGER NOT NULL DEFAULT {BASELINE_SCHEMA_VERSION}",
    "ALTER TABLE ai_tenant_schema ALTER COLUMN schema_version DROP DEFAULT",
)
SET_SCHEMA_VERSION = "UPDATE ai_tenant_schema SET schema_version = %s WHERE singleton"


def schema_version() -> int:
    """The tenant schema version this release creates and requires."""
    return BASELINE_SCHEMA_VERSION + len(SCHEMA_STEPS)


RUN_COLUMNS = "run_id, user_ref, status, created_at, updated_at, lease, pending_call_id, title, title_locked, archived_at"
_OLD_RUN_IDS = "SELECT run_id FROM ai_runs WHERE updated_at < now() - make_interval(days => %s) FOR UPDATE"
DELETE_USER_CHECKPOINTS = (
    "DELETE FROM checkpoint_writes WHERE thread_id IN (SELECT run_id FROM ai_runs WHERE user_ref = %s FOR UPDATE)",
    "DELETE FROM checkpoint_blobs WHERE thread_id IN (SELECT run_id FROM ai_runs WHERE user_ref = %s FOR UPDATE)",
    "DELETE FROM checkpoints WHERE thread_id IN (SELECT run_id FROM ai_runs WHERE user_ref = %s FOR UPDATE)",
)
DELETE_OLD_CHECKPOINTS = (
    "DELETE FROM checkpoint_writes WHERE thread_id IN (" + _OLD_RUN_IDS + ")",
    "DELETE FROM checkpoint_blobs WHERE thread_id IN (" + _OLD_RUN_IDS + ")",
    "DELETE FROM checkpoints WHERE thread_id IN (" + _OLD_RUN_IDS + ")",
)


class PostgresRunStore:
    def __init__(self, pool) -> None:
        self.pool = pool

    async def activity(self) -> dict[str, int]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(
                "SELECT status, count(*) FROM ai_runs WHERE status = ANY(%s) GROUP BY status", (list(DRAIN_ACTIVE),),
            )).fetchall()
        return {status: dict(rows).get(status, 0) for status in DRAIN_ACTIVE}

    async def setup(self) -> None:
        async with self.pool.connection() as conn:
            for statement in CREATE_RUNS:  # one statement per call: the pool prepares every query
                await conn.execute(statement)

    async def create(self, run_id: str, user_ref: str, title: str | None = None) -> RunRecord | None:
        record = RunRecord(run_id, user_ref, lease=new_lease(), title=title)
        async with self.pool.connection() as conn:
            row = await (await conn.execute(
                "INSERT INTO ai_runs (run_id, user_ref, status, created_at, updated_at, lease, title)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (run_id) DO NOTHING RETURNING run_id",
                (run_id, user_ref, record.status, record.created_at, record.updated_at, record.lease, title),
            )).fetchone()
        return record if row is not None else None

    async def get(self, run_id: str) -> RunRecord | None:
        async with self.pool.connection() as conn:
            row = await (await conn.execute(
                f"SELECT {RUN_COLUMNS} FROM ai_runs WHERE run_id = %s", (run_id,),
            )).fetchone()
        return RunRecord(*row) if row else None

    async def list_for_owner(self, user_ref: str, limit: int = 50, *, archived: bool = False) -> list[RunRecord]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(
                f"SELECT {RUN_COLUMNS} FROM ai_runs WHERE user_ref = %s AND (archived_at IS NOT NULL) = %s"
                " ORDER BY updated_at DESC LIMIT %s",
                (user_ref, archived, limit),
            )).fetchall()
        return [RunRecord(*row) for row in rows]

    async def set_generated_title(self, run_id: str, title: str) -> bool:
        async with self.pool.connection() as conn:
            row = await (await conn.execute(
                "UPDATE ai_runs SET title = %s WHERE run_id = %s AND NOT title_locked RETURNING run_id", (title, run_id),
            )).fetchone()
        return row is not None

    async def update_meta(self, run_id: str, *, title: str | None = None, archived: bool | None = None) -> RunRecord | None:
        async with self.pool.connection() as conn:
            row = await (await conn.execute(
                "UPDATE ai_runs SET title = COALESCE(%s::text, title), title_locked = title_locked OR %s::text IS NOT NULL,"
                " archived_at = CASE WHEN %s::boolean IS NULL THEN archived_at WHEN %s::boolean THEN COALESCE(archived_at, now()) END"
                f" WHERE run_id = %s RETURNING {RUN_COLUMNS}",
                (title, title, archived, archived, run_id),
            )).fetchone()
        return RunRecord(*row) if row else None

    async def acquire(
        self, run_id: str, allowed: tuple[str, ...], *, stale_after_seconds: float, pending_call_id: str | None = None, to_status: str = "running",
        takeover: tuple[str, ...] = ("running",),
    ) -> str | None:
        lease = new_lease()
        async with self.pool.connection() as conn:
            row = await (await conn.execute(
                "UPDATE ai_runs SET status = %s, lease = %s, updated_at = now() WHERE run_id = %s AND ("
                "(status = ANY(%s) AND (%s::text IS NULL OR pending_call_id = %s::text)"
                " AND NOT (status = %s AND updated_at < now() - make_interval(secs => %s)))"
                " OR (status = ANY(%s) AND updated_at < now() - make_interval(secs => %s))) RETURNING run_id",
                (to_status, lease, run_id, list(allowed), pending_call_id, pending_call_id, EXECUTING, float(stale_after_seconds),
                 list(takeover), float(stale_after_seconds)),
            )).fetchone()
        return lease if row else None

    async def finish(self, run_id: str, status: str, lease: str | None, pending_call_id: str | None = None) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                "UPDATE ai_runs SET status = %s, pending_call_id = %s, updated_at = now() WHERE run_id = %s AND status = ANY(%s) AND lease = %s",
                (status, pending_call_id, run_id, list(ACTIVE), lease),
            )

    async def delete_runs_of(self, user_ref: str) -> list[str]:
        async with self.pool.connection() as conn, conn.transaction():
            for statement in DELETE_USER_CHECKPOINTS:
                await conn.execute(statement, (user_ref,))
            rows = await (await conn.execute("DELETE FROM ai_runs WHERE user_ref = %s RETURNING run_id", (user_ref,))).fetchall()
        return [row[0] for row in rows]

    async def delete_older_than(self, days: int) -> list[str]:
        _require_window(days)
        async with self.pool.connection() as conn, conn.transaction():
            # Lock the old rows first so a run resumed meanwhile blocks, then finds itself gone (409) instead of losing checkpoints alone.
            for statement in DELETE_OLD_CHECKPOINTS:
                await conn.execute(statement, (days,))
            rows = await (await conn.execute(
                "DELETE FROM ai_runs WHERE updated_at < now() - make_interval(days => %s) RETURNING run_id", (days,),
            )).fetchall()
        return [row[0] for row in rows]


TENANT_TABLES = (
    "ai_runs", "checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations", "ai_tenant_config",
    *MEMORY_TABLES, *KNOWLEDGE_TABLES, "ai_tenant_schema",
)  # the version marker last: it is written last


TENANT_TABLES_QUERY = (
    "SELECT to_regclass('ai_runs'), to_regclass('checkpoints'), to_regclass('checkpoint_blobs'), to_regclass('checkpoint_writes'),"
    " to_regclass('checkpoint_migrations'), to_regclass('ai_tenant_config'), to_regclass('ai_memory'), to_regclass('ai_outbox'),"
    " to_regclass('ai_leavers'), to_regclass('ai_knowledge_queue'), to_regclass('ai_knowledge_chunk'), to_regclass('ai_tenant_schema')"
)  # the tables of TENANT_TABLES, in its order


# How ``format_type`` names each type the tenant DDL declares; a type missing here fails at import, never at runtime.
CATALOG_TYPES = {
    "bigint": "bigint", "bigserial": "bigint", "boolean": "boolean", "bytea": "bytea", "integer": "integer",
    "jsonb": "jsonb", "text": "text", "timestamptz": "timestamp with time zone", "vector": "vector",
}
TABLE_CONSTRAINTS = frozenset({"CHECK", "CONSTRAINT", "PRIMARY", "UNIQUE", "FOREIGN", "EXCLUDE"})
CREATE_TABLE = re.compile(r"CREATE TABLE (?:IF NOT EXISTS )?(\w+) \(", re.IGNORECASE)


def _top_level_items(body: str) -> list[str]:
    """``body`` split on the commas outside parentheses and string literals."""
    items, depth, quoted, start = [], 0, False, 0
    for index, char in enumerate(body):
        if char == "'":
            quoted = not quoted
        elif quoted:
            continue
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            items.append(body[start:index])
            start = index + 1
    items.append(body[start:])
    return [item.strip() for item in items]


def _outside_parentheses(text: str) -> str:
    kept, depth = [], 0
    for char in text:
        depth += char == "("
        if depth == 0:
            kept.append(char)
        depth -= char == ")"
    return "".join(kept)


def _table_body(statement: str, opened: int) -> str:
    """The text between the parenthesis at ``opened - 1`` and its matching close."""
    depth, quoted = 1, False
    for index in range(opened, len(statement)):
        char = statement[index]
        if char == "'":
            quoted = not quoted
        elif not quoted and char in "()":
            depth += 1 if char == "(" else -1
            if depth == 0:
                return statement[opened:index]
    msg = f"unbalanced CREATE TABLE: {statement[:60]}"
    raise ValueError(msg)


def defined_columns(statements: tuple[str, ...]) -> dict[str, frozenset[tuple[str, str, bool]]]:
    """``{table: {(column, catalog type, not null)}}`` read from the CREATE TABLE statements: the one schema definition."""
    tables: dict[str, frozenset[tuple[str, str, bool]]] = {}
    for statement in statements:
        match = CREATE_TABLE.search(statement)
        if not match:
            continue
        columns: dict[str, tuple[str, bool]] = {}
        primary_key: set[str] = set()
        for item in _top_level_items(_table_body(statement, match.end())):
            words = item.split()
            if words[0].upper() in TABLE_CONSTRAINTS:
                if words[0].upper() == "PRIMARY":
                    primary_key.update(name.strip() for name in item[item.index("(") + 1:item.rindex(")")].split(","))
                continue
            declared = _outside_parentheses(item).upper()  # a CHECK's own "IS NOT NULL" never marks the column
            columns[words[0]] = (CATALOG_TYPES[words[1].lower()], "NOT NULL" in declared or "PRIMARY KEY" in declared)
        tables[match.group(1)] = frozenset(
            (name, kind, not_null or name in primary_key) for name, (kind, not_null) in columns.items()
        )
    return tables


TENANT_COLUMNS = defined_columns((*CREATE_RUNS, *CREATE_TENANT_SCHEMA, *CREATE_MEMORY, *CREATE_KNOWLEDGE))
TENANT_COLUMNS_QUERY = (
    "SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull FROM pg_attribute a"
    " JOIN pg_class c ON c.oid = a.attrelid"
    " WHERE c.relnamespace = current_schema()::regnamespace AND c.relname = ANY(%s) AND a.attnum > 0 AND NOT a.attisdropped"
)


# Every column of the service's own tables (all named ``ai_*``), as TENANT_COLUMNS_QUERY reads them.
OWN_COLUMNS_QUERY = (
    "SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull FROM pg_attribute a"
    " JOIN pg_class c ON c.oid = a.attrelid"
    " WHERE c.relnamespace = current_schema()::regnamespace AND c.relkind = 'r' AND left(c.relname, 3) = 'ai_'"
    " AND a.attnum > 0 AND NOT a.attisdropped"
)
# columns_fingerprint of the version 1 schema: what an unversioned schema must equal to be labelled version 1.
BASELINE_COLUMNS_SHA256 = "4c3e77a0828faff6815b62c57946ce69fad409ded2edf30b38cfe3087201f0a0"
SCHEMA_VERSION_COLUMN = (
    "SELECT 1 FROM pg_attribute"
    " WHERE attrelid = to_regclass('ai_tenant_schema') AND attname = 'schema_version' AND NOT attisdropped"
)


def columns_fingerprint(rows: list[tuple[str, str, str, bool]]) -> str:
    """One digest of ``(table, column, catalog type, not null)`` rows, whatever their order."""
    lines = sorted(f"{table}.{column} {kind} {'not null' if not_null else 'null'}" for table, column, kind, not_null in rows)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def _incompatible(found: int | None, detail: str) -> StateCompatibilityError:
    label = "is unversioned" if found is None else f"is at version {found}"
    return StateCompatibilityError(
        f"ai_state_incompatible: the tenant schema {label} and this release expects version {schema_version()}: {detail}"
    )


async def stored_schema_version(conn) -> int | None:
    """The version the tenant schema is labelled with; None for a schema created before versioning."""
    if not await (await conn.execute(SCHEMA_VERSION_COLUMN)).fetchone():
        return None
    row = await (await conn.execute("SELECT schema_version FROM ai_tenant_schema WHERE singleton")).fetchone()
    if not row:
        raise StateCompatibilityError("ai_state_incompatible: ai_tenant_schema holds no version row")
    return row[0]


async def _label_baseline(conn) -> None:
    """Label an unversioned schema as version 1, only when it is exactly the schema that release created."""
    rows = await (await conn.execute(OWN_COLUMNS_QUERY)).fetchall()
    if columns_fingerprint(rows) != BASELINE_COLUMNS_SHA256:
        raise _incompatible(None, f"its columns are not those of version {BASELINE_SCHEMA_VERSION}, so it cannot be upgraded")
    async with conn.transaction():
        for statement in LABEL_BASELINE:
            await conn.execute(statement)


async def _run_schema_steps(conn, found: int) -> None:
    """Bring a labelled schema forward one version at a time; a step and its version bump commit together."""
    if found < BASELINE_SCHEMA_VERSION:
        raise _incompatible(found, "no such version exists")
    for version in range(found + 1, schema_version() + 1):
        async with conn.transaction():
            for statement in SCHEMA_STEPS[version - BASELINE_SCHEMA_VERSION - 1]:
                await conn.execute(statement)
            await conn.execute(SET_SCHEMA_VERSION, (version,))


async def upgrade_tenant(conn) -> None:
    """Bring an existing tenant schema to this release's version; a schema already there is left untouched."""
    found = await stored_schema_version(conn)
    if found is None:
        await _label_baseline(conn)
        found = BASELINE_SCHEMA_VERSION
    await _run_schema_steps(conn, found)


async def _require_defined_columns(conn, found: int) -> None:
    """Refuse a schema whose columns differ from this release's definition (a hand edit, a step applied by hand)."""
    rows = await (await conn.execute(TENANT_COLUMNS_QUERY, (list(TENANT_COLUMNS),))).fetchall()
    actual: dict[str, set[tuple[str, str, bool]]] = {table: set() for table in TENANT_COLUMNS}
    for table, column, kind, not_null in rows:
        actual[table].add((column, kind, not_null))
    for table, expected in TENANT_COLUMNS.items():
        if actual[table] != expected:
            differing = sorted({column for column, *_ in actual[table] ^ expected})
            raise _incompatible(found, f"{table} columns differ ({', '.join(differing)})")


async def _tenant_tables(conn):
    return await (await conn.execute(TENANT_TABLES_QUERY)).fetchone()


async def create_tenant_tables(conn, retention_days: int) -> None:
    """The tenant schema at this release's version, created once; nothing here alters an existing table."""
    for statement in CREATE_TENANT_SCHEMA:
        await conn.execute(statement, {"retention_days": retention_days} if "%(" in statement else None)
    for statement in CREATE_MEMORY:
        await conn.execute(statement)
    await grant_outbox(conn)
    for statement in CREATE_KNOWLEDGE:
        await conn.execute(statement)
    await grant_knowledge_queue(conn)


async def validate_tenant(conn, checkpoint_version: int) -> None:
    """Refuse a tenant schema that the operator bootstrap never created, or one this runtime cannot use."""
    tables = await _tenant_tables(conn)
    if not tables or len(tables) != len(TENANT_TABLES) or not any(tables):
        raise StateCompatibilityError("ai_state_uninitialized")  # no AI state at all: a sweep may skip it
    if not all(tables):
        raise StateCompatibilityError("ai_state_incompatible")  # partial state (an incomplete restore) is never skipped
    await require_vector(conn)
    found = await stored_schema_version(conn)
    if found != schema_version():
        raise _incompatible(found, "run --initialize-tenant for this database")
    await _require_defined_columns(conn, found)
    version = await (await conn.execute("SELECT state_version, checkpoint_version FROM ai_tenant_schema WHERE singleton")).fetchone()
    migration = await (await conn.execute("SELECT max(v) FROM checkpoint_migrations")).fetchone()
    if (not version or len(version) != 2 or version != (AI_STATE_VERSION, checkpoint_version) or migration != (checkpoint_version,)):
        raise _incompatible(found, "its state or checkpoint version differs")


async def initialize_tenant(conninfo: str, retention_days: int = DEFAULT_RETENTION_DAYS) -> None:
    """Operator bootstrap of one tenant database's ``liwan_ai`` schema; ``conninfo`` already sets ``search_path``.

    Creates the schema at this release's version, or brings one an older release created forward step by step. It runs
    as the schema's owner, and a schema already at this version is only validated.
    ``retention_days`` is the run retention window the tenant starts with (``AI_RUN_RETENTION_DAYS`` from the CLI).
    """
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from psycopg_pool import AsyncConnectionPool

    checkpoint_version = len(AsyncPostgresSaver.MIGRATIONS) - 1
    pool = AsyncConnectionPool(conninfo, min_size=1, max_size=5, kwargs={"autocommit": True, "prepare_threshold": 0}, open=False)
    await pool.open()
    try:
        checkpointer = AsyncPostgresSaver(pool)
        async with pool.connection() as conn:
            await conn.execute(f"SELECT pg_advisory_lock({TENANT_LOCK[0]}, {TENANT_LOCK[1]})")
            try:
                await require_vector(conn)  # before any DDL: a schema without pgvector is not half-bootstrapped
                tables = await _tenant_tables(conn)
                if tables[-1]:  # the version marker is written last: a finished bootstrap is only brought forward
                    await upgrade_tenant(conn)
                else:
                    # Both setups are idempotent, so a bootstrap interrupted before the marker simply completes here.
                    await checkpointer.setup()
                    await PostgresRunStore(pool).setup()
                    async with conn.transaction():
                        await create_tenant_tables(conn, retention_days)
                        await conn.execute(INSERT_TENANT_SCHEMA, (AI_STATE_VERSION, checkpoint_version, schema_version()))
                await validate_tenant(conn, checkpoint_version)
            finally:
                await conn.execute(f"SELECT pg_advisory_unlock({TENANT_LOCK[0]}, {TENANT_LOCK[1]})")
    finally:
        await pool.close()


async def _initialize_control_from_env() -> None:
    from liwan_ai_service.control import open_control

    control = await open_control(_database_url(), initialize=True)
    await control.aclose()


async def _initialize_tenant_from_env(database: str) -> None:
    from liwan_ai_service.tenancy import DATABASE_NAME

    if not DATABASE_NAME.fullmatch(database):
        msg = "the tenant database must match ^[a-z][a-z0-9_]{0,62}$"
        raise ValueError(msg)
    import os

    from psycopg.conninfo import make_conninfo

    from liwan_ai_service.settings import bootstrap_retention_days

    conninfo = make_conninfo(_database_url(), dbname=database, options="-c search_path=liwan_ai")
    await initialize_tenant(conninfo, bootstrap_retention_days(os.environ))


def _database_url() -> str:
    import os

    database_url = os.environ.get("AI_DATABASE_URL")
    if not database_url or os.environ.get("AI_STATE_VERSION", AI_STATE_VERSION) != AI_STATE_VERSION:
        raise StateCompatibilityError("AI_DATABASE_URL and a compatible AI_STATE_VERSION are required")
    return database_url


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Operator bootstrap of the AI control state and bootstrap or upgrade of a tenant's state")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--initialize-control", action="store_true", help="create the release control tables in AI_DATABASE_URL")
    mode.add_argument("--initialize-tenant", metavar="DATABASE", help="create or upgrade schema liwan_ai's tables in one tenant database")
    args = parser.parse_args()
    try:
        if args.initialize_control:
            asyncio.run(_initialize_control_from_env())
        else:
            asyncio.run(_initialize_tenant_from_env(args.initialize_tenant))
    except StateCompatibilityError as error:
        # This service builds the text from versions, table and column names only, so the operator sees why it refused.
        parser.exit(1, f"AI initialization failed: {error}\n")
    except Exception as error:
        # Never print a connection exception's text; it can include the database credential.
        parser.exit(1, f"AI initialization failed: {type(error).__name__}\n")
