import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { transaction } from '../db.js'
import { orderBranchChange } from '../commercial/covered-orders.js'
import { applyReceipt, processFulfillmentOutbox } from '../commercial/fulfillment.js'
import { generateRenewals, onRenewalPaid } from '../commercial/renewals.js'
import { enqueueOutbox } from '../commercial/outbox.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { url } from './commercial-helpers.js'
import { dealDesk, type DealDesk } from './helpers/agreements.js'

const suite = url ? describe : describe.skip

suite('orders against the state of the account', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  let desk: DealDesk
  beforeAll(async () => { desk = await dealDesk(pool, { grace_days: 2 }) })
  beforeEach(async () => { await pool.query('TRUNCATE customers CASCADE'); await pool.query('TRUNCATE commercial_outbox') })
  afterAll(async () => { await pool.end() })

  const sub = async (id: string) => (await pool.query('SELECT *,renewal_at::text AS renewal_on FROM subscriptions WHERE id=$1', [id])).rows[0]
  const move = (id: string, state: string) => pool.query('UPDATE subscriptions SET state=$2,revision=revision+1 WHERE id=$1', [id, state])

  /** A paid customer with a bound workspace whose first period started `startedDaysAgo` days ago, delivered through the real receipt. */
  async function paying(startedDaysAgo: number) {
    const customer = randomUUID(), tenant = randomUUID(), slug = `t${tenant.replaceAll('-', '')}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'State','saas','dedicated_managed',$2,true)", [tenant, slug])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [tenant, slug, `${slug}.state.test`, `liwan_scratch_${slug.slice(1)}`])
    await pool.query('INSERT INTO customers(id,name,tenant_id,admin_name,admin_login) VALUES($1,$2,$3,$4,$5)', [customer, 'State customer', tenant, 'Manager', 'state@example.test'])
    const { order } = await desk.sell(customer, { recurring_minor: 10000, extra_branches: 1 }, { now: new Date(Date.now() - startedDaysAgo * 86_400_000) })
    expect((await sub(order.subscription_id)).state).toBe('pending')
    await settle(order.id)
    await deliver(order.id)
    return { customer, id: order.subscription_id as string }
  }
  /** The order is paid and waits for its delivery. */
  async function settle(order: string) {
    await pool.query("UPDATE orders SET payment_state='paid' WHERE id=$1", [order])
    await pool.query("UPDATE invoices SET status='paid',paid_at=now() WHERE order_id=$1", [order])
    await transaction(pool, async client => {
      await onRenewalPaid(client, order)
      await enqueueOutbox(client, { kind: 'fulfillment.enqueue', aggregate_id: order, dedupe_key: 'paid', payload: { order_id: order } })
    })
  }
  async function deliver(order: string) {
    await processFulfillmentOutbox(pool)
    const row = (await pool.query('SELECT o.target_revision_id,r.snapshot FROM orders o JOIN subscription_revisions r ON r.id=o.target_revision_id WHERE o.id=$1', [order])).rows[0]
    const job = (await pool.query("SELECT payload FROM shared_jobs WHERE payload->'authority'->>'order_id'=$1", [order])).rows[0].payload
    const branches = (await pool.query('SELECT id FROM commercial_branches WHERE order_id=$1 AND state=$2', [order, 'pending'])).rows
    await applyReceipt(pool, { order_id: order, receipt: { order_id: order, tenant_id: job.binding.database, database: job.binding.database, target_revision_id: row.target_revision_id, observed_entitlement_digest: row.snapshot.entitlement.digest,
      observed_at: new Date().toISOString(), modules_installed: [], root_company_id: 1, branch_bindings: branches.map((b, i) => ({ branch_id: b.id, odoo_company_id: 10 + i })) } as never })
  }
  const change = (s: { customer: string }) => desk.sell(s.customer, { recurring_minor: 13000, extra_branches: 1, users: 4 })

  /** The tenant adds a branch inside its places. */
  const addBranch = async (s: { id: string; customer: string }) => {
    const { revision, tenant_id } = await sub(s.id)
    return orderBranchChange(pool, { actor_id: '8', kind: 'customer', customer_id: s.customer, tenant_id, capabilities: ['subscription.manage', 'branches.manage'] },
      { expected_subscription_revision: revision, idempotency_key: randomUUID(), add: [{ name: 'Second' }] })
  }

  it('prices and accepts a change for the period the first ordinary renewal paid for', async () => {
    const s = await paying(35)
    const boundary = (await sub(s.id)).renewal_on as string
    await generateRenewals(pool, { returnOrigin: fixedReturnOrigin('https://liwan.test'), subscription_id: s.id })
    const renewal = (await pool.query('SELECT order_id,period_start::text AS start,period_end::text AS "end" FROM renewals WHERE subscription_id=$1', [s.id])).rows[0]
    expect(renewal.start).toBe(boundary)
    await settle(renewal.order_id)
    await processFulfillmentOutbox(pool)
    // The renewal kept the applied revision, so its snapshot still names the first period while the account runs in the second.
    const renewed = await sub(s.id)
    expect(renewed).toMatchObject({ state: 'active', renewal_on: renewal.end })
    const applied = (await pool.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [renewed.applied_revision_id])).rows[0].snapshot
    expect(applied.period_end).toBe(renewal.start)

    const { order } = await change(s)
    expect(order.due_now.minor).toBeGreaterThan(0)
    expect(order.due_now.minor).toBeLessThan(3000)
    const target = (await pool.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [order.target_revision_id])).rows[0].snapshot
    expect([target.period_start, target.period_end]).toEqual([renewal.start, renewal.end])
  })

  // The one order a cancelled account takes is the vendor's new agreement: commercial-customer-return.test.ts.
  it.each([['suspended', [change, addBranch]], ['cancelled', [addBranch]]] as const)('accepts no order of a %s account', async (state, orders) => {
    const s = await paying(1)
    await move(s.id, state)
    for (const place of orders.map(order => () => order(s))) await expect(place()).rejects.toMatchObject({ status: 409, code: `subscription_${state}` })
    expect((await pool.query('SELECT count(*)::int AS n FROM orders WHERE subscription_id=$1', [s.id])).rows[0].n).toBe(1)
  })

  it.each(['trialing', 'past_due', 'suspended', 'cancelled'])('delivering a covered branch to a %s account leaves its state alone', async state => {
    const s = await paying(1)
    const { order } = await addBranch(s)
    expect(order.due_now.minor).toBe(0)
    await move(s.id, state)
    await deliver(order.id)
    expect(await sub(s.id)).toMatchObject({ state, applied_revision_id: order.target_revision_id, target_revision_id: null })
    expect((await pool.query("SELECT 1 FROM audit_events WHERE step='subscription.resumed' AND subject=$1", [s.id])).rowCount).toBe(0)
  })
})
