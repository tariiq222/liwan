import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { afterEach, expect, it, vi } from 'vitest'
import { migrate } from '../db.js'
import { claimServiceNonce, startServiceNoncePruning } from '../service-nonces.js'
import { url } from './commercial-helpers.js'

const signed = (nonce: string = randomUUID()) => ({ issuer: 'fixture', nonce, timestamp: Math.floor(Date.now() / 1000) })
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks() })

it('does not renew a claimed nonce or prune on the request path', async () => {
  const query = vi.fn<(sql: string, values?: unknown[]) => Promise<{ rowCount: number }>>()
    .mockResolvedValueOnce({ rowCount: 1 }).mockResolvedValueOnce({ rowCount: 0 })
  const pool = { query } as unknown as Pool
  const nonce = signed('nonce-1')
  await expect(claimServiceNonce(pool, nonce)).resolves.toBe(true)
  await expect(claimServiceNonce(pool, nonce)).resolves.toBe(false)
  expect(query.mock.calls).toEqual(Array.from({ length: 2 }, () => [expect.stringMatching(/^INSERT INTO service_nonces[\s\S]*WHERE abs\(floor\(extract\(epoch FROM clock_timestamp\(\)\)\)[\s\S]*ON CONFLICT DO NOTHING RETURNING nonce$/),
    [nonce.issuer, nonce.nonce, nonce.timestamp, 30]]))
})

it('refuses a nonce whose insert waited past the signed assertion window', async () => {
  vi.useFakeTimers()
  const nonce = signed()
  const query = vi.fn().mockImplementation(async () => {
    vi.setSystemTime(new Date((nonce.timestamp + 31) * 1000))
    return { rowCount: 1 }
  })
  await expect(claimServiceNonce({ query } as unknown as Pool, nonce)).resolves.toBe(false)
})

it('sweeps using a transaction lock once per minute and stops before pool shutdown', async () => {
  vi.useFakeTimers()
  const query = vi.fn().mockResolvedValue({ rowCount: 2 })
  const pool = { query, end: vi.fn() } as unknown as Pool
  const stop = startServiceNoncePruning(pool)
  await vi.advanceTimersByTimeAsync(59_999)
  expect(query).not.toHaveBeenCalled()
  await vi.advanceTimersByTimeAsync(1)
  expect(query).toHaveBeenCalledExactlyOnceWith(expect.stringMatching(/pg_try_advisory_xact_lock[\s\S]*DELETE FROM service_nonces USING permit WHERE permit\.held AND expires_at <= clock_timestamp\(\)/))
  await vi.advanceTimersByTimeAsync(60_000)
  expect(query).toHaveBeenCalledTimes(2)
  stop()
  await pool.end()
  await vi.advanceTimersByTimeAsync(120_000)
  expect(query).toHaveBeenCalledTimes(2)
})

it('does not overlap a delayed sweep or dispatch one after the worker is fenced', async () => {
  vi.useFakeTimers()
  const log = vi.spyOn(console, 'error').mockImplementation(() => {})
  const query = vi.fn().mockRejectedValue(new Error('fixture failure'))
  const pool = { query } as unknown as Pool
  let unblock!: () => void
  const blocked = new Promise<void>(resolve => { unblock = resolve })
  let admitted = true
  const dispatch = vi.fn((work: () => Promise<unknown>) => admitted ? blocked.then(work) : undefined)
  const stop = startServiceNoncePruning(pool, dispatch)
  await vi.advanceTimersByTimeAsync(180_000)
  expect(dispatch).toHaveBeenCalledOnce()
  expect(query).not.toHaveBeenCalled()
  admitted = false
  unblock()
  await vi.advanceTimersByTimeAsync(60_000)
  expect(dispatch).toHaveBeenCalledTimes(2)
  expect(query).toHaveBeenCalledOnce()
  expect(log).toHaveBeenCalledExactlyOnceWith('[control-plane] service nonce prune failed')
  stop()
})

it.skipIf(!url)('refuses expired nonce rows and refuses stale signed assertions after pruning', async () => {
  const pool = new Pool({ connectionString: url })
  const nonce = signed()
  try {
    await migrate(pool)
    expect(await claimServiceNonce(pool, nonce)).toBe(true)
    expect(await claimServiceNonce(pool, nonce)).toBe(false)
    await pool.query("UPDATE service_nonces SET expires_at=now()-interval '1 minute' WHERE issuer=$1 AND nonce=$2", [nonce.issuer, nonce.nonce])
    expect(await claimServiceNonce(pool, nonce)).toBe(false)
    await pool.query('DELETE FROM service_nonces WHERE issuer=$1 AND nonce=$2', [nonce.issuer, nonce.nonce])
    expect(await claimServiceNonce(pool, { ...nonce, timestamp: nonce.timestamp - 60 })).toBe(false)
    expect((await pool.query('SELECT 1 FROM service_nonces WHERE issuer=$1 AND nonce=$2', [nonce.issuer, nonce.nonce])).rowCount).toBe(0)
  } finally { await pool.end() }
})

it.skipIf(!url)('skips another database session’s sweep and prunes after its transaction ends', async () => {
  const pool = new Pool({ connectionString: url })
  await migrate(pool)
  const nonce = signed()
  const holder = await pool.connect()
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  let pending: Promise<unknown> | undefined
  const stop = startServiceNoncePruning(pool, work => (pending = work()))
  const exists = async () => (await pool.query('SELECT 1 FROM service_nonces WHERE issuer=$1 AND nonce=$2', [nonce.issuer, nonce.nonce])).rowCount === 1
  try {
    await pool.query("INSERT INTO service_nonces VALUES($1,$2,now()-interval '1 minute')", [nonce.issuer, nonce.nonce])
    await holder.query('BEGIN')
    await holder.query("SELECT pg_advisory_xact_lock(hashtextextended('control-plane:prune-service-nonces', 0))")
    vi.advanceTimersByTime(60_000)
    await pending
    expect(await exists()).toBe(true)
    await holder.query('ROLLBACK')
    vi.advanceTimersByTime(60_000)
    await pending
    expect(await exists()).toBe(false)
  } finally {
    stop()
    holder.release(true)
    await pool.end()
  }
})
