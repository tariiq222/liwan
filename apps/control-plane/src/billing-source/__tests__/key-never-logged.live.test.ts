import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { url } from '../../__tests__/commercial-helpers.js'
import { migrate } from '../../db.js'
import { createSourceClient } from '../client.js'
import { syncDelayedIssues } from '../delayed-issues.js'
import { runInvoicesPullPass } from '../paid-invoices.js'
import { runPullPass } from '../pull.js'
import { reportDelivery, sendDueWritebacks } from '../writeback.js'
import { seedSubscription } from './source-support.js'
import { clockAt, MAPPING, PULL_INTERVAL_MS } from './support.js'

const suite = url ? describe : describe.skip
const KEY = `liwan_sk_${'Q'.repeat(43)}`
const PREFIX = KEY.slice(0, 12)

/** What a failing transport or instance could echo back: the key itself, in a message, a cause and a body. */
const hostile = (kind: 'throw' | 'status' | 'body'): typeof fetch => (async (_url: string, init?: RequestInit) => {
  const header = (init?.headers as Record<string, string>).Authorization
  if (kind === 'throw') throw Object.assign(new TypeError(`fetch failed for ${header}`), { cause: Object.assign(new Error(`connect ECONNREFUSED ${header}`), { code: 'ECONNREFUSED' }) })
  if (kind === 'status') return new Response(JSON.stringify({ detail: `bad key ${header}` }), { status: 401 })
  return new Response(`not json ${header}`)
}) as unknown as typeof fetch

suite('the integration key never leaves the client', () => {
  const pool = new Pool({ connectionString: url })
  const output: string[] = []
  const log = (message: string, error?: unknown) => { output.push(message, error instanceof Error ? `${error.message}\n${error.stack ?? ''}` : String(error ?? '')) }
  const ctx = { mapping: MAPPING, now: clockAt('2026-12-22T10:00:00Z') }

  beforeAll(async () => { await migrate(pool) })
  beforeEach(async () => {
    output.length = 0
    await pool.query('TRUNCATE billing_source_issues, billing_source_writebacks, billing_source_subscriptions CASCADE')
    await pool.query('UPDATE billing_source_pull_state SET cursor_at=NULL, last_success_started_at=NULL, last_success_at=NULL, last_attempt_at=NULL, consecutive_failures=0, last_error=NULL')
    for (const method of ['error', 'log', 'warn', 'info'] as const) vi.spyOn(console, method).mockImplementation((...args: unknown[]) => { output.push(args.map(String).join(' ')) })
  })
  afterAll(async () => { vi.restoreAllMocks(); await pool.end() })

  it.each(['throw', 'status', 'body'] as const)('keeps it out of logs, last_error and issue details when the instance fails by %s', async kind => {
    const client = createSourceClient({ sourceUrl: 'https://liwan.example.com', key: KEY, fetch: hostile(kind) })
    await seedSubscription(pool, { id: 41 })
    await reportDelivery(pool, { subscriptionId: '41', state: 'pending', reason: 'awaiting_workspace' })
    expect(await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS, log })).toMatchObject({ state: 'failed' })
    expect(await runInvoicesPullPass(pool, { client, ctx: { ...ctx, invoicesFrom: new Date('2026-12-01T00:00:00Z') }, log })).toMatchObject({ state: 'failed' })
    expect(await sendDueWritebacks(pool, { client, log: message => log(message) })).toEqual({ acknowledged: 0, failed: 1 })
    // Everything the delayed issues would report, as if the alert delay had passed.
    await pool.query("UPDATE billing_source_writebacks SET reported_at=reported_at - interval '1 day'")
    await syncDelayedIssues(pool, { alertAfterMs: 5 * 60_000, now: new Date() })

    const stored = JSON.stringify([
      (await pool.query('SELECT * FROM billing_source_pull_state')).rows,
      (await pool.query('SELECT * FROM billing_source_writebacks')).rows,
      (await pool.query('SELECT * FROM billing_source_issues')).rows,
    ])
    for (const { last_error } of (await pool.query('SELECT last_error FROM billing_source_pull_state')).rows) expect(last_error).toMatch(/^[a-z0-9_]{1,40}$/)
    expect((await pool.query('SELECT 1 FROM billing_source_issues WHERE kind IN (\'pull_failing\',\'writeback_failing\')')).rowCount).toBe(3)
    for (const text of [output.join('\n'), stored]) {
      expect(text).not.toContain(KEY)
      expect(text).not.toContain(PREFIX)
    }
  })
})
