import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { loadMigrations } from '../db.js'

const f = vi.hoisted(() => {
  const pool = { query: vi.fn(), end: vi.fn(), on: vi.fn(), connect: vi.fn() }
  return { pool, create: vi.fn(function () { return pool }), reseal: vi.fn(), url: 'postgres://runtime@127.0.0.1/example', keyring: {}, paymentTokens: {} }
})
vi.mock('pg', () => ({ Pool: f.create }))
vi.mock('../config.js', () => ({ getConfig: () => ({ databaseUrl: f.url, admin: { keyring: f.keyring }, paymentTokenKeyring: f.paymentTokens }) }))
vi.mock('../reseal.js', () => ({ resealAll: f.reseal }))

const versions = [...(await loadMigrations()).keys()]
let originalExit: typeof process.exitCode
beforeEach(() => {
  originalExit = process.exitCode
  vi.resetModules()
  vi.clearAllMocks()
  vi.spyOn(console, 'error').mockImplementation(() => {})
  vi.spyOn(console, 'log').mockImplementation(() => {})
})
afterEach(() => {
  process.exitCode = originalExit
  vi.restoreAllMocks()
})

function database(applied: number[] | null) {
  f.pool.query.mockImplementation(async (sql: string) => {
    if (sql.includes('FROM pg_roles r WHERE')) return { rows: [{ role: 'runtime' }] }
    if (sql.includes('to_regclass')) return { rows: [{ present: applied !== null }] }
    if (sql === 'SELECT version FROM schema_migrations' && applied) return { rows: applied.map(version => ({ version })) }
    throw new Error(`unexpected query: ${sql}`)
  })
}

it.each([null, versions.slice(0, -1)])('refuses an empty or older runtime database before resealing (%#)', async applied => {
  database(applied)
  await import('../reseal-main.js')
  const at = applied ? applied.at(-1) : 'empty'
  expect(process.exitCode).toBe(1)
  expect(console.error).toHaveBeenCalledExactlyOnceWith(`reseal: control database is at ${at}, this build needs ${versions.at(-1)}: run control-migrate`)
  expect(console.log).not.toHaveBeenCalled()
  expect(f.create).toHaveBeenCalledWith(expect.objectContaining({ connectionString: f.url }))
  expect(f.reseal).not.toHaveBeenCalled()
  expect(f.pool.end).toHaveBeenCalledOnce()
})

it('checks the runtime pool before resealing and uses that same pool for the command', async () => {
  database(versions)
  f.reseal.mockResolvedValue({ census: {}, ok: true })
  await import('../reseal-main.js')
  expect(f.pool.query.mock.calls[0][0]).toContain('FROM pg_roles r WHERE')
  expect(f.pool.query.mock.calls[2][0]).toBe('SELECT version FROM schema_migrations')
  expect(f.pool.query).toHaveBeenCalledBefore(f.reseal)
  expect(f.reseal.mock.invocationCallOrder[0]).toBeGreaterThan(f.pool.query.mock.invocationCallOrder[2])
  expect(f.reseal).toHaveBeenCalledExactlyOnceWith(f.pool, { admin: f.keyring, paymentTokens: f.paymentTokens }, false)
  expect(f.pool.end).toHaveBeenCalledAfter(f.reseal)
  expect(console.error).not.toHaveBeenCalled()
})
