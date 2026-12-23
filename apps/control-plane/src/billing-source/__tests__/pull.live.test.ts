import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { url } from '../../__tests__/commercial-helpers.js'
import { migrate } from '../../db.js'
import { SourceError } from '../client.js'
import { lastPullSuccessStartedAt, PULL_PAGE_SIZE, runPullPass } from '../pull.js'
import { applySnapshot } from '../snapshot-store.js'
import { seedSubscription, stubClient } from './source-support.js'
import { clockAt, MAPPING, PULL_INTERVAL_MS, snapshotOf } from './support.js'

// The snapshot store is group A's and has its own tests: here it is a stub, so the pass's own behavior is what is checked.
vi.mock('../snapshot-store.js', () => ({ applySnapshot: vi.fn() }))

const suite = url ? describe : describe.skip
const ctx = { mapping: MAPPING, now: clockAt('2026-12-22T10:00:00Z') }
const at = (minutes: number) => new Date(Date.UTC(2026, 11, 22, 8, minutes)).toISOString()
/** A page item as the instance sends it. */
const item = (id: number, minutes: number, over: Record<string, unknown> = {}) => ({ ...snapshotOf({ id, updated_at: at(minutes) }), ...over })

suite('billing source pull pass', () => {
  const pool = new Pool({ connectionString: url })
  const apply = vi.mocked(applySnapshot)
  const state = async () => (await pool.query(`SELECT cursor_updated_at, last_success_started_at, last_success_at, last_attempt_at, consecutive_failures, last_error FROM billing_source_pull_state`)).rows[0]
  const issues = async () => (await pool.query('SELECT kind, subject, detail FROM billing_source_issues WHERE resolved_at IS NULL ORDER BY kind, subject')).rows

  beforeAll(async () => { await migrate(pool) })
  beforeEach(async () => {
    await pool.query('TRUNCATE billing_source_issues, billing_source_subscriptions CASCADE')
    await pool.query('UPDATE billing_source_pull_state SET cursor_updated_at=NULL, last_success_started_at=NULL, last_success_at=NULL, last_attempt_at=NULL, consecutive_failures=0, last_error=NULL')
    apply.mockReset().mockResolvedValue('stored')
  })
  afterAll(async () => { await pool.end() })

  it('applies every item as a pull, then moves the cursor to the last row verbatim and the watermark to the start of the pass', async () => {
    const client = stubClient()
    client.pullPage.mockResolvedValue({ items: [item(1, 1), item(2, 2)], total: 2 })
    expect(await lastPullSuccessStartedAt(pool)).toBeNull()
    expect(await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS })).toEqual({ state: 'ok', items: 2, stored: 2 })
    expect(client.pullPage).toHaveBeenCalledWith({ updatedSince: '1970-01-01T00:00:00.000Z', afterId: 0, limit: PULL_PAGE_SIZE })
    expect(apply.mock.calls.map(call => [call[1].id, call[2]])).toEqual([[1, 'pull'], [2, 'pull']])
    const done = await state()
    expect(done).toMatchObject({ cursor_updated_at: at(2), consecutive_failures: 0, last_error: null })
    expect(done.last_success_started_at).toEqual(done.last_attempt_at)
    expect(done.last_success_at.getTime()).toBeGreaterThanOrEqual(done.last_success_started_at.getTime())
    expect(await lastPullSuccessStartedAt(pool)).toEqual(done.last_success_started_at)
  })

  it('starts the next pass ten minutes before the cursor and keeps the cursor when a pass returns nothing', async () => {
    const client = stubClient()
    client.pullPage.mockResolvedValueOnce({ items: [item(1, 30)], total: 1 })
    await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS })
    client.pullPage.mockResolvedValueOnce({ items: [], total: 0 })
    await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS })
    expect(client.pullPage.mock.calls[1]![0]).toEqual({ updatedSince: at(20), afterId: 0, limit: PULL_PAGE_SIZE })
    expect((await state()).cursor_updated_at).toBe(at(30))
  })

  it('pages by keyset from the last row of a full page until a short page', async () => {
    const full = Array.from({ length: PULL_PAGE_SIZE }, (_, index) => item(index + 1, 1 + Math.floor(index / 50)))
    const client = stubClient()
    client.pullPage.mockResolvedValueOnce({ items: full, total: PULL_PAGE_SIZE + 1 }).mockResolvedValueOnce({ items: [item(900, 5)], total: 1 })
    expect(await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS })).toMatchObject({ state: 'ok', items: PULL_PAGE_SIZE + 1 })
    expect(client.pullPage).toHaveBeenCalledTimes(2)
    expect(client.pullPage.mock.calls[1]![0]).toEqual({ updatedSince: at(4), afterId: PULL_PAGE_SIZE, limit: PULL_PAGE_SIZE })
    expect((await state()).cursor_updated_at).toBe(at(5))
  })

  it('moves neither the cursor nor the watermark when the instance fails, and counts the failure with its class', async () => {
    const client = stubClient()
    client.pullPage.mockResolvedValueOnce({ items: [item(1, 1)], total: 1 })
    await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS })
    const good = await state()
    client.pullPage.mockRejectedValue(new SourceError('http_500'))
    expect(await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS })).toEqual({ state: 'failed', errorClass: 'http_500', consecutiveFailures: 1 })
    expect(await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS })).toMatchObject({ consecutiveFailures: 2 })
    const failed = await state()
    expect(failed).toMatchObject({ cursor_updated_at: good.cursor_updated_at, consecutive_failures: 2, last_error: 'http_500' })
    expect(failed.last_success_started_at).toEqual(good.last_success_started_at)
    expect(failed.last_success_at).toEqual(good.last_success_at)
    client.pullPage.mockResolvedValue({ items: [], total: 0 })
    await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS })
    expect(await state()).toMatchObject({ consecutive_failures: 0, last_error: null })
  })

  it('applies the readable items of a page that holds an unreadable one, then fails the pass without moving the watermark', async () => {
    const client = stubClient()
    client.pullPage.mockResolvedValue({ items: [item(1, 1), item(2, 2, { unknown_key: true }), item(3, 3)], total: 3 })
    expect(await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS })).toEqual({ state: 'failed', errorClass: 'item_invalid', consecutiveFailures: 1 })
    expect(apply.mock.calls.map(call => call[1].id)).toEqual([1, 3])
    expect(await state()).toMatchObject({ cursor_updated_at: null, last_success_started_at: null, last_error: 'item_invalid' })
    expect(await issues()).toEqual([{ kind: 'pull_item_invalid', subject: 'pull', detail: { count: 1 } }])
    client.pullPage.mockResolvedValue({ items: [item(1, 1), item(3, 3)], total: 2 })
    expect(await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS })).toMatchObject({ state: 'ok' })
    expect(await issues()).toEqual([])
    expect((await state()).last_success_started_at).not.toBeNull()
  })

  it('isolates an item that fails to apply: the walk goes on, the pass fails at its end and nothing moves', async () => {
    const client = stubClient()
    client.pullPage.mockResolvedValue({ items: [item(1, 1), item(2, 2), item(3, 3)], total: 3 })
    apply.mockResolvedValueOnce('stored').mockRejectedValueOnce(new Error('deadlock detected for secret-payload')).mockResolvedValueOnce('stored')
    const log = vi.fn()
    expect(await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS, log })).toEqual({ state: 'failed', errorClass: 'apply_failed', consecutiveFailures: 1 })
    expect(apply).toHaveBeenCalledTimes(3)
    expect(await state()).toMatchObject({ cursor_updated_at: null, last_success_started_at: null, last_error: 'apply_failed' })
    expect(JSON.stringify(log.mock.calls)).not.toContain('secret-payload')
  })

  it('aborts at a last row whose position cannot be read, since the next page could not continue', async () => {
    const client = stubClient()
    client.pullPage.mockResolvedValue({ items: [item(1, 1), { garbage: true }], total: 2 })
    expect(await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS })).toMatchObject({ state: 'failed', errorClass: 'invalid_body' })
    expect((await state()).last_success_started_at).toBeNull()
  })

  it('reports an older revision as a regression only when the stored one was there before the pass began', async () => {
    await seedSubscription(pool, { id: 1 })
    await seedSubscription(pool, { id: 2 })
    await pool.query("UPDATE billing_source_subscriptions SET stored_at=clock_timestamp() - interval '1 hour' WHERE subscription_id=1")
    await pool.query("UPDATE billing_source_subscriptions SET stored_at=clock_timestamp() + interval '1 hour' WHERE subscription_id=2")
    const client = stubClient()
    client.pullPage.mockResolvedValue({ items: [item(1, 1), item(2, 2)], total: 2 })
    apply.mockResolvedValue('older')
    expect(await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS })).toMatchObject({ state: 'ok', stored: 0 })
    expect(await issues()).toEqual([{ kind: 'revision_regressed', subject: 'subscription:1', detail: {} }])
    apply.mockResolvedValue('stored')
    await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS })
    expect(await issues()).toEqual([])
  })

  it('runs one pass at a time: while another session holds the lock nothing is requested', async () => {
    const holder = await pool.connect()
    try {
      await holder.query('SELECT pg_advisory_lock(1397969237, 1)')
      const client = stubClient()
      expect(await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS })).toEqual({ state: 'locked' })
      expect(client.pullPage).not.toHaveBeenCalled()
      expect((await state()).last_attempt_at).toBeNull()
    } finally { await holder.query('SELECT pg_advisory_unlock(1397969237, 1)'); holder.release() }
    expect(await runPullPass(pool, { client: stubClient(), ctx, pullIntervalMs: PULL_INTERVAL_MS })).toMatchObject({ state: 'ok' })
  })

  it('stops between pages when the worker stops, without counting a failure', async () => {
    const stop = new AbortController()
    stop.abort()
    const client = stubClient()
    expect(await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS, signal: stop.signal })).toMatchObject({ state: 'failed', errorClass: 'stopped', consecutiveFailures: 0 })
    expect(client.pullPage).not.toHaveBeenCalled()
    expect((await state()).consecutive_failures).toBe(0)
  })
})
