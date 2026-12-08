import type { Pool, PoolClient } from 'pg'

const COLUMNS = 'id,actor,action,subject,reason,metadata'

/**
 * audit_events is append-only, so a test cannot delete or re-date a row. It rebuilds the table instead:
 * the rows to keep are copied aside, the table is truncated and the copy is put back.
 */
async function rebuild(pool: Pool, copy: (client: PoolClient) => Promise<unknown>) {
  const client = await pool.connect()
  try {
    await client.query('BEGIN')
    await client.query('LOCK TABLE audit_events IN ACCESS EXCLUSIVE MODE')
    await client.query('CREATE TEMP TABLE audit_events_kept (LIKE audit_events) ON COMMIT DROP')
    await copy(client)
    await client.query('TRUNCATE audit_events')
    await client.query('INSERT INTO audit_events SELECT * FROM audit_events_kept')
    await client.query('COMMIT')
  } catch (error) {
    await client.query('ROLLBACK')
    throw error
  } finally {
    client.release()
  }
}

/** Removes the audit rows matching `where` (a condition over audit_events columns, with `params` as its $n values). */
export function removeAuditEvents(pool: Pool, where: string, params: unknown[] = []) {
  return rebuild(pool, client => client.query(
    `INSERT INTO audit_events_kept(${COLUMNS},created_at) SELECT ${COLUMNS},created_at FROM audit_events WHERE NOT COALESCE((${where}), false)`, params))
}

/** Sets created_at of the audit rows matching `where` to the SQL expression `createdAt`; both share `params`. */
export function redateAuditEvents(pool: Pool, createdAt: string, where: string, params: unknown[] = []) {
  return rebuild(pool, client => client.query(
    `INSERT INTO audit_events_kept(${COLUMNS},created_at) SELECT ${COLUMNS},CASE WHEN (${where}) THEN (${createdAt}) ELSE created_at END FROM audit_events`, params))
}
