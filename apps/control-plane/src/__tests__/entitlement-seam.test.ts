import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool, type PoolClient } from 'pg'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { setup, url } from './commercial-helpers.js'
import { transaction } from '../db.js'
import { pushCommercialExpiry } from '../commercial/expiry-push.js'
import { assertReleaseAuthority } from '../entitlements/authority.js'
import { deliveryTarget } from '../entitlements/delivery.js'
import { bumpCoverageRevision, markApplied, releaseOf } from '../entitlements/store.js'
import { PRE_WRITE_REFUSALS } from '../shared/commercial-recovery.js'
import { applyReceipt } from '../commercial/fulfillment.js'
import { forgetPushedStatus, PENDING_STATUS_SQL, recordStatusPushed } from '../entitlements/lifecycle.js'

const suite = url ? describe : describe.skip
/** The tenant status and suspension reason a subscription asked for before the seam (commercial/suspension.ts, before schema_098). */
const tenantStatusSql = (alias: string) => `CASE WHEN (${alias}.state='suspended' OR ${alias}.manual_suspension) THEN 'suspended' ELSE 'active' END`
const suspensionReasonSql = (alias: string) => `CASE WHEN ${alias}.manual_suspension THEN 'vendor' WHEN ${alias}.state='suspended' THEN 'non_payment' END`
const digest = (n: number) => String(n).padStart(64, '0')
const entitlement = (n: number) => ({ modules: ['liwan_core'], features: { 'tasks.enabled': true }, digest: digest(n), compiler_version: 1 })

/** The order rule of subscription-reconfigure.ts, stated over the order alone. */
const releasedByOrder = (o: { payment_state: string; fulfillment_state: string; cancelled: boolean }) =>
  !o.cancelled && (['paid', 'not_required'].includes(o.payment_state) || (o.payment_state === 'reversed' && o.fulfillment_state === 'applied'))

