import { expect, it, vi } from 'vitest'
import type { Pool } from 'pg'
import { migrate, loadMigrations } from '../db.js'

const migrations = await loadMigrations()
const newest = Math.max(...migrations.keys())
// The CI and local scripts declare their fresh databases through the environment; these cases say which database they
// are, so the ambient value never decides their outcome.
const served = { allowEmptyDatabase: false }

/** A control database holding the given applied versions, or none at all: no table, or the table empty. */
function database(applied: number[] | 'no_table') {
  const query = vi.fn(async (sql: string) => {
    if (sql.includes('to_regclass')) return { rowCount: 1, rows: [{ present: applied !== 'no_table' }] }
    if (sql === 'SELECT max(version) AS version FROM schema_migrations') {
      return { rowCount: 1, rows: [{ version: applied !== 'no_table' && applied.length ? Math.max(...applied) : null }] }
    }
    const match = sql.match(/SELECT version FROM schema_migrations WHERE version=(\d+)/)
    return { rowCount: match && applied !== 'no_table' && applied.includes(Number(match[1])) ? 1 : 0, rows: [] }
  })
  const release = vi.fn()
  return { query, release, pool: { connect: async () => ({ query, release }) } as unknown as Pool }
}

function statements(f: ReturnType<typeof database>): string[] {
  return f.query.mock.calls.map(([sql]) => String(sql))
}

it('refuses a database with no migration table unless the empty database is declared', async () => {
  const f = database('no_table')
  await expect(migrate(f.pool, served)).rejects.toThrow('refusing to migrate an empty database')
  expect(statements(f).some(sql => sql.includes('CREATE TABLE IF NOT EXISTS schema_migrations'))).toBe(false)
  expect(f.release).toHaveBeenCalledOnce()
})

it('refuses a migration table that holds no row unless the empty database is declared', async () => {
  const f = database([])
  await expect(migrate(f.pool, served)).rejects.toThrow('refusing to migrate an empty database')
  expect(statements(f).some(sql => sql.includes('INSERT INTO schema_migrations'))).toBe(false)
})

it('migrates the declared fresh database from empty to the newest version and returns both', async () => {
  const f = database('no_table')
  await expect(migrate(f.pool, { allowEmptyDatabase: true })).resolves.toEqual({ before: null, after: newest })
  expect(statements(f)).toContain(`INSERT INTO schema_migrations(version) VALUES(${newest})`)
})

it('migrates a database at the previous version, applies only what is due and returns both', async () => {
  const previous = newest - 1
  const applied = [...migrations.keys()].filter(version => version <= previous)
  const f = database(applied)
  await expect(migrate(f.pool, served)).resolves.toEqual({ before: previous, after: newest })
  const sql = statements(f)
  expect(sql).toContain(`SELECT version FROM schema_migrations WHERE version=${newest}`)
  expect(sql).toContain(`INSERT INTO schema_migrations(version) VALUES(${newest})`)
  for (const version of applied) expect(sql).not.toContain(`INSERT INTO schema_migrations(version) VALUES(${version})`)
})

it('leaves a database already at the newest version alone and returns it twice', async () => {
  const f = database([...migrations.keys()])
  await expect(migrate(f.pool, served)).resolves.toEqual({ before: newest, after: newest })
  expect(statements(f).some(sql => sql.includes('INSERT INTO schema_migrations'))).toBe(false)
})

it('refuses a version newer than the newest migration of this build', async () => {
  const f = database([newest + 1])
  await expect(migrate(f.pool, served)).rejects.toThrow(`refusing to migrate schema version ${newest + 1}: it is newer than this build's newest migration (${newest})`)
  expect(statements(f).some(sql => sql.includes('INSERT INTO schema_migrations'))).toBe(false)
})

it('refuses a version this build has no migration for', async () => {
  const f = database([40])  // the numbering skips 40 and 41
  await expect(migrate(f.pool, served)).rejects.toThrow('refusing to migrate schema version 40: this build has no such migration')
})

it('takes the declaration from the environment the test and CI databases set', async () => {
  const f = database('no_table')
  process.env.CONTROL_ALLOW_EMPTY_DATABASE = '1'
  try {
    await expect(migrate(f.pool)).resolves.toEqual({ before: null, after: newest })
  } finally {
    delete process.env.CONTROL_ALLOW_EMPTY_DATABASE
  }
  expect(statements(f)).toContain(`INSERT INTO schema_migrations(version) VALUES(${newest})`)
})
