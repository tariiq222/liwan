import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { addCadence, riyadhDate, type Principal } from '@liwan/commercial-contracts'
import { client, money, monthly, setup, url } from './commercial-helpers.js'
import { processAiPushes } from '../commercial/ai-ledger.js'
import { getAnalytics } from '../commercial/analytics.js'
import { attention } from '../commercial/attention.js'
import { claimBankTransfer, confirmBankTransfer } from '../commercial/bank-transfer.js'
import { sendBillingNotices } from '../commercial/billing-notices.js'
import { sendCancellationNotices } from '../commercial/cancellation-notices.js'
import { createBranchQuote, customerHttp, type PaymentRuntime } from '../commercial/customer-http.js'
import { failFulfillment, processFulfillmentOutbox } from '../commercial/fulfillment.js'
import { cancelAtPeriodEnd, cancelNow, processCancellations } from '../commercial/cancellation.js'
import { acceptQuote, cancelOrder } from '../commercial/orders.js'
import { recoverPaidFulfillment } from '../commercial/paid-fulfillment-recovery.js'
import { enqueueRetentionDelivery, RETENTION_RETRY_MINUTES, sweepRetentionDeliveries } from '../commercial/delivery-target.js'
import { createPaymentAttempt, handleProviderEvent } from '../commercial/payments.js'
import { SimulatorAdapter } from '../commercial/payment-simulator.js'
import { createQuoteForCustomer } from '../commercial/quotes.js'
import { uploadReceipt } from '../commercial/receipts.js'
import { routesB } from '../commercial/routes-b.js'
import { voidRenewalInvoice } from '../commercial/renewal-void.js'
import { applyDunning, generateRenewals, onRenewalPaid } from '../commercial/renewals.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { refundCreditNote, requestInvoiceRefund } from '../commercial/settlements.js'
import { getSubscription } from '../commercial/subscriptions.js'
import { endSubscriptionOn } from '../commercial/subscription-end.js'
import { resumeSubscription, suspendSubscription } from '../commercial/suspension.js'
import { dismissTransferClaim, recordSalesTransfer, reviewTransfer } from '../commercial/transfer-review.js'
import { extendTrial, startTrial } from '../commercial/trial.js'
import { expireTrials, voidUnpaidFirstInvoices } from '../commercial/trial-expiry.js'
import { sendTrialNotices } from '../commercial/trial-notices.js'
import { voidUnpaidTopups } from '../commercial/unpaid-topups.js'
import { recordUsage } from '../commercial/usage.js'
import { loadMigrations, migrate, transaction } from '../db.js'
import { signServiceRequest } from '@liwan/commercial-contracts/server'
import { findBlockingJob, lockTenantJobs } from '../shared/job-store.js'
import { expireSharedLeases } from '../shared/job-worker.js'
import { runSubscriptionReconfigure } from '../shared/subscription-reconfigure.js'

const DAY_MS = 86_400_000
const POLICY = '6f1c3d8e-0000-4000-8000-000000000002'
const BASE = 10000, APP = 19900, USER = 2900, BRANCH = 5000
const SALES = 'account:901', FINANCE = 'account:902'
const suite = url ? describe : describe.skip