suite('entitlement seam', () => {
  const pool = new Pool({ connectionString: url })
  beforeAll(async () => { await setup(pool) })
  afterAll(async () => { await pool.end() })

  async function tenant() {
    const id = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Seam','saas','shared_managed',$2,true)", [id, `seam-${id}`])
    return id
  }
  async function subscription(tenantId: string | null, state = 'active') {
    const customer = randomUUID(), id = randomUUID()
    await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Seam customer',$2)", [customer, tenantId])
    await pool.query('INSERT INTO subscriptions(id,customer_id,tenant_id,state) VALUES($1,$2,$3,$4)', [id, customer, tenantId, state])
    return { id, customer }
  }
  let revisionSeq = 0
  async function revision(subscriptionId: string, n: number) {
    const id = randomUUID()
    await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,$3,$4,$5)',
      [id, subscriptionId, ++revisionSeq, { entitlement: { ...entitlement(n), catalog_release_id: randomUUID() } }, randomUUID()])
    return id
  }
  async function order(sub: { id: string; customer: string }, target: string, over: { payment_state?: string; fulfillment_state?: string; replaces?: string } = {}) {
    const id = randomUUID()
    await pool.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent,replaces_order_id)
      VALUES($1,$2,$3,'change',$4,$5,$6,$7,$8,'d',0,'SAR',2,$9)`,
    [id, sub.customer, sub.id, randomUUID(), target, over.payment_state ?? 'paid', over.fulfillment_state ?? 'not_started', randomUUID(), over.replaces ?? null])
    return id
  }
  const deliver = (orderId: string) => pool.query('INSERT INTO fulfillment_effects(id,order_id,operation_id) VALUES($1,$2,$3)', [randomUUID(), orderId, randomUUID()])
  const setOrder = (id: string, set: string) => pool.query(`UPDATE orders SET ${set} WHERE id=$1`, [id])
  const setSubscription = (id: string, set: string) => pool.query(`UPDATE subscriptions SET ${set},revision=revision+1 WHERE id=$1`, [id])

  /** Every release of the tenant agrees with the order rule of its order. */
  async function expectReleasesMatchOrders(tenantId: string) {
    const rows = (await pool.query('SELECT r.authorized,o.payment_state,o.fulfillment_state,o.cancelled FROM entitlement_releases r JOIN orders o ON o.id=r.id WHERE r.control_tenant_id=$1', [tenantId])).rows
    expect(rows.length).toBeGreaterThan(0)
    for (const row of rows) expect(row.authorized).toBe(releasedByOrder(row))
  }
  /** The tenant's status and reason equal what the old subscription CASE asks for. */
  async function expectStatusMatchesSubscription(tenantId: string) {
    const row = (await pool.query(`SELECT st.status,st.suspension_reason,${tenantStatusSql('s')} AS wanted,${suspensionReasonSql('s')} AS reason
      FROM entitlement_state st JOIN subscriptions s ON s.tenant_id=st.control_tenant_id WHERE st.control_tenant_id=$1`, [tenantId])).rows[0]
    expect(row.status).toBe(row.wanted)
    expect(row.suspension_reason).toBe(row.reason)
  }
  /** A status write names its writer (`liwan.entitlement_writer`, schema_099): these tests stand in for billing's own. */
  async function asBilling(sql: string, params: unknown[]) {
    const client = await pool.connect()
    try {
      await client.query('BEGIN')
      await client.query("SELECT set_config('liwan.entitlement_writer','billing',true)")
      const result = await client.query(sql, params)
      await client.query('COMMIT')
      return result
    } catch (error) { await client.query('ROLLBACK'); throw error } finally { client.release() }
  }
  const state = async (tenantId: string) => (await pool.query('SELECT * FROM entitlement_state WHERE control_tenant_id=$1', [tenantId])).rows[0]

  it('creates a release when a delivery is recorded', async () => {
    const t = await tenant(), sub = await subscription(t)
    const r1 = await revision(sub.id, 1), r2 = await revision(sub.id, 2)
    const first = await order(sub, r1)
    await deliver(first)
    await setSubscription(sub.id, `applied_revision_id='${r1}'`)
    const second = await order(sub, r2)
    await deliver(second)
    const a = await releaseOf(pool, first), b = await releaseOf(pool, second)
    expect(a).toMatchObject({ control_tenant_id: t, source: 'billing', revision_id: r1, authorized: true, applied_at: null })
    expect(b).toMatchObject({ revision_id: r2, entitlement: entitlement(2) })
    // A replayed effect row (fulfillment.ts upserts it) adds no second release.
    await pool.query(`INSERT INTO fulfillment_effects(id,order_id,operation_id) VALUES($1,$2,'x') ON CONFLICT(order_id) DO UPDATE SET order_id=EXCLUDED.order_id`, [randomUUID(), second])
    expect((await pool.query('SELECT count(*)::int AS n FROM entitlement_releases WHERE control_tenant_id=$1', [t])).rows[0].n).toBe(2)
  })

  it('refuses a release for a subscription without a tenant', async () => {
    const sub = await subscription(null), r = await revision(sub.id, 3)
    await expect(deliver(await order(sub, r))).rejects.toThrow(/entitlement_release_tenant_required/)
  })

  it('keeps authorized equal to the order rule through payment, cancellation, reversal and replacement', async () => {
    const t = await tenant(), sub = await subscription(t)
    const r = await revision(sub.id, 4)
    const paid = await order(sub, r), free = await order(sub, r, { payment_state: 'not_required' })
    const reversedLate = await order(sub, r), reversedEarly = await order(sub, r), refunded = await order(sub, r), cancelled = await order(sub, r)
    const replacement = await order(sub, r, { payment_state: 'awaiting_payment', replaces: paid })
    for (const id of [paid, free, reversedLate, reversedEarly, refunded, cancelled, replacement]) await deliver(id)
    await expectReleasesMatchOrders(t)
    // An unpaid replacement is not authorized until it is paid.
    expect((await releaseOf(pool, replacement))!.authorized).toBe(false)
    await setOrder(reversedLate, "fulfillment_state='applied'")
    await setOrder(reversedLate, "payment_state='reversed'")
    await setOrder(reversedEarly, "fulfillment_state='queued'")
    await setOrder(reversedEarly, "payment_state='reversed'")
    await setOrder(refunded, "payment_state='refunded'")
    await setOrder(cancelled, 'cancelled=true')
    await setOrder(replacement, "payment_state='paid'")
    await expectReleasesMatchOrders(t)
    expect((await releaseOf(pool, reversedLate))!.authorized).toBe(true)
    expect((await releaseOf(pool, reversedEarly))!.authorized).toBe(false)
    expect((await releaseOf(pool, replacement))!.authorized).toBe(true)
  })

  it('keeps the status equal to the subscription CASE through suspensions, resumption, cancellation and binding', async () => {
    const t = await tenant(), sub = await subscription(null, 'trialing')
    expect(await state(t)).toBeUndefined()
    await setSubscription(sub.id, `tenant_id='${t}'`)
    await expectStatusMatchesSubscription(t)
    for (const set of ["state='past_due'", "state='suspended'", "state='suspended',manual_suspension=true", "state='active',manual_suspension=false",
      "manual_suspension=true", "manual_suspension=false", "state='cancelled'"]) {
      await setSubscription(sub.id, set)
      await expectStatusMatchesSubscription(t)
    }
  })

  it('tracks the status delivery: a new status restarts the pushes and the pending clock runs until Odoo confirms', async () => {
    const t = await tenant(), sub = await subscription(t)
    await pool.query('UPDATE entitlement_state SET status_failures=3,status_next_at=now() WHERE control_tenant_id=$1', [t])
    expect((await state(t)).status_pending_since).toBeNull()
    await setSubscription(sub.id, 'manual_suspension=true')
    const suspended = await state(t)
    expect(suspended).toMatchObject({ status: 'suspended', suspension_reason: 'vendor', status_failures: 0, status_next_at: null })
    expect(suspended.status_pending_since).not.toBeNull()
    await pool.query("INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)",
      [t, `odoo-${t}`, `${t}.example.test`, `db_${t.replaceAll('-', '')}`])
    expect((await pool.query(PENDING_STATUS_SQL)).rows.map(r => r.tenant_id)).toContain(t)
    await recordStatusPushed(pool, t, 'suspended', 'vendor')
    expect((await state(t)).status_pending_since).toBeNull()
    expect((await pool.query(PENDING_STATUS_SQL)).rows.map(r => r.tenant_id)).not.toContain(t)
    await forgetPushedStatus(pool, t)
    expect((await state(t)).status_pending_since).not.toBeNull()
  })

  it('never changes a release except its authorization and its first applied time, and never deletes one', async () => {
    const t = await tenant(), sub = await subscription(t), r = await revision(sub.id, 5)
    const id = await order(sub, r)
    await deliver(id)
    await expect(pool.query('UPDATE entitlement_releases SET revision_id=$2 WHERE id=$1', [id, randomUUID()])).rejects.toThrow(/entitlement_release_immutable/)
    await expect(pool.query(`UPDATE entitlement_releases SET entitlement=entitlement||'{"digest":"x"}' WHERE id=$1`, [id])).rejects.toThrow(/entitlement_release_immutable/)
    await expect(pool.query('UPDATE entitlement_releases SET created_at=created_at+interval \'1 day\' WHERE id=$1', [id])).rejects.toThrow(/entitlement_release_immutable/)
    await expect(pool.query('DELETE FROM entitlement_releases WHERE id=$1', [id])).rejects.toThrow(/entitlement_release_immutable/)
    await pool.query('UPDATE entitlement_releases SET authorized=false WHERE id=$1', [id])
    await markApplied(pool, id)
    await expect(pool.query("UPDATE entitlement_releases SET applied_at=now() + interval '1 day' WHERE id=$1", [id])).rejects.toThrow(/entitlement_release_immutable/)
    await expect(pool.query('UPDATE entitlement_releases SET applied_at=NULL WHERE id=$1', [id])).rejects.toThrow(/entitlement_release_immutable/)
    expect((await state(t)).applied_release_id).toBe(id)
  })

  it('makes ended terminal and refuses an inconsistent status', async () => {
    const t = await tenant(), sub = await subscription(t)
    await expect(asBilling("UPDATE entitlement_state SET status='ended' WHERE control_tenant_id=$1", [t])).rejects.toThrow(/check/)
    await expect(asBilling("UPDATE entitlement_state SET status='suspended',suspension_reason=NULL WHERE control_tenant_id=$1", [t])).rejects.toThrow(/check/)
    await asBilling("UPDATE entitlement_state SET status='suspended',suspension_reason='vendor' WHERE control_tenant_id=$1", [t])
    await asBilling("UPDATE entitlement_state SET status='ended',suspension_reason=NULL,ended_at=now() WHERE control_tenant_id=$1", [t])
    expect((await state(t)).status_pending_since).toBeNull()
    await expect(asBilling("UPDATE entitlement_state SET status='active',ended_at=NULL WHERE control_tenant_id=$1", [t])).rejects.toThrow(/entitlement_ended/)
    await expect(asBilling("UPDATE entitlement_state SET status='suspended',suspension_reason='vendor',ended_at=NULL WHERE control_tenant_id=$1", [t])).rejects.toThrow(/entitlement_ended/)
    await expect(pool.query("UPDATE entitlement_state SET ended_at=now() - interval '1 day' WHERE control_tenant_id=$1", [t])).rejects.toThrow(/entitlement_ended/)
    await expect(pool.query('DELETE FROM entitlement_state WHERE control_tenant_id=$1', [t])).rejects.toThrow(/entitlement_ended/)
    // Billing never reopens an ended tenant.
    await setSubscription(sub.id, 'manual_suspension=true')
    await setSubscription(sub.id, 'manual_suspension=false')
    expect((await state(t)).status).toBe('ended')
  })

  it('lets billing bump the subscription revision alone, and keeps every other revision rule', async () => {
    const t = await tenant(), sub = await subscription(t)
    const revision = async () => Number((await pool.query('SELECT revision FROM subscriptions WHERE id=$1', [sub.id])).rows[0].revision)
    const before = await revision()
    await pool.query('UPDATE subscriptions SET revision=revision+1 WHERE id=$1', [sub.id])
    expect(await revision()).toBe(before + 1)
    await expect(pool.query('UPDATE subscriptions SET revision=revision+2 WHERE id=$1', [sub.id])).rejects.toThrow(/subscription_revision_conflict/)
    await expect(pool.query("UPDATE subscriptions SET state='past_due' WHERE id=$1", [sub.id])).rejects.toThrow(/subscription_revision_conflict/)
  })

  it('counts the coverage fence per tenant', async () => {
    const t = await tenant()
    await subscription(t)
    expect(await bumpCoverageRevision(pool, t)).toBe(1)
    expect(await bumpCoverageRevision(pool, t)).toBe(2)
    await expect(bumpCoverageRevision(pool, randomUUID())).rejects.toThrow(/entitlement_state_missing/)
  })

  /** Waits until the backend runs but is blocked on a lock. */
  async function waitForLock(pid: number) {
    for (let i = 0; i < 100; i++) {
      if ((await pool.query("SELECT 1 FROM pg_stat_activity WHERE pid=$1 AND wait_event_type='Lock'", [pid])).rowCount) return
      await new Promise(resolve => setTimeout(resolve, 50))
    }
    throw new Error('backend never waited on a lock')
  }

  describe('release authority and delivery target', () => {
    const job = (t: string, release: string, target: string, n: number, over: Partial<SharedReconfigureJob> = {}) => ({
      schemaVersion: 1, operation: 'reconfigure', requestId: randomUUID(), controlTenantId: t, host: 'h',
      binding: { tenantId: 'x', database: 'd', filestore: 'f', registryRevision: 1 },
      authority: { order_id: release, operation_id: randomUUID(), previous_revision_id: null, target_revision_id: target, entitlement: entitlement(n), branches: { apply: [], archive: [] } },
      ...over }) as SharedReconfigureJob
    const authorize = (j: SharedReconfigureJob) => transaction(pool, client => assertReleaseAuthority(client, j))

    async function appliedTenant() {
      const t = await tenant(), sub = await subscription(t)
      const r1 = await revision(sub.id, 11)
      const first = await order(sub, r1)
      await deliver(first)
      await markApplied(pool, first)
      await setOrder(first, "fulfillment_state='applied'")
      await setSubscription(sub.id, `applied_revision_id='${r1}'`)
      return { t, sub, r1, first }
    }

    it('accepts the subscription target and the applied release, and refuses the rest', async () => {
      const { t, sub, r1, first } = await appliedTenant()
      const r2 = await revision(sub.id, 12), r3 = await revision(sub.id, 13)
      const change = await order(sub, r2)
      await deliver(change)
      // Billing proves the target by its subscription: a change nobody made the target is stale.
      await expect(authorize(job(t, change, r2, 12))).rejects.toThrow('stale_target')
      await setSubscription(sub.id, `target_revision_id='${r2}'`)
      await authorize(job(t, change, r2, 12))
      await authorize(job(t, first, r1, 11))
      await expect(authorize(job(t, change, r2, 99))).rejects.toThrow('observed_mismatch')
      await expect(authorize(job(t, randomUUID(), r2, 12))).rejects.toThrow('order_not_released')
      const newer = await order(sub, r3)
      await deliver(newer)
      await expect(authorize(job(t, newer, r3, 13))).rejects.toThrow('stale_target')
      await setOrder(newer, 'cancelled=true')
      await expect(authorize(job(t, newer, r3, 13))).rejects.toThrow('order_not_released')
      await authorize(job(t, change, r2, 12))
    })

    it('refuses a pending release of the applied revision once a paid change has taken the target, before its release exists', async () => {
      const { t, sub, r1 } = await appliedTenant()
      const renewal = await order(sub, r1)
      await deliver(renewal)
      await authorize(job(t, renewal, r1, 11))
      const r2 = await revision(sub.id, 15)
      await setSubscription(sub.id, `target_revision_id='${r2}'`)
      await expect(authorize(job(t, renewal, r1, 11))).rejects.toThrow('stale_target')
    })

    it('lets an order reversed after it was applied authorize the applied revision only', async () => {
      const { t, sub } = await appliedTenant()
      const r2 = await revision(sub.id, 16), r3 = await revision(sub.id, 17)
      const reversed = await order(sub, r2)
      await deliver(reversed)
      await setOrder(reversed, "fulfillment_state='applied'")
      await setSubscription(sub.id, `applied_revision_id='${r2}'`)
      const later = await order(sub, r3)
      await deliver(later)
      await setOrder(later, "fulfillment_state='applied'")
      await setSubscription(sub.id, `applied_revision_id='${r3}'`)
      await setOrder(reversed, "payment_state='reversed'")
      expect((await releaseOf(pool, reversed))!.authorized).toBe(true)
      await expect(authorize(job(t, reversed, r2, 16))).rejects.toThrow('order_not_released')
      await authorize(job(t, reversed, r3, 17))
    })

    it('targets the newest-created applied order of the revision, whatever order they were applied in', async () => {
      const { t, sub, r1 } = await appliedTenant()
      const older = await order(sub, r1), newer = await order(sub, r1)
      await deliver(older)
      await deliver(newer)
      expect((await releaseOf(pool, older))!.created_at).toEqual((await pool.query('SELECT created_at FROM orders WHERE id=$1', [older])).rows[0].created_at)
      await setOrder(newer, "fulfillment_state='applied'")
      await setOrder(older, "fulfillment_state='applied'")
      expect((await state(t)).applied_release_id).toBe(older)
      expect((await deliveryTarget(pool, t))!.releaseId).toBe(newer)
    })

    it('makes an applied order the applied release, also one applied without a delivery', async () => {
      const { t, sub, r1, first } = await appliedTenant()
      const renewal = await order(sub, r1, { fulfillment_state: 'applied' })
      expect(await releaseOf(pool, renewal)).toMatchObject({ revision_id: r1, authorized: true })
      expect((await deliveryTarget(pool, t))!.releaseId).toBe(renewal)
      // The worker's record of an earlier release changes nothing.
      await markApplied(pool, first)
      expect((await state(t)).applied_release_id).toBe(renewal)
    })

    it('keeps the applied release on the applied revision when a paid replacement of an older revision is applied without a delivery', async () => {
      const { t, sub, r1, first } = await appliedTenant()
      const r2 = await revision(sub.id, 12), change = await order(sub, r2)
      await deliver(change)
      // A receipt applies its order before it moves the subscription.
      await setOrder(change, "fulfillment_state='applied'")
      await setSubscription(sub.id, `applied_revision_id='${r2}'`)
      expect((await state(t)).applied_release_id).toBe(change)
      // The transfer that paid the first order is rejected after the subscription moved on; its replacement targets r1 again.
      const replacement = await order(sub, r1, { payment_state: 'awaiting_payment', replaces: first })
      await setOrder(replacement, "payment_state='paid',fulfillment_state='applied'")
      expect(await releaseOf(pool, replacement)).toMatchObject({ revision_id: r1, authorized: true })
      expect((await state(t)).applied_release_id).toBe(change)
      expect(await deliveryTarget(pool, t)).toMatchObject({ appliedRevisionId: r2, entitlement: entitlement(12), releaseId: change })
      // When the subscription returns to r1 the newest applied release of r1 is the replacement.
      await setSubscription(sub.id, `applied_revision_id='${r1}'`)
      expect((await state(t)).applied_release_id).toBe(replacement)
      expect(await deliveryTarget(pool, t)).toMatchObject({ appliedRevisionId: r1, releaseId: replacement })
    })

    it('authorizes an AI push by the applied release only', async () => {
      const { t, sub, r1, first } = await appliedTenant()
      const push = (release: string) => job(t, release, r1, 11, { authority: { ...job(t, release, r1, 11).authority, previous_revision_id: r1, ai_push: true } })
      await setOrder(first, "payment_state='refunded'")
      await authorize(push(first))
      const r2 = await revision(sub.id, 14), change = await order(sub, r2)
      await deliver(change)
      await expect(authorize(push(change))).rejects.toThrow('order_not_released')
    })

    it('targets the applied release, never a newer pending one', async () => {
      const { t, sub, r1, first } = await appliedTenant()
      expect(await deliveryTarget(pool, t)).toMatchObject({ appliedRevisionId: r1, entitlement: entitlement(11), releaseId: first })
      const renewal = await order(sub, r1)
      await deliver(renewal)
      expect((await deliveryTarget(pool, t))!.releaseId).toBe(first)
      await markApplied(pool, renewal)
      expect((await deliveryTarget(pool, t))!.releaseId).toBe(renewal)
      expect(await deliveryTarget(pool, await tenant())).toBeNull()
    })

    it('refuses every delivery but a restore for an ended tenant, before anything is written', async () => {
      const { t, sub, r1, first } = await appliedTenant()
      const r2 = await revision(sub.id, 18), change = await order(sub, r2)
      await deliver(change)
      await setSubscription(sub.id, `target_revision_id='${r2}'`)
      await authorize(job(t, change, r2, 18))
      await asBilling("UPDATE entitlement_state SET status='ended',suspension_reason=NULL,ended_at=now() WHERE control_tenant_id=$1", [t])
      await expect(authorize(job(t, change, r2, 18))).rejects.toThrow('tenant_ended')
      await expect(authorize(job(t, first, r1, 11, { authority: { ...job(t, first, r1, 11).authority, previous_revision_id: r1, ai_push: true } }))).rejects.toThrow('tenant_ended')
      // A restore re-delivers what the tenant ran.
      await authorize(job(t, first, r1, 11, { restore: true } as Partial<SharedReconfigureJob>))
      // The refusal precedes any write, so the worker fails the job cleanly instead of quarantining it as may-have-written.
      expect(PRE_WRITE_REFUSALS).toContain('tenant_ended')
    })

    describe('lock order against billing writers', () => {
      /**
       * A billing writer locks its billing row first and its trigger then writes the seam. `writer` holds that row lock
       * and has not written yet when the delivery starts; the delivery must wait on the billing row before it locks any
       * seam row, or the writer's trigger and the delivery wait on each other and PostgreSQL kills one of them.
       */
      async function interleave(billingLock: string | string[], billingWrite: string, params: unknown[], start: (worker: PoolClient) => Promise<string>) {
        const writer = await pool.connect(), worker = await pool.connect()
        try {
          await writer.query('BEGIN')
          await worker.query('BEGIN')
          await worker.query("SET LOCAL lock_timeout='15s'")
          const pid = Number((await worker.query('SELECT pg_backend_pid() AS pid')).rows[0].pid)
          for (const lock of [billingLock].flat()) await writer.query(lock, params)
          const delivery = start(worker)
          await waitForLock(pid)
          await writer.query(billingWrite, params)
          await writer.query('COMMIT')
          const outcome = await delivery
          await worker.query('COMMIT')
          return outcome
        } finally { writer.release(); worker.release() }
      }

      const authorizing = (ids: { t: string; release: string; target: string; n: number }) => (worker: PoolClient) =>
        assertReleaseAuthority(worker, job(ids.t, ids.release, ids.target, ids.n)).then(() => 'authorized', (error: Error) => error.message)

      it('does not deadlock with a suspension of the subscription', async () => {
        const { t, sub, r1, first } = await appliedTenant()
        const outcome = await interleave('SELECT 1 FROM subscriptions WHERE id=$1 FOR NO KEY UPDATE',
          "UPDATE subscriptions SET state='suspended',revision=revision+1 WHERE id=$1", [sub.id], authorizing({ t, release: first, target: r1, n: 11 }))
        expect(outcome).toBe('authorized')
        expect((await state(t)).status).toBe('suspended')
      })

      it('does not deadlock a coverage push with a suspension of the subscription', async () => {
        const { t, sub } = await appliedTenant()
        await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision,retired) VALUES($1,$2,$3,$4,$4,true,1,false)',
          [t, `seam${t.slice(0, 8)}`, `seam${t.slice(0, 8)}.test`, `liwan_scratch_${t.slice(0, 8)}`])
        const outcome = await interleave('SELECT 1 FROM subscriptions WHERE id=$1 FOR NO KEY UPDATE',
          "UPDATE subscriptions SET state='suspended',revision=revision+1 WHERE id=$1", [sub.id],
          worker => pushCommercialExpiry(worker, sub.id, '2027-01-01').then(() => 'pushed', (error: Error) => error.message))
        expect(outcome).toBe('pushed')
        expect((await state(t)).status).toBe('suspended')
        expect((await state(t)).coverage_revision).toBe(1)
      })

      it('does not deadlock with a settlement that locks the subscription before the order', async () => {
        const { t, r1, first } = await appliedTenant()
        // lockSettlement (commercial/form-payments.ts): the subscription first, the job's order after it.
        const outcome = await interleave(`SELECT 1 FROM subscriptions s JOIN orders o ON o.subscription_id=s.id WHERE o.id=$1 FOR UPDATE OF s`,
          'SELECT 1 FROM orders WHERE id=$1 FOR UPDATE', [first], authorizing({ t, release: first, target: r1, n: 11 }))
        expect(outcome).toBe('authorized')
      })

      it('does not deadlock a receipt with a settlement that locks customer, subscription and order in that order', async () => {
        const { sub } = await appliedTenant()
        const r2 = await revision(sub.id, 19), change = await order(sub, r2)
        await deliver(change)
        await setSubscription(sub.id, `target_revision_id='${r2}'`)
        await setOrder(change, "fulfillment_state='applying'")
        // applyReceipt (commercial/fulfillment.ts) opens its own transaction on a pooled client: lend it the worker whose lock wait the helper watches.
        let worker!: PoolClient
        const lent = { connect: async () => ({ query: (...args: unknown[]) => (worker.query as (...a: unknown[]) => unknown).apply(worker, args), release: () => {} }) } as never as Pool
        const outcome = await interleave(['SELECT 1 FROM customers WHERE id=(SELECT customer_id FROM orders WHERE id=$1) FOR UPDATE', 'SELECT 1 FROM subscriptions WHERE id=(SELECT subscription_id FROM orders WHERE id=$1) FOR UPDATE'],
          'SELECT 1 FROM orders WHERE id=$1 FOR UPDATE', [change], client => {
            worker = client
            return applyReceipt(lent, { order_id: change, receipt: { order_id: change, tenant_id: 'seam', database: 'seam', target_revision_id: r2, observed_entitlement_digest: digest(19),
              observed_at: new Date().toISOString(), branch_bindings: [], modules_installed: [], root_company_id: 1 } as never }).then(result => JSON.stringify(result), (error: Error) => error.message)
          })
        expect(outcome).toBe(JSON.stringify({ applied: true, replay: false }))
        expect((await pool.query('SELECT fulfillment_state FROM orders WHERE id=$1', [change])).rows[0].fulfillment_state).toBe('applied')
        expect((await pool.query('SELECT applied_revision_id FROM subscriptions WHERE id=$1', [sub.id])).rows[0].applied_revision_id).toBe(r2)
      })

      async function pendingChange() {
        const { t, sub } = await appliedTenant()
        const r2 = await revision(sub.id, 19), change = await order(sub, r2)
        await deliver(change)
        await setSubscription(sub.id, `target_revision_id='${r2}'`)
        return { ids: { t, release: change, target: r2, n: 19 }, change }
      }

      it('does not deadlock with a refund of the release order', async () => {
        const { ids, change } = await pendingChange()
        expect(await interleave('SELECT 1 FROM orders WHERE id=$1 FOR NO KEY UPDATE', "UPDATE orders SET payment_state='refunded' WHERE id=$1", [change], authorizing(ids))).toBe('order_not_released')
        expect((await releaseOf(pool, change))!.authorized).toBe(false)
      })

      it('does not deadlock with a cancellation of the release order', async () => {
        const { ids, change } = await pendingChange()
        expect(await interleave('SELECT 1 FROM orders WHERE id=$1 FOR NO KEY UPDATE', 'UPDATE orders SET cancelled=true WHERE id=$1', [change], authorizing(ids))).toBe('order_not_released')
        expect((await releaseOf(pool, change))!.authorized).toBe(false)
      })
    })
  })
})
