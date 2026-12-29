import { fixtureAuthority } from '../../__tests__/helpers.js'
import { expect } from 'vitest'
import type { Pool } from 'pg'
import type { PlatformRoute } from '../../routes.js'

// A statement that is not a plain read: a write or DDL keyword anywhere (this also catches a writable CTE and `FOR UPDATE`), `SELECT ... INTO`
// (creates a table), a row lock (`FOR UPDATE|SHARE`), and the functions that write or lock although they sit in a SELECT.
const WRITE_KEYWORD = /\b(?:INSERT|UPDATE|DELETE|TRUNCATE|ALTER|CREATE|DROP|GRANT|REVOKE|LOCK|COPY|MERGE|CALL|DO|INTO)\b/i
const ROW_LOCK = /\bFOR\s+(?:NO\s+KEY\s+UPDATE|KEY\s+SHARE|UPDATE|SHARE)\b/i
const WRITING_FUNCTION = /\b(?:nextval|setval|pg_(?:try_)?advisory_(?:xact_)?lock(?:_shared)?|lo_\w+)\s*\(/i
const READ_START = /^\s*(?:SELECT|WITH)\b/i

/** Why the statement is not a plain read, or null when it is one. */
export function writeReason(statement: string): string | null {
  if (!READ_START.test(statement)) return 'does not start with SELECT or WITH'
  return WRITE_KEYWORD.exec(statement)?.[0] ?? ROW_LOCK.exec(statement)?.[0] ?? WRITING_FUNCTION.exec(statement)?.[0] ?? null
}

/** A pool that answers SELECT and WITH statements only and refuses a transaction; every statement it ran is in `sql`, every refusal in `violations`. */
export function readOnlyPool(pool: Pool): { pool: Pool; sql: string[]; violations: string[] } {
  const sql: string[] = []
  const violations: string[] = []
  const refuse = (message: string): never => { violations.push(message); throw new Error(message) }
  const guard = {
    query: (text: string | { text: string }, values?: unknown[]) => {
      const statement = typeof text === 'string' ? text : text.text
      sql.push(statement)
      const reason = writeReason(statement)
      if (reason) refuse(`a read route ran a statement that is not a plain read (${reason}): ${statement.slice(0, 100)}`)
      return pool.query(text as string, values)
    },
    connect: () => refuse('a read route opened a transaction'),
  } as unknown as Pool
  return { pool: guard, sql, violations }
}

/** Runs the route's handler itself, on a read-only pool, and returns its answer and the statements it ran. */
export async function runReadOnly(route: PlatformRoute, pool: Pool, path: string, input: Record<string, unknown> = {}) {
  const match = route.pattern.exec(path)
  expect(match, `${route.name}: ${path} must match the route pattern`).not.toBeNull()
  const guarded = readOnlyPool(pool)
  const answer = await route.handler({ pool: guarded.pool, actor: fixtureAuthority(1), match: match!, input: route.input.parse(input) })
  expect(guarded.sql.length, `${route.name} must read something`).toBeGreaterThan(0)
  return { answer, sql: guarded.sql }
}

/**
 * Runs the handler of any route on a read-only pool and returns what it did: its answer, or the error it threw. A handler may answer 404 or
 * 409 or read no SQL at all (a file reader); the only failure is a statement the guard refused, which is returned in `violations` even when the
 * handler swallowed the error.
 */
export async function probeReadOnly(route: PlatformRoute, pool: Pool, path: string, input: Record<string, unknown>) {
  const match = route.pattern.exec(path)
  expect(match, `${route.name}: ${path} must match the route pattern`).not.toBeNull()
  const guarded = readOnlyPool(pool)
  const outcome = await route.handler({ pool: guarded.pool, actor: fixtureAuthority(1), match: match!, input: route.input.parse(input) }).then(answer => ({ answer }), (error: unknown) => ({ error }))
  return { ...outcome, sql: guarded.sql, violations: guarded.violations }
}
