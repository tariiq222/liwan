import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { createRelease } from '../../commercial/catalog-releases.js'
import { setup, url } from '../../__tests__/commercial-helpers.js'
import { transaction } from '../../db.js'
import type { SubscriptionSnapshot } from '../../events/catalogue.js'
import { evaluateSubscription } from '../evaluate.js'
import { runPullPass } from '../pull.js'
import { applySnapshot } from '../snapshot-store.js'
import { stubClient } from './source-support.js'
import { clockAt, MAPPING, NO_PRODUCTS, PULL_INTERVAL_MS, seedTenant, snapshotOf } from './support.js'

const suite = url ? describe : describe.skip
const ctx = { mapping: MAPPING, now: clockAt('2026-12-22T10:00:00Z') }
const CURSOR = '2026-12-22T09:00:00.000Z'
/** Older than the cursor minus the ten minute overlap: the cursor walk alone never returns it. */
const OLD = '2026-12-20T08:00:00Z'

suite('billing source pull: rows an event stored below the cursor', () => {
  const pool = new Pool({ connectionString: url })
  let counter = 0

  beforeAll(async () => {
    const { version } = await setup(pool)
    await createRelease(pool, { issuer: 'billing-source-test', actorUid: 7 }, { catalog_version: version, reason: 'billing source tests' }, NO_PRODUCTS)
  })
  beforeEach(async () => {
    await pool.query('TRUNCATE billing_source_issues, billing_source_subscriptions CASCADE')
    await pool.query('UPDATE billing_source_pull_state SET cursor_at=$1, last_success_started_at=NULL, last_success_at=NULL, last_attempt_at=NULL, consecutive_failures=0, last_error=NULL WHERE feed=\'subscriptions\'', [CURSOR])
  })
  afterAll(async () => { await pool.end() })

  const apply = (snapshot: SubscriptionSnapshot, origin: 'event' | 'pull') => transaction(pool, client => applySnapshot(client, snapshot, origin, ctx))
  const tenantStatus = async (tenantId: string) => (await pool.query('SELECT status FROM entitlement_state WHERE control_tenant_id=$1', [tenantId])).rows[0].status
  const heldFor = (id: number, interval: string) => pool.query(`UPDATE billing_source_subscriptions SET held_since=clock_timestamp() - $2::interval, stored_at=clock_timestamp() - $2::interval WHERE subscription_id=$1`, [id, interval])

  /** An active tenant whose suspension an event stored with an old updated_at; its row waits for the pull. */
  async function waitingForPull() {
    const id = Date.now() * 10 + ++counter
    const tenantId = await seedTenant(pool)
    await apply(snapshotOf({ id, revision: 1, status: 'active', updated_at: OLD }), 'event')
    await pool.query('UPDATE billing_source_subscriptions SET control_tenant_id=$2,bound_at=now() WHERE subscription_id=$1', [id, tenantId])
    await transaction(pool, client => evaluateSubscription(client, String(id), ctx))
    const suspended = snapshotOf({ id, revision: 2, status: 'suspended', updated_at: OLD })
    await apply(suspended, 'event')
    expect((await pool.query('SELECT hold FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0].hold).toBe('awaiting_pull')
    return { id, tenantId, suspended }
  }

  /** The instance: answers the rows whose updated_at is not before the requested start. */
  function instance(items: SubscriptionSnapshot[]) {
    const client = stubClient()
    client.pullPage.mockImplementation(async ({ updatedSince }) => ({ items: items.filter(item => Date.parse(item.updated_at) >= Date.parse(updatedSince)), total: items.length }))
    return client
  }

  it('reaches back to a row held for more than two pull intervals, and confirms its suspension', async () => {
    const { id, tenantId, suspended } = await waitingForPull()
    await heldFor(id, '3 hours')
    const client = instance([suspended])
    expect(await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS })).toMatchObject({ state: 'ok', items: 1 })
    expect(client.pullPage.mock.calls[0]![0].updatedSince).toBe('2026-12-20T07:50:00.000Z')
    expect(await tenantStatus(tenantId)).toBe('suspended')
    expect((await pool.query('SELECT hold,pull_seen_revision FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0]).toEqual({ hold: null, pull_seen_revision: 2 })
    expect((await pool.query("SELECT cursor_at FROM billing_source_pull_state WHERE feed='subscriptions'")).rows[0].cursor_at).toBe(CURSOR)
  })

  it('also reaches back to a suspended row with no hold, such as one under a live manual activation', async () => {
    const { id, suspended } = await waitingForPull()
    await heldFor(id, '3 hours')
    await pool.query('UPDATE billing_source_subscriptions SET hold=NULL, held_since=NULL WHERE subscription_id=$1', [id])
    const client = instance([suspended])
    expect(await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS })).toMatchObject({ state: 'ok', items: 1 })
    expect(client.pullPage.mock.calls[0]![0].updatedSince).toBe('2026-12-20T07:50:00.000Z')
    expect((await pool.query('SELECT pull_seen_revision FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0].pull_seen_revision).toBe(2)
  })

  it.each([['a row held for less than two pull intervals', '1 minute'], ['a row held for more than seven days', '8 days']])('keeps the cursor start for %s', async (_label, held) => {
    const { id, tenantId, suspended } = await waitingForPull()
    await heldFor(id, held)
    const client = instance([suspended])
    await runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS })
    expect(client.pullPage.mock.calls[0]![0].updatedSince).toBe('2026-12-22T08:50:00.000Z')
    expect(await tenantStatus(tenantId)).toBe('active')
  })
})
