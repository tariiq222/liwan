import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { url } from '../../__tests__/commercial-helpers.js'
import { loadMigrations, migrate } from '../../db.js'
import { ISSUE_KINDS, openIssue } from '../issues.js'

const suite = url ? describe : describe.skip
const FEEDS_VERSION = 105

suite('schema_105 carries the pull state of a database that ran schema_001..104', () => {
  const dbName = `liwan_control_scratch_feeds${randomUUID().slice(0, 8)}`
  const withDb = (name: string) => { const u = new URL(url!); u.pathname = `/${name}`; return u.toString() }
  let pool: Pool
  let created = false

  beforeAll(async () => {
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`CREATE DATABASE ${dbName}`); created = true } finally { await admin.end() }
    pool = new Pool({ connectionString: withDb(dbName), max: 4 })
    const client = await pool.connect()
    try {
      await client.query('BEGIN')
      await client.query('CREATE TABLE schema_migrations(version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())')
      for (const [version, body] of await loadMigrations()) {
        if (version >= FEEDS_VERSION) continue
        // An empty database has no payment token to seal; the data-step migrations only check that the step is open.
        await client.query("SET LOCAL liwan.seal_payment_tokens = 'on'")
        await client.query(body)
        await client.query("SET LOCAL liwan.seal_payment_tokens = 'off'")
        await client.query('INSERT INTO schema_migrations(version) VALUES($1)', [version])
      }
      await client.query('COMMIT')
    } catch (error) { await client.query('ROLLBACK'); throw error } finally { client.release() }
    await pool.query(`UPDATE billing_source_pull_state SET cursor_updated_at='2026-12-22T09:00:00Z', last_success_started_at='2026-12-22T09:05:00Z',
      last_success_at='2026-12-22T09:05:01Z', last_attempt_at='2026-12-22T09:10:00Z', consecutive_failures=2, last_error='http_500'`)
    await migrate(pool)
  })
  afterAll(async () => {
    await pool?.end()
    if (!created) return
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`DROP DATABASE ${dbName}`) } finally { await admin.end() }
  })

  it('keeps the existing row as the subscriptions feed and seeds an empty invoices feed', async () => {
    const at = (time: string) => new Date(`2026-12-22T${time}Z`)
    expect((await pool.query('SELECT * FROM billing_source_pull_state ORDER BY feed')).rows).toEqual([
      { feed: 'invoices', cursor_at: null, last_success_started_at: null, last_success_at: null, last_attempt_at: null, consecutive_failures: 0, last_error: null },
      { feed: 'subscriptions', cursor_at: '2026-12-22T09:00:00Z', last_success_started_at: at('09:05:00'), last_success_at: at('09:05:01'), last_attempt_at: at('09:10:00'), consecutive_failures: 2, last_error: 'http_500' },
    ])
  })

  it('holds one row per known feed', async () => {
    await expect(pool.query("INSERT INTO billing_source_pull_state(feed) VALUES('invoices')")).rejects.toThrow(/billing_source_pull_state_pkey/)
    await expect(pool.query("INSERT INTO billing_source_pull_state(feed) VALUES('orders')")).rejects.toThrow(/feed_check/)
    await expect(pool.query('INSERT INTO billing_source_pull_state DEFAULT VALUES')).rejects.toThrow(/not-null/)
  })

  it('accepts every issue kind of the code, invoice_conflict included, and no other', async () => {
    for (const kind of ISSUE_KINDS) await openIssue(pool, { kind, subject: 'any' })
    expect((await pool.query('SELECT 1 FROM billing_source_issues')).rowCount).toBe(ISSUE_KINDS.length)
    await expect(pool.query("INSERT INTO billing_source_issues(id,kind,subject) VALUES($1,'other','any')", [randomUUID()])).rejects.toThrow(/kind_check/)
  })
})
