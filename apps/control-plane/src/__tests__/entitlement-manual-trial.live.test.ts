import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { riyadhDate, type Principal } from '@liwan/commercial-contracts'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import type { Config } from '../config.js'
import { transaction } from '../db.js'
import { declareWriter } from '../entitlements/source.js'
import { grantPermanentEntitlement, type ManualGrantInput } from '../entitlements/manual.js'
import { runSubscriptionReconfigure } from '../shared/subscription-reconfigure.js'
import { queueScheduledBillingNotices } from '../commercial/billing-notices.js'
import { cancelAtPeriodEnd } from '../commercial/cancellation.js'
import { applyReceipt } from '../commercial/fulfillment.js'
import { processFreeBaseLocks } from '../commercial/free-base-lock.js'
import { getVendorInvoice } from '../commercial/invoices.js'
import type { MailAdapter } from '../commercial/mail-adapter.js'
import { acceptQuote } from '../commercial/orders.js'
import { recoverPaidFulfillment } from '../commercial/paid-fulfillment-recovery.js'
import { SimulatorAdapter } from '../commercial/payment-simulator.js'
import { createPaymentAttempt, handleProviderEvent } from '../commercial/payments.js'
import { createQuoteForCustomer } from '../commercial/quotes.js'
import { generateRenewals } from '../commercial/renewals.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { createCommercialScheduler } from '../commercial/scheduler.js'
import { processRefundOutbox, requestInvoiceRefund } from '../commercial/settlements.js'
import { getSubscription } from '../commercial/subscriptions.js'
import { suspendSubscription } from '../commercial/suspension.js'
import { convertTrial, extendTrial, startTrial } from '../commercial/trial.js'
import { voidTrialCheckoutOn } from '../commercial/trial-checkout.js'
import { expireTrials } from '../commercial/trial-expiry.js'
import { sendTrialNotices } from '../commercial/trial-notices.js'
import { collectUsage, type UsageObserveRunner } from '../commercial/usage-collector.js'
import { client, money, monthly, seedPaymentMethod, setup, url } from './commercial-helpers.js'
import { runAdminCli } from './helpers/admin-cli.js'
import { RUNTIME_ROLE, roleUrl } from './helpers/control-roles.js'

const DAY_MS = 86_400_000
const TRIAL_DAYS = 14
const ORIGIN = 'https://liwan.test'
const suite = url ? describe : describe.skip

