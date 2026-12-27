import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { createRelease } from '../../commercial/catalog-releases.js'
import { setup, url } from '../../__tests__/commercial-helpers.js'
import { TEST_KEY as key } from '../../__tests__/helpers/vendor-session.js'
import type { Config } from '../../config.js'
import { createApp } from '../../http.js'
import { LIWAN_EVENTS_PATH } from '../../events/receiver.js'
import { fixture, FIXTURE_SECRET, signatureHeader, type EventFixture } from '../../events/__tests__/fixtures.js'
import { billingSourceHandlers } from '../handlers.js'
import { MAPPING, NO_PRODUCTS, seedTenant } from './support.js'

const suite = url ? describe : describe.skip
const FIXTURE_SUBSCRIPTION = 41

suite('billing source: event handlers', () => {
  const pool = new Pool({ connectionString: url })
  const baseConfig = { installationId: 'vendor-scratch', key, inventoryPath: '', repositoryRoot: '/nonexistent', python: 'python3', stateDir: '/nonexistent-state' }
  const config = { ...baseConfig, liwanEvents: { secret: FIXTURE_SECRET, sourceUrl: 'https://liwan.example.com' },
    billingSource: { sourceUrl: 'https://liwan.example.com', mapping: MAPPING, pullIntervalMs: 300_000, alertAfterMs: 1_800_000, invoicesFrom: new Date('2027-01-01T00:00:00Z') } } as unknown as Config
  const servers: Array<{ close: (done: () => void) => void }> = []
  let clock = 0

  beforeAll(async () => {
    const { version } = await setup(pool)
    await createRelease(pool, { issuer: 'billing-source-test', actorUid: 7 }, { catalog_version: version, reason: 'billing source tests' }, NO_PRODUCTS)
  })
  beforeEach(async () => {
    await pool.query('TRUNCATE received_events')
    await pool.query('DELETE FROM billing_source_activations WHERE subscription_id=$1', [FIXTURE_SUBSCRIPTION])
    await pool.query('DELETE FROM billing_source_writebacks WHERE subscription_id=$1', [FIXTURE_SUBSCRIPTION])
    await pool.query('DELETE FROM billing_source_subscriptions WHERE subscription_id=$1', [FIXTURE_SUBSCRIPTION])
  })
  afterAll(async () => {
    for (const server of servers) await new Promise<void>(resolve => server.close(() => resolve()))
    await new Promise(resolve => setTimeout(resolve, 50))
    await pool.end()
  })

  async function start(): Promise<string> {
    const server = createApp(pool, config, { eventHandlers: billingSourceHandlers({ pool, config }), eventsNow: () => clock }).listen(0, '127.0.0.1')
    await new Promise<void>(resolve => server.once('listening', resolve))
    servers.push(server)
    const address = server.address()
    if (!address || typeof address === 'string') throw new Error('missing address')
    return `http://127.0.0.1:${address.port}`
  }
  async function deliver(origin: string, item: EventFixture, headers: Partial<{ body: string; header: string }> = {}) {
    clock = item.signed.t
    const res = await fetch(origin + LIWAN_EVENTS_PATH, { method: 'POST', headers: { 'content-type': 'application/json', 'liwan-signature': headers.header ?? item.signed.header }, body: headers.body ?? item.signed.body })
    return { status: res.status, body: await res.json() as Record<string, unknown> }
  }
  /** The fixture's event under another envelope id and with `data` keys replaced, signed again at the fixture's time. */
  function resigned(item: EventFixture, id: string, data: Record<string, unknown>) {
    const body = JSON.stringify({ ...item.event, id, data: { ...item.event.data, ...data } })
    return { body, header: signatureHeader(FIXTURE_SECRET, item.signed.t, body) }
  }
  const received = async () => (await pool.query('SELECT type,status,reason FROM received_events ORDER BY type')).rows
  const subscription = async () => (await pool.query('SELECT revision,status,hold FROM billing_source_subscriptions WHERE subscription_id=$1', [FIXTURE_SUBSCRIPTION])).rows[0]
  const bind = (tenantId: string) => pool.query('UPDATE billing_source_subscriptions SET control_tenant_id=$2,bound_at=now() WHERE subscription_id=$1', [FIXTURE_SUBSCRIPTION, tenantId])
  const releases = async (tenantId: string) => (await pool.query('SELECT entitlement FROM entitlement_releases WHERE control_tenant_id=$1', [tenantId])).rows

  it('handles every fixture in catalogue order: the row ends at revision 9, ended, and the free_until line was granted', async () => {
    const origin = await start()
    const tenantId = await seedTenant(pool)
    expect(await deliver(origin, fixture('subscription.created'))).toMatchObject({ status: 200, body: { received: true } })
    expect(await subscription()).toEqual({ revision: 1, status: 'founding', hold: 'unbound' })
    await bind(tenantId)
    for (const type of ['subscription.updated', 'subscription.ended', 'finance.invoice.paid']) expect(await deliver(origin, fixture(type))).toMatchObject({ status: 200, body: { received: true } })
    expect(await received()).toEqual([
      { type: 'finance.invoice.paid', status: 'handled', reason: null }, { type: 'subscription.created', status: 'handled', reason: null },
      { type: 'subscription.ended', status: 'handled', reason: null }, { type: 'subscription.updated', status: 'handled', reason: null }])
    expect(await subscription()).toMatchObject({ revision: 9, status: 'ended' })
    const [release, ...rest] = await releases(tenantId)
    expect(rest).toEqual([])
    expect(release!.entitlement.features).toMatchObject({ 'crm.enabled': true, 'appointments.enabled': true })
  })

  it('answers a replay as a duplicate and a new envelope of a stored revision as a no-op', async () => {
    const origin = await start()
    const tenantId = await seedTenant(pool)
    const created = fixture('subscription.created')
    await deliver(origin, created)
    await bind(tenantId)
    const updated = fixture('subscription.updated')
    expect((await deliver(origin, updated)).body).toEqual({ received: true })
    expect((await deliver(origin, updated)).body).toEqual({ received: true, duplicate: true })
    const before = { releases: await releases(tenantId), jobs: (await pool.query('SELECT id FROM shared_jobs WHERE control_tenant_id=$1', [tenantId])).rows }
    expect((await deliver(origin, updated, resigned(updated, '11111111-1111-4111-8111-111111111111', {}))).body).toEqual({ received: true })
    expect(await releases(tenantId)).toEqual(before.releases)
    expect((await pool.query('SELECT id FROM shared_jobs WHERE control_tenant_id=$1', [tenantId])).rows).toEqual(before.jobs)
    expect(before.releases).toHaveLength(1)
    expect(before.jobs).toHaveLength(1)
  })

  it('ignores an older revision: revision 2 stays after revision 1 arrives later', async () => {
    const origin = await start()
    expect((await deliver(origin, fixture('subscription.updated'))).status).toBe(200)
    expect((await deliver(origin, fixture('subscription.created'))).status).toBe(200)
    expect(await subscription()).toMatchObject({ revision: 2 })
    expect((await received()).every(item => item.status === 'handled')).toBe(true)
  })

  it('refuses a reopening of an ended subscription: the event is rejected as subscription_ended', async () => {
    const origin = await start()
    expect((await deliver(origin, fixture('subscription.ended'))).status).toBe(200)
    expect(await subscription()).toMatchObject({ revision: 9, status: 'ended' })
    const created = fixture('subscription.created')
    const answered = await deliver(origin, created, resigned(created, '22222222-2222-4222-8222-222222222222', { revision: 10, status: 'active' }))
    expect(answered.status).toBe(200)
    expect((await pool.query("SELECT status,reason FROM received_events WHERE id='22222222-2222-4222-8222-222222222222'")).rows).toEqual([{ status: 'rejected', reason: 'subscription_ended' }])
    expect(await subscription()).toMatchObject({ revision: 9, status: 'ended' })
  })
})
