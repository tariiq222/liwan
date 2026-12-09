import type { Pool, PoolClient } from 'pg'
import { afterEach, expect, it, vi } from 'vitest'
import type { Config } from '../config.js'
import { claimNext, executeClaimed } from '../worker.js'

const target = 'fixture-target'
const empty = { rows: [], rowCount: 0 }
const cases = ['error', 'false', 'success'] as const
const failure = new Error('connection lost while unlocking')
function connection(unlock: typeof cases[number], acquisitionError?: Error) {
  const release = vi.fn()
  const query = vi.fn(async (sql: string) => {
    if (sql.startsWith('SELECT o.*') && sql.includes("o.status='queued' ORDER BY")) return { rows: [{ id: 'candidate', inventory_target: target }], rowCount: 1 }
    if (sql.includes('pg_try_advisory_lock')) {
      if (acquisitionError) throw acquisitionError
      return { rows: [{ locked: true }], rowCount: 1 }
    }
    if (sql.includes('pg_advisory_unlock')) {
      if (unlock === 'error') throw failure
      return { rows: [{ unlocked: unlock === 'success' }], rowCount: 1 }
    }
    return empty
  })
  return { client: { query, release } as unknown as PoolClient, query, release }
}
afterEach(() => vi.unstubAllEnvs())

it.each(cases)('claimNext checkout only returns to the pool after a successful unlock (%s)', async unlock => {
  vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')
  const { client, release } = connection(unlock)
  const pool = { connect: async () => client } as Pool
  if (unlock === 'success') {
    await expect(claimNext(pool)).resolves.toBeNull()
    expect(release).toHaveBeenCalledExactlyOnceWith()
  } else {
    await expect(claimNext(pool)).rejects.toThrow(unlock === 'error' ? failure.message : 'advisory_unlock_failed')
    expect(release).toHaveBeenCalledExactlyOnceWith(true)
  }
})

it('destroys the checkout when the advisory-lock acquisition outcome is unknown', async () => {
  vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')
  const cancelled = Object.assign(new Error('canceling statement due to statement timeout'), { code: '57014' })
  const { client, query, release } = connection('success', cancelled)
  await expect(claimNext({ connect: async () => client } as Pool)).rejects.toBe(cancelled)
  expect(query.mock.calls.some(([sql]) => sql.includes('pg_try_advisory_lock'))).toBe(true)
  expect(query.mock.calls.some(([sql]) => sql.includes('pg_advisory_unlock'))).toBe(false)
  expect(release).toHaveBeenCalledExactlyOnceWith(true)
})

it.each(cases)('executeClaimed destroys a connection whose unlock did not succeed (%s)', async unlock => {
  vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
  // Shared mode takes the intentional no-effect path; only the checked-out lock client needs the failing unlock.
  const pool = { connect: async () => ({ query: async () => empty, release() {} }) } as unknown as Pool
  const { client, query, release } = connection(unlock)
  await expect(executeClaimed(pool, { client, lockKey: target, operation: {}, tenant: {} }, {} as Config)).resolves.toBeUndefined()
  expect(query).toHaveBeenCalledExactlyOnceWith(expect.stringContaining('pg_advisory_unlock'), [target])
  expect(release).toHaveBeenCalledExactlyOnceWith(unlock !== 'success')
})