suite('the trial: its first invoice, its end, and what follows', () => {
  const pool = new Pool({ connectionString: url, max: 10 }), api = client(pool), reason = 'Trial lifecycle'
  const returnOrigin = fixedReturnOrigin('https://liwan.test')
  const vendor = { actor_id: 'account:901', kind: 'vendor', customer_id: null, tenant_id: null, capabilities: ['vendor.subscriptions.manage', 'vendor.pricing.manage', 'vendor.billing.manage'] } as unknown as Principal
  const now = new Date(), today = riyadhDate(now)
  const days = (n: number, from = now) => new Date(from.getTime() + n * DAY_MS)
  const day = (n: number) => riyadhDate(days(n))
  let limits: (readonly [string, string[]])[] = []
  let bundle: any, other: any, plan: any, shortPlan: any, freePlan: any

  async function publishPlan(over: Record<string, unknown> = {}) {
    const p = await api('POST', '/plans', { name: `Lifecycle ${randomUUID()}`, audience: { kind: 'public' }, term_months: 12, currency: 'SAR', prices: [{ cadence: monthly, amount: money(BASE) }], platform_limits: {},
      included_bundle_revision_ids: [], optional_bundle_revision_ids: [bundle.id, other.id], included_extra_branches: 0, extra_branch_prices: [{ cadence: monthly, amount: money(BRANCH) }], extra_branches_limit: null,
      included_users: 3, included_storage_mb: 20480, storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400, user_prices: [{ cadence: monthly, amount: money(USER) }],
      storage_prices: [{ cadence: monthly, amount: money(100) }], policy_revision_id: POLICY, trial_days: 14, grace_days: 7, auto_suspend: true, auto_renew_allowed: true, ...over })
    expect(p.status, JSON.stringify(p.body)).toBe(201)
    const v = await api('POST', `/plans/${p.body.id}/validate`, { edit_revision: 1, reason })
    return (await api('POST', `/plans/${p.body.id}/publish`, { edit_revision: v.body.edit_revision, reason })).body
  }
  const sell = async (release: any, key: string, limits: Record<string, number>) => {
    const app = release.applications.find((a: any) => a.features.some((f: any) => f.key === key))
    const b = await api('POST', '/bundles', { name: `Lifecycle app ${randomUUID()}`, description: 'Test', audience: { kind: 'public' }, catalog_release_id: release.id,
      selections: [{ app_id: app.id, feature_keys: [key] }], domain_limits: limits, prices: [{ cadence: monthly, amount: money(APP) }] })
    const v = await api('POST', `/bundles/${b.body.id}/validate`, { edit_revision: 1, reason })
    return (await api('POST', `/bundles/${b.body.id}/publish`, { edit_revision: v.body.edit_revision, reason })).body
  }
  beforeAll(async () => {
    const { version } = await setup(pool)
    const release = (await api('POST', '/catalog/releases', { catalog_version: version, reason })).body
    limits = release.applications.flatMap((a: any) => a.features.filter((f: any) => f.kind === 'limit').map((f: any) => [f.key, a.selectable ? a.features.filter((g: any) => g.kind === 'boolean').map((g: any) => g.key) : []] as const))
    bundle = await sell(release, 'pmo.enabled', { 'projects.max_projects': 10 })
    other = await sell(release, 'finance.enabled', {})
    plan = await publishPlan()
    shortPlan = await publishPlan({ trial_days: 5 })
    freePlan = await publishPlan({ prices: [{ cadence: monthly, amount: money(0) }] })
  })
  const setting = (value: string) => pool.query('UPDATE billing_settings SET transfer_activation=$1 WHERE singleton', [value])
  beforeEach(async () => { await pool.query('TRUNCATE customers CASCADE'); await pool.query('TRUNCATE commercial_outbox'); await setting('on_record') })
  afterAll(async () => { await setting('on_record'); await pool.query('TRUNCATE customers CASCADE'); await pool.query('TRUNCATE commercial_outbox'); await pool.end() })

  type Trial = { customer: string; tenant: string; sub: string }
  const request = (over: Record<string, unknown> = {}) => ({ kind: 'new' as const, plan_revision_id: plan.id, bundle_revision_ids: [bundle.id], cadence: monthly, requested_extra_branches: 0, requested_users: 3, requested_storage_mb: 20480, ...over })
  /** A delivered trial that ends `left` days from now. */
  async function trial(left: number, over: Record<string, unknown> = {}, length = 14, applied = true): Promise<Trial> {
    const customer = randomUUID(), tenant = randomUUID(), slug = `t${tenant.replaceAll('-', '')}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Lifecycle','saas','shared_managed',$2,true)", [tenant, slug])
    await pool.query('INSERT INTO customers(id,name,tenant_id,admin_name,admin_login) VALUES($1,$2,$3,$4,$5)', [customer, 'Lifecycle', tenant, 'Manager', `${customer}@example.test`])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [tenant, slug, `${slug}.test`, `liwan_scratch_${slug.slice(1)}`])
    await recordUsage(pool, { tenant_id: tenant, observed_at: new Date(), metrics: Object.fromEntries(limits.map(([key]) => [key, 0])), limit_gates: Object.fromEntries(limits), source: 'lifecycle' })
    await startTrial(pool, { customer_id: customer, request: request(over), principal: vendor, now: days(left - length) })
    const sub = (await pool.query('SELECT id FROM subscriptions WHERE customer_id=$1', [customer])).rows[0].id
    if (applied) await deliver(sub)
    return { customer, tenant, sub }
  }
  /** What a delivery receipt leaves behind for the change in flight. */
  async function deliver(sub: string) {
    await pool.query("UPDATE commercial_outbox SET status='done' WHERE kind='fulfillment.enqueue' AND aggregate_id IN (SELECT id::text FROM orders WHERE subscription_id=$1 AND kind<>'renewal')", [sub])
    await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE subscription_id=$1 AND payment_state IN ('paid','not_required') AND NOT cancelled AND kind<>'renewal'", [sub])
    await pool.query('UPDATE subscriptions SET applied_revision_id=target_revision_id,target_revision_id=NULL,revision=revision+1 WHERE id=$1 AND target_revision_id IS NOT NULL', [sub])
  }
  const row = async (sub: string) => (await pool.query('SELECT *,renewal_at::text AS renewal_on FROM subscriptions WHERE id=$1', [sub])).rows[0]
  const issue = (at = now) => generateRenewals(pool, { now: at, returnOrigin })
  const expire = (at = now) => expireTrials(pool, { now: at })
  const invoices = async (sub: string, status = 'issued') => (await pool.query(`SELECT i.*,i.period_start::text AS starts,i.period_end::text AS ends FROM invoices i WHERE i.subscription_id=$1 AND i.status=$2 ORDER BY i.created_at,i.id`, [sub, status])).rows
  const first = async (sub: string) => (await invoices(sub))[0]
  const renewals = async (sub: string) => (await pool.query('SELECT status,period_start::text AS s,period_end::text AS e FROM renewals WHERE subscription_id=$1 ORDER BY created_at,id', [sub])).rows
  const reference = () => `TRF-${randomUUID().slice(0, 12)}`
  const pay = (invoice: any) => confirmBankTransfer(pool, { invoice_id: invoice.id, operator: FINANCE, reference: reference(), amount: Number(invoice.total_minor), value_date: today })
  /** Runs the outbox until the order's period is rolled over and the balance is on its way. */
  const rollOver = async () => { for (let i = 0; i < 3; i++) await processFulfillmentOutbox(pool, { limit: 100 }); await processAiPushes(pool) }
  async function record(invoice: any) {
    const { receipt } = await uploadReceipt(pool, { invoice_id: invoice.id, content: Buffer.from(`%PDF-1.7\n${randomUUID()}`), media_type: 'application/pdf', actor: SALES })
    return recordSalesTransfer(pool, { invoice_id: invoice.id, actor: SALES, body: { receipt_id: receipt.id, reference: reference(), amount: Number(invoice.total_minor), value_date: today } })
  }
  const reject = (invoiceId: string, at = now) => reviewTransfer(pool, { invoice_id: invoiceId, reviewer: FINANCE, review: { decision: 'reject', reason_code: 'not_received' }, now: at })
  const approve = (invoiceId: string) => reviewTransfer(pool, { invoice_id: invoiceId, reviewer: FINANCE, review: { decision: 'approve' } })
  const extend = (sub: string, count = 7, at = now) => extendTrial(pool, { subscription_id: sub, days: count, reason: 'More time to decide', actor: SALES, now: at })
  const steps = async (sub: string, step: string) => (await pool.query('SELECT actor,reason,changes FROM audit_events WHERE subject=$1 AND step=$2 ORDER BY created_at,id', [sub, step])).rows
  const jobs = async (t: Trial) => (await pool.query("SELECT payload FROM shared_jobs WHERE control_tenant_id=$1 ORDER BY created_at", [t.tenant])).rows.map(r => r.payload)
  async function change(t: Trial, over: Record<string, unknown>) {
    const s = await getSubscription(pool, t.customer)
    const quote = await createQuoteForCustomer(pool, { customer_id: t.customer, request: { ...request(over), kind: 'change', subscription_id: t.sub } })
    const { order } = await acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: s.revision, idempotency_key: randomUUID() }, vendor)
    return { quote, order }
  }
  /** A card payment opened and never finished. */
  async function liveAttempt(t: Trial, invoice: any) {
    const adapter = new SimulatorAdapter()
    const attempt = await createPaymentAttempt(pool, { order_id: invoice.order_id, customer_id: t.customer, adapter, returnOrigin })
    return { adapter, attempt, settle: (at?: Date) => { adapter.settle(attempt.provider_ref); return handleProviderEvent(pool, { provider: 'simulator', adapter, rawBody: adapter.webhookBody(attempt.provider_ref), headers: {}, now: at }) } }
  }
  /** A trial that ended `ago` days ago with its invoice unpaid. */
  async function ended(ago: number, over: Record<string, unknown> = {}) {
    const t = await trial(-ago, over)
    await issue(days(-ago - 2)); await expire()
    return t
  }
  const TOPUP = 10000
  /** Issues invoices that fall due this many days from now. */
  async function dueIn<T>(count: number, action: () => Promise<T>): Promise<T> {
    process.env.LIWAN_INVOICE_DUE_DAYS = String(count)
    try { return await action() } finally { delete process.env.LIWAN_INVOICE_DUE_DAYS }
  }
  const order = async (id: string) => (await pool.query('SELECT cancelled,automatic_refund,payment_state FROM orders WHERE id=$1', [id])).rows[0]
  const invoiceOf = async (id: string) => (await pool.query('SELECT * FROM invoices WHERE order_id=$1', [id])).rows[0]
  const kinds = async (customer: string) => (await attention(pool, true, customer)).items.map(item => item.kind)
  /** A trial with an AI balance it ordered and did not pay. */
  const topup = (left: number, over: Record<string, unknown> = {}) => ordered(left, over, {})
  /** The same together with more users, which is a change of the configuration. */
  const unpaid = (left: number, over: Record<string, unknown> = {}) => ordered(left, over, { requested_users: 5 })
  async function ordered(left: number, over: Record<string, unknown>, more: Record<string, unknown>) {
    const t = await trial(Math.max(left, 1), over), { order: placed } = await change(t, { ...over, ...more, ai_topup_minor: TOPUP })
    if (left < 1) await pool.query("UPDATE subscriptions SET trial_ends_at=$2,renewal_at=$3,revision=revision+1 WHERE id=$1", [t.sub, days(left), day(left)])
    return { t, id: placed.id, invoice: await invoiceOf(placed.id) }
  }
  async function paying() {
    const t = await trial(3)
    await issue(); await pay(await first(t.sub)); await rollOver()
    const { order: placed } = await change(t, { requested_users: 5 })
    const at = new Date(`${(await row(t.sub)).renewal_on}T09:00:00Z`)
    return { t, id: placed.id, invoice: await invoiceOf(placed.id), at }
  }
  const claim = (t: Trial, invoice: any) => claimBankTransfer(pool, { invoice_id: invoice.id, customer_id: t.customer, body: { value_date: today } })
  /** What opening a payment does, stopped just before it commits. */
  async function openingPayment(invoice: any) {
    const c = await pool.connect()
    await c.query('BEGIN')
    await c.query('SELECT 1 FROM orders WHERE id=$1 FOR UPDATE', [invoice.order_id])
    await c.query(`INSERT INTO payment_attempts(id,order_id,invoice_id,provider,mode,merchant_ref,amount_minor,currency,exponent,kind) VALUES($1,$2::uuid,$3,'simulator','simulator',$2::uuid::text,$4,$5,$6,'hosted_invoice')`,
      [randomUUID(), invoice.order_id, invoice.id, invoice.total_minor, invoice.currency, invoice.exponent])
    return async () => { await new Promise(resolve => setTimeout(resolve, 150)); await c.query('COMMIT'); c.release() }
  }
  /** The customer confirmed the deletion of its workspace: no new period is opened. */
  const deletion = (t: Trial) => pool.query("INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,renewal_outcome,renewal_refusal) VALUES($1,$2,'confirmed',now(),'customer:1',now(),'customer:1',now()+interval '90 days','not_cancellable','cancel_trial_unsupported')", [randomUUID(), t.customer])

  describe('the first invoice', () => {
    it('is issued 7 days before the end, not before, once, due on the end, and delivers nothing', async () => {
      const t = await trial(8), before = await row(t.sub)
      expect(await issue()).toEqual([])
      expect(await issue(days(1))).toHaveLength(1)
      expect(await issue(days(2))).toEqual([])
      const [invoice, ...rest] = await invoices(t.sub)
      expect(rest).toEqual([])
      expect(invoice).toMatchObject({ kind: 'renewal', subtotal_minor: String(BASE + APP), starts: day(8), ends: addCadence(day(8), monthly, 1) })
      expect(invoice.due_at).toEqual(before.trial_ends_at)
      expect((await pool.query('SELECT kind,target_revision_id,payment_state FROM orders WHERE id=$1', [invoice.order_id])).rows[0]).toEqual({ kind: 'renewal', target_revision_id: before.applied_revision_id, payment_state: 'awaiting_payment' })
      expect(await row(t.sub)).toMatchObject({ state: 'trialing', trial_ends_at: before.trial_ends_at, target_revision_id: null })
      expect(await jobs(t)).toEqual([])
    })
    it('is issued at the start of a trial shorter than 7 days', async () => {
      const t = await trial(5, { plan_revision_id: shortPlan.id }, 5)
      expect(await issue()).toHaveLength(1)
      expect((await first(t.sub)).starts).toBe(day(5))
    })
    it('a configuration that costs nothing gets no invoice and activates at the end, not before', async () => {
      const t = await trial(1, { plan_revision_id: freePlan.id, bundle_revision_ids: [] })
      await issue(); await expire()
      expect((await row(t.sub)).state).toBe('trialing')
      await expire(days(1.1)); await rollOver()
      expect(await row(t.sub)).toMatchObject({ state: 'active', renewal_on: addCadence(day(1), monthly, 1) })
      expect((await pool.query('SELECT 1 FROM invoices WHERE subscription_id=$1', [t.sub])).rowCount).toBe(0)
      expect(await renewals(t.sub)).toEqual([{ status: 'paid', s: day(1), e: addCadence(day(1), monthly, 1) }])
    })
    it('bills the branches the customer bought, not the ones it is using', async () => {
      const t = await trial(3, { requested_extra_branches: 3 })
      await pool.query("UPDATE commercial_branches SET state='archived',archived_at=now() WHERE subscription_id=$1 AND kind='extra' AND id IN (SELECT id FROM commercial_branches WHERE subscription_id=$1 AND kind='extra' LIMIT 2)", [t.sub])
      await issue()
      expect((await first(t.sub)).subtotal_minor).toBe(String(BASE + APP + 3 * BRANCH))
    })
    it('a customer without a usable return origin is shown to the vendor, keeps its trial, and is invoiced once the origin works', async () => {
      const t = await trial(2)
      await expect(generateRenewals(pool, { now, returnOrigin: fixedReturnOrigin('http://billing.example.com') })).rejects.toMatchObject({ code: 'return_url_forbidden' })
      expect((await row(t.sub)).billing_blocked_at).toBeInstanceOf(Date)
      expect((await attention(pool, true)).items.map(i => i.kind)).toContain('billing_blocked')
      await expire(days(3))
      expect((await row(t.sub)).state).toBe('trialing')
      await issue(days(3))
      expect((await row(t.sub)).billing_blocked_at).toBeNull()
      expect(await invoices(t.sub)).toHaveLength(1)
    })
  })

  describe('the end', () => {
    it('paid before the end: active, the period starts at the end, and the next renewal follows it', async () => {
      const t = await trial(3)
      await issue(); await pay(await first(t.sub))
      expect((await row(t.sub)).state).toBe('active')
      await rollOver()
      const next = addCadence(day(3), monthly, 1)
      expect(await row(t.sub)).toMatchObject({ state: 'active', renewal_on: next })
      expect(await renewals(t.sub)).toEqual([{ status: 'paid', s: day(3), e: next }])
      expect((await expire(days(4))).ended).toEqual([])
      expect((await row(t.sub)).state).toBe('active')
      expect(await issue(days(20))).toEqual([])
      const [second] = await issue(new Date(`${next}T09:00:00Z`))
      expect((await pool.query('SELECT period_start::text AS s FROM renewals WHERE order_id=$1', [second!.id])).rows[0].s).toBe(next)
      // Renewals deliver nothing; the one job is the payment telling the workspace what the trial opened is bought.
      expect((await jobs(t)).map(job => job.authority.trial)).toEqual([false])
    })
    it('unpaid: read-only, nothing is dropped or replaced, the invoice stays payable, and the customer is told', async () => {
      const t = await trial(2), before = await row(t.sub)
      await issue()
      expect((await expire(days(1.9))).ended).toEqual([])
      expect((await expire(days(2))).ended).toEqual([t.sub])
      expect((await expire(days(2))).ended).toEqual([])
      expect(await row(t.sub)).toMatchObject({ state: 'suspended', applied_revision_id: before.applied_revision_id, target_revision_id: null, trial_ends_at: before.trial_ends_at })
      expect(await invoices(t.sub)).toHaveLength(1)
      expect((await pool.query("SELECT 1 FROM orders WHERE subscription_id=$1 AND kind='change'", [t.sub])).rowCount).toBe(0)
      expect(await steps(t.sub, 'subscription.suspended')).toMatchObject([{ reason: 'payment_overdue', changes: { subscription_state: { from: 'trialing', to: 'suspended' } } }])
      const sent: any[] = []
      await sendBillingNotices(pool, { now: days(2), mail: { send: async (m: any) => { sent.push(m); return { accepted: true, provider_message_id: 'x' } } } as never })
      expect(sent).toHaveLength(1)
      expect((await applyDunning(pool, { now: days(20) }))).toEqual([])
    })
    it('a vendor suspension stands over the clock: the invoice is issued, the trial ends underneath, and lifting it shows where the account is', async () => {
      const t = await trial(2)
      await suspendSubscription(pool, { subscription_id: t.sub, reason: 'Vendor stop', actor: SALES })
      await issue(); await expire(days(2))
      expect(await row(t.sub)).toMatchObject({ state: 'suspended', manual_suspension: true })
      await resumeSubscription(pool, { subscription_id: t.sub, reason: 'Vendor lift', actor: SALES })
      expect(await row(t.sub)).toMatchObject({ state: 'suspended', manual_suspension: false })
      await pay(await first(t.sub))
      expect((await row(t.sub)).state).toBe('active')
    })
    it('a trial whose workspace was never delivered does not end', async () => {
      const customer = randomUUID()
      await pool.query('INSERT INTO customers(id,name,admin_name,admin_login) VALUES($1,$2,$3,$4)', [customer, 'Waiting', 'Manager', `${customer}@example.test`])
      await startTrial(pool, { customer_id: customer, request: request(), principal: vendor, now: days(-20) })
      await issue(); await expire()
      expect((await getSubscription(pool, customer)).state).toBe('trialing')
      expect((await pool.query('SELECT 1 FROM invoices')).rowCount).toBe(0)
    })
    it('a payment racing the end settles once: paid in time or late, never lost', async () => {
      for (let round = 0; round < 6; round++) {
        const t = await trial(1)
        await issue()
        const invoice = await first(t.sub)
        await Promise.all([pay(invoice), expire(days(1))])
        expect((await row(t.sub)).state).toBe('active')
        expect((await renewals(t.sub)).map(r => r.status)).toEqual(['paid'])
      }
    })
  })

  describe('an order left unpaid when an invoice is due', () => {
    it('in a trial: it is voided with a trace, the first invoice is issued without it, and the trial ends with that invoice to pay', async () => {
      const { t, id, invoice } = await unpaid(1)
      await issue()
      expect(await order(id)).toEqual({ cancelled: true, automatic_refund: true, payment_state: 'awaiting_payment' })
      expect((await pool.query('SELECT status FROM invoices WHERE id=$1', [invoice.id])).rows[0].status).toBe('void')
      expect((await steps(invoice.id, 'invoice.voided')).map(s => [s.actor, s.reason])).toEqual([['system:billing', 'payment_overdue']])
      expect((await row(t.sub)).target_revision_id).toBeNull()
      const due = await invoices(t.sub)
      expect(due.map(i => [i.kind, i.subtotal_minor])).toEqual([['renewal', String(BASE + APP)]])
      await expire(days(2))
      expect((await row(t.sub)).state).toBe('suspended')
      await pay(due[0])
      expect((await row(t.sub)).state).toBe('active')
    })
    it('in a trial: a payment that is open, a claim or a review keeps the trial running, and the vendor sees it', async () => {
      const open = await unpaid(-0.1), claimed = await unpaid(-0.1), reviewed = await unpaid(-0.1)
      await liveAttempt(open.t, open.invoice); await claim(claimed.t, claimed.invoice)
      await setting('on_finance_confirm'); await record(reviewed.invoice)
      for (let round = 0; round < 2; round++) { await issue(); await expire() }
      for (const x of [open, claimed, reviewed]) {
        expect((await row(x.t.sub)).state).toBe('trialing')
        expect((await invoices(x.t.sub)).map(i => i.id)).toEqual([x.invoice.id])
        expect(await kinds(x.t.customer)).toContain('trial_end_overdue')
      }
      expect(await kinds(claimed.t.customer)).toContain('bank_transfer_claimed')
      expect(await kinds(reviewed.t.customer)).toContain('transfer_review_pending')
      // The payment came to nothing: the invoice follows at the next run, and the trial ends with it.
      await pool.query("UPDATE payment_attempts SET status='failed' WHERE order_id=$1", [open.id])
      await issue(); await expire(days(3.1))
      expect((await row(open.t.sub)).state).toBe('suspended')
      expect((await invoices(open.t.sub)).map(i => i.kind)).toEqual(['renewal'])
    })
    it('in a trial: a paid change still being delivered waits, and is never voided', async () => {
      const { t, id } = await unpaid(-0.1)
      await pool.query("UPDATE orders SET payment_state='paid' WHERE id=$1", [id])
      await pool.query("UPDATE invoices SET status='paid',paid_at=now() WHERE order_id=$1", [id])
      await issue(); await expire()
      expect(await row(t.sub)).toMatchObject({ state: 'trialing', target_revision_id: expect.any(String) })
      expect((await order(id)).cancelled).toBe(false)
    })
    it('a trial that costs nothing activates at its end, unless a payment of the order is open', async () => {
      const free = { plan_revision_id: freePlan.id, bundle_revision_ids: [] }
      const left = await unpaid(-0.1, free), open = await unpaid(-0.1, free)
      await liveAttempt(open.t, open.invoice)
      await issue(); await expire()
      expect((await row(left.t.sub)).state).toBe('active')
      expect((await order(left.id)).cancelled).toBe(true)
      expect((await row(open.t.sub)).state).toBe('trialing')
      expect((await order(open.id)).cancelled).toBe(false)
    })
    it('at a renewal: it is voided, dunning for it ends, and the renewal is issued', async () => {
      const { t, id, invoice, at } = await paying()
      await pool.query("UPDATE subscriptions SET state='past_due',grace_ends_at=$2,revision=revision+1 WHERE id=$1", [t.sub, days(60)])
      const [renewal, ...rest] = await issue(at)
      expect(rest).toEqual([])
      expect((await order(id)).cancelled).toBe(true)
      expect(await row(t.sub)).toMatchObject({ state: 'active', grace_ends_at: null, target_revision_id: null })
      expect((await invoices(t.sub)).map(i => [i.order_id, i.subtotal_minor])).toEqual([[renewal!.id, String(BASE + APP)]])
      expect(await steps(invoice.id, 'invoice.voided')).toHaveLength(1)
    })
    it('at a renewal: a payment that is open, a claim or a review holds the renewal, and the vendor sees it', async () => {
      const open = await paying(), claimed = await paying(), reviewed = await paying()
      await liveAttempt(open.t, open.invoice); await claim(claimed.t, claimed.invoice)
      await setting('on_finance_confirm'); await record(reviewed.invoice)
      expect(await issue(open.at)).toEqual([])
      for (const x of [open, claimed, reviewed]) {
        expect((await order(x.id)).cancelled).toBe(false)
        await pool.query('UPDATE subscriptions SET renewal_at=$2,revision=revision+1 WHERE id=$1', [x.t.sub, day(-1)])
        expect(await kinds(x.t.customer)).toContain('renewal_missed')
      }
    })
    it('a payment starting at that moment wins, at a trial and at a renewal', async () => {
      for (const make of [async () => ({ ...await unpaid(1), at: now }), paying]) {
        const x = await make(), { at } = x
        const commit = await openingPayment(x.invoice)
        const [made] = await Promise.all([generateRenewals(pool, { now: at, returnOrigin, subscription_id: x.t.sub }), commit()])
        expect(made).toEqual([])
        expect((await order(x.id)).cancelled).toBe(false)
      }
    })
    it('a payment started just after it is refused', async () => {
      const { t, invoice } = await unpaid(1)
      await issue()
      await expect(liveAttempt(t, invoice)).rejects.toMatchObject({ code: 'payment_not_awaiting' })
    })
    it('a payment of the first invoice starting at that moment stops an extension', async () => {
      const t = await trial(2)
      await issue()
      const invoice = await first(t.sub), commit = await openingPayment(invoice)
      const [extended] = await Promise.all([extend(t.sub).then(() => 'extended', error => error.code), commit()])
      expect(extended).toBe('payment_reconciliation_required')
      expect((await first(t.sub)).id).toBe(invoice.id)
    })
  })

  describe('a top-up left unpaid', () => {
    const buy = async (t: Trial) => { const { order: placed } = await change(t, { ai_topup_minor: TOPUP }); return { id: placed.id, invoice: await invoiceOf(placed.id) } }
    const units = async (id: string) => (await pool.query('SELECT 1 FROM ai_topups WHERE order_id=$1', [id])).rowCount
    const fulfilled = async (id: string) => (await pool.query('SELECT fulfillment_state FROM orders WHERE id=$1', [id])).rows[0].fulfillment_state
    it('in the last week of a trial stands beside the first invoice, which it neither replaces nor stops, whichever is paid first', async () => {
      for (const order of ['topup', 'invoice']) {
        const t = await trial(4), before = await row(t.sub)
        await issue()
        const due = await first(t.sub), { id, invoice } = await buy(t)
        expect(await issue(days(1))).toEqual([])
        expect((await invoices(t.sub)).map(i => i.id).sort()).toEqual([due.id, invoice.id].sort())
        expect(await row(t.sub)).toMatchObject({ applied_revision_id: before.applied_revision_id, target_revision_id: null })
        for (const paid of order === 'topup' ? [invoice, due] : [due, invoice]) await pay(paid)
        await rollOver()
        expect(await row(t.sub)).toMatchObject({ state: 'active', renewal_on: addCadence(day(4), monthly, 1), target_revision_id: null })
        expect([await units(id), await fulfilled(id), await fulfilled(due.order_id)]).toEqual([1, 'applied', 'applied'])
        expect((await jobs(t)).some(job => job.authority.ai_push === true)).toBe(true)
      }
    })
    it('accepted before the first invoice does not stop it, and the trial ends on its day with both to pay', async () => {
      const { t, id, invoice } = await topup(8)
      await issue(days(2))
      expect((await invoices(t.sub)).map(i => i.kind).sort()).toEqual(['change', 'renewal'])
      await expire(days(8.1))
      expect((await row(t.sub)).state).toBe('suspended')
      await pay(invoice)
      expect((await row(t.sub)).state).toBe('suspended')
      await pay(await first(t.sub))
      expect((await row(t.sub)).state).toBe('active')
      expect(await units(id)).toBe(1)
    })
    it('beside an ordinary renewal stops neither, and another change still waits for it', async () => {
      const t = await trial(1)
      await issue(); await pay(await first(t.sub)); await rollOver()
      const at = new Date(`${(await row(t.sub)).renewal_on}T09:00:00Z`)
      const { id, invoice } = await buy(t)
      await expect(buy(t)).rejects.toMatchObject({ code: 'subscription_change_pending' })
      expect(await issue(at)).toHaveLength(1)
      const renewal = (await invoices(t.sub)).find(i => i.kind === 'renewal')
      await pay(renewal); await rollOver()
      expect((await row(t.sub)).renewal_on).toBe(renewal.ends)
      await pay(invoice)
      expect([await units(id), await fulfilled(id)]).toEqual([1, 'applied'])
      const next = new Date(`${renewal.ends}T09:00:00Z`)
      await issue(next)
      expect(await buy(t)).toMatchObject({ invoice: { status: 'issued' } })
    })
    it('a quote already ordered is not ordered again', async () => {
      const t = await trial(4), quote = await createQuoteForCustomer(pool, { customer_id: t.customer, request: { ...request({ ai_topup_minor: TOPUP }), kind: 'change', subscription_id: t.sub } })
      const accept = async () => acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: (await row(t.sub)).revision, idempotency_key: randomUUID() }, vendor)
      const { order: placed } = await accept()
      await pay(await invoiceOf(placed.id))
      await expect(accept()).rejects.toMatchObject({ code: 'revision_conflict' })
    })
    it('does not keep a trial that costs nothing from activating at its end', async () => {
      const { t, id } = await topup(-0.1, { plan_revision_id: freePlan.id, bundle_revision_ids: [] })
      await issue(); await expire()
      expect((await row(t.sub)).state).toBe('active')
      expect((await order(id)).cancelled).toBe(false)
    })
    /** A customer inside its first paid period, and the day its next renewal is issued. */
    async function customer() {
      const t = await trial(1)
      await issue(); await pay(await first(t.sub)); await rollOver()
      return { t, at: new Date(`${(await row(t.sub)).renewal_on}T09:00:00Z`) }
    }
    const due = (invoice: any, n: number) => days(n, new Date(invoice.due_at))
    const standing = async (t: Trial) => { const { state, grace_ends_at, revision, applied_revision_id, target_revision_id } = await row(t.sub); return { state, grace_ends_at, revision, applied_revision_id, target_revision_id } }
    const asCustomer = (t: Trial) => ({ actor_id: `customer:${t.customer}`, kind: 'customer', customer_id: t.customer, tenant_id: t.tenant, capabilities: ['subscription.manage'] }) as unknown as Principal
    const gone = async (id: string, invoice: any) => {
      expect(await order(id)).toEqual({ cancelled: true, automatic_refund: true, payment_state: 'awaiting_payment' })
      expect((await invoiceOf(id)).status).toBe('void')
      expect(await steps(invoice.id, 'invoice.voided')).toMatchObject([{ actor: 'system:billing', reason: 'payment_overdue' }])
    }

    it('alone on a paid account is voided when it falls due, and the account never moves', async () => {
      const { t } = await customer(), { id, invoice } = await buy(t), before = await standing(t)
      await applyDunning(pool, { now: due(invoice, 0.1) }); await applyDunning(pool, { now: due(invoice, 20) })
      expect(await standing(t)).toEqual(before)
      expect(await voidUnpaidTopups(pool, { now: due(invoice, -0.1) })).toEqual([])
      expect(await voidUnpaidTopups(pool, { now: due(invoice, 0.1) })).toEqual([t.sub])
      await gone(id, invoice)
      expect(await standing(t)).toEqual(before)
      expect(await voidUnpaidTopups(pool, { now: due(invoice, 0.2) })).toEqual([])
      expect(await buy(t)).toMatchObject({ invoice: { status: 'issued' } })
    })
    it('is not a late payment of the customer in the attention list', async () => {
      const { t } = await customer()
      await dueIn(0, () => buy(t))
      expect(await kinds(t.customer)).not.toContain('past_due')
      expect((await attention(pool, true, t.customer)).counts.past_due).toBe(0)
    })
    it('beside a first invoice goes alone: the invoice stays, and only it stops the account', async () => {
      const t = await trial(4)
      await issue()
      const asked = await first(t.sub), { id, invoice } = await dueIn(1, () => buy(t)), before = await standing(t)
      expect(await voidUnpaidTopups(pool, { now: days(1.1) })).toEqual([t.sub])
      await gone(id, invoice)
      expect(await standing(t)).toEqual(before)
      expect((await invoices(t.sub)).map(i => i.id)).toEqual([asked.id])
      await expire(days(4.1))
      expect((await row(t.sub)).state).toBe('suspended')
      await pay(asked)
      expect((await row(t.sub)).state).toBe('active')
    })
    it('beside an overdue renewal changes nothing of its grace, paid, voided or cancelled', async () => {
      const { t, at } = await customer()
      const bought = await dueIn(1, () => buy(t))
      const [placed] = await dueIn(0, () => issue(at)), renewal = await invoiceOf(placed!.id)
      await applyDunning(pool, { now: due(renewal, 0.1) })
      const late = await standing(t), grace = days(7, (await row(t.sub)).trial_ends_at)
      expect(late).toMatchObject({ state: 'past_due', grace_ends_at: grace })
      expect(await voidUnpaidTopups(pool, { now: due(bought.invoice, 0.1) })).toEqual([t.sub])
      expect(await standing(t)).toEqual(late)
      const paid = await buy(t)
      await pay(paid.invoice)
      expect([await standing(t), await units(paid.id)]).toEqual([late, 1])
      const other = await buy(t)
      await applyDunning(pool, { now: days(0.1, grace) })
      const stopped = await standing(t)
      expect(stopped.state).toBe('suspended')
      await cancelOrder(pool, { order_id: other.id, principal: asCustomer(t), reason: 'Not wanted any more' })
      expect(await standing(t)).toEqual(stopped)
      await pay(renewal)
      expect(await row(t.sub)).toMatchObject({ state: 'active', grace_ends_at: null })
    })
    it('waits while money for it may still come, and the account goes on', async () => {
      await setting('on_finance_confirm')
      for (const waiting of ['payment', 'claim', 'review']) {
        const { t } = await customer(), { id, invoice } = await buy(t), before = await standing(t)
        const card = waiting === 'payment' ? await liveAttempt(t, invoice) : null
        if (waiting === 'claim') await claim(t, invoice)
        if (waiting === 'review') await record(invoice)
        expect(await voidUnpaidTopups(pool, { now: due(invoice, 5) })).toEqual([])
        await applyDunning(pool, { now: due(invoice, 5) }); await applyDunning(pool, { now: due(invoice, 40) })
        expect(await standing(t)).toEqual(before)
        if (waiting === 'claim') {
          await dismissTransferClaim(pool, { invoice_id: invoice.id, reviewer: FINANCE, reason_code: 'not_received' })
          expect(await voidUnpaidTopups(pool, { now: due(invoice, 5) })).toEqual([t.sub])
          await gone(id, invoice)
        } else {
          if (card) await card.settle(); else await approve(invoice.id)
          expect([await units(id), await fulfilled(id)]).toEqual([1, 'applied'])
          expect(await standing(t)).toEqual(before)
        }
      }
    })
    it('a payment opened at that moment wins', async () => {
      const { t } = await customer(), { id, invoice } = await buy(t), commit = await openingPayment(invoice)
      const run = voidUnpaidTopups(pool, { now: due(invoice, 0.1) })
      await commit()
      expect(await run).toEqual([])
      expect((await order(id)).cancelled).toBe(false)
    })
    it('blocks neither the cancellation of the subscription, more trial time nor a reopened trial, and the customer may cancel it', async () => {
      const { t } = await customer(), { id } = await buy(t)
      expect((await getSubscription(pool, t.customer)).cancellable).toBe(true)
      await cancelAtPeriodEnd(pool, { customer_id: t.customer, by: 'customer', actor: `customer:${t.customer}`, reason: 'Leaving', now })
      expect((await row(t.sub)).cancel_requested_at).not.toBeNull()
      await cancelOrder(pool, { order_id: id, principal: asCustomer(t), reason: 'Not wanted any more' })
      expect((await order(id)).cancelled).toBe(true)
      const running = await trial(2), beside = await buy(running)
      await issue(); await extend(running.sub)
      expect((await row(running.sub)).state).toBe('trialing')
      await issue(days(8)); await expire(days(9.1))
      expect((await row(running.sub)).state).toBe('suspended')
      await extend(running.sub, 7, days(9.2))
      expect((await row(running.sub)).state).toBe('trialing')
      expect((await order(beside.id)).cancelled).toBe(false)
    })
    it('is cancelled by its customer on the customer route, which refuses everything else as before', async () => {
      const config = { customerCommercialIssuer: 'lifecycle-customer', customerCommercialServiceKey: 'synthetic-customer-key-'.repeat(3), key: 'synthetic-vendor-key-'.repeat(3), installationId: 'lifecycle' } as unknown as Parameters<typeof customerHttp>[1]
      const http = async (t: Trial, method: string, route: string, body?: unknown, runtime?: PaymentRuntime) => {
        const path = `/v1/customer${route}`, raw = body ? JSON.stringify(body) : ''
        const header = Buffer.from(JSON.stringify({ actor_id: '7', kind: 'customer', tenant_id: t.tenant, capabilities: ['subscription.manage', 'subscription.read'] })).toString('base64')
        const signed = signServiceRequest({ method, path, body: `liwan-principal:${header}\n${raw}`, actor: 7, issuer: 'lifecycle-customer', key: config.customerCommercialServiceKey! })
        return (await customerHttp(pool, config, { method, path, raw, headers: { ...signed, 'x-liwan-principal': header } }, runtime)) as { status: number; data: any }
      }
      const cancel = (t: Trial, id: string, runtime?: PaymentRuntime) => http(t, 'POST', `/orders/${id}/cancel`, { reason: 'Not wanted any more' }, runtime)
      const offered = async (t: Trial, id: string) => (await http(t, 'GET', `/orders/${id}`)).data.customer_cancellable
      const refused = { status: 409, code: 'order_not_cancellable' }
      const { t, at } = await customer(), { t: stranger } = await customer(), own = await buy(t)
      await expect(cancel(stranger, own.id)).rejects.toMatchObject({ status: 404, code: 'not_found' })
      expect(await offered(t, own.id)).toBe(true)
      expect((await cancel(t, own.id)).status).toBe(200)
      expect((await order(own.id)).cancelled).toBe(true)
      expect(await offered(t, own.id)).toBe(false)
      const paid = await buy(t)
      await pay(paid.invoice)
      const { order: changed } = await change(stranger, { requested_users: 5 }), [renewal] = await issue(at)
      const owner = renewal!.subscription_id === t.sub ? t : stranger
      for (const [who, id] of [[t, paid.id], [stranger, changed.id], [owner, renewal!.id]] as const) {
        await expect(cancel(who, id)).rejects.toMatchObject(refused)
        expect(await offered(who, id)).toBe(false)
      }
      await setting('on_finance_confirm')
      const { t: waiting } = await customer(), reviewed = await buy(waiting)
      await record(reviewed.invoice)
      await expect(cancel(waiting, reviewed.id)).rejects.toMatchObject({ status: 409, code: 'transfer_review_pending' })
      const { t: paying } = await customer(), open = await buy(paying), card = await liveAttempt(paying, open.invoice)
      await expect(cancel(paying, open.id)).rejects.toMatchObject({ status: 409, code: 'payment_reconciliation_required' })
      expect((await cancel(paying, open.id, { adapter: card.adapter, returnOrigin })).status).toBe(200)
      expect((await order(open.id)).cancelled).toBe(true)
    })
    it('whose transfer finance rejected owes nothing: the balance goes back and the replacement is voided when it falls due', async () => {
      const { t } = await customer(), bought = await buy(t)
      await record(bought.invoice)
      expect(await units(bought.id)).toBe(1)
      const before = await standing(t), { replacement_invoice_id } = await reject(bought.invoice.id)
      expect((await pool.query('SELECT refunded_at IS NOT NULL AS back FROM ai_topups WHERE order_id=$1', [bought.id])).rows).toEqual([{ back: true }])
      const replacement = (await invoices(t.sub)).find(i => i.id === replacement_invoice_id)
      expect(await getSubscription(pool, t.customer)).toMatchObject({ used_period_unpaid: false, cancellable: true })
      await applyDunning(pool, { now: days(3.1) })
      expect(await standing(t)).toEqual(before)
      expect(await voidUnpaidTopups(pool, { now: days(2.9) })).toEqual([])
      expect(await voidUnpaidTopups(pool, { now: days(3.1) })).toEqual([t.sub])
      await gone(replacement.order_id, replacement)
      expect((await steps(replacement.id, 'invoice.voided'))[0].changes).not.toHaveProperty('amount_minor')
    })
    it('whose replacement is paid delivers the balance again', async () => {
      const { t } = await customer(), { invoice } = await buy(t)
      await record(invoice)
      const { replacement_invoice_id } = await reject(invoice.id)
      const replacement = (await invoices(t.sub)).find(i => i.id === replacement_invoice_id)
      await pay(replacement)
      expect((await pool.query('SELECT order_id FROM ai_topups WHERE customer_id=$1 AND refunded_at IS NULL', [t.customer])).rows).toEqual([{ order_id: replacement.order_id }])
    })
    it('whose transfer finance rejected in a trial leaves more trial time open', async () => {
      const t = await trial(2), { invoice } = await buy(t)
      await record(invoice); await reject(invoice.id)
      await extend(t.sub)
      expect((await row(t.sub)).state).toBe('trialing')
    })
    it('whose recorded transfer is rejected gives an overdue account no longer grace', async () => {
      await setting('on_finance_confirm')
      const { t, at } = await customer(), { invoice } = await buy(t)
      const [placed] = await dueIn(0, () => issue(at)), renewal = await invoiceOf(placed!.id)
      await applyDunning(pool, { now: due(renewal, 0.1) })
      const late = await standing(t)
      await record(invoice); await reject(invoice.id, due(renewal, 6))
      expect(await standing(t)).toEqual(late)
      const sent: any[] = []
      await sendBillingNotices(pool, { now: due(renewal, 6), returnOrigin, mail: { send: async (m: any) => { sent.push(m); return { accepted: true, provider_message_id: 'x' } } } as never })
      const told = sent.map(m => m.text).find(text => text.includes('We did not confirm the transfer'))
      expect(told).toContain('after that day the top-up is cancelled')
      expect(told).not.toContain('to keep editing')
    })
    it('a payment that may still come for it keeps a first invoice from being voided after 30 days', async () => {
      await setting('on_finance_confirm')
      for (const waiting of ['payment', 'claim', 'review']) {
        const t = await trial(1)
        await issue()
        const { invoice } = await buy(t), card = waiting === 'payment' ? await liveAttempt(t, invoice) : null
        if (waiting === 'claim') await claim(t, invoice)
        await expire(days(1.1))
        if (waiting === 'review') await record(invoice)
        expect((await getSubscription(pool, t.customer)).first_invoice_void_on).toBeNull()
        expect(await voidUnpaidFirstInvoices(pool, { now: days(32) })).toEqual([])
        if (card) await card.settle(); else if (waiting === 'review') await approve(invoice.id); else await pay(invoice)
        expect(await voidUnpaidFirstInvoices(pool, { now: days(32) })).toEqual([t.sub])
      }
    })
    it('paid or given back queues its delivery without waiting for a delivery that holds the workspace', async () => {
      const { t } = await customer(), { invoice } = await buy(t), worker = await pool.connect()
      const pushes = async () => (await jobs(t)).filter(job => job.authority.ai_push === true).length
      try {
        await worker.query('BEGIN'); await worker.query("SET LOCAL lock_timeout='2s'")
        await lockTenantJobs(worker, t.tenant)
        const settled = (async () => { await record(invoice); await reject(invoice.id) })()
        const outcome = await Promise.race([settled.then(() => 'settled'), new Promise(resolve => setTimeout(() => resolve('waiting'), 1500))])
        await worker.query('SELECT 1 FROM subscriptions WHERE id=$1 FOR SHARE', [t.sub])
        await worker.query('COMMIT'); await settled
        expect(outcome).toBe('settled')
      } finally { await worker.query('ROLLBACK'); worker.release() }
      expect(await pushes()).toBe(0)
      await processAiPushes(pool)
      expect(await pushes()).toBe(1)
      await processAiPushes(pool)
      expect(await pushes()).toBe(1)
    })
  })

  describe('a recorded transfer', () => {
    it('that waits for finance holds the end, and approval starts the period at the end', async () => {
      await setting('on_finance_confirm')
      const t = await trial(1)
      await issue()
      const invoice = await first(t.sub)
      await record(invoice)
      expect((await expire(days(5))).ended).toEqual([])
      expect((await row(t.sub)).state).toBe('trialing')
      await approve(invoice.id)
      await rollOver()
      expect(await row(t.sub)).toMatchObject({ state: 'active', renewal_on: addCadence(day(1), monthly, 1) })
    })
    it('rejected while it waited: the trial runs on until three days later, and a second recording does not hold it', async () => {
      await setting('on_finance_confirm')
      const t = await trial(1), end = (await row(t.sub)).trial_ends_at
      await issue()
      const invoice = await first(t.sub)
      await record(invoice)
      await reject(invoice.id)
      expect((await row(t.sub)).trial_ends_at).toEqual(end)
      await expire(days(2.9))
      expect((await row(t.sub)).state).toBe('trialing')
      await record(invoice)
      await expire(days(3.1))
      expect((await row(t.sub)).state).toBe('suspended')
      expect((await invoices(t.sub)).map(i => i.id)).toEqual([invoice.id])
    })
    it('that activated the account and is rejected: stays active on a replacement, then read-only on its due date with no more grace', async () => {
      const t = await trial(1)
      await issue()
      const invoice = await first(t.sub)
      await record(invoice); await rollOver()
      expect((await row(t.sub)).state).toBe('active')
      const { replacement_invoice_id } = await reject(invoice.id)
      expect((await row(t.sub)).state).toBe('active')
      await applyDunning(pool, { now: days(2.9) })
      expect((await row(t.sub)).state).toBe('active')
      await applyDunning(pool, { now: days(3.1) })
      expect((await row(t.sub)).state).toBe('suspended')
      // The period it was using goes on being the one it owes: paying the replacement moves no date.
      const [, replaced] = await renewals(t.sub)
      await pay((await invoices(t.sub)).find(i => i.id === replacement_invoice_id))
      expect((await row(t.sub)).state).toBe('active')
      expect((await renewals(t.sub))[1]).toEqual({ ...replaced, status: 'paid' })
    })
    it('for an add-on never exists: an add-on taken in a trial owes nothing and is billed once, in the first invoice', async () => {
      const t = await trial(5)
      const { quote, order } = await change(t, { bundle_revision_ids: [bundle.id, other.id], requested_users: 5 })
      expect(quote.due_now.minor).toBe(0)
      expect(order.payment_state).toBe('not_required')
      expect(await invoices(t.sub)).toEqual([])
      await deliver(t.sub)
      await issue()
      const all = await invoices(t.sub)
      expect(all.map(i => i.subtotal_minor)).toEqual([String(BASE + 2 * APP + 2 * USER)])
      await pay(all[0]); await rollOver()
      expect((await pool.query("SELECT sum(subtotal_minor)::int AS n FROM invoices WHERE subscription_id=$1 AND status='paid'", [t.sub])).rows[0].n).toBe(BASE + 2 * APP + 2 * USER)
    })
  })

  describe('a late payment', () => {
    it('opens the account once, with the period from the payment day; the printed invoice does not change', async () => {
      const t = await ended(10)
      const invoice = await first(t.sub), stopped = (await row(t.sub))
      expect(stopped.state).toBe('suspended')
      await pay(invoice); await rollOver()
      const next = addCadence(today, monthly, 1)
      expect(await row(t.sub)).toMatchObject({ state: 'active', renewal_on: next })
      expect(await renewals(t.sub)).toEqual([{ status: 'paid', s: today, e: next }])
      const [paid] = await invoices(t.sub, 'paid')
      expect([paid.starts, paid.ends, paid.due_at]).toEqual([invoice.starts, invoice.ends, invoice.due_at])
      // The same period is not invoiced again, and the next one starts where it ends.
      expect(await issue()).toEqual([])
      expect(await issue(new Date(`${next}T09:00:00Z`))).toHaveLength(1)
      expect((await renewals(t.sub))[1]).toMatchObject({ s: next })
    })
    it('two payments at once open one period, and the second goes back', async () => {
      const t = await ended(4), invoice = await first(t.sub)
      const card = await liveAttempt(t, invoice)
      await Promise.allSettled([card.settle(), pay(invoice)])
      await rollOver()
      expect((await renewals(t.sub)).filter(r => r.status === 'paid')).toEqual([{ status: 'paid', s: today, e: addCadence(today, monthly, 1) }])
      expect((await row(t.sub)).state).toBe('active')
    })
  })

  describe('thirty days unpaid', () => {
    it('voids the invoice and ends the subscription on day 30, not before, with its own cause and notice', async () => {
      const t = await ended(29)
      expect(await voidUnpaidFirstInvoices(pool, { now: days(0.9) })).toEqual([])
      expect(await voidUnpaidFirstInvoices(pool, { now: days(1) })).toEqual([t.sub])
      expect(await voidUnpaidFirstInvoices(pool, { now: days(1) })).toEqual([])
      expect((await row(t.sub)).state).toBe('cancelled')
      expect(await invoices(t.sub)).toEqual([])
      expect(await steps(t.sub, 'subscription.ended')).toEqual([{ actor: 'system:trial-expiry', reason: 'payment_overdue',
        changes: { subscription_state: { from: 'suspended', to: 'cancelled' }, end_cause: { from: null, to: 'first_invoice_unpaid' } } }])
      expect(await steps(t.sub, 'subscription.suspended')).toHaveLength(1)
      expect((await pool.query("SELECT metadata->>'cause' AS cause FROM audit_events WHERE action='subscription.cancellation_effective' AND subject=$1", [t.sub])).rows).toEqual([{ cause: 'first_invoice_unpaid' }])
      const sent: any[] = []
      await sendCancellationNotices(pool, { now: days(1), mail: { send: async (m: any) => { sent.push(m); return { accepted: true, provider_message_id: 'x' } } } as never })
      expect(sent).toHaveLength(1)
      expect(sent[0].text).toContain('30')
    })
    it('the view names the day the run acts, and no day while it would not', async () => {
      const voidOn = async (t: Trial) => (await getSubscription(pool, t.customer)).first_invoice_void_on
      const at = (date: string, hours: number) => new Date(new Date(`${date}T00:00:00+03:00`).getTime() + hours * 3_600_000)
      for (const reading of ['dated', 'extended']) {
        const t = await ended(20)
        const due = (await first(t.sub)).due_at
        if (reading === 'extended') await pool.query("INSERT INTO invoice_due_extensions(invoice_id,due_at,created_by) VALUES($1,$2,'account:902')", [(await first(t.sub)).id, days(4, due)])
        const on = (await voidOn(t))!
        expect(on).toBe(riyadhDate(days(reading === 'extended' ? 34 : 30, due)))
        expect(await voidUnpaidFirstInvoices(pool, { now: at(on, 0) })).toEqual([])
        expect((await row(t.sub)).state).toBe('suspended')
        expect(await voidUnpaidFirstInvoices(pool, { now: at(on, 24) })).toEqual([t.sub])
        expect(await voidOn(t)).toBeNull()
      }
      await setting('on_finance_confirm')
      const running = await trial(2), held = await ended(20), claimed = await ended(20), live = await ended(20), stopped = await ended(20), beside = await trial(1)
      await issue()
      await record(await first(held.sub)); await claim(claimed, await first(claimed.sub)); await liveAttempt(live, await first(live.sub))
      await suspendSubscription(pool, { subscription_id: stopped.sub, reason: 'Vendor stop', actor: SALES })
      const { order: credit } = await change(beside, { ai_topup_minor: TOPUP })
      await expire(days(1.1)); await record(await invoiceOf(credit.id))
      expect((await row(beside.sub)).state).toBe('suspended')
      for (const t of [running, held, claimed, live, stopped, beside]) expect(await voidOn(t)).toBeNull()
      expect(await voidUnpaidFirstInvoices(pool, { now: days(60) })).toEqual([])
    })
    it('waits for finance, for a payment that is open, and for a vendor suspension to be lifted', async () => {
      await setting('on_finance_confirm')
      const held = await ended(40), live = await ended(40), stopped = await ended(40)
      await record(await first(held.sub))
      const card = await liveAttempt(live, await first(live.sub))
      await suspendSubscription(pool, { subscription_id: stopped.sub, reason: 'Vendor stop', actor: SALES })
      expect(await voidUnpaidFirstInvoices(pool, { now })).toEqual([])
      for (const t of [held, live, stopped]) expect((await row(t.sub)).state).toBe('suspended')
      await card.settle()
      expect((await row(live.sub)).state).toBe('active')
      await resumeSubscription(pool, { subscription_id: stopped.sub, reason: 'Vendor lift', actor: SALES })
      expect(await voidUnpaidFirstInvoices(pool, { now })).toEqual([stopped.sub])
      await approve((await first(held.sub)).id)
      expect((await row(held.sub)).state).toBe('active')
    })
    it('counts from the later date a rejected transfer gave', async () => {
      await setting('on_finance_confirm')
      const t = await trial(0.01)
      await issue(); await record(await first(t.sub)); await reject((await first(t.sub)).id)
      await expire(days(4))
      expect(await voidUnpaidFirstInvoices(pool, { now: days(32.9) })).toEqual([])
      expect(await voidUnpaidFirstInvoices(pool, { now: days(33.1) })).toEqual([t.sub])
    })
    it('a payment racing it wins or is sent back, never both', async () => {
      for (let round = 0; round < 6; round++) {
        const t = await ended(31), invoice = await first(t.sub)
        const [paid] = await Promise.allSettled([pay(invoice), voidUnpaidFirstInvoices(pool, { now })])
        const state = (await row(t.sub)).state, status = (await pool.query('SELECT status FROM invoices WHERE id=$1', [invoice.id])).rows[0].status
        expect([state, status]).toEqual(paid.status === 'fulfilled' ? ['active', 'paid'] : ['cancelled', 'void'])
      }
    })
    it('never touches the unpaid renewal of a customer who already paid a period', async () => {
      const t = await trial(1)
      await issue(); await pay(await first(t.sub)); await rollOver()
      const next = new Date(`${addCadence(day(1), monthly, 1)}T09:00:00Z`)
      await issue(next)
      await applyDunning(pool, { now: days(20, next) })
      expect((await row(t.sub)).state).toBe('suspended')
      expect(await voidUnpaidFirstInvoices(pool, { now: days(90, next) })).toEqual([])
    })
  })

  describe('more trial time', () => {
    it('extends a running trial, voids its unpaid invoice, issues it again for the new end, and sends nothing to the workspace', async () => {
      const t = await trial(3), end = (await row(t.sub)).trial_ends_at
      await issue()
      const old = await first(t.sub)
      const answer = await extend(t.sub, 10)
      const extended = days(10, end)
      expect(new Date(answer.trial_ends_at)).toEqual(extended)
      expect(await row(t.sub)).toMatchObject({ state: 'trialing', trial_ends_at: extended })
      expect(await invoices(t.sub)).toEqual([])
      expect(await issue()).toEqual([])
      await issue(days(7))
      const reissued = await first(t.sub)
      expect(reissued).toMatchObject({ starts: day(13), due_at: extended, total_minor: old.total_minor })
      expect(await steps(t.sub, 'trial.extended')).toEqual([{ actor: SALES, reason: 'vendor_decision', changes: { trial_ends_at: { from: end.toISOString(), to: extended.toISOString() } } }])
      expect(await jobs(t)).toEqual([])
    })
    it('reopens a read-only trial, and one that ended for good, from now; a paid one never', async () => {
      const t = await ended(5)
      await extend(t.sub, 1)
      expect(await row(t.sub)).toMatchObject({ state: 'trialing', trial_ends_at: days(1) })
      expect(await invoices(t.sub)).toEqual([])
      expect(await steps(t.sub, 'trial.reopened')).toHaveLength(1)
      await transaction(pool, async c => endSubscriptionOn(c, await row(t.sub) as never, { cause: 'cancelled_now', by: 'vendor', actor: SALES, reason: 'Ended', now }))
      await extend(t.sub, 4)
      expect(await row(t.sub)).toMatchObject({ state: 'trialing', trial_ends_at: days(5) })
      await issue()
      await pay(await first(t.sub))
      await expect(extend(t.sub)).rejects.toMatchObject({ status: 409, code: 'trial_not_active' })
      await rollOver()
      await transaction(pool, async c => endSubscriptionOn(c, await row(t.sub) as never, { cause: 'cancelled_now', by: 'vendor', actor: SALES, reason: 'Ended', now }))
      await expect(extend(t.sub)).rejects.toMatchObject({ status: 409, code: 'trial_not_active' })
    })
    it('is refused while finance reviews the invoice or a payment of it is open', async () => {
      await setting('on_finance_confirm')
      const t = await trial(3), u = await trial(3)
      await issue()
      await record(await first(t.sub))
      await expect(extend(t.sub)).rejects.toMatchObject({ status: 409, code: 'transfer_review_pending' })
      await liveAttempt(u, await first(u.sub))
      await expect(extend(u.sub)).rejects.toMatchObject({ status: 409, code: 'payment_reconciliation_required' })
      for (const x of [t, u]) expect(await invoices(x.sub)).toHaveLength(1)
    })
    it('a payment racing an extension: paid, or extended with the invoice gone', async () => {
      for (let round = 0; round < 6; round++) {
        const t = await trial(2)
        await issue()
        const invoice = await first(t.sub)
        const [paid, extended] = await Promise.allSettled([pay(invoice), extend(t.sub)])
        expect([paid.status, extended.status].sort()).toEqual(['fulfilled', 'rejected'])
        expect((await row(t.sub)).state).toBe(paid.status === 'fulfilled' ? 'active' : 'trialing')
      }
    })
  })

  describe('a change during the trial', () => {
    it('replaces the unpaid first invoice by one for what the customer now has', async () => {
      const t = await trial(4)
      await issue()
      const old = await first(t.sub)
      await change(t, { bundle_revision_ids: [bundle.id, other.id] })
      expect(await invoices(t.sub)).toEqual([])
      // Nothing is invoiced for a configuration that is still on its way.
      expect(await issue()).toEqual([])
      await deliver(t.sub); await issue()
      const next = await first(t.sub)
      expect(next.id).not.toBe(old.id)
      expect([next.subtotal_minor, next.starts]).toEqual([String(BASE + 2 * APP), old.starts])
    })
    it('is refused while finance reviews the first invoice or a payment of it is open, and leaves it as it is', async () => {
      await setting('on_finance_confirm')
      const t = await trial(4), u = await trial(4)
      await issue()
      await record(await first(t.sub)); await liveAttempt(u, await first(u.sub))
      await expect(change(t, { bundle_revision_ids: [] })).rejects.toMatchObject({ status: 409, code: 'transfer_review_pending' })
      await expect(change(u, { bundle_revision_ids: [] })).rejects.toMatchObject({ status: 409, code: 'payment_reconciliation_required' })
      for (const x of [t, u]) expect(await invoices(x.sub)).toHaveLength(1)
    })
    it('is delivered with no date at all, and a delivery that fails is tried again', async () => {
      const t = await trial(4)
      const { order } = await change(t, { bundle_revision_ids: [bundle.id, other.id] })
      await rollOver()
      const [job] = await jobs(t)
      expect(job.authority).toMatchObject({ order_id: order.id, trial_ends_at: null, trial: true, commercial_valid_until: null })
      expect(Object.keys(job.authority).filter(k => k.startsWith('post_trial') || k === 'excess_settle')).toEqual([])
      await pool.query("UPDATE shared_jobs SET state='needs_intervention' WHERE control_tenant_id=$1", [t.tenant])
      await pool.query("UPDATE orders SET fulfillment_state='failed',fulfillment_retry_at=now()-interval '1 minute',fulfillment_failure_code='timeout' WHERE id=$1", [order.id])
      await recoverPaidFulfillment(pool)
      expect((await pool.query('SELECT fulfillment_state,cancelled FROM orders WHERE id=$1', [order.id])).rows[0]).toEqual({ fulfillment_state: 'queued', cancelled: false })
      expect((await pool.query('SELECT state FROM shared_jobs WHERE control_tenant_id=$1', [t.tenant])).rows).toEqual([{ state: 'queued' }])
    })
    it('a branch bought in a trial is free until its end and in full in the first invoice', async () => {
      const t = await trial(4), s = await getSubscription(pool, t.customer)
      const quote = await createBranchQuote(pool, t.customer, JSON.stringify({ add: [{ name: 'Jeddah' }] }))
      expect(quote.due_now.minor).toBe(0)
      await acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: s.revision, idempotency_key: randomUUID() }, vendor)
      await deliver(t.sub); await issue()
      expect((await first(t.sub)).subtotal_minor).toBe(String(BASE + APP + BRANCH))
    })
  })

  describe('a change once the first period is paid', () => {
    it('before that period starts is charged for all of it', async () => {
      const t = await trial(5)
      await issue(); await pay(await first(t.sub)); await rollOver()
      const { quote } = await change(t, { requested_users: 4 })
      expect(quote.lines.filter(l => l.timing === 'now' && l.kind === 'users').map(l => l.amount.minor)).toEqual([USER])
    })
    it('inside the period is charged for the days left of it', async () => {
      const t = await trial(1)
      await issue(); await pay(await first(t.sub)); await rollOver()
      const start = day(1), end = addCadence(start, monthly, 1), length = (Date.parse(end) - Date.parse(start)) / DAY_MS
      const quote = await createQuoteForCustomer(pool, { customer_id: t.customer, request: { ...request({ requested_users: 4 }), kind: 'change', subscription_id: t.sub } }, days(11))
      expect(quote.lines.filter(l => l.timing === 'now' && l.kind === 'users').map(l => l.amount.minor)).toEqual([Math.round(USER * (length - 10) / length)])
    })
  })

  describe('a payment ends dunning', () => {
    const late = (invoice: any, n: number) => new Date(new Date(invoice.due_at).getTime() + n * DAY_MS)
    it('whatever it paid: the overdue change of a paying customer, read-only or still in its grace', async () => {
      for (const [after, state] of [[20, 'suspended'], [1, 'past_due']] as const) {
        const { t, id, invoice } = await paying()
        await applyDunning(pool, { now: late(invoice, 0.1) }); await applyDunning(pool, { now: late(invoice, after) })
        expect((await row(t.sub)).state).toBe(state)
        await pay(invoice)
        expect(await row(t.sub)).toMatchObject({ state: 'active', grace_ends_at: null })
        expect((await order(id)).payment_state).toBe('paid')
        expect((await steps(t.sub, 'subscription.resumed')).map(s => s.reason)).toEqual(state === 'suspended' ? ['payment_received'] : [])
      }
    })
    it('not while another invoice is overdue, and the last one does', async () => {
      const { t, invoice, at } = await paying()
      await record(invoice); await deliver(t.sub)
      await pool.query('UPDATE subscriptions SET trial_ends_at=$2,revision=revision+1 WHERE id=$1', [t.sub, days(-20)])
      const { replacement_invoice_id } = await reject(invoice.id, days(-5))
      await issue(at)
      const due = await invoices(t.sub), used = due.find(i => i.id === replacement_invoice_id), renewal = due.find(i => i.kind === 'renewal')
      await applyDunning(pool, { now: days(20, at) })
      expect((await row(t.sub)).state).toBe('suspended')
      await pay(renewal)
      expect((await row(t.sub)).state).toBe('suspended')
      await pay(used)
      expect((await row(t.sub)).state).toBe('active')
    })
    it('so does cancelling the overdue order, by the vendor or the customer', async () => {
      const customer = (t: Trial) => ({ actor_id: `customer:${t.customer}`, kind: 'customer', customer_id: t.customer, tenant_id: t.tenant, capabilities: ['subscription.manage'] }) as unknown as Principal
      for (const by of [() => vendor, customer]) {
        const { t, id, invoice } = await paying()
        await applyDunning(pool, { now: late(invoice, 0.1) }); await applyDunning(pool, { now: late(invoice, 20) })
        expect((await row(t.sub)).state).toBe('suspended')
        await cancelOrder(pool, { order_id: id, principal: by(t), reason: 'Not wanted any more' })
        expect(await row(t.sub)).toMatchObject({ state: 'active', grace_ends_at: null, target_revision_id: null })
        expect((await steps(t.sub, 'subscription.resumed')).map(s => s.reason)).toEqual(['invoice_voided'])
        expect(await steps(invoice.id, 'invoice.voided')).toHaveLength(1)
      }
    })
    it('with another overdue invoice inside its own grace the account is late, not read-only, until that grace ends', async () => {
      const { t, invoice, at } = await paying()
      await record(invoice); await deliver(t.sub)
      const { replacement_invoice_id } = await reject(invoice.id, days(1))
      const used = (await invoices(t.sub)).find(i => i.id === replacement_invoice_id)
      const [placed] = await dueIn(0, () => issue(at)), renewal = await invoiceOf(placed!.id), grace = days(7, (await row(t.sub)).trial_ends_at)
      const debt = await liveAttempt(t, used), card = await liveAttempt(t, renewal)
      await applyDunning(pool, { now: days(4.1) })
      expect((await row(t.sub)).state).toBe('suspended')
      await debt.settle(days(4.2))
      expect(await row(t.sub)).toMatchObject({ state: 'past_due', grace_ends_at: grace, left_service_at: null })
      expect((await steps(t.sub, 'subscription.resumed')).map(s => [s.reason, s.changes])).toEqual([['payment_received', { subscription_state: { from: 'suspended', to: 'past_due' } }]])
      await applyDunning(pool, { now: days(-0.1, grace) })
      expect((await row(t.sub)).state).toBe('past_due')
      await applyDunning(pool, { now: days(0.1, grace) })
      expect((await row(t.sub)).state).toBe('suspended')
      await card.settle(days(0.2, grace))
      expect(await row(t.sub)).toMatchObject({ state: 'active', grace_ends_at: null })
    })
    it('an overdue change costs no trial day: its grace counts from the end of the trial', async () => {
      const t = await trial(6)
      await issue(); await pay(await first(t.sub)); await rollOver()
      await dueIn(0, () => change(t, { requested_users: 5 }))
      await applyDunning(pool, { now: days(6.5) })
      expect((await row(t.sub)).state).toBe('past_due')
      await applyDunning(pool, { now: days(12.9) })
      expect((await row(t.sub)).state).toBe('past_due')
      await applyDunning(pool, { now: days(13.5) })
      expect((await row(t.sub)).state).toBe('suspended')
    })
    it('never for a trial customer that paid no period', async () => {
      const { t, invoice } = await topup(-0.1), card = await liveAttempt(t, invoice)
      await deletion(t); await expire()
      expect((await row(t.sub)).state).toBe('suspended')
      await card.settle()
      expect((await invoices(t.sub, 'paid')).map(i => i.id)).toEqual([invoice.id])
      expect((await row(t.sub)).state).toBe('suspended')
    })
  })

  describe('a run beside a payment of the same customer', () => {
    /** Holds the customer as a payment does, then takes the subscription while the run waits. A run that held it already would deadlock. */
    async function beside<T>(t: Trial, run: () => Promise<T>): Promise<T> {
      const c = await pool.connect()
      try {
        await c.query('BEGIN')
        await c.query('SELECT 1 FROM customers WHERE id=$1 FOR UPDATE', [t.customer])
        const running = run()
        running.catch(() => undefined)
        await new Promise(resolve => setTimeout(resolve, 200))
        await c.query('SELECT 1 FROM subscriptions WHERE id=$1 FOR UPDATE NOWAIT', [t.sub])
        await c.query('COMMIT')
        return await running
      } finally { await c.query('ROLLBACK'); c.release() }
    }
    it('takes the customer first: billing, the end of a trial, dunning, cancellation and the 30 days', async () => {
      const t = await trial(1)
      expect(await beside(t, () => issue())).toHaveLength(1)
      await beside(t, () => expire(days(2))); await expire(days(2))
      expect((await row(t.sub)).state).toBe('suspended')
      await beside(t, () => extend(t.sub, 1, days(2)))
      expect((await row(t.sub)).state).toBe('trialing')
      const late = await ended(40)
      await beside(late, () => voidUnpaidFirstInvoices(pool, { now })); await voidUnpaidFirstInvoices(pool, { now })
      expect((await row(late.sub)).state).toBe('cancelled')
      const { t: customer, invoice } = await paying(), overdue = days(1, invoice.due_at)
      await beside(customer, () => applyDunning(pool, { now: overdue })); await applyDunning(pool, { now: overdue })
      expect((await row(customer.sub)).state).toBe('past_due')
      await beside(customer, () => cancelNow(pool, { subscription_id: customer.sub, actor: SALES, reason: 'Leaving now', now }))
      expect((await row(customer.sub)).state).toBe('cancelled')
      const leaving = await trial(1)
      await issue(); await pay(await first(leaving.sub)); await rollOver()
      await beside(leaving, () => cancelAtPeriodEnd(pool, { customer_id: leaving.customer, by: 'customer', actor: 'customer:1', reason: 'Leaving', now }))
      await beside(leaving, () => processCancellations(pool, { now: days(40) }))
      expect((await row(leaving.sub)).state).toBe('cancelled')
    })
  })

  describe('a trial whose workspace is being deleted', () => {
    it('is stopped at its end without an invoice, and withdrawing the deletion gets it one to pay', async () => {
      const t = await trial(8)
      await deletion(t)
      await issue(days(2)); await expire(days(7.9))
      expect((await row(t.sub)).state).toBe('trialing')
      expect((await expire(days(8.1))).ended).toEqual([t.sub])
      expect((await row(t.sub)).state).toBe('suspended')
      expect((await steps(t.sub, 'subscription.suspended')).map(s => s.reason)).toEqual(['payment_overdue'])
      expect(await invoices(t.sub)).toEqual([])
      await pool.query("UPDATE tenant_deletion_requests SET state='withdrawn',withdrawn_at=now(),withdrawn_by='customer',withdrawn_actor='customer:1' WHERE customer_id=$1", [t.customer])
      await issue(days(9))
      const invoice = await first(t.sub)
      expect((await row(t.sub)).state).toBe('suspended')
      await pay(invoice)
      expect((await row(t.sub)).state).toBe('active')
    })
    it('activates at its end when it costs nothing', async () => {
      const t = await trial(1, { plan_revision_id: freePlan.id, bundle_revision_ids: [] })
      await deletion(t)
      await expire(days(1.1))
      expect((await row(t.sub)).state).toBe('active')
    })
  })

  describe('money owed for a period already used', () => {
    /** A first period paid by a transfer that finance rejected after the account had it: the replacement is what it owes. */
    async function owing(left = 1) {
      const t = await trial(left)
      await issue(); await record(await first(t.sub)); await rollOver()
      const { replacement_invoice_id } = await reject((await invoices(t.sub, 'paid'))[0].id)
      return { t, invoice: (await invoices(t.sub)).find(i => i.id === replacement_invoice_id) }
    }
    const asked = (t: Trial, at = now) => cancelAtPeriodEnd(pool, { customer_id: t.customer, by: 'customer', actor: `customer:${t.customer}`, reason: 'Leaving', now: at })
    it('is not wiped by more trial time, and the trial is not offered again', async () => {
      const { t, invoice } = await owing()
      await applyDunning(pool, { now: days(3.1) })
      expect(await getSubscription(pool, t.customer)).toMatchObject({ trial_reopenable: false, used_period_unpaid: true, first_invoice_void_on: null })
      await expect(extend(t.sub, 7, days(4))).rejects.toMatchObject({ status: 409, code: 'used_period_unpaid' })
      expect((await row(t.sub)).state).toBe('suspended')
      expect((await invoices(t.sub)).map(i => i.id)).toEqual([invoice.id])
    })
    it('is the reason more trial time is refused, whatever state the account is in', async () => {
      const { t } = await owing()
      expect((await row(t.sub)).state).toBe('active')
      await expect(extend(t.sub)).rejects.toMatchObject({ status: 409, code: 'used_period_unpaid' })
      await pool.query("UPDATE subscriptions SET state='past_due',revision=revision+1 WHERE id=$1", [t.sub])
      await expect(extend(t.sub)).rejects.toMatchObject({ status: 409, code: 'used_period_unpaid' })
    })
    it('stops a customer from asking to cancel until it is paid', async () => {
      const { t, invoice } = await owing()
      expect((await getSubscription(pool, t.customer)).cancellable).toBe(false)
      await expect(asked(t)).rejects.toMatchObject({ status: 409, code: 'used_period_unpaid' })
      await pay(invoice)
      expect(await getSubscription(pool, t.customer)).toMatchObject({ cancellable: true, used_period_unpaid: false })
    })
    it('holds a cancellation asked earlier: read-only by dunning, and it ends once paid', async () => {
      const t = await trial(1)
      await issue(); await record(await first(t.sub)); await rollOver()
      await asked(t)
      await reject((await invoices(t.sub, 'paid'))[0].id)
      const over = days(40)
      await processCancellations(pool, { now: over }); await applyDunning(pool, { now: over })
      expect((await row(t.sub)).state).toBe('suspended')
      const [invoice] = await invoices(t.sub)
      await pay(invoice)
      await processCancellations(pool, { now: over })
      expect((await row(t.sub)).state).toBe('cancelled')
      expect((await invoices(t.sub, 'paid')).map(i => i.id)).toContain(invoice.id)
    })
    it('is written off only by the vendor, with the amount in the log', async () => {
      const { t, invoice } = await owing()
      await cancelNow(pool, { subscription_id: t.sub, actor: SALES, reason: 'Written off', now })
      expect((await row(t.sub)).state).toBe('cancelled')
      expect((await steps(invoice.id, 'invoice.voided'))[0].changes).toMatchObject({ amount_minor: { from: Number(invoice.total_minor), to: 0 } })
      const other = await ended(1), unpaid = await first(other.sub)
      await cancelNow(pool, { subscription_id: other.sub, actor: SALES, reason: 'Nothing was used', now })
      expect((await steps(unpaid.id, 'invoice.voided'))[0].changes).not.toHaveProperty('amount_minor')
    })
    it('an undelivered period is no such debt: its late replacement starts the period on the payment day', async () => {
      const t = await trial(-0.1)
      await issue(); await record(await first(t.sub))
      await reject((await invoices(t.sub, 'paid'))[0].id)
      await applyDunning(pool, { now: days(3.1) })
      expect((await row(t.sub)).state).toBe('suspended')
      await pool.query("UPDATE renewals SET period_start=period_start-10,period_end=period_end-10 WHERE subscription_id=$1 AND status<>'superseded'", [t.sub])
      await pay(await first(t.sub)); await rollOver()
      const next = addCadence(today, monthly, 1)
      expect((await renewals(t.sub)).at(-1)).toEqual({ status: 'paid', s: today, e: next })
      expect(await row(t.sub)).toMatchObject({ state: 'active', renewal_on: next })
    })
  })

  describe('the three days after a rejected transfer', () => {
    it('are given once per deal: not again after more trial time, a change or a new invoice for the same period', async () => {
      await setting('on_finance_confirm')
      const again: [string, (t: Trial, invoice: any) => Promise<unknown>][] = [
        ['more trial time', t => extend(t.sub, 1)],
        ['a change', async t => { await change(t, { requested_users: 4 }); await deliver(t.sub) }],
        ['a new invoice', (_, invoice) => voidRenewalInvoice(pool, { invoice_id: invoice.id, actor: SALES, reason: 'Wrong address', outcome: 'rebill' })],
      ]
      for (const [name, step] of again) {
        const t = await trial(1)
        await issue(); await record(await first(t.sub)); await reject((await first(t.sub)).id)
        await step(t, await first(t.sub)); await issue()
        const invoice = await first(t.sub)
        await record(invoice)
        // The second recording neither holds the end nor buys three days.
        const { due_at } = await reject(invoice.id)
        expect(new Date(due_at!), name).toEqual(invoice.due_at)
        await record(invoice)
        await expire(days(2.5))
        expect((await row(t.sub)).state, name).toBe('suspended')
      }
    })
    it('nor when the second transfer activated the account', async () => {
      await setting('on_finance_confirm')
      const t = await trial(1)
      await issue(); await record(await first(t.sub)); await reject((await first(t.sub)).id)
      await extend(t.sub, 1); await issue(); await setting('on_record')
      const invoice = await first(t.sub)
      await record(invoice)
      expect(new Date((await reject(invoice.id)).due_at!)).toEqual(invoice.due_at)
    })
  })

  describe('a transfer the customer only said it made', () => {
    const dismiss = (invoice: any) => dismissTransferClaim(pool, { invoice_id: invoice.id, reviewer: FINANCE, reason_code: 'not_received' })
    it('is dismissed by finance: the customer is told, the log says why, no time is given, and what it blocked goes on', async () => {
      const t = await ended(31), invoice = await first(t.sub)
      await claim(t, invoice)
      expect(await voidUnpaidFirstInvoices(pool, { now })).toEqual([])
      await expect(extend(t.sub)).rejects.toMatchObject({ code: 'transfer_claimed' })
      await dismiss(invoice)
      expect((await invoices(t.sub))[0]).toMatchObject({ id: invoice.id, due_at: invoice.due_at })
      expect((await pool.query('SELECT 1 FROM invoice_due_extensions')).rowCount).toBe(0)
      const [step] = await steps(invoice.order_id, 'transfer.claim_dismissed')
      expect(step).toEqual({ actor: FINANCE, reason: 'not_received', changes: { amount_minor: { from: null, to: Number(invoice.total_minor) }, value_date: { from: today, to: null } } })
      expect((await pool.query("SELECT payload FROM commercial_outbox WHERE payload->>'type'='transfer_rejected'")).rows.map(r => r.payload)).toMatchObject([{ invoice_id: invoice.id, rejection_reason: 'not_received' }])
      expect(await kinds(t.customer)).not.toContain('bank_transfer_claimed')
      await expect(dismiss(invoice)).rejects.toMatchObject({ status: 409, code: 'transfer_claim_missing' })
      expect(await voidUnpaidFirstInvoices(pool, { now })).toEqual([t.sub])
    })
    it('needs the billing capability with a recent identity check', async () => {
      const path = `/v1/commercial/invoices/${randomUUID()}/transfer-claim/dismiss`
      const call = (capability: 'vendor.billing.manage' | 'vendor.subscriptions.manage', stepUpFresh: boolean) => routesB(pool,
        { method: 'POST', pathname: path, raw: JSON.stringify({ reason_code: 'not_received' }), issuer: 'claims', actor: 1, capabilities: [capability], stepUpFresh }, new URL(`http://localhost${path}`))
      await expect(call('vendor.subscriptions.manage', true)).rejects.toMatchObject({ code: 'forbidden' })
      await expect(call('vendor.billing.manage', false)).rejects.toMatchObject({ code: 'step_up_required' })
      await expect(call('vendor.billing.manage', true)).rejects.toMatchObject({ status: 404 })
    })
    it('leaves what sales recorded beside it', async () => {
      await setting('on_finance_confirm')
      const t = await trial(1)
      await issue()
      const invoice = await first(t.sub)
      await claim(t, invoice); await record(invoice); await dismiss(invoice)
      expect((await pool.query('SELECT value_date,sender_reference,receipt_id FROM bank_transfer_claims WHERE invoice_id=$1', [invoice.id])).rows).toEqual([{ value_date: null, sender_reference: null, receipt_id: expect.any(String) }])
      await approve(invoice.id)
      expect((await row(t.sub)).state).toBe('active')
    })
  })

  describe('a first invoice issued after the end', () => {
    it('falls due three days after it is issued, and only then stops the account', async () => {
      const t = await trial(-2)
      await issue()
      expect((await first(t.sub)).due_at).toEqual(days(3))
      expect((await expire(days(2.9))).ended).toEqual([])
      expect((await expire(days(3.1))).ended).toEqual([t.sub])
    })
    it('gives that time once: the customer changes and cancels nothing after the end', async () => {
      const t = await trial(-0.1)
      await issue()
      await expect(change(t, { requested_users: 4 })).rejects.toMatchObject({ code: 'trial_ending' })
      await record(await first(t.sub))
      await reject((await invoices(t.sub, 'paid'))[0].id)
      const replacement = await first(t.sub)
      const customer = { actor_id: `customer:${t.customer}`, kind: 'customer', customer_id: t.customer, tenant_id: t.tenant, capabilities: ['subscription.manage'] } as unknown as Principal
      await expect(cancelOrder(pool, { order_id: replacement.order_id, principal: customer, reason: 'Start over' })).rejects.toMatchObject({ status: 409, code: 'trial_ending' })
      expect((await first(t.sub)).id).toBe(replacement.id)
    })
  })

  describe('what a trial opened, told to the workspace through the worker', () => {
    const delivered: Array<{ trial: unknown; target: string }> = []
    let refuse: string | null = null
    const runner = async ({ job }: { job: any }) => {
      if (refuse) throw Error(refuse)
      delivered.push({ trial: job.authority.trial, target: job.authority.target_revision_id })
      return { order_id: job.authority.order_id, tenant_id: job.binding.database, database: job.binding.database, target_revision_id: job.authority.target_revision_id,
        observed_entitlement_digest: job.authority.entitlement.digest, observed_at: new Date().toISOString(), branch_bindings: [], modules_installed: [], root_company_id: 1 } as never
    }
    beforeEach(() => { delivered.length = 0; refuse = null })
    const rows = async (t: Trial) => (await pool.query(`SELECT id,state,payload->'authority'->>'trial' AS trial,payload->'authority'->>'target_revision_id' AS target
      FROM shared_jobs WHERE control_tenant_id=$1 ORDER BY created_at,id`, [t.tenant])).rows
    const states = async (t: Trial) => (await rows(t)).map(r => [r.state, r.trial])
    /** The trial's first delivery, run by the worker so its receipt is recorded and the revision applied for real. */
    async function applied(left: number) {
      const t = await trial(left, {}, 14, false)
      await processFulfillmentOutbox(pool, { limit: 100 })
      const [first] = await rows(t)
      expect(first!.trial).toBe('true')
      await runSubscriptionReconfigure(pool, first!.id, runner)
      expect((await row(t.sub)).applied_revision_id).toBeTruthy()
      return t
    }
    const runQueued = async (t: Trial) => { for (const job of (await rows(t)).filter(r => r.state === 'queued')) await runSubscriptionReconfigure(pool, job.id, runner).catch(() => undefined) }
    const retain = (t: Trial) => transaction(pool, c => enqueueRetentionDelivery(c, t.sub))
    /** The workspace's binding switched off or on, as a registry publication does (each one is a new registry revision). */
    const binding = (t: Trial, on: boolean) => pool.query('UPDATE shared_registry_bindings SET enabled=$2,registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [t.tenant, on])

    it('queues one paid delivery of the applied revision when the first period is paid, runs it, and never a second', async () => {
      const t = await applied(3)
      await issue()
      expect((await rows(t)).map(r => r.state)).toEqual(['verified'])
      await pay(await first(t.sub))
      const [, retention, ...rest] = await rows(t)
      expect(rest).toEqual([])
      expect(retention).toMatchObject({ state: 'queued', trial: 'false' })
      // A replay of the payment's effect, the request itself and the sweep queue nothing.
      const renewalOrder = (await pool.query('SELECT order_id FROM renewals WHERE subscription_id=$1', [t.sub])).rows[0].order_id
      await transaction(pool, c => onRenewalPaid(c, renewalOrder))
      await retain(t)
      expect(await sweepRetentionDeliveries(pool)).toBe(0)
      expect(await rows(t)).toHaveLength(2)
      await runQueued(t)
      expect((await rows(t)).map(r => r.state)).toEqual(['verified', 'verified'])
      expect(delivered.map(d => d.trial)).toEqual([true, false])
      expect(delivered[1]!.target).toBe(delivered[0]!.target)
      // Delivered as paid: nobody asks for it again.
      expect(await retain(t)).toBe(false)
      expect(await sweepRetentionDeliveries(pool)).toBe(0)
      expect(await rows(t)).toHaveLength(2)
    })

    it('goes at the payment even with a trial change on its way, and again for the revision that change applies', async () => {
      // Used to break: a change in flight held the retention back, and a change that then failed or was cancelled left the paid keys unretained.
      const t = await applied(3)
      await issue()
      await change(t, { bundle_revision_ids: [bundle.id, other.id] })
      await processFulfillmentOutbox(pool, { limit: 100 })
      expect(await states(t)).toEqual([['verified', 'true'], ['queued', 'true']])
      // The first period is paid while that change is still on its way.
      await pool.query("UPDATE renewals SET status='paid' WHERE id=(SELECT id FROM renewals WHERE subscription_id=$1 ORDER BY created_at DESC LIMIT 1)", [t.sub])
      expect(await retain(t)).toBe(true)
      const before = (await row(t.sub)).applied_revision_id
      expect(await states(t)).toEqual([['verified', 'true'], ['queued', 'true'], ['queued', 'false']])
      expect((await rows(t))[2]!.target).toBe(before)
      // The change applies first: its revision is due in turn, and the retention of the older revision is moot.
      await runQueued(t)
      await runQueued(t)
      expect(await states(t)).toEqual([['verified', 'true'], ['verified', 'true'], ['verified', 'false'], ['verified', 'false']])
      expect(delivered.map(d => d.trial)).toEqual([true, true, false])
      expect(delivered[2]!.target).toBe(delivered[1]!.target)
      expect(delivered[2]!.target).not.toBe(before)
    })

    it('ends failed when it fails, blocks no later delivery, and is asked for again', async () => {
      // Used to break: a failed retention ended needs_intervention and every later delivery of the tenant waited for an operator.
      const t = await applied(3)
      await issue(); await pay(await first(t.sub))
      refuse = 'observed_mismatch'
      await runQueued(t)
      expect(await states(t)).toEqual([['verified', 'true'], ['failed', 'false']])
      expect(await transaction(pool, c => findBlockingJob(c, t.tenant, { aiPush: false }))).toBeNull()
      expect((await row(t.sub)).target_revision_id).toBeNull()
      // The sweep asks for it again, as a new job, once its first back-off step has passed.
      refuse = null
      expect(await sweepRetentionDeliveries(pool)).toBe(0)
      expect(await sweepRetentionDeliveries(pool, new Date(Date.now() + 6 * 60_000))).toBe(1)
      expect(await sweepRetentionDeliveries(pool)).toBe(0)
      const [, failed, again] = await rows(t)
      expect(again).toMatchObject({ state: 'queued', trial: 'false', target: failed!.target })
      expect(again!.id).not.toBe(failed!.id)
      await runQueued(t)
      expect(await states(t)).toEqual([['verified', 'true'], ['failed', 'false'], ['verified', 'false']])
    })

    it('backs off after each failure, stops after its last attempt, and only then tells the operator, with its code', async () => {
      // Used to break: a retention that always failed was queued again by every sweep, for ever, and the operator was never told.
      const t = await applied(3)
      await issue(); await pay(await first(t.sub))
      refuse = 'observed_mismatch'
      const later = () => new Date(Date.now() + 2 * 3_600_000)
      const told = async () => (await attention(pool, true, t.customer)).items.filter(item => item.kind === 'shared_operation_failed')
      for (let attempt = 1; attempt <= RETENTION_RETRY_MINUTES.length; attempt++) {
        await runQueued(t)
        expect(await told()).toEqual([])
        expect(await sweepRetentionDeliveries(pool)).toBe(0)
        expect(await sweepRetentionDeliveries(pool, later())).toBe(1)
      }
      await runQueued(t)
      expect(await sweepRetentionDeliveries(pool, later())).toBe(0)
      expect(await transaction(pool, c => enqueueRetentionDelivery(c, t.sub, later()))).toBe(false)
      expect((await rows(t)).filter(r => r.state === 'failed')).toHaveLength(RETENTION_RETRY_MINUTES.length + 1)
      const [item, ...more] = await told()
      expect(more).toEqual([])
      expect(item!.detail).toBe('retention: observed_mismatch')
      // A routine AI push that verifies later leaves it listed: only a delivery that restarts the count clears it.
      const last = (await pool.query("SELECT payload,business_key FROM shared_jobs WHERE control_tenant_id=$1 AND state='failed' ORDER BY created_at DESC LIMIT 1", [t.tenant])).rows[0]
      const { trial: _trial, ...authority } = last.payload.authority
      await pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state)
        VALUES($1,$2,$3,$4,$5,'commercial-fulfillment',1,'AI push',$6)`, [randomUUID(), t.tenant, `${last.business_key}:ai`, { ...last.payload, authority: { ...authority, ai_push: true } }, 'a'.repeat(64), 'verified'])
      expect(await told()).toHaveLength(1)
      expect(await transaction(pool, c => findBlockingJob(c, t.tenant, { aiPush: false }))).toBeNull()
    })

    it('ends failed, not quarantined, when its lease runs out', async () => {
      const t = await applied(3)
      await issue(); await pay(await first(t.sub))
      const [, retention] = await rows(t)
      await pool.query("UPDATE shared_jobs SET state='running',attempt_id=gen_random_uuid(),lease_until=now()-interval '1 second' WHERE id=$1", [retention!.id])
      await expireSharedLeases(pool)
      expect((await rows(t)).map(r => r.state)).toEqual(['verified', 'failed'])
      expect(await transaction(pool, c => findBlockingJob(c, t.tenant, { aiPush: false }))).toBeNull()
    })

    it('waits for an enabled binding and goes once the sweep or a failed order finds one', async () => {
      // Used to break: a binding disabled at the payment left the retention unasked for good.
      const t = await applied(3), late = await applied(3)
      await issue()
      await binding(t, false); await binding(late, false)
      await pay(await first(t.sub)); await pay(await first(late.sub))
      expect(await states(t)).toEqual([['verified', 'true']])
      expect(await sweepRetentionDeliveries(pool)).toBe(0)
      await binding(t, true); await binding(late, true)
      expect(await sweepRetentionDeliveries(pool)).toBe(2)
      expect(await states(t)).toEqual([['verified', 'true'], ['queued', 'false']])
      expect(await states(late)).toEqual([['verified', 'true'], ['queued', 'false']])
    })

    it('is asked for when a change on its way fails or is cancelled', async () => {
      const failing = await applied(3), cancelled = await applied(3)
      await issue()
      await change(failing, { bundle_revision_ids: [bundle.id, other.id] })
      await processFulfillmentOutbox(pool, { limit: 100 })
      // Both pay while their binding is off, so the payment queues nothing. The change in flight has replaced the failing one's first invoice.
      await binding(failing, false)
      await pool.query("UPDATE renewals SET status='paid' WHERE id=(SELECT id FROM renewals WHERE subscription_id=$1 ORDER BY created_at DESC LIMIT 1)", [failing.sub])
      await binding(failing, true)
      await binding(cancelled, false); await pay(await first(cancelled.sub)); await binding(cancelled, true)
      expect(await states(failing)).toEqual([['verified', 'true'], ['queued', 'true']])
      // The change, queued for the binding it had then, is refused by the current one.
      await runQueued(failing)
      expect(await states(failing)).toEqual([['verified', 'true'], ['needs_intervention', 'true'], ['queued', 'false']])
      await processFulfillmentOutbox(pool, { limit: 100 })
      const { order: dropped } = await change(cancelled, { requested_users: 5 })
      expect(dropped.payment_state).toBe('awaiting_payment')
      expect(await states(cancelled)).toEqual([['verified', 'true']])
      await cancelOrder(pool, { order_id: dropped.id, principal: vendor, reason: 'Not wanted any more' })
      expect(await states(cancelled)).toEqual([['verified', 'true'], ['queued', 'false']])
    })

    it('is dropped without touching the workspace when the subscription ends before it runs', async () => {
      const t = await applied(3)
      await issue(); await pay(await first(t.sub))
      expect((await rows(t)).map(r => r.state)).toEqual(['verified', 'queued'])
      await pool.query("UPDATE subscriptions SET state='cancelled',revision=revision+1 WHERE id=$1", [t.sub])
      await runQueued(t)
      expect((await rows(t)).map(r => r.state)).toEqual(['verified', 'verified'])
      expect(delivered.map(d => d.trial)).toEqual([true])
      expect(await sweepRetentionDeliveries(pool)).toBe(0)
    })

    it('the migration delivers again, with the mark, a job written before deliveries carried it, and frees a failed one only when it wrote nothing', async () => {
      // Used to break: such a job failed every claim, and recovery's safeParse skipped it and deferred its order for good. Freeing one that
      // may have written would let the recovery refund a delivery that may have reached the workspace.
      const t = await applied(3), u = await applied(3), v = await applied(3)
      for (const x of [t, u, v]) await change(x, { bundle_revision_ids: [bundle.id, other.id] })
      await processFulfillmentOutbox(pool, { limit: 100 })
      const [, queued] = await rows(t), [, broken] = await rows(u), [, written] = await rows(v)
      /** The job as the release before wrote it: a payload is immutable, so the test lifts the guard for this one write. */
      const unmark = async (id: string) => {
        const { payload } = (await pool.query('SELECT payload FROM shared_jobs WHERE id=$1', [id])).rows[0]
        delete payload.authority.trial
        await pool.query('ALTER TABLE shared_jobs DISABLE TRIGGER shared_job_identity')
        try { await pool.query('UPDATE shared_jobs SET payload=$2 WHERE id=$1', [id, payload]) } finally { await pool.query('ALTER TABLE shared_jobs ENABLE TRIGGER shared_job_identity') }
      }
      await unmark(queued!.id); await unmark(broken!.id); await unmark(written!.id)
      await expect(runSubscriptionReconfigure(pool, queued!.id, runner)).rejects.toThrow()
      const orderOf = async (id: string) => (await pool.query("SELECT payload->'authority'->>'order_id' AS id,payload->'authority'->>'operation_id' AS operation FROM shared_jobs WHERE id=$1", [id])).rows[0]
      const failedOrder = (await orderOf(broken!.id)).id, writtenOrder = (await orderOf(written!.id)).id
      for (const [job, order, wrote] of [[broken!.id, failedOrder, false], [written!.id, writtenOrder, true]] as const) {
        await pool.query("UPDATE shared_jobs SET state='failed',journal=jsonb_build_object('stage','failed','error_code','timeout','may_have_written',$2::boolean) WHERE id=$1", [job, wrote])
        await pool.query("UPDATE orders SET fulfillment_state='failed',fulfillment_failure_code='timeout' WHERE id=$1", [order])
      }
      const version = [...await loadMigrations()].find(([, body]) => body.includes('unmarked_jobs'))![0]
      await pool.query('DELETE FROM schema_migrations WHERE version=$1', [version])
      await migrate(pool)
      // The queued one closes and its order is delivered again under the same operation, marked from the subscription as it is now.
      expect(await states(t)).toEqual([['verified', 'true'], ['failed', null]])
      await processFulfillmentOutbox(pool, { limit: 100 })
      const [, , again] = await rows(t)
      expect(again).toMatchObject({ state: 'queued', trial: 'true' })
      expect((await orderOf(again!.id)).operation).toBe((await orderOf(queued!.id)).operation)
      await runQueued(t)
      expect((await rows(t))[2]!.state).toBe('verified')
      // The failed one leaves its order to the recovery, which no longer finds an unreadable job on it.
      expect((await pool.query('SELECT job_id FROM fulfillment_effects WHERE order_id=$1', [failedOrder])).rows[0].job_id).toBeNull()
      expect((await pool.query('SELECT fulfillment_state FROM orders WHERE id=$1', [failedOrder])).rows[0].fulfillment_state).toBe('failed')
      expect((await pool.query('SELECT business_key FROM shared_jobs WHERE id=$1', [broken!.id])).rows[0].business_key).toMatch(/:trial-mark$/)
      // The one that may have written stays linked and keeps its key: the recovery defers its order to the operator, it is not refunded.
      expect((await pool.query('SELECT job_id FROM fulfillment_effects WHERE order_id=$1', [writtenOrder])).rows[0].job_id).toBe(written!.id)
      expect((await pool.query('SELECT business_key FROM shared_jobs WHERE id=$1', [written!.id])).rows[0].business_key).not.toMatch(/:trial-mark$/)
      // Paid, with its retries used up: without its job the recovery would refund and cancel it.
      await pool.query("UPDATE orders SET payment_state='paid',fulfillment_retries=3,fulfillment_retry_at=now()-interval '1 minute' WHERE id=$1", [writtenOrder])
      await recoverPaidFulfillment(pool)
      expect(await order(writtenOrder)).toMatchObject({ cancelled: false })
    })
  })

  describe('what a trial opened is told to the workspace as bought', () => {
    it('is sent once, as the applied revision with no trial mark, when the first period is paid and not before', async () => {
      const t = await trial(3), unpaid = await trial(3)
      await issue()
      expect(await jobs(t)).toEqual([])
      await pay(await first(t.sub))
      const [job, ...rest] = await jobs(t)
      expect(rest).toEqual([])
      expect(job.authority).toMatchObject({ trial: false, previous_revision_id: job.authority.target_revision_id, branches: { apply: [], archive: [] } })
      expect(job.authority.ai_push).toBeUndefined()
      await transaction(pool, c => enqueueRetentionDelivery(c, t.sub))
      expect(await jobs(t)).toHaveLength(1)
      expect(await jobs(unpaid)).toEqual([])
    })
    it('is not sent while no period is paid', async () => {
      const t = await trial(3)
      await issue()
      expect(await transaction(pool, c => enqueueRetentionDelivery(c, t.sub))).toBe(false)
      expect(await sweepRetentionDeliveries(pool)).toBe(0)
      expect(await jobs(t)).toEqual([])
    })
    it('says trial true on the delivery of an order that costs something while no period is paid, and false after', async () => {
      const t = await trial(3)
      await pool.query("UPDATE orders SET payment_state='paid' WHERE subscription_id=$1", [t.sub])
      const { order } = await change(t, { bundle_revision_ids: [bundle.id, other.id] })
      await pool.query("UPDATE orders SET payment_state='paid' WHERE id=$1", [order.id])
      await rollOver()
      expect((await jobs(t)).map(job => job.authority.trial)).toEqual([true])
    })
  })

  it('a change to the same configuration costs nothing, delivers again and clears a date the workspace still holds', async () => {
    const running = await trial(4), paid = await trial(3)
    await issue(); await pay(await first(paid.sub)); await rollOver()
    for (const t of [running, paid]) {
      expect((await change(t, {})).order.payment_state).toBe('not_required')
      await rollOver()
      expect((await jobs(t)).map(job => job.authority.trial_ends_at)).toEqual(t === running ? [null] : [undefined, null])
      // The mark tells the workspace whether the applications are a trial's: a trial that paid its first period delivers paid grants,
      // and its payment already sent the applied revision again for the workspace to retain what the trial opened.
      expect((await jobs(t)).map(job => job.authority.trial)).toEqual(t === running ? [true] : [false, false])
      await deliver(t.sub)
    }
  })

  it('reminds at 7, 3, 1 and 0 days with the amount to pay, and not while finance reviews the transfer', async () => {
    await setting('on_finance_confirm')
    const t = await trial(9), sent: any[] = []
    const mail = { send: async (m: any) => { sent.push(m); return { accepted: true, provider_message_id: 'x' } } } as never
    for (const at of [8, 7, 6, 3, 2, 1, 0]) { await issue(days(9 - at)); await sendTrialNotices(pool, { now: days(9 - at), mail, returnOrigin }) }
    expect(sent).toHaveLength(4)
    expect(sent[0].text).toContain(((BASE + APP) / 100).toFixed(2))
    const held = await trial(3)
    await issue(); await record(await first(held.sub))
    sent.length = 0
    await sendTrialNotices(pool, { now, mail, returnOrigin })
    expect(sent).toEqual([])
    expect(t.sub).toBeTruthy()
  })
  it('refunding the first payment of a customer who had cancelled already takes its revenue out of the figures', async () => {
    const t = await ended(10), invoice = await first(t.sub)
    await pay(invoice); await rollOver()
    const counted = async () => { const { customers, collection } = (await getAnalytics(pool, { from: day(-5), to: day(1) }, days(1))).current; return [customers.new, customers.churned, collection.collected].map((f: any) => f.value.minor ?? f.value) }
    await transaction(pool, async c => endSubscriptionOn(c, await row(t.sub) as never, { cause: 'cancelled_now', by: 'vendor', actor: SALES, reason: 'Ended', now }))
    expect(await counted()).toEqual([1, 1, BASE + APP])
    const note = await requestInvoiceRefund(pool, { invoice_id: invoice.id, actor: { issuer: 'liwan', account_id: 901 } as never, reason: 'Asked within the window' })
    await refundCreditNote(pool, { adjustment_id: note.id, actor: { issuer: 'liwan', account_id: 902 } as never, request: { external_reference: 'BANK-1', reason: 'Returned by transfer' } as never })
    expect((await pool.query("SELECT metadata->>'cause' AS cause FROM audit_events WHERE action='subscription.cancellation_effective' AND subject=$1 ORDER BY created_at", [t.sub])).rows.map(r => r.cause)).toEqual(['cancelled_now', 'refund'])
    expect((await row(t.sub)).state).toBe('cancelled')
    // One ending, told once.
    expect((await pool.query("SELECT 1 FROM commercial_outbox WHERE kind='cancellation.notice'")).rowCount).toBe(1)
    expect(await counted()).toEqual([0, 0, 0])
  })
  // Last: it publishes a new price for the shared add-on.
  it('asks the agreed price even after the published price of an add-on changed', async () => {
    const t = await trial(3)
    const { body: draft } = await api('POST', `/bundles/${bundle.id}/revisions`, { edit_revision: bundle.edit_revision, reason })
    const edited = await api('PATCH', `/bundles/${draft.id}`, { edit_revision: draft.edit_revision, reason, name: draft.name, description: draft.description, audience: draft.audience,
      catalog_release_id: draft.catalog_release_id, selections: draft.selections, domain_limits: draft.domain_limits, prices: [{ cadence: monthly, amount: money(APP * 2) }] })
    expect(edited.status, JSON.stringify(edited.body)).toBe(200)
    const checked = await api('POST', `/bundles/${draft.id}/validate`, { edit_revision: edited.body.edit_revision, reason })
    expect((await api('POST', `/bundles/${draft.id}/publish`, { edit_revision: checked.body.edit_revision, reason })).status).toBe(200)
    await issue()
    expect((await first(t.sub)).subtotal_minor).toBe(String(BASE + APP))
    expect((await pool.query("SELECT 1 FROM commercial_outbox WHERE payload->>'type'='price_changed'")).rowCount).toBe(0)
  })
})
