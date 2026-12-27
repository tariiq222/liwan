import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { migrate } from '../../db.js'
import { createApp } from '../../http.js'
import { TEST_KEY as key } from '../../__tests__/helpers/vendor-session.js'
import { fixture, FIXTURE_SECRET } from '../../events/__tests__/fixtures.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
if (url) {
  const parsed = new URL(url)
  if (!['127.0.0.1', 'localhost', '::1'].includes(parsed.hostname) || !/^liwan_control_scratch_[a-z0-9]+$/.test(parsed.pathname.slice(1))) throw new Error('CONTROL_TEST_DATABASE_URL must select a unique loopback liwan_control_scratch database')
}
// config.billingSource is unset and no handler list is injected: createApp builds the real handler factory.
const config = { installationId: 'vendor-scratch', key, inventoryPath: '', repositoryRoot: '/nonexistent', python: 'python3', stateDir: '/nonexistent-state', liwanEvents: { secret: FIXTURE_SECRET, sourceUrl: 'https://liwan.example.com' } }
const TYPES = ['subscription.created', 'subscription.updated', 'subscription.ended', 'finance.invoice.paid']

const ASSERTED_TABLES = "SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND (table_name LIKE 'billing\\_source\\_%' OR table_name='entitlement_releases') AND table_name<>'billing_source_pull_state'"

const suite = url ? describe : describe.skip
suite('billing-source adapter with its keys unset', () => {
  const pool = new Pool({ connectionString: url })
  let clock = 0
  let server: ReturnType<ReturnType<typeof createApp>['listen']>
  let origin = ''

  beforeAll(async () => {
    await migrate(pool)
    // The database is shared with other suites in one CI group: empty every table this one asserts on.
    await pool.query('TRUNCATE received_events')
    await pool.query(`TRUNCATE ${(await pool.query(ASSERTED_TABLES)).rows.map(row => row.table_name).join(',')} CASCADE`)
    server = createApp(pool, config, { eventsNow: () => clock }).listen(0, '127.0.0.1')
    await new Promise<void>(resolve => server.once('listening', resolve))
    const address = server.address()
    if (!address || typeof address === 'string') throw new Error('missing address')
    origin = `http://127.0.0.1:${address.port}`
  })
  afterAll(async () => {
    await new Promise<void>(resolve => server.close(() => resolve()))
    await new Promise(resolve => setTimeout(resolve, 50))
    await pool.end()
  })

  it('records the four subscription and invoice events as ignored and writes no billing-source or release row', async () => {
    for (const type of TYPES) {
      const item = fixture(type)
      clock = item.signed.t
      const res = await fetch(`${origin}/v1/liwan/events`, { method: 'POST', headers: { 'content-type': 'application/json', 'liwan-signature': item.signed.header }, body: item.signed.body })
      expect(res.status).toBe(200)
      expect(await res.json()).toEqual({ received: true })
    }
    const recorded = (await pool.query('SELECT type,status FROM received_events ORDER BY type')).rows
    expect(recorded).toEqual([...TYPES].sort().map(type => ({ type, status: 'ignored' })))
    const tables = (await pool.query(ASSERTED_TABLES)).rows.map(row => row.table_name as string)
    expect(tables).toContain('entitlement_releases')
    expect(tables.length).toBeGreaterThan(1)
    // billing_source_pull_state holds one seeded row per feed (its cursor), not a record of a received event.
    for (const table of tables) expect((await pool.query(`SELECT count(*)::int AS n FROM ${table}`)).rows[0].n, table).toBe(0)
  })
})