suite('a manual grant that replaces billing during a trial (requires CONTROL_TEST_DATABASE_URL)', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  const api = client(pool)
  const returnOrigin = fixedReturnOrigin(ORIGIN)
  const reason = 'the owner opens it by hand'
  let plan: any

  beforeAll(async () => {
    const { version } = await setup(pool)
    expect((await api('POST', '/catalog/releases', { catalog_version: version, reason })).status).toBe(201)
    const created = await api('POST', '/plans', { name: `Manual trial ${randomUUID()}`, audience: { kind: 'public' }, term_months: 12, currency: 'SAR',
      prices: [{ cadence: monthly, amount: money(30000) }], platform_limits: {}, included_bundle_revision_ids: [], optional_bundle_revision_ids: [],
      included_extra_branches: 0, extra_branch_prices: [{ cadence: monthly, amount: money(0) }], extra_branches_limit: null,
      included_users: 3, included_storage_mb: 5120, storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400,
      user_prices: [{ cadence: monthly, amount: money(2900) }], storage_prices: [{ cadence: monthly, amount: money(0) }],
      policy_revision_id: '6f1c3d8e-0000-4000-8000-000000000002', trial_days: TRIAL_DAYS, grace_days: 7, auto_suspend: true, auto_renew_allowed: true })
    expect(created.status, JSON.stringify(created.body)).toBe(201)
    const validated = await api('POST', `/plans/${created.body.id}/validate`, { edit_revision: 1, reason })
    plan = (await api('POST', `/plans/${created.body.id}/publish`, { edit_revision: validated.body.edit_revision, reason })).body
  })
  /** The workspaces of this file. Other files share the database and run the whole scheduler: what a refused case left open (a trial, a lock, a queued job) must not reach them. */
  const created: string[] = []
  afterAll(async () => {
    await pool.query('DELETE FROM free_base_locks WHERE subscription_id=ANY($1::uuid[])', [created])
    await pool.query("UPDATE subscriptions SET state='cancelled',renewal_at=NULL,revision=revision+1 WHERE id=ANY($1::uuid[])", [created])
    await pool.query("UPDATE shared_jobs SET state='failed' WHERE state='queued' AND control_tenant_id IN (SELECT tenant_id FROM subscriptions WHERE id=ANY($1::uuid[]))", [created])
    await pool.end()
  })

  const request = () => ({ kind: 'new' as const, plan_revision_id: plan.id, bundle_revision_ids: [], cadence: monthly,
    requested_extra_branches: 0, requested_users: 3, requested_storage_mb: 5120 })

  /** A workspace on a delivered trial that ends `daysLeft` days from now (negative: the end passed and the sweep has not run). */
  async function trialWorkspace(daysLeft = 5) {
    const tenant = randomUUID(), customer = randomUUID(), slug = `t${tenant.replaceAll('-', '')}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,post_trial_supported,excess_supported) VALUES($1,'Manual trial','saas','shared_managed',$2,true,true,true)", [tenant, slug])
    await pool.query("INSERT INTO customers(id,name,tenant_id,admin_name,admin_login) VALUES($1,'Manual trial',$2,'Manager',$3)", [customer, tenant, `${customer}@example.test`])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [tenant, slug, `${slug}.test`, `liwan_scratch_${slug.slice(1)}`])
    const principal = { actor_id: '7', kind: 'customer', customer_id: customer, tenant_id: tenant, capabilities: ['subscription.manage'] } as unknown as Principal
    const { order } = await startTrial(pool, { customer_id: customer, request: request(), principal, now: new Date(Date.now() - (TRIAL_DAYS - daysLeft) * DAY_MS) })
    // The delivery of the trial's order, as its receipt records it.
    await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE id=$1", [order.id])
    await pool.query(`UPDATE subscriptions s SET applied_revision_id=target_revision_id,target_revision_id=NULL,renewal_at=(r.snapshot->>'period_end')::date,revision=s.revision+1
      FROM subscription_revisions r WHERE r.id=s.target_revision_id AND s.customer_id=$1`, [customer])
    await pool.query("UPDATE commercial_outbox SET status='done' WHERE kind='fulfillment.enqueue' AND aggregate_id=$1", [order.id])
    const row = (await pool.query('SELECT id,trial_ends_at FROM subscriptions WHERE customer_id=$1', [customer])).rows[0]
    created.push(row.id)
    return { tenant, customer, principal, order: order.id as string, subscription: row.id as string, endsAt: row.trial_ends_at as Date }
  }
  type Workspace = Awaited<ReturnType<typeof trialWorkspace>>

  const grant = (tenantId: string, over: Partial<ManualGrantInput> = {}) =>
    grantPermanentEntitlement(pool, { tenantId, apps: 'all', replaces: 'billing', actor: 'cli:alice', reason, dryRun: false, ...over })
  const rowsOf = async (sql: string, id: string) => (await pool.query(sql, [id])).rows
  const subscriptionRow = async (w: Workspace) => (await rowsOf('SELECT * FROM subscriptions WHERE id=$1', w.subscription))[0]
  const manualReleases = (w: Workspace) => rowsOf("SELECT * FROM entitlement_releases WHERE control_tenant_id=$1 AND source='manual'", w.tenant)
  const reconfigureJobs = (w: Workspace) => rowsOf("SELECT id,state,payload FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='reconfigure' ORDER BY created_at,id", w.tenant)
  const switches = (w: Workspace) => rowsOf('SELECT from_source,to_source,actor,reason FROM entitlement_source_switches WHERE control_tenant_id=$1', w.tenant)
  const grantAudits = (w: Workspace) => rowsOf("SELECT actor,reason,metadata FROM audit_events WHERE subject=$1 AND action='entitlement.manual_granted'", w.tenant)
  const ordersOf = (w: Workspace) => rowsOf('SELECT id,kind,payment_state,fulfillment_state,cancelled FROM orders WHERE subscription_id=$1 ORDER BY created_at,id', w.subscription)
  const invoicesOf = (w: Workspace) => rowsOf('SELECT id,status FROM invoices WHERE subscription_id=$1 ORDER BY created_at,id', w.subscription)
  const locksOf = (w: Workspace) => rowsOf('SELECT * FROM free_base_locks WHERE subscription_id=$1', w.subscription)
  const outboxOf = (w: Workspace) => rowsOf(`SELECT kind,status,payload FROM commercial_outbox WHERE aggregate_id=$1 OR payload->>'subscription_id'=$1
    OR aggregate_id IN (SELECT id::text FROM orders WHERE subscription_id=$1::uuid) ORDER BY created_at,id`, w.subscription)
  const stateOf = async (w: Workspace) => (await rowsOf('SELECT source,status,suspension_reason,applied_release_id,coverage_revision FROM entitlement_state WHERE control_tenant_id=$1', w.tenant))[0]
  /** Every row about the workspace that a grant, a sweep or a customer could change. */
  const footprint = async (w: Workspace) => JSON.stringify(await Promise.all([subscriptionRow(w), manualReleases(w), reconfigureJobs(w), switches(w), grantAudits(w),
    ordersOf(w), invoicesOf(w), locksOf(w), outboxOf(w), stateOf(w), rowsOf('SELECT * FROM customers WHERE id=$1', w.customer),
    rowsOf('SELECT action FROM audit_events WHERE subject=$1 ORDER BY created_at,id', w.subscription)]))

  const runner = async ({ job }: { job: SharedReconfigureJob }) => ({
    order_id: job.authority.order_id, tenant_id: job.binding.database, database: job.binding.database, target_revision_id: job.authority.target_revision_id,
    observed_entitlement_digest: job.authority.entitlement.digest, observed_at: new Date().toISOString(), branch_bindings: [], modules_installed: [], root_company_id: 1,
  } as never)
  const deliver = async (w: Workspace) => runSubscriptionReconfigure(pool, (await reconfigureJobs(w)).at(-1)!.id, runner)

  /** Pays the order through the provider; the lifted trial deadline a conversion pushes to the workspace is delivered. */
  async function pay(w: Workspace, orderId: string, adapter: SimulatorAdapter) {
    const attempt = await createPaymentAttempt(pool, { order_id: orderId, customer_id: w.customer, adapter, returnOrigin })
    adapter.settle(attempt.provider_ref!, 'succeeded')
    expect(await handleProviderEvent(pool, { provider: 'simulator', rawBody: adapter.webhookBody(attempt.provider_ref!), headers: {}, adapter })).toMatchObject({ outcome: 'accepted' })
    if ((await reconfigureJobs(w)).at(-1)?.state === 'queued') expect(await deliver(w)).toMatchObject({ state: 'verified' })
  }
  /** Records the delivery of the order, as its receipt would. */
  async function deliverOrder(w: Workspace, orderId: string) {
    const order = (await rowsOf('SELECT o.target_revision_id,r.snapshot FROM orders o JOIN subscription_revisions r ON r.id=o.target_revision_id WHERE o.id=$1', orderId))[0]
    await pool.query('INSERT INTO fulfillment_effects(id,order_id,operation_id) VALUES($1,$2,$3)', [randomUUID(), orderId, randomUUID()])
    await applyReceipt(pool, { order_id: orderId, receipt: { order_id: orderId, tenant_id: w.tenant, target_revision_id: order.target_revision_id,
      observed_entitlement_digest: order.snapshot.entitlement.digest, observed_at: new Date().toISOString(), branch_bindings: [] } })
    await pool.query("UPDATE commercial_outbox SET status='done' WHERE kind='fulfillment.enqueue' AND aggregate_id=$1", [orderId])
  }
  /** A workspace whose customer converted its trial: the first period is paid and delivered, and it renews. */
  async function convertedWorkspace(adapter: SimulatorAdapter) {
    const w = await trialWorkspace()
    const paid = (await convertTrial(pool, { customer_id: w.customer, now: new Date(), returnOrigin })).order!.id
    await pay(w, paid, adapter)
    await deliverOrder(w, paid)
    expect(await subscriptionRow(w)).toMatchObject({ state: 'active', trial_outcome: 'converted', trial_ends_at: null, target_revision_id: null })
    return { w, paid }
  }

  it('ends the trial in place: the subscription row, one release, one job, one switch, one audit row, and nothing of billing', async () => {
    const w = await trialWorkspace()
    const before = await subscriptionRow(w)
    expect(before).toMatchObject({ state: 'trialing' })
    expect(before.renewal_at).not.toBeNull()
    const usedAt = (await rowsOf('SELECT trial_used_at FROM customers WHERE id=$1', w.customer))[0].trial_used_at
    expect(usedAt).toBeInstanceOf(Date)
    const [orders, outbox] = [await ordersOf(w), await outboxOf(w)]

    const result = await grant(w.tenant)
    expect(result).toMatchObject({ outcome: 'granted', replaced: 'billing', endedTrial: w.endsAt, stoppedRenewal: true, stoppedAutoRenew: false, liftedNonPayment: false })
    // Nothing else of the row moves: no outcome and no end date (a reopenable trial, a lost conversion), one revision for the end and one for the parking.
    expect(await subscriptionRow(w)).toEqual({ ...before, state: 'active', trial_ends_at: null, renewal_at: null, revision: before.revision + 2 })
    expect(before).toMatchObject({ trial_outcome: null, trial_ended_at: null })
    expect((await rowsOf('SELECT trial_used_at FROM customers WHERE id=$1', w.customer))[0].trial_used_at).toEqual(usedAt)
    const releases = await manualReleases(w)
    expect(releases).toHaveLength(1)
    expect(await switches(w)).toEqual([{ from_source: 'billing', to_source: 'manual', actor: 'cli:alice', reason }])
    expect(await grantAudits(w)).toEqual([{ actor: 'cli:alice', reason, metadata: { apps: (result as { apps: string[] }).apps, digest: result.digest, replaced: 'billing',
      release_id: releases[0].id, ended_trial_ends_at: w.endsAt.toISOString() } }])
    expect(await stateOf(w)).toMatchObject({ source: 'manual', status: 'active', suspension_reason: null })
    expect(await locksOf(w)).toEqual([])
    expect(await ordersOf(w)).toEqual(orders)
    expect(await invoicesOf(w)).toEqual([])
    expect(await outboxOf(w)).toEqual(outbox)
  })

  it('queues the delivery as for an active tenant: no trial end, no expiry, the trial\'s revision as the predecessor, and it verifies', async () => {
    const w = await trialWorkspace()
    const applied = (await subscriptionRow(w)).applied_revision_id
    await grant(w.tenant)
    const jobs = await reconfigureJobs(w)
    expect(jobs).toHaveLength(1)
    const [release] = await manualReleases(w)
    expect(jobs[0]).toMatchObject({ state: 'queued', payload: { authority: { order_id: release.id, target_revision_id: release.revision_id, previous_revision_id: applied,
      trial_ends_at: null, commercial_valid_until: null } } })
    expect(jobs[0].payload).not.toHaveProperty('origin')
    for (const key of ['post_trial_features', 'post_trial_modules', 'post_trial_digest', 'excess_settle']) expect(jobs[0].payload.authority).not.toHaveProperty(key)
    expect(await deliver(w)).toMatchObject({ state: 'verified' })
    expect((await stateOf(w)).applied_release_id).toBe(release.id)
  })

  it('running the same command again writes nothing, queued or delivered, and other applications are a new grant', async () => {
    const w = await trialWorkspace()
    const first = await grant(w.tenant)
    let before = await footprint(w)
    expect(await grant(w.tenant)).toEqual({ outcome: 'already_queued', digest: first.digest })
    expect(await footprint(w)).toBe(before)
    await deliver(w)
    before = await footprint(w)
    expect(await grant(w.tenant)).toEqual({ outcome: 'already_granted', digest: first.digest })
    expect(await footprint(w)).toBe(before)
    // The word must name the source that was really replaced last.
    await expect(grant(w.tenant, { replaces: 'billing_source' })).rejects.toThrow('--replaces billing_source given, but the tenant is already fed by manual')
    expect(await footprint(w)).toBe(before)
    expect(await grant(w.tenant, { apps: ['crm'] })).toMatchObject({ outcome: 'granted', apps: ['crm'], replaced: null, endedTrial: null, stoppedRenewal: false })
    expect(await switches(w)).toHaveLength(1)
  })

  it('two operators at once end the trial once', async () => {
    const w = await trialWorkspace()
    const results = await Promise.allSettled([grant(w.tenant), grant(w.tenant)])
    expect(results.filter(r => r.status === 'fulfilled' && r.value.outcome === 'granted')).toHaveLength(1)
    expect([(await manualReleases(w)).length, (await reconfigureJobs(w)).length, (await switches(w)).length, (await grantAudits(w)).length]).toEqual([1, 1, 1, 1])
  })

  it('a dry run reports the end date and writes nothing', async () => {
    const w = await trialWorkspace()
    const before = await footprint(w)
    expect(await grant(w.tenant, { dryRun: true })).toMatchObject({ outcome: 'would_grant', replaced: 'billing', endedTrial: w.endsAt, stoppedRenewal: true })
    expect(await footprint(w)).toBe(before)
  })

  it('grants a trial whose date passed before the sweep ended it', async () => {
    const w = await trialWorkspace(-1)
    expect(w.endsAt.getTime()).toBeLessThan(Date.now())
    expect(await grant(w.tenant)).toMatchObject({ outcome: 'granted', endedTrial: w.endsAt })
    expect(await subscriptionRow(w)).toMatchObject({ state: 'active', trial_ends_at: null, renewal_at: null })
    expect((await expireTrials(pool, { now: new Date(), subscription_id: w.subscription })).lapsed).toEqual([])
    expect(await locksOf(w)).toEqual([])
  })

  describe('a refusal leaves the trial and its date as they were', () => {
    const invoice = async (w: Workspace, status: string) => {
      const id = randomUUID()
      await pool.query(`INSERT INTO invoices(id,customer_id,subscription_id,order_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,issued_at,due_at)
        VALUES($1,$2,$3,$4,'change',$5,'SAR',2,100,0,100,'2026-01-01','2026-02-01',now(),now())`, [id, w.customer, w.subscription, w.order, status])
      return id
    }
    /** A second order of the applied revision in the given state. */
    const order = (w: Workspace, payment: string, fulfillment: string) => pool.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,
        idempotency_key,request_digest,due_now_minor,currency,exponent) SELECT $1,customer_id,subscription_id,'change',gen_random_uuid(),target_revision_id,$3,$4,$5,'d',100,'SAR',2 FROM orders WHERE id=$2`,
    [randomUUID(), w.order, payment, fulfillment, randomUUID()])
    const set = (w: Workspace, assignment: string) => pool.query(`UPDATE subscriptions SET ${assignment},revision=revision+1 WHERE id=$1`, [w.subscription])
    const NOT_SETTLED = 'the billing subscription is not settled'

    const cases: [string, (w: Workspace) => Promise<unknown>, string][] = [
      ['an open trial checkout', w => convertTrial(pool, { customer_id: w.customer, now: new Date(), returnOrigin }), `${NOT_SETTLED} (trialing): a change or checkout is not applied yet`],
      ['an unpaid order', w => order(w, 'awaiting_payment', 'applied'), 'the billing subscription has an order that is not settled'],
      ['an unapplied order', w => order(w, 'not_required', 'queued'), 'the billing subscription has an order that is not settled'],
      ['a transfer under review', async w => {
        const target = await invoice(w, 'paid'), receipt = randomUUID()
        await pool.query("INSERT INTO payment_receipts(id,customer_id,invoice_id,content,media_type,size_bytes,sha256,uploaded_by) VALUES($1,$2,$3,'\\x00','application/pdf',1,repeat('a',64),'test')", [receipt, w.customer, target])
        await pool.query(`INSERT INTO payment_attempts(id,order_id,invoice_id,provider,mode,amount_minor,currency,exponent,status,kind,receipt_id,recorded_by,review_state)
          VALUES($1,$2,$3,'bank_transfer','live',100,'SAR',2,'succeeded','bank_transfer',$4,'sales','pending')`, [randomUUID(), w.order, target, receipt])
      }, 'the billing subscription has money in flight'],
      ['an open invoice', w => invoice(w, 'issued'), 'the billing subscription has money in flight'],
      ['a pending credit note', async w => pool.query(`INSERT INTO invoice_adjustments(id,invoice_id,customer_id,kind,reason,amount_minor,currency,exponent,status,created_by,origin,cause)
          VALUES($1,$2,$3,'credit_note','Refund still to pay out',100,'SAR',2,'pending','test','system','duplicate_payment')`, [randomUUID(), await invoice(w, 'credit_pending'), w.customer]), 'the billing subscription has money in flight'],
      ['a pending cancellation', w => set(w, "cancel_requested_at=now(),cancel_requested_by='customer'"), `${NOT_SETTLED} (trialing): a cancellation is pending`],
      ['a vendor suspension', w => suspendSubscription(pool, { subscription_id: w.subscription, reason: 'Stopped by the vendor', actor: 'cli:alice' }), `${NOT_SETTLED} (suspended): suspended by the vendor, run resume first`],
      ['an open free-base lock', w => pool.query(`INSERT INTO free_base_locks(subscription_id,pre_lock_revision_id,period_start,armed_at,trial_ended_at,cause,next_attempt_at)
          SELECT id,applied_revision_id,current_date,now(),now(),'trial_end',now() FROM subscriptions WHERE id=$1`, [w.subscription]),
      'the billing subscription has a free-base lock open: it settles by itself, run the command again in a few minutes'],
      ['an overdue invoice', w => set(w, "state='past_due'"), `${NOT_SETTLED} (past_due): an invoice is overdue`],
      ['a suspension for non-payment', w => set(w, "state='suspended'"), `${NOT_SETTLED} (suspended): an overdue invoice must be settled first`],
      ['an ended tenant', w => transaction(pool, async c => {
        await declareWriter(c, 'billing')
        await c.query("UPDATE entitlement_state SET status='ended',suspension_reason=NULL,ended_at=now() WHERE control_tenant_id=$1", [w.tenant])
      }), 'the tenant has ended; nothing can be granted to it'],
      ['an open delivery job', w => pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state)
          VALUES($1,$2,$3,$4,repeat('a',64),'test',1,'busy','queued')`, [randomUUID(), w.tenant, randomUUID(), { operation: 'reconfigure', requestId: randomUUID(), authority: {} }]), 'entitlement_source_switch_busy'],
    ]
    it.each(cases)('%s', async (_name, arrange, message) => {
      const w = await trialWorkspace()
      await arrange(w)
      const before = await footprint(w)
      await expect(grant(w.tenant)).rejects.toThrow(message)
      await expect(grant(w.tenant, { dryRun: true })).rejects.toThrow(message)
      expect(await footprint(w)).toBe(before)
      expect((await subscriptionRow(w)).trial_ends_at).toEqual(w.endsAt)
      expect((await stateOf(w)).source).toBe('billing')
    })
  })

  it('nothing happens when the old end date passes: no expiry, lock, notice, renewal or charge, in a targeted run and in the whole scheduler', async () => {
    const w = await trialWorkspace(2), control = await trialWorkspace(2)
    await grant(w.tenant)
    await deliver(w)
    const adapter = new SimulatorAdapter()
    const sent: string[] = []
    const mail = { send: async (message: { to: string }) => { sent.push(message.to); return { accepted: true, provider_message_id: randomUUID() } } } as unknown as MailAdapter
    const before = await footprint(w)
    // Inside the notice window of the old end: a trial still running is told, this one is not.
    await sendTrialNotices(pool, { now: new Date(), mail, returnOrigin })
    expect(sent).toContain(`${control.customer}@example.test`)
    const log = vi.spyOn(console, 'error').mockImplementation(() => {}), debug = vi.spyOn(console, 'debug').mockImplementation(() => {})
    try {
      for (const now of [new Date(w.endsAt.getTime() + DAY_MS), new Date(w.endsAt.getTime() + 40 * DAY_MS)]) {
        expect(await expireTrials(pool, { now, subscription_id: w.subscription })).toEqual({ lapsed: [], deferred: [] })
        await processFreeBaseLocks(pool, { now, adapter, subscription_id: w.subscription })
        expect(await generateRenewals(pool, { now, returnOrigin, subscription_id: w.subscription })).toEqual([])
        // Dunning, the trial and billing notices and the saved-card charges have no filter: they run here, with every other job.
        const scheduler = createCommercialScheduler({ pool, config: {} as Config, env: { LIWAN_COMMERCIAL_RECONCILE_EVERY: '1', LIWAN_PAYMENT_RETURN_ORIGINS: ORIGIN },
          clock: () => now.getTime(), paymentAdapter: adapter, mailAdapter: mail, subscriptionRunner: runner as never, tenantStatusRunner: async () => {}, log: () => {} })
        await scheduler.tick()
        await scheduler.tick()
      }
    } finally { log.mockRestore(); debug.mockRestore() }
    // The passes did run: the control trial lapsed.
    expect((await subscriptionRow(control)).state).not.toBe('trialing')
    expect(await footprint(w)).toBe(before)
    expect(sent).not.toContain(`${w.customer}@example.test`)
  }, 120_000)

  it('the usage collector queues no trial bootstrap order for it, and does for a trial that is still running', async () => {
    const granted = await trialWorkspace(), running = await trialWorkspace()
    await grant(granted.tenant)
    await deliver(granted)
    // An older workspace whose capabilities are not confirmed yet is what the bootstrap order is for.
    const own: string[] = [granted.tenant, running.tenant]
    await pool.query('UPDATE tenants SET post_trial_supported=NULL,excess_supported=NULL WHERE id=ANY($1::uuid[])', [own])
    const usage = { 'users.limit': 1, 'storage.limit_mb': 1, 'branches.extra_limit': 0 }
    const observe: UsageObserveRunner = async ({ tenant_id, database }) => {
      if (!own.includes(tenant_id)) throw Error('another suite\'s tenant')
      return { database, observed_at: new Date().toISOString(), usage, limit_gates: Object.fromEntries(Object.keys(usage).map(key => [key, []])), post_trial_supported: true, excess_supported: true }
    }
    const before = await ordersOf(granted)
    await collectUsage(pool, { runner: observe, limit: 10_000, log: () => {} })
    expect((await ordersOf(running)).length).toBe(2)
    expect(await ordersOf(granted)).toEqual(before)
    expect((await subscriptionRow(granted)).target_revision_id).toBeNull()
    expect((await rowsOf('SELECT post_trial_supported FROM tenants WHERE id=$1', granted.tenant))[0].post_trial_supported).toBe(true)
  })

  it('leaves the customer nothing to convert, restart, reopen, buy or cancel, and a subscription page that reads', async () => {
    const w = await trialWorkspace()
    await grant(w.tenant)
    await deliver(w)
    const view = await getSubscription(pool, w.customer)
    expect(view).toMatchObject({ state: 'active', renewal_at: null, trial_ends_at: null, trial_outcome: null, trial_reopenable: false, cancellable: false, cancellation: null, pending_order: null, target: null })
    const before = await footprint(w)
    await expect(convertTrial(pool, { customer_id: w.customer, now: new Date(), returnOrigin })).rejects.toMatchObject({ code: 'trial_not_active' })
    await expect(startTrial(pool, { customer_id: w.customer, request: { ...request(), requested_users: 4 }, principal: w.principal })).rejects.toMatchObject({ code: 'trial_already_used' })
    await expect(extendTrial(pool, { subscription_id: w.subscription, days: 5, reason, actor: 'vendor' })).rejects.toMatchObject({ code: 'trial_not_reopenable' })
    await expect(cancelAtPeriodEnd(pool, { customer_id: w.customer, by: 'customer', actor: '7', reason: null, now: new Date() })).rejects.toMatchObject({ code: 'nothing_to_cancel' })
    const quote = await createQuoteForCustomer(pool, { customer_id: w.customer, request: { ...request(), kind: 'change', subscription_id: w.subscription, requested_users: 4 } })
    await expect(acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: view.revision, idempotency_key: randomUUID() }, w.principal)).rejects.toMatchObject({ code: 'entitlement_source_refused' })
    expect(await footprint(w)).toBe(before)
    expect((await getSubscription(pool, w.customer)).cancellation).toBeNull()
  })

  it('refunds a late capture of a voided trial checkout and leaves the grant alone', async () => {
    const w = await trialWorkspace()
    const adapter = new SimulatorAdapter()
    const checkout = (await convertTrial(pool, { customer_id: w.customer, now: new Date(), returnOrigin })).order!
    const attempt = await createPaymentAttempt(pool, { order_id: checkout.id, customer_id: w.customer, adapter, returnOrigin })
    await transaction(pool, async c => voidTrialCheckoutOn(c, (await c.query('SELECT * FROM orders WHERE id=$1', [checkout.id])).rows[0]))
    expect(await grant(w.tenant)).toMatchObject({ outcome: 'granted', endedTrial: w.endsAt })
    const granted = [await subscriptionRow(w), await manualReleases(w), await reconfigureJobs(w), await stateOf(w)]
    adapter.settle(attempt.provider_ref!, 'succeeded')
    await handleProviderEvent(pool, { provider: 'simulator', rawBody: adapter.webhookBody(attempt.provider_ref!), headers: {}, adapter })
    await processRefundOutbox(pool, adapter)
    expect((await ordersOf(w)).find(o => o.id === checkout.id)).toMatchObject({ cancelled: true, payment_state: 'refunded' })
    expect([await subscriptionRow(w), await manualReleases(w), await reconfigureJobs(w), await stateOf(w)]).toEqual(granted)
    expect(await locksOf(w)).toEqual([])
  })

  describe('a refund of money paid before the grant', () => {
    const operator = { issuer: 'vendor-test', actorUid: 7 }
    const invoiceOf = async (orderId: string) => (await rowsOf('SELECT id FROM invoices WHERE order_id=$1', orderId))[0].id as string
    /** Every row a refund writes about money, with what differs between two workspaces (ids, times, references) named instead of kept. */
    const moneyOf = async (w: Workspace, orderId: string, refunds: unknown[][]) => JSON.parse(JSON.stringify([
      await rowsOf('SELECT kind,status,subtotal_minor,tax_minor,total_minor,currency,paid_at IS NOT NULL AS paid FROM invoices WHERE subscription_id=$1 ORDER BY created_at,id', w.subscription),
      await rowsOf('SELECT kind,payment_state,fulfillment_state,cancelled,automatic_refund,due_now_minor FROM orders WHERE subscription_id=$1 ORDER BY created_at,id', w.subscription),
      await rowsOf('SELECT status,amount_minor,currency,kind,provider FROM payment_attempts WHERE order_id=$1 ORDER BY created_at,id', orderId),
      await rowsOf(`SELECT kind,reason,amount_minor,currency,status,origin,cause,created_by,refunded_by,refund_reference IS NOT NULL AS referenced,refunded_at IS NOT NULL AS refunded
        FROM invoice_adjustments WHERE customer_id=$1 ORDER BY created_at,id`, w.customer),
      await rowsOf("SELECT kind,status,attempts,payload FROM commercial_outbox WHERE aggregate_id=$1 AND kind='reconcile.refund' ORDER BY created_at,id", orderId),
      await rowsOf(`SELECT actor,action,reason,metadata FROM audit_events WHERE subject IN (SELECT id::text FROM invoices WHERE order_id=$1 UNION SELECT a.id::text FROM invoice_adjustments a JOIN invoices i ON i.id=a.invoice_id WHERE i.order_id=$1)
        ORDER BY created_at,id`, orderId),
      refunds,
    ]).replace(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/g, '<id>').replace(/\d{4}-\d\d-\d\dT[\d:.]+Z/g, '<time>').replace(/sim_pay_\w+/g, '<payment>'))
    async function refund(w: Workspace, orderId: string, adapter: SimulatorAdapter) {
      const call = vi.spyOn(adapter, 'refund')
      try {
        await requestInvoiceRefund(pool, { invoice_id: await invoiceOf(orderId), actor: operator, reason: 'The customer asked within the window' })
        await processRefundOutbox(pool, adapter)
        return await moneyOf(w, orderId, call.mock.calls)
      } finally { call.mockRestore() }
    }
    const armed = (w: Workspace) => rowsOf("SELECT 1 FROM audit_events WHERE subject=$1 AND action='subscription.refund_lock_armed'", w.subscription)

    it('granted from active: the same money goes back as for a tenant billing feeds, which alone is locked to the free base', async () => {
      const adapter = new SimulatorAdapter()
      const granted = await convertedWorkspace(adapter), fed = await convertedWorkspace(adapter)
      await grant(granted.w.tenant)
      await deliver(granted.w)
      expect((await getVendorInvoice(pool, await invoiceOf(granted.paid)))!.refund.locks_subscription).toBe(false)
      const money = await refund(granted.w, granted.paid, adapter)
      expect(await refund(fed.w, fed.paid, adapter)).toEqual(money)
      expect(money[3]).toEqual([expect.objectContaining({ status: 'refunded', cause: 'vendor_refund', referenced: true, refunded: true })])
      expect(money[4]).toEqual([expect.objectContaining({ status: 'done' })])
      expect(money[6]).toHaveLength(1)
      expect(await locksOf(fed.w)).toEqual([expect.objectContaining({ cause: 'refund', state: 'pending' })])
      expect(await armed(fed.w)).toHaveLength(1)
      expect(await locksOf(granted.w)).toEqual([])
      expect(await armed(granted.w)).toEqual([])
      expect((await getSubscription(pool, fed.w.customer)).pending_free_base_lock).toBe('refund')
      expect((await getSubscription(pool, granted.w.customer)).pending_free_base_lock).toBeNull()
    })

    it('granted during a trial that had paid for a change: the money goes back and no lock is left behind', async () => {
      const adapter = new SimulatorAdapter()
      const paidChange = async () => {
        const w = await trialWorkspace()
        const quote = await createQuoteForCustomer(pool, { customer_id: w.customer, request: { ...request(), kind: 'change', subscription_id: w.subscription, requested_users: 5 } })
        expect(quote.due_now.minor).toBeGreaterThan(0)
        const { order } = await acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: quote.expected_subscription_revision, idempotency_key: randomUUID() }, w.principal)
        await pay(w, order.id, adapter)
        await deliverOrder(w, order.id)
        return { w, order: order.id }
      }
      const granted = await paidChange(), running = await paidChange()
      expect(await grant(granted.w.tenant)).toMatchObject({ outcome: 'granted', endedTrial: granted.w.endsAt })
      await deliver(granted.w)
      const money = await refund(granted.w, granted.order, adapter)
      expect(await refund(running.w, running.order, adapter)).toEqual(money)
      expect(money[3]).toEqual([expect.objectContaining({ status: 'refunded', cause: 'vendor_refund' })])
      expect(await locksOf(granted.w)).toEqual([])
      expect(await armed(granted.w)).toEqual([])
      expect((await getSubscription(pool, granted.w.customer)).pending_free_base_lock).toBeNull()
    })
  })

  it.each(['ahead', 'passed'] as const)('clears the trial date a refunded conversion left, %s: refused while the money is in flight, then reported and audited', async when => {
    const w = await trialWorkspace()
    const adapter = new SimulatorAdapter()
    const conversion = (await convertTrial(pool, { customer_id: w.customer, now: new Date(), returnOrigin })).order!.id
    await pay(w, conversion, adapter)
    await expect(grant(w.tenant)).rejects.toThrow('the billing subscription is not settled (active): a change or checkout is not applied yet')
    // The delivery failed for good: the recovery gives the money back and drops the target. The subscription stays active with its trial date.
    await pool.query("UPDATE orders SET fulfillment_state='failed',fulfillment_retries=99,fulfillment_retry_at='2000-01-01' WHERE id=$1", [conversion])
    for (let pass = 0; pass < 20 && !(await ordersOf(w)).find(o => o.id === conversion)!.cancelled; pass++) await recoverPaidFulfillment(pool)
    const left = await subscriptionRow(w)
    expect(left).toMatchObject({ state: 'active', trial_outcome: 'converted', trial_ends_at: w.endsAt, target_revision_id: null })
    await expect(grant(w.tenant)).rejects.toThrow('the billing subscription has money in flight')
    await processRefundOutbox(pool, adapter)
    if (when === 'passed') await pool.query("UPDATE subscriptions SET trial_ends_at=now()-interval '1 day',revision=revision+1 WHERE id=$1", [w.subscription])
    const unswept = await subscriptionRow(w)
    expect(unswept).toMatchObject({ state: 'active', trial_ends_at: expect.any(Date) })
    expect(await grant(w.tenant, { dryRun: true })).toMatchObject({ outcome: 'would_grant', endedTrial: unswept.trial_ends_at })
    expect(await subscriptionRow(w)).toEqual(unswept)
    expect(await grant(w.tenant)).toMatchObject({ outcome: 'granted', endedTrial: unswept.trial_ends_at })
    expect(await subscriptionRow(w)).toEqual({ ...unswept, trial_ends_at: null, renewal_at: null, revision: unswept.revision + 2 })
    expect((await grantAudits(w))[0].metadata).toMatchObject({ ended_trial_ends_at: unswept.trial_ends_at.toISOString() })
  })

  it('turns automatic renewal by saved card off with its own audit row, so no card-expiry warning follows', async () => {
    // Riyadh is already in January while UTC is still in December. Both cards expire 30 days after this scan.
    const noticeNow = new Date('2026-12-31T21:47:00Z')
    const [expYear, expMonth] = riyadhDate(noticeNow).split('-').map(Number)
    const withCard = async (w: Workspace) => {
      const card = await seedPaymentMethod(pool, w.customer, `tok_${randomUUID()}`)
      await pool.query('UPDATE payment_methods SET exp_month=$2,exp_year=$3 WHERE id=$1', [card, expMonth, expYear])
      await pool.query('UPDATE subscriptions SET auto_renew_enabled=true,auto_renew_consent_at=now(),revision=revision+1 WHERE id=$1', [w.subscription])
      return card
    }
    const w = await trialWorkspace(), { w: fed } = await convertedWorkspace(new SimulatorAdapter())
    const card = await withCard(w)
    await withCard(fed)
    const before = await footprint(w)
    expect(await grant(w.tenant, { dryRun: true })).toMatchObject({ outcome: 'would_grant', stoppedAutoRenew: true })
    expect(await footprint(w)).toBe(before)
    const dry = await runAdminCli(['entitlement-grant', w.tenant, '--permanent', '--apps', 'all', '--replaces', 'billing', '--reason', reason, '--operator', 'alice', '--dry-run'],
      { databaseUrl: await roleUrl(url!, RUNTIME_ROLE), installationId: 'cli-grant-card-test' })
    expect(dry.stdout.split('\n')).toContain('dry run: turns off automatic renewal by saved card')
    expect(await footprint(w)).toBe(before)

    expect(await grant(w.tenant)).toMatchObject({ outcome: 'granted', stoppedAutoRenew: true })
    expect((await subscriptionRow(w)).auto_renew_enabled).toBe(false)
    expect(await rowsOf("SELECT actor,reason FROM audit_events WHERE subject=$1 AND action='auto_renew.disabled'", w.subscription)).toEqual([{ actor: 'cli:alice', reason }])
    expect(await grantAudits(w)).toHaveLength(1)
    expect(await rowsOf('SELECT status,is_default FROM payment_methods WHERE id=$1', card)).toEqual([{ status: 'active', is_default: true }])
    // The scan reads every subscription. It runs in a transaction that hides the other files' renewals, whose fixtures it may not be able to price.
    const solo = new Pool({ connectionString: url, max: 1 })
    try {
      await solo.query('BEGIN')
      await solo.query('UPDATE subscriptions SET renewal_at=NULL,revision=revision+1 WHERE renewal_at IS NOT NULL AND id<>ALL($1::uuid[])', [created])
      await queueScheduledBillingNotices(solo, noticeNow)
      const warned = async (id: string) => (await solo.query("SELECT 1 FROM commercial_outbox WHERE kind='billing.notice' AND aggregate_id=$1 AND payload->>'type'='card_expiring'", [id])).rowCount
      expect(await warned(fed.subscription)).toBe(1)
      expect(await warned(w.subscription)).toBe(0)
      await solo.query('ROLLBACK')
    } finally { await solo.end() }
  }, 60_000)

  it('works from the host CLI as the runtime role: the dry run says what ends, the real run says it did, a repeat is a no-op', async () => {
    const w = await trialWorkspace()
    const databaseUrl = await roleUrl(url!, RUNTIME_ROLE)
    const cli = (...rest: string[]) => runAdminCli(['entitlement-grant', w.tenant, '--permanent', '--apps', 'crm,people', '--replaces', 'billing', '--reason', reason, '--operator', 'alice', ...rest],
      { databaseUrl, installationId: 'cli-grant-trial-test' })
    const before = await footprint(w)
    const dry = await cli('--dry-run')
    expect(dry.stderr).toBe(''); expect(dry.code).toBe(0)
    const [first, ...lines] = dry.stdout.trimEnd().split('\n')
    expect(first).toMatch(new RegExp(`^dry run: would grant tenant ${w.tenant} 2 applications, no end date \\(digest [0-9a-f]{12}\\), replacing billing$`))
    expect(lines).toEqual(['dry run: applications: crm, people', `dry run: ends the trial that would have run until ${w.endsAt.toISOString()}`, "dry run: stops billing's renewal"])
    expect(await footprint(w)).toBe(before)
    const real = await cli()
    expect(real.stderr).toBe(''); expect(real.code).toBe(0)
    expect(real.stdout).toMatch(new RegExp(`^granted tenant ${w.tenant} 2 applications, no end date \\(digest [0-9a-f]{12}\\), replacing billing, ended the trial that would have run until ${w.endsAt.toISOString()}\\n$`))
    const after = await footprint(w)
    const again = await cli()
    expect(again.code).toBe(0); expect(again.stdout).toMatch(/^already granted, delivery is queued: /)
    expect(await footprint(w)).toBe(after)
  }, 90_000)
})
