// The one read-only snapshot the export runs in, and the proofs it makes before it reads a row: every table and column of
// the database is declared, the schema is the version the registry was written for, and the role can read what it needs.
import { Client, type QueryResult } from 'pg'
import { ArchiveAbort, compareText } from './canonical.js'
import { ANCHOR_TABLES, NOT_BILLING, PG_TYPES, SCHEMA_VERSION, TABLES, type Col, type TableSpec } from './registry.js'

/** Called with every statement before it is sent; a test uses it to see the order of statements and to act between them. */
export type QueryHook = (sql: string) => void | Promise<void>

export class Snapshot {
  private constructor(readonly client: Client, private readonly hook?: QueryHook) {}

  /** Connects and opens `REPEATABLE READ READ ONLY` as the first statement; every later read sees the one snapshot. */
  static async open(url: string, hook?: QueryHook): Promise<Snapshot> {
    const client = new Client({ connectionString: url, application_name: 'liwan-billing-archive' })
    await client.connect()
    const snapshot = new Snapshot(client, hook)
    try {
      await snapshot.query('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
      // The archive's own values: text is read in UTC and ISO forms whatever the role or server defaults are, and no statement times out.
      for (const setting of ["TimeZone = 'UTC'", "DateStyle = 'ISO'", "IntervalStyle = 'iso_8601'", "bytea_output = 'hex'", 'extra_float_digits = 3', 'statement_timeout = 0'])
        await snapshot.query(`SET LOCAL ${setting}`)
    } catch (error) { await client.end().catch(() => undefined); throw error }
    return snapshot
  }

  async query(sql: string, params?: unknown[]): Promise<QueryResult<Record<string, any>>> {
    await this.hook?.(sql)
    return this.client.query(sql, params)
  }
  async rows(sql: string, params?: unknown[]): Promise<Record<string, string | null>[]> { return (await this.query(sql, params)).rows }

  /** Streams a query in batches through a cursor of the snapshot (the rows are never all in memory). */
  async *cursor(sql: string, batch = 500): AsyncGenerator<Record<string, string | null>[]> {
    await this.query(`DECLARE billing_archive_cursor NO SCROLL CURSOR FOR ${sql}`)
    let failure: unknown
    try {
      for (;;) {
        const rows = await this.rows(`FETCH FORWARD ${batch} FROM billing_archive_cursor`)
        if (!rows.length) return
        yield rows
      }
    } catch (error) { failure = error; throw error } finally {
      // After a failed FETCH the transaction is aborted and CLOSE fails too: that second error must not replace the first (the real one).
      try { await this.query('CLOSE billing_archive_cursor') } catch (error) { if (failure === undefined) throw error }
    }
  }

  async close(): Promise<void> {
    try { await this.client.query('ROLLBACK') } finally { await this.client.end() }
  }
}

export type SourceFacts = { current_database: string; server_version: string; server_address: string | null; server_port: string | null; snapshot: string; transaction_time: string; restored_at: string | null }

/** Takes the snapshot's first read and returns what identifies it. `restored_at` is read only when the role may (a marker of a restored copy). */
export async function sourceFacts(snapshot: Snapshot): Promise<SourceFacts> {
  const base = (await snapshot.rows(`SELECT pg_current_snapshot()::text AS snapshot, current_database() AS current_database, current_setting('server_version') AS server_version,
    inet_server_addr()::text AS server_address, inet_server_port()::text AS server_port,
    to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS transaction_time,
    has_column_privilege(current_user, 'control_plane_state', 'restored_at', 'SELECT')::text AS can_read_restore`))[0]!
  let restored_at: string | null = null
  if (base.can_read_restore === 'true')
    restored_at = (await snapshot.rows(`SELECT to_char(restored_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS restored_at FROM control_plane_state LIMIT 1`))[0]?.restored_at ?? null
  return { current_database: base.current_database!, server_version: base.server_version!, server_address: base.server_address, server_port: base.server_port,
    snapshot: base.snapshot!, transaction_time: base.transaction_time!, restored_at }
}

const declared = new Map<string, 'archived' | 'not_billing'>([...TABLES.map(t => [t.name, 'archived'] as const), ...NOT_BILLING.map(t => [t.name, 'not_billing'] as const)])

/** The relations of every user schema, read from pg_class (not information_schema, which hides what the role cannot access). */
async function relations(snapshot: Snapshot): Promise<{ schema: string; name: string; kind: string }[]> {
  return (await snapshot.rows(`SELECT n.nspname AS schema, c.relname AS name, c.relkind::text AS kind FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f') AND n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg\\_toast%' AND n.nspname NOT LIKE 'pg\\_temp\\_%'
    ORDER BY 1, 2`)) as { schema: string; name: string; kind: string }[]
}

export type Coverage = { externalReferences: { table: string; column: string; to: string }[] }

/**
 * The coverage proof. Aborts, naming the table or column, when: a relation is in neither the archived nor the not_billing list;
 * an archived column is neither emitted nor withheld (or one of the registry does not exist, or sits on another type);
 * the schema is not the registry's version; a not_billing table points at an archived one; or the role cannot read a column it needs.
 */
export async function proveCoverage(snapshot: Snapshot): Promise<Coverage> {
  const found = await relations(snapshot)
  const undeclared = found.filter(r => r.schema !== 'public' || !declared.has(r.name))
  if (undeclared.length) throw new ArchiveAbort(`undeclared relation: ${undeclared.map(r => (r.schema === 'public' ? r.name : `${r.schema}.${r.name}`)).join(', ')}`)
  const present = new Set(found.map(r => r.name))
  const missing = [...declared.keys()].filter(name => !present.has(name))
  if (missing.length) throw new ArchiveAbort(`declared relation missing from the database: ${missing.join(', ')}`)

  const version = Number((await snapshot.rows('SELECT max(version)::text AS version FROM schema_migrations'))[0]?.version)
  if (version !== SCHEMA_VERSION) throw new ArchiveAbort(`schema version ${version} is not the registry's ${SCHEMA_VERSION}`)

  const spec = TABLES.filter(t => t.kind !== 'sequence')
  const columns = await snapshot.rows(`SELECT c.relname AS "table", a.attname AS "column", format_type(a.atttypid, a.atttypmod) AS type FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND a.attnum > 0 AND NOT a.attisdropped AND c.relname = ANY($1) ORDER BY 1, a.attnum`,
  [spec.map(t => t.name)])
  for (const table of spec) {
    const real = new Map(columns.filter(c => c.table === table.name).map(c => [c.column!, c.type!]))
    const known = new Set([...table.columns.filter(c => !c.sql || real.has(c.name)).map(c => c.name), ...table.withheld.map(w => w.column.split('.')[0]!)])
    const unknown = [...real.keys()].filter(column => !known.has(column))
    if (unknown.length) throw new ArchiveAbort(`undeclared column: ${unknown.map(c => `${table.name}.${c}`).join(', ')}`)
    for (const col of table.columns) {
      const type = real.get(col.name)
      if (type === undefined) { if (col.sql) continue; throw new ArchiveAbort(`registry column ${table.name}.${col.name} does not exist`) }
      if (!PG_TYPES[col.type].test(type)) throw new ArchiveAbort(`${table.name}.${col.name} is ${type}, not the registered ${col.type}`)
    }
    for (const w of table.withheld) { const column = w.column.split('.')[0]!; if (!real.has(column)) throw new ArchiveAbort(`withheld column ${table.name}.${column} does not exist`) }
  }

  const foreign = await snapshot.rows(`SELECT (SELECT relname FROM pg_class WHERE oid = conrelid) AS "from", (SELECT relname FROM pg_class WHERE oid = confrelid) AS "to",
    (SELECT attname FROM pg_attribute WHERE attrelid = conrelid AND attnum = conkey[1]) AS "column" FROM pg_constraint WHERE contype = 'f' ORDER BY 1, 2, 3`)
  const archived = new Set(TABLES.map(t => t.name))
  const crossing = foreign.filter(fk => declared.get(fk.from!) === 'not_billing' && archived.has(fk.to!) && !ANCHOR_TABLES.includes(fk.to!))
  if (crossing.length) throw new ArchiveAbort(`a table outside the archive points at an archived one: ${crossing.map(fk => `${fk.from}.${fk.column} -> ${fk.to}`).join(', ')}`)
  return { externalReferences: foreign.filter(fk => archived.has(fk.from!) && declared.get(fk.to!) === 'not_billing').map(fk => ({ table: fk.from!, column: fk.column!, to: fk.to! })) }
}

/** The pairs a column needs SELECT on. A plain column needs itself; a derived one lists what its expression reads. */
export const needsOf = (table: TableSpec, col: Col): [string, string][] => col.needs ?? [[table.name, col.name]]

/**
 * The columns the role cannot read. A derived column with a fallback is not an error: the fallback runs and the anomaly kind is returned.
 * Anything else the role lacks aborts naming table.column.
 */
export async function proveReadable(snapshot: Snapshot): Promise<{ blocked: Set<string>; anomalies: string[] }> {
  const wanted = new Map<string, [string, string]>()
  for (const table of TABLES) {
    if (table.kind === 'sequence') continue
    for (const col of table.columns) for (const [t, c] of needsOf(table, col)) wanted.set(`${t}.${c}`, [t, c])
  }
  const pairs = [...wanted.values()]
  const rows = await snapshot.rows(`SELECT t AS "table", c AS "column", has_column_privilege(current_user, quote_ident(t), c, 'SELECT')::text AS ok FROM unnest($1::text[], $2::text[]) AS w(t, c)`,
    [pairs.map(p => p[0]), pairs.map(p => p[1])])
  const blocked = new Set(rows.filter(r => r.ok !== 'true').map(r => `${r.table}.${r.column}`))
  const sequences = await snapshot.rows(`SELECT has_sequence_privilege(current_user, 'invoice_number_seq', 'SELECT')::text AS ok`)
  if (sequences[0]!.ok !== 'true') blocked.add('invoice_number_seq.last_value')
  const anomalies = new Set<string>()
  const fatal: string[] = []
  for (const table of TABLES) {
    if (table.kind === 'sequence') { if (blocked.has('invoice_number_seq.last_value')) fatal.push('invoice_number_seq'); continue }
    for (const col of table.columns) {
      const lacking = needsOf(table, col).filter(([t, c]) => blocked.has(`${t}.${c}`))
      if (!lacking.length) continue
      if (col.fallback) anomalies.add(col.fallback.anomaly)
      else fatal.push(...lacking.map(([t, c]) => `${t}.${c}`))
    }
  }
  const receiptContent = await snapshot.rows(`SELECT has_column_privilege(current_user, 'payment_receipts', 'content', 'SELECT')::text AS ok`)
  if (receiptContent[0]!.ok !== 'true') fatal.push('payment_receipts.content')
  if (fatal.length) throw new ArchiveAbort(`the role cannot read: ${[...new Set(fatal)].sort(compareText).join(', ')}`)
  return { blocked, anomalies: [...anomalies].sort(compareText) }
}
