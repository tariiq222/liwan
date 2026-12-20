import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { randomUUID, createHash } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { url, client } from './commercial-helpers.js'
import { dealDesk, type DealDesk } from './helpers/agreements.js'
import { pushCatalogEntitlement } from '../commercial/catalog-entitlements.js'
import { pendingChangeRefusal } from '../commercial/cancellation-rules.js'
import { processFulfillmentOutbox } from '../commercial/fulfillment.js'
import { buildRenewalOn, generateRenewals } from '../commercial/renewals.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { recordUsage } from '../commercial/usage.js'
import { migrate, transaction } from '../db.js'

const suite = url ? describe.sequential : describe.skip
const REASON = 'Catalog entitlement follow'
/** What every customer here pays a month. */
const AGREED = 15000
const LIMIT = 'projects.max_projects'
const NEW_APP = 'fieldwork.enabled'

suite('catalog entitlement follow', () => {
  // The push sweeps every eligible subscription, so other suites must not share this database.
  const dbName = `liwan_control_scratch_catalog${randomUUID().replaceAll('-', '')}`
  const withDb = (name: string) => {
    const connection = new URL(url!)
    connection.pathname = `/${name}`
    return connection.toString()
  }
  let pool: Pool
  let api: ReturnType<typeof client>
  let created = false
  let desk: DealDesk, raised: any
  let pushSub: { id: string }

  async function publishResponse(solution: unknown) {
    const version = `commercial-${randomUUID()}`
    const raw = JSON.stringify(solution)
    await pool.query("INSERT INTO catalog_entries(id,version,status,solution,source_sha256) VALUES($1,$2,'published',$3,$4)",
      [randomUUID(), version, solution, createHash('sha256').update(raw).digest('hex')])
    return api('POST', '/catalog/releases', { catalog_version: version, reason: REASON })
  }
  async function publish(solution: unknown) {
    const created = await publishResponse(solution)
    expect(created.status, JSON.stringify(created.body)).toBe(201)
    expect(created.body.id, JSON.stringify(created.body)).toBeTruthy()
    return created.body
  }
  async function catalogOrders(id: string) {
    return (await pool.query("SELECT count(*)::int AS n FROM orders WHERE subscription_id=$1 AND idempotency_key LIKE 'catalog-release:%'", [id])).rows[0].n as number
  }
  function catalog(ceiling: number | 'drop' | 'drop-limit', extra = false) {
    const solution = JSON.parse(JSON.stringify(base))
    const projects = solution.tiers.find((t: any) => t.id === 'projects')
    if (ceiling === 'drop') solution.tiers = solution.tiers.filter((t: any) => t.id !== 'projects')
    else if (ceiling === 'drop-limit') projects.features = projects.features.filter((f: string) => !f.startsWith('limit:projects.max_projects'))
    else projects.features = projects.features.map((f: string) => f.startsWith('limit:projects.max_projects') ? `limit:projects.max_projects:${ceiling}` : f)
    if (extra) solution.tiers.push({
      id: 'fieldwork', name: 'Fieldwork', description: 'An application a later release adds', sellable: true,
      modules: ['liwan_fieldwork'], features: ['boolean:fieldwork.enabled', 'limit:fieldwork.max_jobs:0'],
    })
    return solution
  }
  async function snapshotOf(revisionId: string) {
    return (await pool.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [revisionId])).rows[0].snapshot
  }
  async function appliedOf(id: string) {
    const row = (await pool.query('SELECT applied_revision_id, target_revision_id FROM subscriptions WHERE id=$1', [id])).rows[0]
    return { ...row, snapshot: await snapshotOf(row.applied_revision_id) }
  }
  /** A customer of the projects application, sold on the newest release, whose first period started `daysAgo` days ago. */
  async function subscribe(daysAgo = 0) {
    const { id } = await desk.customer()
    const { order } = await desk.sell(id, { apps: ['projects'], recurring_minor: AGREED }, { now: new Date(Date.now() - daysAgo * 86_400_000) })
    await desk.settle(order.id)
    return { id: order.subscription_id as string }
  }
  async function renew(id: string, start: string) {
    return transaction(pool, async client => {
      const sub = (await client.query('SELECT * FROM subscriptions WHERE id=$1 FOR UPDATE', [id])).rows[0]
      return buildRenewalOn(client, sub, { now: new Date('2026-12-01T08:00:00Z'), start })
    })
  }
  let base: any
  beforeAll(async () => {
    const admin = new Pool({ connectionString: withDb('postgres') })
    try {
      await admin.query(`CREATE DATABASE ${dbName}`)
      created = true
    } finally {
      await admin.end()
    }
    pool = new Pool({ connectionString: withDb(dbName), max: 4 })
    api = client(pool)
    await migrate(pool, { allowEmptyDatabase: true })
    base = JSON.parse((await readFile(new URL('../../../../deploy/catalog/solutions/platform_v5.json', import.meta.url))).toString())
    desk = await dealDesk(pool)
    await publish(catalog(5))
    pushSub = { id: (await subscribe()).id }
  })
  afterAll(async () => {
    await pool?.end()
    if (!created) return
    const admin = new Pool({ connectionString: withDb('postgres') })
    try {
      await admin.query(`DROP DATABASE ${dbName}`)
    } finally {
      await admin.end()
    }
  })

  it('returns 201 and creates no order when a republished release leaves the feature map unchanged', async () => {
    const before = await appliedOf(pushSub.id)
    const created = await publishResponse(catalog(5))
    expect(created.status, JSON.stringify(created.body)).toBe(201)
    expect(created.body.id).toBeTruthy()
    const after = await appliedOf(pushSub.id)
    expect(after.target_revision_id).toBeNull()
    expect(after.snapshot.entitlement.features).toEqual(before.snapshot.entitlement.features)
    expect(await catalogOrders(pushSub.id)).toBe(0)
  })

  it('delivers a raised owned limit after the push, never a new application, and not twice', async () => {
    const before = await appliedOf(pushSub.id)
    expect(before.snapshot.entitlement.features[LIMIT]).toBe(5)
    expect(before.snapshot.entitlement.features[NEW_APP]).toBeUndefined()
    expect(before.target_revision_id).toBeNull()
    // Publishing the release is the push: the route delivers it before the response returns.
    raised = await publish(catalog(20, true))
    const after = await appliedOf(pushSub.id)
    const sub = (await pool.query('SELECT * FROM subscriptions WHERE id=$1', [pushSub.id])).rows[0]
    const follow = (await pool.query("SELECT target_revision_id FROM orders WHERE subscription_id=$1 AND idempotency_key LIKE 'catalog-release:%'", [pushSub.id])).rows[0]
    const delivered = await snapshotOf(follow.target_revision_id)
    expect(after.target_revision_id).toBeNull()
    expect(await pendingChangeRefusal(pool, sub)).toBeNull()
    expect(after.snapshot.entitlement.features[LIMIT]).toBe(5)
    expect(delivered.entitlement.features[LIMIT]).toBe(20)
    expect(delivered.apps).toEqual(before.snapshot.apps)
    expect(delivered.entitlement.features[NEW_APP]).toBe(false)
    expect(await catalogOrders(pushSub.id)).toBe(1)
    const tenant = sub.tenant_id as string
    const slug = `t${tenant.replaceAll('-', '')}`
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)',
      [tenant, slug, `${slug}.test`, `liwan_scratch_${slug.slice(1)}`])
    await processFulfillmentOutbox(pool)
    expect((await pool.query("SELECT count(*)::int AS n FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='reconfigure' AND payload->'authority'->>'target_revision_id'=$2", [tenant, follow.target_revision_id])).rows[0].n).toBe(1)
    expect((await pool.query('SELECT target_revision_id FROM subscriptions WHERE id=$1', [pushSub.id])).rows[0].target_revision_id).toBeNull()
    const second = await pushCatalogEntitlement(pool, { id: raised.id })
    expect(second.pushed).toBe(0)
    expect(second.failed).toBe(0)
    expect(await catalogOrders(pushSub.id)).toBe(1)
  })

  it('recompiles the renewal entitlement and keeps the agreed price', async () => {
    const bought = await subscribe()
    const applied = await appliedOf(bought.id)
    expect(applied.snapshot.entitlement.features[LIMIT]).toBe(20)
    await publish(catalog(25, true))
    const renewal = await renew(bought.id, '2027-01-01')
    expect(renewal).not.toBeNull()
    expect(renewal!.order.due_now.minor).toBe(AGREED)
    expect(renewal!.invoice!.total.minor).toBe(AGREED)
    // A renewal does not open a target revision. The catalog push delivers the feature change.
    expect(renewal!.order.target_revision_id).toBe(applied.applied_revision_id)
    expect((await appliedOf(bought.id)).target_revision_id).toBeNull()
  })

  it('keeps the pinned entitlement when the latest release refuses to compile', async () => {
    const bought = await subscribe()
    const applied = await appliedOf(bought.id)
    await publish(catalog('drop'))
    const incompatibilities = async () => (await pool.query("SELECT count(*)::int AS n FROM audit_events WHERE action='catalog_release.entitlement_incompatible' AND subject=$1", [bought.id])).rows[0].n
    const recorded = await incompatibilities()
    const logged: string[] = []
    const spy = vi.spyOn(console, 'error').mockImplementation(line => { logged.push(String(line)) })
    let renewal: Awaited<ReturnType<typeof renew>>
    try {
      renewal = await renew(bought.id, '2027-02-01')
    } finally {
      spy.mockRestore()
    }
    expect(renewal).not.toBeNull()
    expect(logged.some(line => line.includes('commercial_entitlement_recompile_fallback'))).toBe(true)
    expect(renewal!.order.target_revision_id).toBe(applied.applied_revision_id)
    expect(renewal!.order.due_now.minor).toBe(AGREED)
    expect((await appliedOf(bought.id)).snapshot.entitlement.digest).toBe(applied.snapshot.entitlement.digest)
    expect(await incompatibilities()).toBe(recorded + 1)
  })

  it('reports a failed push and creates no order when a release removes an owned application', async () => {
    await publish(catalog(20, true))
    const bought = await subscribe()
    const created = await publishResponse(catalog('drop'))
    expect(created.status, JSON.stringify(created.body)).toBe(201)
    expect(created.body.id).toBeTruthy()
    expect(created.body.failures).toEqual(expect.arrayContaining([
      expect.objectContaining({ subscription_id: bought.id, code: 'unknown_app' }),
    ]))
    expect(await catalogOrders(bought.id)).toBe(0)
    expect((await pool.query('SELECT target_revision_id FROM subscriptions WHERE id=$1', [bought.id])).rows[0].target_revision_id).toBeNull()
    expect((await pool.query("SELECT reason FROM audit_events WHERE action='catalog_release.entitlement_incompatible' AND subject=$1", [bought.id])).rows[0].reason).toBe('unknown_app')
  })

  it('refuses a release that removes a limit the customer exceeds and creates no change order', async () => {
    await publish(catalog(20, true))
    const bought = await subscribe()
    const tenant = (await pool.query('SELECT tenant_id FROM subscriptions WHERE id=$1', [bought.id])).rows[0].tenant_id
    await recordUsage(pool, { tenant_id: tenant, observed_at: new Date(), metrics: { [LIMIT]: 5 }, limit_gates: { [LIMIT]: ['pmo.enabled'] }, source: 'catalog-follow' })
    const created = await publishResponse(catalog('drop-limit'))
    expect(created.status, JSON.stringify(created.body)).toBe(201)
    expect(created.body.failures).toEqual(expect.arrayContaining([
      expect.objectContaining({ subscription_id: bought.id, code: 'downgrade_below_usage', field: LIMIT, used: 5 }),
    ]))
    expect(await catalogOrders(bought.id)).toBe(0)
    expect((await pool.query('SELECT target_revision_id FROM subscriptions WHERE id=$1', [bought.id])).rows[0].target_revision_id).toBeNull()
  })

  it('follows a release in the period the first ordinary renewal paid for, and gives the new revision that period', async () => {
    const bought = await subscribe(35)
    const [renewal] = await generateRenewals(pool, { subscription_id: bought.id, returnOrigin: fixedReturnOrigin('https://liwan.test') })
    await pool.query("UPDATE orders SET payment_state='paid',fulfillment_state='applied' WHERE id=$1", [renewal!.id])
    await pool.query("UPDATE invoices SET status='paid',paid_at=now() WHERE order_id=$1", [renewal!.id])
    const period = (await pool.query('SELECT period_start::text AS start,period_end::text AS "end" FROM renewals WHERE order_id=$1', [renewal!.id])).rows[0]
    await pool.query("UPDATE subscriptions SET state='active',renewal_at=$2,revision=revision+1 WHERE id=$1", [bought.id, period.end])
    expect((await appliedOf(bought.id)).snapshot.period_end).toBe(period.start)
    await publish(catalog(30))
    expect(await catalogOrders(bought.id)).toBe(1)
    const follow = (await pool.query("SELECT target_revision_id FROM orders WHERE subscription_id=$1 AND idempotency_key LIKE 'catalog-release:%'", [bought.id])).rows[0]
    const delivered = await snapshotOf(follow.target_revision_id)
    expect(delivered.entitlement.features[LIMIT]).toBe(30)
    expect([delivered.period_start, delivered.period_end]).toEqual([period.start, period.end])
  })

  it.each([['suspended for non-payment', "state='suspended'"], ['cancelled', "state='cancelled'"], ['suspended by the vendor', 'manual_suspension=true']])('never touches a subscription that is %s', async (_name, stop) => {
    const bought = await subscribe()
    await pool.query(`UPDATE subscriptions SET ${stop},revision=revision+1 WHERE id=$1`, [bought.id])
    const before = (await pool.query('SELECT * FROM subscriptions WHERE id=$1', [bought.id])).rows[0]
    await publish(catalog(30))
    expect(await catalogOrders(bought.id)).toBe(0)
    expect((await pool.query('SELECT * FROM subscriptions WHERE id=$1', [bought.id])).rows[0]).toEqual(before)
  })
})
