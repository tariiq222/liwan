import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { createRelease } from '../../commercial/catalog-releases.js'
import { setup, url } from '../../__tests__/commercial-helpers.js'
import { transaction } from '../../db.js'
import { recordStatusPushed } from '../../entitlements/lifecycle.js'
import { runSubscriptionReconfigure, type SubscriptionRunner } from '../../shared/subscription-reconfigure.js'
import type { SubscriptionSnapshot } from '../../events/catalogue.js'
import { recoverDeliveries } from '../delivery-recovery.js'
import { evaluateSubscription } from '../evaluate.js'
import type { BillingSourceContext } from '../mapping.js'
import { applySnapshot } from '../snapshot-store.js'
import { MAPPING, NO_PRODUCTS, seedTenant, snapshotOf } from './support.js'

const suite = url ? describe : describe.skip
const MINUTE = 60_000

suite('billing source: a change that arrives while a delivery is with the tenant', () => {
  const pool = new Pool({ connectionString: url })
  const ctx: BillingSourceContext = { mapping: { ...MAPPING, products: { ...MAPPING.products, 'APP-INBOX': { kind: 'app', app: 'inbox' } } }, now: () => new Date() }
  const tenants: string[] = []
  let counter = 0

  beforeAll(async () => {
    const { version } = await setup(pool)
    await createRelease(pool, { issuer: 'billing-source-test', actorUid: 7 }, { catalog_version: version, reason: 'delivery overlap tests' }, NO_PRODUCTS)
  })
  afterAll(async () => {
    // Nothing is left open for the suites that share this database.
    await pool.query("UPDATE shared_jobs SET state='failed',lease_until=NULL WHERE control_tenant_id=ANY($1::uuid[]) AND state IN ('queued','running','needs_intervention')", [tenants])
    await pool.end()
  })

  type Lines = SubscriptionSnapshot['lines']
  const crm = { product_code: 'APP-CRM', quantity: 1, free_until: null }
  const inbox = (channels?: number): Lines => [{ product_code: 'APP-INBOX', quantity: 1, free_until: null, ...(channels === undefined ? {} : { limits: { 'inbox.channels': channels } }) }]

  /** A workspace that runs a delivered release of these lines, with what its Odoo holds: the revision and the features written there. */
  async function workspace(lines: Lines) {
    const id = Date.now() * 10 + ++counter, tenantId = await seedTenant(pool)
    const odoo: { revision: string | null; features: Record<string, unknown>; overUsed?: number } = { revision: null, features: {} }
    let revision = 0
    tenants.push(tenantId)
    await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Overlap customer',$2)", [randomUUID(), tenantId])
    const evaluate = () => transaction(pool, client => evaluateSubscription(client, String(id), ctx))
    const change = (next: Lines, over: Partial<SubscriptionSnapshot> = {}) =>
      transaction(pool, client => applySnapshot(client, snapshotOf({ id, revision: ++revision, status: 'active', lines: next, ...over }), 'pull', ctx))
    const row = async () => (await pool.query('SELECT hold,evaluated_at FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0]
    const jobs = async () => (await pool.query('SELECT id,state FROM shared_jobs WHERE control_tenant_id=$1 ORDER BY created_at,id', [tenantId])).rows as { id: string; state: string }[]
    /** Runs the queued job as the worker does. The tenant takes a job only from the revision it runs; `during` happens after the write and before the next heartbeat; the limit named by `overUsed` is below what the tenant uses. */
    const run = async (during?: () => Promise<unknown>, on = pool) => {
      const queued = (await jobs()).find(job => job.state === 'queued')
      if (!queued) throw new Error('no queued job')
      const runner: SubscriptionRunner = async ({ job, assertOwned }: { job: SharedReconfigureJob; assertOwned: () => Promise<void> }) => {
        const { authority } = job
        if (![null, authority.previous_revision_id, authority.target_revision_id].includes(odoo.revision)) throw new Error('stale_target')
        if (odoo.overUsed !== undefined && authority.entitlement.features['inbox.channels'] === odoo.overUsed) throw new Error('downgrade_below_usage')
        await assertOwned()
        Object.assign(odoo, { revision: authority.target_revision_id, features: authority.entitlement.features })
        await during?.()
        await assertOwned()
        return { order_id: authority.order_id, database: job.binding.database, tenant_id: job.binding.database, target_revision_id: authority.target_revision_id,
          observed_entitlement_digest: authority.entitlement.digest, observed_at: new Date().toISOString(), branch_bindings: [], modules_installed: [], root_company_id: 1 }
      }
      const result = await runSubscriptionReconfigure(on, queued.id, runner)
      if (result.state === 'contended') throw new Error('another suite left a running job in this database')
      return result
    }
    /** What the worker's ticks do until nothing is left: the recovery, the evaluation, then the queued job. */
    const settle = async () => {
      for (let tick = 0; tick < 4; tick++) {
        await recoverDeliveries(pool, new Date(Date.now() + tick * 2 * 60 * MINUTE))
        await evaluate()
        if ((await jobs()).some(job => job.state === 'queued')) await run().catch(error => { if (!(error instanceof Error) || error.message.startsWith('another suite')) throw error })
      }
    }
    await change(lines)
    await pool.query('UPDATE billing_source_subscriptions SET control_tenant_id=$2,bound_at=now() WHERE subscription_id=$1', [id, tenantId])
    await evaluate()
    await run()
    await evaluate()
    expect(await row()).toMatchObject({ hold: null })
    return { tenantId, odoo, before: { ...odoo }, evaluate, change, row, jobs, run, settle }
  }
  type Workspace = Awaited<ReturnType<typeof workspace>>
  const expectSettled = async (w: Workspace) => {
    expect((await w.jobs()).filter(job => !['verified', 'failed'].includes(job.state))).toEqual([])
    expect(await w.row()).toMatchObject({ hold: null })
  }

  it('lets the running delivery of a limit land when the limit is cleared, then delivers the clearing', async () => {
    const w = await workspace(inbox())
    await w.change(inbox(5))
    await w.run(async () => {
      await w.change(inbox())
      expect(await w.row()).toMatchObject({ hold: 'delivery_in_flight' })
    })
    expect(w.odoo.features).toMatchObject({ 'inbox.channels': 5 })
    await w.settle()
    expect(w.odoo.features).toMatchObject({ 'inbox.channels': null })
    await expectSettled(w)
    await w.change(inbox(7))
    await w.settle()
    expect(w.odoo.features).toMatchObject({ 'inbox.channels': 7 })
    await expectSettled(w)
  })

  it('switches an application off then on: a delivery nobody started is withdrawn, a running one lands and is followed by the new one', async () => {
    const both = [crm, ...inbox()]
    const quick = await workspace(both)
    await quick.change([crm])
    await quick.change(both)
    expect((await quick.jobs()).map(job => job.state)).toEqual(['verified', 'failed'])
    await expectSettled(quick)
    const running = await workspace(both)
    await running.change([crm])
    await running.run(() => running.change(both))
    expect(running.odoo.features).toMatchObject({ 'inbox.enabled': false })
    await running.settle()
    expect(running.odoo.features).toMatchObject({ 'inbox.enabled': true })
    await expectSettled(running)
  })

  it('keeps the hold when the delivery that landed is not what the subscription says now, and asks for its evaluation', async () => {
    const w = await workspace(inbox(3))
    await w.change(inbox(5))
    await w.run(() => w.change(inbox()))
    expect(w.odoo.features).toMatchObject({ 'inbox.channels': 5 })
    expect(await w.row()).toEqual({ hold: 'delivery_in_flight', evaluated_at: null })
    await w.settle()
    expect(w.odoo.features).toMatchObject({ 'inbox.channels': null })
    await expectSettled(w)
  })

  it('clears the hold at once when the delivery that landed is what the subscription says', async () => {
    const w = await workspace(inbox(3))
    await w.change(inbox(5))
    await w.run()
    expect(await w.row()).toMatchObject({ hold: null })
  })

  it('does not withdraw a stopped delivery that may have written, nor its queued retry', async () => {
    const w = await workspace(inbox())
    await w.change(inbox(5))
    await expect(w.run(async () => { throw new Error('effect_timeout') })).rejects.toThrow('effect_timeout')
    await w.change(inbox())
    expect(await w.row()).toMatchObject({ hold: 'delivery_failed' })
    const now = Date.now()
    await recoverDeliveries(pool, new Date(now))
    await recoverDeliveries(pool, new Date(now + 6 * MINUTE))
    expect((await w.jobs()).at(-1)).toMatchObject({ state: 'queued' })
    await w.evaluate()
    expect(await w.row()).toMatchObject({ hold: 'delivery_in_flight' })
    // Another number is no reason to withdraw it either: the tenant accepts a release only from the revision it runs.
    await w.change(inbox(7))
    expect(await w.jobs()).toHaveLength(2)
    expect(await w.row()).toMatchObject({ hold: 'delivery_in_flight' })
    await w.settle()
    expect(w.odoo.features).toMatchObject({ 'inbox.channels': 7 })
    await expectSettled(w)
  })

  it.each(['needs_intervention', 'queued'] as const)('closes a delivery that may have written and is %s once the workspace has ended', async start => {
    const w = await workspace(inbox())
    await w.change(inbox(5))
    await expect(w.run(async () => { throw new Error('effect_timeout') })).rejects.toThrow('effect_timeout')
    const now = Date.now()
    await recoverDeliveries(pool, new Date(now))
    if (start === 'queued') await recoverDeliveries(pool, new Date(now + 6 * MINUTE))
    expect((await w.jobs()).at(-1)).toMatchObject({ state: start })
    await w.change(inbox(5), { status: 'ended', renewal_date: null })
    await recordStatusPushed(pool, w.tenantId, 'suspended', 'non_payment')
    await w.evaluate()
    expect((await pool.query('SELECT status FROM entitlement_state WHERE control_tenant_id=$1', [w.tenantId])).rows[0].status).toBe('ended')
    await recoverDeliveries(pool, new Date(now + 6 * MINUTE))
    expect((await w.jobs()).at(-1)).toMatchObject({ state: 'failed' })
    await expectSettled(w)
  })

  it('goes on with the next change when a delivery that was interrupted is then refused for its use', async () => {
    const w = await workspace(inbox())
    await w.change(inbox(5))
    await w.run(async () => { throw new Error('effect_timeout') }).catch(() => {})
    // The attempt wrote nothing after all, and the tenant refuses the number from now on.
    Object.assign(w.odoo, w.before, { overUsed: 5 })
    for (let round = 0; round < 3; round++) await w.settle()
    await w.change(inbox(7))
    await w.settle()
    expect(w.odoo.features).toMatchObject({ 'inbox.channels': 7 })
    await expectSettled(w)
  })

  it('finishes a delivery whose release was recorded as applied before its job could be, so the next change goes on', async () => {
    const w = await workspace(inbox())
    await w.change(inbox(5))
    // The first statement after the source recorded the receipt fails.
    const failing = new Proxy(pool, { get(target, key) {
      if (key === 'query') return async (sql: string, values: unknown[]) => { if (sql.includes('commercial_expiry_supported')) throw new Error('connection lost'); return target.query(sql, values) }
      const value = Reflect.get(target, key, target)
      return typeof value === 'function' ? value.bind(target) : value
    } })
    await expect(w.run(undefined, failing)).rejects.toThrow('connection lost')
    expect((await w.jobs()).at(-1)).toMatchObject({ state: 'needs_intervention' })
    await w.change(inbox(7))
    expect(await w.row()).toMatchObject({ hold: 'delivery_failed' })
    await w.settle()
    expect((await w.jobs()).map(job => job.state)).toEqual(['verified', 'verified', 'verified'])
    expect(w.odoo.features).toMatchObject({ 'inbox.channels': 7 })
    await expectSettled(w)
  })

  it('lets a running delivery land when the subscription is suspended meanwhile, and goes on once it is active again', async () => {
    const w = await workspace(inbox())
    await w.change(inbox(5))
    await w.run(() => w.change(inbox(5), { status: 'suspended' }))
    expect((await w.jobs()).at(-1)).toMatchObject({ state: 'verified' })
    await w.change(inbox())
    await w.settle()
    expect(w.odoo.features).toMatchObject({ 'inbox.channels': null })
    await expectSettled(w)
  })
})
