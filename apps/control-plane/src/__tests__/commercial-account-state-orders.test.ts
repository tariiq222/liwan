import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { riyadhDate } from '@liwan/commercial-contracts'
import { transaction } from '../db.js'
import { createQuoteForCustomer } from '../commercial/quotes.js'
import { acceptQuote } from '../commercial/quote-orders.js'
import { orderBranchChange } from '../commercial/covered-orders.js'
import { applyReceipt, processFulfillmentOutbox } from '../commercial/fulfillment.js'
import { generateRenewals, onRenewalPaid } from '../commercial/renewals.js'
import { enqueueOutbox } from '../commercial/outbox.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { client, money, monthly, setup, url } from './commercial-helpers.js'

const suite = url ? describe : describe.skip

suite('orders against the state of the account', () => {
  const pool = new Pool({ connectionString: url, max: 4 }), api = client(pool)
  const vendor: any = { actor_id: '7', kind: 'vendor', customer_id: null, tenant_id: null, capabilities: ['vendor.subscriptions.manage'] }
  let plan: any
  beforeAll(async () => {
    const { version } = await setup(pool, { grace_days: 2 })
    await api('POST', '/catalog/releases', { catalog_version: version, reason: 'Account state orders' })
    const draft = await api('POST', '/plans', { name: `State ${randomUUID()}`, audience: { kind: 'public' }, term_months: 12, currency: 'SAR', prices: [{ cadence: monthly, amount: money(10000) }], platform_limits: {},
      included_bundle_revision_ids: [], optional_bundle_revision_ids: [], included_extra_branches: 1, extra_branch_prices: [{ cadence: monthly, amount: money(5000) }], extra_branches_limit: null, included_users: 1, included_storage_mb: 0,
      storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400, user_prices: [{ cadence: monthly, amount: money(3000) }], storage_prices: [{ cadence: monthly, amount: money(0) }],
      policy_revision_id: '6f1c3d8e-0000-4000-8000-000000000002', trial_days: 0 })
    const valid = await api('POST', `/plans/${draft.body.id}/validate`, { edit_revision: 1, reason: 'Account state orders' })
    plan = (await api('POST', `/plans/${draft.body.id}/publish`, { edit_revision: valid.body.edit_revision, reason: 'Account state orders' })).body
  })
  beforeEach(async () => { await pool.query('TRUNCATE customers CASCADE'); await pool.query('TRUNCATE commercial_outbox') })
  afterAll(async () => { await pool.end() })

  const sub = async (id: string) => (await pool.query('SELECT *,renewal_at::text AS renewal_on FROM subscriptions WHERE id=$1', [id])).rows[0]
  const move = (id: string, state: string) => pool.query('UPDATE subscriptions SET state=$2,revision=revision+1 WHERE id=$1', [id, state])
  const daysAgo = (days: number) => riyadhDate(new Date(Date.now() - days * 86_400_000))

  /** A paid customer with a bound workspace whose first period started `startedDaysAgo` days ago, delivered through the real receipt. */
  async function paying(startedDaysAgo: number) {
    const customer = randomUUID(), tenant = randomUUID(), slug = `t${tenant.replaceAll('-', '')}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'State','saas','dedicated_managed',$2,true)", [tenant, slug])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [tenant, slug, `${slug}.state.test`, `liwan_scratch_${slug.slice(1)}`])
    await pool.query('INSERT INTO customers(id,name,tenant_id,admin_name,admin_login) VALUES($1,$2,$3,$4,$5)', [customer, 'State customer', tenant, 'Manager', 'state@example.test'])
    const quote = await createQuoteForCustomer(pool, { customer_id: customer, request: { kind: 'new', plan_revision_id: plan.id, bundle_revision_ids: [], cadence: monthly,
      requested_extra_branches: 0, requested_users: 1, requested_storage_mb: 0, effective_date: daysAgo(startedDaysAgo) } })
    const { order } = await acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: 0, idempotency_key: randomUUID() }, vendor)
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
  const change = (s: { customer: string }, users = 2) => createQuoteForCustomer(pool, { customer_id: s.customer, request: { kind: 'change', plan_revision_id: plan.id, bundle_revision_ids: [], cadence: monthly,
    requested_extra_branches: 1, requested_users: users, requested_storage_mb: 0 } })
  const accept = async (s: { id: string }, quote: { id: string }) => acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: (await sub(s.id)).revision, idempotency_key: randomUUID() }, vendor)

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

    const quote = await change(s)
    expect(quote.next_renewal_at).toBe(renewal.end)
    expect(quote.due_now.minor).toBeGreaterThan(0)
    expect(quote.due_now.minor).toBeLessThan(3000)
    const { order } = await accept(s, quote)
    const target = (await pool.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [order.target_revision_id])).rows[0].snapshot
    expect([target.period_start, target.period_end]).toEqual([renewal.start, renewal.end])
  })

  it.each(['suspended', 'cancelled'])('accepts no order of a %s account, whoever places it', async state => {
    const s = await paying(1)
    await move(s.id, state)
    for (const place of [async () => accept(s, await change(s)), () => addBranch(s)]) await expect(place()).rejects.toMatchObject({ status: 409, code: `subscription_${state}` })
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
