import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { loadMigrations, migrate } from '../db.js'
import { url } from './commercial-helpers.js'

const suite = url ? describe : describe.skip
/** The tenant status and suspension reason a subscription asked for before the seam (commercial/suspension.ts, before schema_097). */
const tenantStatusSql = (alias: string) => `CASE WHEN (${alias}.state='suspended' OR ${alias}.manual_suspension) THEN 'suspended' ELSE 'active' END`
const suspensionReasonSql = (alias: string) => `CASE WHEN ${alias}.manual_suspension THEN 'vendor' WHEN ${alias}.state='suspended' THEN 'non_payment' END`
const SEAM_VERSION = 97
const digest = (n: number) => String(n).padStart(64, '0')

/**
 * schema_097 carries a database that ran schema_001..096 forward: every release and every tenant state it writes must equal
 * what the old order rule (subscription-reconfigure.ts) and the old subscription CASE (suspension.ts) said for the same rows.
 */
suite('schema_097 backfills the entitlement seam from billing', () => {
  const dbName = `liwan_control_scratch_seam${randomUUID().slice(0, 8).replace(/-/g, '')}`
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
        if (version >= SEAM_VERSION) continue
        // An empty database has no payment token to seal; the data-step migrations only check that the step is open.
        await client.query("SET LOCAL liwan.seal_payment_tokens = 'on'")
        await client.query(body)
        await client.query("SET LOCAL liwan.seal_payment_tokens = 'off'")
        await client.query('INSERT INTO schema_migrations(version) VALUES($1)', [version])
      }
      await client.query('COMMIT')
    } catch (error) { await client.query('ROLLBACK'); throw error } finally { client.release() }
  })
  afterAll(async () => {
    await pool?.end()
    if (!created) return
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`DROP DATABASE ${dbName}`) } finally { await admin.end() }
  })

  let revisionSeq = 0
  async function seedSubscription(state: string, manual: boolean, pushed: { status: string | null; reason: string | null; failures: number; expiry: number; pending: boolean }) {
    const tenant = randomUUID(), customer = randomUUID(), sub = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Old','saas','shared_managed',$2,true)", [tenant, `old-${tenant}`])
    await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Old customer',$2)", [customer, tenant])
    await pool.query(`INSERT INTO subscriptions(id,customer_id,tenant_id,state,manual_suspension,commercial_expiry_revision,tenant_status_pushed,
        tenant_suspension_reason_pushed,tenant_status_failures,tenant_status_next_at,tenant_status_pending_since)
      VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,CASE WHEN $9::int>0 THEN now() END,CASE WHEN $10::boolean THEN now() - interval '3 hours' END)`,
    [sub, customer, tenant, state, manual, pushed.expiry, pushed.status, pushed.reason, pushed.failures, pushed.pending])
    return { tenant, customer, sub }
  }
  async function seedRevision(sub: string, n: number) {
    const id = randomUUID()
    await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,$3,$4,$5)',
      [id, sub, ++revisionSeq, { entitlement: { modules: ['liwan_core'], features: { n }, digest: digest(n), compiler_version: 2, catalog_release_id: randomUUID() } }, randomUUID()])
    return id
  }
  async function seedDeliveredOrder(s: { customer: string; sub: string }, target: string, expected: string | null,
    o: { payment_state: string; fulfillment_state: string; cancelled?: boolean; replaces?: string; delivered?: boolean }) {
    const id = randomUUID()
    await pool.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,expected_applied_revision_id,payment_state,fulfillment_state,cancelled,
        idempotency_key,request_digest,due_now_minor,currency,exponent,replaces_order_id)
      VALUES($1,$2,$3,'change',$4,$5,$6,$7,$8,$9,$10,'d',0,'SAR',2,$11)`,
    [id, s.customer, s.sub, randomUUID(), target, expected, o.payment_state, o.fulfillment_state, o.cancelled ?? false, randomUUID(), o.replaces ?? null])
    if (o.delivered ?? true) await pool.query(`INSERT INTO fulfillment_effects(id,order_id,operation_id,applied_at) VALUES($1,$2,$3,CASE WHEN $4::boolean THEN now() END)`,
      [randomUUID(), id, randomUUID(), o.fulfillment_state === 'applied'])
    return id
  }

  it('writes releases and states that equal the old order rule and subscription CASE', async () => {
    const a = await seedSubscription('active', false, { status: 'active', reason: null, failures: 0, expiry: 4, pending: false })
    const a1 = await seedRevision(a.sub, 1), a2 = await seedRevision(a.sub, 2)
    const applied = await seedDeliveredOrder(a, a1, null, { payment_state: 'paid', fulfillment_state: 'applied' })
    await pool.query('UPDATE subscriptions SET applied_revision_id=$2,revision=revision+1 WHERE id=$1', [a.sub, a1])
    const cases = [
      await seedDeliveredOrder(a, a2, a1, { payment_state: 'paid', fulfillment_state: 'queued' }),
      await seedDeliveredOrder(a, a2, a1, { payment_state: 'not_required', fulfillment_state: 'failed' }),
      await seedDeliveredOrder(a, a2, a1, { payment_state: 'paid', fulfillment_state: 'queued', cancelled: true }),
      await seedDeliveredOrder(a, a2, a1, { payment_state: 'refunded', fulfillment_state: 'failed' }),
      await seedDeliveredOrder(a, a2, a1, { payment_state: 'awaiting_payment', fulfillment_state: 'not_started', replaces: applied }),
    ]
    const reversedApplied = await seedDeliveredOrder(a, a1, null, { payment_state: 'paid', fulfillment_state: 'applied' })
    await pool.query("UPDATE orders SET payment_state='reversed' WHERE id=$1", [reversedApplied])
    const reversedEarly = await seedDeliveredOrder(a, a2, a1, { payment_state: 'paid', fulfillment_state: 'queued' })
    await pool.query("UPDATE orders SET payment_state='reversed' WHERE id=$1", [reversedEarly])
    // A paid renewal that keeps the applied revision is applied without a delivery (fulfillment.ts renewalFastPath).
    const renewal = await seedDeliveredOrder(a, a1, a1, { payment_state: 'paid', fulfillment_state: 'applied', delivered: false })
    await seedDeliveredOrder(a, a2, a1, { payment_state: 'paid', fulfillment_state: 'not_started', delivered: false })
    const vendor = await seedSubscription('suspended', true, { status: 'suspended', reason: 'vendor', failures: 0, expiry: 0, pending: false })
    const dunning = await seedSubscription('suspended', false, { status: 'active', reason: null, failures: 6, expiry: 1, pending: true })
    const resumed = await seedSubscription('past_due', false, { status: 'suspended', reason: 'non_payment', failures: 2, expiry: 9, pending: true })
    const unknown = await seedSubscription('cancelled', false, { status: null, reason: null, failures: 0, expiry: 0, pending: true })
    const untenanted = randomUUID(), untenantedCustomer = randomUUID()
    await pool.query("INSERT INTO customers(id,name) VALUES($1,'No tenant')", [untenantedCustomer])
    await pool.query("INSERT INTO subscriptions(id,customer_id,state) VALUES($1,$2,'pending')", [untenanted, untenantedCustomer])

    const expectedReleases = (await pool.query(`SELECT o.id,o.payment_state,o.fulfillment_state,o.cancelled,o.target_revision_id,o.expected_applied_revision_id,
        r.snapshot->'entitlement' AS entitlement FROM orders o JOIN subscription_revisions r ON r.id=o.target_revision_id
      WHERE o.fulfillment_state='applied' OR EXISTS (SELECT 1 FROM fulfillment_effects e WHERE e.order_id=o.id)`)).rows
    const expectedStates = (await pool.query(`SELECT tenant_id,${tenantStatusSql('s')} AS status,${suspensionReasonSql('s')} AS reason,commercial_expiry_revision,
        tenant_status_pushed,tenant_suspension_reason_pushed,tenant_status_failures,tenant_status_next_at,tenant_status_pending_since
      FROM subscriptions s WHERE tenant_id IS NOT NULL`)).rows

    expect(await migrate(pool)).toEqual({ before: SEAM_VERSION - 1, after: SEAM_VERSION })

    const releases = new Map((await pool.query('SELECT * FROM entitlement_releases')).rows.map(r => [r.id, r]))
    expect(releases.size).toBe(expectedReleases.length)
    for (const o of expectedReleases) {
      const release = releases.get(o.id)
      // The order rule of subscription-reconfigure.ts, read over the order alone.
      const released = !o.cancelled && (['paid', 'not_required'].includes(o.payment_state) || (o.payment_state === 'reversed' && o.fulfillment_state === 'applied'))
      expect(release.authorized).toBe(released)
      expect(release.applied_at !== null).toBe(o.fulfillment_state === 'applied')
      expect(release).toMatchObject({ control_tenant_id: a.tenant, source: 'billing', revision_id: o.target_revision_id,
        entitlement: { modules: o.entitlement.modules, features: o.entitlement.features, digest: o.entitlement.digest, compiler_version: o.entitlement.compiler_version } })
    }
    expect([...releases.values()].map(r => Number(r.seq)).sort((x, y) => x - y)).toEqual(expectedReleases.map((_, i) => i + 1))
    expect(releases.get(cases[4]).authorized).toBe(false)
    expect(releases.get(reversedApplied).authorized).toBe(true)
    expect(releases.get(reversedEarly).authorized).toBe(false)

    const states = new Map((await pool.query('SELECT * FROM entitlement_state')).rows.map(r => [r.control_tenant_id, r]))
    expect(states.size).toBe(expectedStates.length)
    for (const s of expectedStates) {
      expect(states.get(s.tenant_id)).toMatchObject({ status: s.status, suspension_reason: s.reason, ended_at: null, coverage_revision: s.commercial_expiry_revision,
        status_pushed: s.tenant_status_pushed, suspension_reason_pushed: s.tenant_suspension_reason_pushed, status_failures: s.tenant_status_failures,
        status_next_at: s.tenant_status_next_at, status_pending_since: s.tenant_status_pending_since })
    }
    // The applied release is the newest applied order of the applied revision, a renewal applied without a delivery included.
    expect(states.get(a.tenant).applied_release_id).toBe(renewal)
    // A later release of a backfilled tenant continues the count.
    expect(Number(states.get(a.tenant).release_seq)).toBe(expectedReleases.length)
    for (const s of [vendor, dunning, resumed, unknown]) expect(Number(states.get(s.tenant).release_seq)).toBe(0)
    for (const s of [vendor, dunning, resumed, unknown]) expect(states.get(s.tenant).applied_release_id).toBeNull()

    const columns = (await pool.query("SELECT column_name FROM information_schema.columns WHERE table_name='subscriptions'")).rows.map(r => r.column_name)
    for (const moved of ['commercial_expiry_revision', 'tenant_status_pushed', 'tenant_suspension_reason_pushed', 'tenant_status_failures', 'tenant_status_next_at', 'tenant_status_pending_since'])
      expect(columns).not.toContain(moved)
    // The guard no longer exempts anything that moved, and still demands a revision bump for a real change.
    await expect(pool.query("UPDATE subscriptions SET state='active' WHERE id=$1", [vendor.sub])).rejects.toThrow(/subscription_revision_conflict/)
    await pool.query("UPDATE subscriptions SET state='active',manual_suspension=false,revision=revision+1 WHERE id=$1", [vendor.sub])
    expect((await pool.query('SELECT status,suspension_reason FROM entitlement_state WHERE control_tenant_id=$1', [vendor.tenant])).rows[0]).toEqual({ status: 'active', suspension_reason: null })
    // A release recorded after the migration takes the next number.
    const later = await seedDeliveredOrder(a, a2, a1, { payment_state: 'paid', fulfillment_state: 'queued' })
    expect(Number((await pool.query('SELECT seq FROM entitlement_releases WHERE id=$1', [later])).rows[0].seq)).toBe(expectedReleases.length + 1)
  })
})
