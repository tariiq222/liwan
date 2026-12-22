import { expect } from 'vitest'
import type { Pool } from 'pg'
import type { PlatformRoute } from '../../routes.js'

// A statement that is not a plain read: a write or DDL keyword anywhere (this also catches a writable CTE and `FOR UPDATE`).
const WRITE_KEYWORD = /\b(?:INSERT|UPDATE|DELETE|TRUNCATE|ALTER|CREATE|DROP|GRANT|REVOKE|LOCK|COPY|MERGE|CALL|DO)\b/i
const READ_START = /^\s*(?:SELECT|WITH)\b/i

/** A pool that answers SELECT and WITH statements only and refuses a transaction; every statement it ran is in `sql`. */
export function readOnlyPool(pool: Pool): { pool: Pool; sql: string[] } {
  const sql: string[] = []
  const guard = {
    query: (text: string | { text: string }, values?: unknown[]) => {
      const statement = typeof text === 'string' ? text : text.text
      sql.push(statement)
      if (!READ_START.test(statement) || WRITE_KEYWORD.test(statement)) throw new Error(`a read route ran a statement that is not a plain read: ${statement.slice(0, 100)}`)
      return pool.query(text as string, values)
    },
    connect: () => { throw new Error('a read route opened a transaction') },
  } as unknown as Pool
  return { pool: guard, sql }
}

/** Runs the route's handler itself, on a read-only pool, and returns its answer and the statements it ran. */
export async function runReadOnly(route: PlatformRoute, pool: Pool, path: string, input: Record<string, unknown> = {}) {
  const match = route.pattern.exec(path)
  expect(match, `${route.name}: ${path} must match the route pattern`).not.toBeNull()
  const guarded = readOnlyPool(pool)
  const answer = await route.handler({ pool: guarded.pool, actor_user_id: 1, match: match!, input: route.input.parse(input) })
  expect(guarded.sql.length, `${route.name} must read something`).toBeGreaterThan(0)
  return { answer, sql: guarded.sql }
}
