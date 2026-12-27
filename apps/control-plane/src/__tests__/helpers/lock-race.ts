import type { Pool, PoolClient } from 'pg'
import { expect, vi } from 'vitest'

/** Resolves once exactly one statement in this database that starts with `query` (any, without it) waits for a lock another transaction holds. */
export const waitsForLock = (pool: Pool, query = '') => vi.waitFor(async () => expect((await pool.query(`SELECT 1 FROM pg_stat_activity
  WHERE datname=current_database() AND wait_event_type='Lock' AND query LIKE $1||'%'`, [query])).rowCount).toBe(1), { timeout: 10_000 })

/** The pool, except that a transaction on it stops before the statement that starts with `statement` until `release` is called. */
export function heldAt(pool: Pool, statement: string) {
  let arrive!: () => void, release!: () => void
  const reached = new Promise<void>(resolve => { arrive = resolve }), released = new Promise<void>(resolve => { release = resolve })
  const held = { connect: async () => {
    const client = await pool.connect()
    const query = client.query
    client.query = (async (...args: unknown[]) => {
      if (typeof args[0] === 'string' && args[0].startsWith(statement)) { arrive(); await released }
      return Reflect.apply(query, client, args)
    }) as PoolClient['query']
    return client
  } } as unknown as Pool
  return { held, reached, release }
}
