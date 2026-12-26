import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { createRelease } from '../../commercial/catalog-releases.js'
import { setup, url } from '../../__tests__/commercial-helpers.js'
import { transaction } from '../../db.js'
import { grantPermanentEntitlement } from '../../entitlements/manual.js'
import { switchSource } from '../../entitlements/source.js'
import { recordPaidInvoice } from '../credits.js'
import { bindSubscription, handOver } from '../handover.js'
import type { BillingSourceContext } from '../mapping.js'
import { applySnapshot } from '../snapshot-store.js'
import { MAPPING, NO_PRODUCTS, snapshotOf } from './support.js'

const suite = url ? describe : describe.skip
const entitlement = { modules: ['liwan_core'], features: { 'tasks.enabled': true }, digest: '2'.repeat(64), compiler_version: 1 }

suite('billing source: handing a workspace over', () => {
  const pool = new Pool({ connectionString: url })
  const ctx: BillingSourceContext = { mapping: MAPPING, now: () => new Date() }
  let counter = 0, revisionSeq = 0
  const nextId = () => Date.now() * 10 + ++counter

  beforeAll(async () => {
    const { version } = await setup(pool)
    await createRelease(pool, { issuer: 'billing-source-test', actorUid: 7 }, { catalog_version: version, reason: 'billing source handover tests' }, NO_PRODUCTS)
  })
  afterAll(async () => { await pool.end() })

  /** A workspace billing runs: customer, active subscription with a renewal date, registry binding and the seam state billing wrote. */
  async function billingWorkspace() {
    const tenant = randomUUID(), customer = randomUUID(), subscription = randomUUID(), slug = `t${tenant.replaceAll('-', '').slice(0, 20)}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Handover','saas','shared_managed',$2,true)", [tenant, `bs-${tenant}`])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$2,$2,true,1)', [tenant, slug, `${slug}.example.test`])
    await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Handover customer',$2)", [customer, tenant])
    await pool.query("INSERT INTO subscriptions(id,customer_id,tenant_id,state,renewal_at) VALUES($1,$2,$3,'active','2027-06-01')", [subscription, customer, tenant])
    return { tenant, customer, subscription }
  }
  /** A Liwan subscription stored by the source, unbound. */
  async function stored(over: Parameters<typeof snapshotOf>[0] = {}) {
    const id = nextId()
    await transaction(pool, client => applySnapshot(client, snapshotOf({ id, revision: 1, status: 'active', ...over }), 'event', ctx))
    return id
  }
  async function order(w: Awaited<ReturnType<typeof billingWorkspace>>, over: { payment_state: string; fulfillment_state: string }) {
    const revision = randomUUID(), id = randomUUID()
    await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,$3,$4,$5)',
      [revision, w.subscription, ++revisionSeq, { entitlement: { ...entitlement, catalog_release_id: randomUUID() } }, randomUUID()])
    await pool.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent)
      VALUES($1,$2,$3,'change',$4,$5,$6,$7,$8,'d',0,'SAR',2)`, [id, w.customer, w.subscription, randomUUID(), revision, over.payment_state, over.fulfillment_state, randomUUID()])
  }
  const input = (tenantId: string, subscriptionId: number) => ({ tenantId, subscriptionId: String(subscriptionId), actor: 'operator-test', reason: 'handover test' })
  const hand = (tenantId: string, subscriptionId: number) => handOver(pool, input(tenantId, subscriptionId), ctx)
  const source = async (tenant: string) => (await pool.query('SELECT source FROM entitlement_state WHERE control_tenant_id=$1', [tenant])).rows[0].source
  const renewal = async (subscription: string) => (await pool.query('SELECT renewal_at FROM subscriptions WHERE id=$1', [subscription])).rows[0].renewal_at

  it('hands over a settled workspace: switches the source with its record, parks billing, binds and evaluates', async () => {
    const w = await billingWorkspace(), id = await stored()
    await order(w, { payment_state: 'not_required', fulfillment_state: 'applied' })
    const revision = (await pool.query('SELECT revision FROM subscriptions WHERE id=$1', [w.subscription])).rows[0].revision
    await hand(w.tenant, id)
    expect(await source(w.tenant)).toBe('billing_source')
    expect((await pool.query('SELECT from_source,to_source,actor,reason FROM entitlement_source_switches WHERE control_tenant_id=$1', [w.tenant])).rows)
      .toEqual([{ from_source: 'billing', to_source: 'billing_source', actor: 'operator-test', reason: 'handover test' }])
    expect(await renewal(w.subscription)).toBeNull()
    expect((await pool.query('SELECT revision FROM subscriptions WHERE id=$1', [w.subscription])).rows[0].revision).toBe(revision + 1)
    expect((await pool.query('SELECT control_tenant_id,evaluated_at FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0]).toMatchObject({ control_tenant_id: w.tenant })
    const releases = (await pool.query("SELECT authorized FROM entitlement_releases WHERE control_tenant_id=$1 AND source='billing_source'", [w.tenant])).rows
    expect(releases).toEqual([{ authorized: true }])
    // A second call changes nothing: the tenant already follows this source.
    await hand(w.tenant, id)
    expect((await pool.query('SELECT count(*)::int AS n FROM entitlement_source_switches WHERE control_tenant_id=$1', [w.tenant])).rows[0].n).toBe(1)
  })

  it('refuses a workspace with money in billing, and leaves everything as it was', async () => {
    const paid = await billingWorkspace(), unapplied = await billingWorkspace(), suspended = await billingWorkspace(), cancelling = await billingWorkspace(), invoiced = await billingWorkspace()
    await pool.query(`INSERT INTO invoices(id,customer_id,subscription_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,issued_at,due_at)
      VALUES($1,$2,$3,'adjustment','issued','SAR',2,0,0,0,'2027-01-01','2027-02-01',now(),now())`, [randomUUID(), invoiced.customer, invoiced.subscription])
    await order(paid, { payment_state: 'paid', fulfillment_state: 'applied' })
    await order(unapplied, { payment_state: 'not_required', fulfillment_state: 'queued' })
    await pool.query('UPDATE subscriptions SET manual_suspension=true,revision=revision+1 WHERE id=$1', [suspended.subscription])
    await pool.query("UPDATE subscriptions SET cancel_requested_at=now(),cancel_requested_by='customer',revision=revision+1 WHERE id=$1", [cancelling.subscription])
    const cases: [Awaited<ReturnType<typeof billingWorkspace>>, string][] = [
      [paid, 'order_open'], [unapplied, 'order_open'], [suspended, 'subscription_not_settled'], [cancelling, 'subscription_not_settled'], [invoiced, 'payment_open']]
    for (const [w, why] of cases) {
      const id = await stored()
      await expect(hand(w.tenant, id)).rejects.toThrow(`billing_source_handover_${why}`)
      expect(await source(w.tenant)).toBe('billing')
      expect(await renewal(w.subscription)).not.toBeNull()
      expect((await pool.query('SELECT control_tenant_id FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0].control_tenant_id).toBeNull()
    }
  })

  it('refuses a running trial, and takes the workspace once a manual grant ended the trial', async () => {
    const w = await billingWorkspace(), id = await stored()
    await pool.query("UPDATE subscriptions SET state='trialing',trial_ends_at=now()+interval '5 days',revision=revision+1 WHERE id=$1", [w.subscription])
    const trial = (await pool.query('SELECT * FROM subscriptions WHERE id=$1', [w.subscription])).rows[0]
    await expect(hand(w.tenant, id)).rejects.toThrow('billing_source_handover_subscription_not_settled')
    expect((await pool.query('SELECT * FROM subscriptions WHERE id=$1', [w.subscription])).rows[0]).toEqual(trial)
    expect(await source(w.tenant)).toBe('billing')
    await grantPermanentEntitlement(pool, { tenantId: w.tenant, apps: 'all', replaces: 'billing', actor: 'tester', reason: 'handover test', dryRun: false })
    await pool.query("UPDATE shared_jobs SET state='verified' WHERE control_tenant_id=$1", [w.tenant])
    await hand(w.tenant, id)
    expect(await source(w.tenant)).toBe('billing_source')
    expect((await pool.query('SELECT from_source,to_source FROM entitlement_source_switches WHERE control_tenant_id=$1 ORDER BY created_at', [w.tenant])).rows)
      .toEqual([{ from_source: 'billing', to_source: 'manual' }, { from_source: 'manual', to_source: 'billing_source' }])
  })

  it('refuses a missing, ended or already bound subscription and an unknown tenant', async () => {
    const w = await billingWorkspace(), other = await billingWorkspace()
    await expect(hand(w.tenant, nextId())).rejects.toThrow('billing_source_handover_snapshot_missing')
    const ended = await stored({ status: 'ended' })
    await expect(hand(w.tenant, ended)).rejects.toThrow('billing_source_handover_subscription_ended')
    const bound = await stored()
    await pool.query('UPDATE billing_source_subscriptions SET control_tenant_id=$2,bound_at=now() WHERE subscription_id=$1', [bound, other.tenant])
    await expect(hand(w.tenant, bound)).rejects.toThrow('billing_source_handover_subscription_bound')
    await expect(hand(randomUUID(), await stored())).rejects.toThrow('billing_source_handover_tenant_unknown')
    expect(await source(w.tenant)).toBe('billing')
  })

  it('takes a workspace from manual without billing\'s checks, and binds a subscription to one tenant only', async () => {
    const w = await billingWorkspace()
    await order(w, { payment_state: 'paid', fulfillment_state: 'applied' })
    await transaction(pool, client => switchSource(client, { tenantId: w.tenant, to: 'manual', actor: 'tester', reason: 'handover test' }))
    const id = await stored()
    await hand(w.tenant, id)
    expect(await source(w.tenant)).toBe('billing_source')
    const second = await stored()
    await expect(transaction(pool, client => bindSubscription(client, { subscriptionId: String(second), tenantId: w.tenant }))).rejects.toThrow('billing_source_handover_tenant_already_bound')
    await expect(transaction(pool, client => bindSubscription(client, { subscriptionId: String(id), tenantId: randomUUID() }))).rejects.toThrow('billing_source_handover_subscription_unavailable')
  })

  it('credits the packs held for the customer once the workspace is handed over, once', async () => {
    const w = await billingWorkspace(), ref = `CUST-${randomUUID()}`
    const id = await stored({ customer: { id: nextId(), external_ref: ref } })
    await order(w, { payment_state: 'not_required', fulfillment_state: 'applied' })
    const invoiceId = nextId()
    await transaction(pool, client => recordPaidInvoice(client, { invoice_id: invoiceId, customer_external_ref: ref, lines: [{ product_code: 'AI-CREDIT-100', quantity: 2 }] }, ctx))
    const ledger = async () => (await pool.query('SELECT state,cause,amount::text AS amount,control_tenant_id FROM billing_source_pack_credits WHERE invoice_id=$1', [invoiceId])).rows
    expect(await ledger()).toEqual([{ state: 'held', cause: 'customer_unknown', amount: null, control_tenant_id: null }])
    await hand(w.tenant, id)
    expect(await ledger()).toEqual([{ state: 'credited', cause: null, amount: '200000', control_tenant_id: w.tenant }])
    await hand(w.tenant, id)
    expect(await ledger()).toEqual([{ state: 'credited', cause: null, amount: '200000', control_tenant_id: w.tenant }])
  })
})
