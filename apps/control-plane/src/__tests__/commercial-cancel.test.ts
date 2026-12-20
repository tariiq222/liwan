import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { riyadhDate, type Principal } from '@liwan/commercial-contracts'
import { client, money, monthly, setup, url } from './commercial-helpers.js'
import { startTrial } from '../commercial/trial.js'
import { confirmBankTransfer } from '../commercial/bank-transfer.js'
import { listInvoices } from '../commercial/invoices.js'
import { settledTrialReopenSource } from '../commercial/trial-reopen.js'
import { trialEndPreview } from '../commercial/trial-preview.js'
import { generateRenewals } from '../commercial/renewals.js'
import { createQuoteForCustomer } from '../commercial/quotes.js'
import { acceptQuoteOn } from '../commercial/orders.js'
import { uploadReceipt } from '../commercial/receipts.js'
import { recordSalesTransfer, reviewTransfer } from '../commercial/transfer-review.js'
import { recordUsage } from '../commercial/usage.js'
import { resumeSubscription, suspendSubscription } from '../commercial/suspension.js'
import { getSubscription } from '../commercial/subscriptions.js'
import { SimulatorAdapter } from '../commercial/payment-simulator.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { transaction } from '../db.js'
import { digestOf } from '../commercial/lifecycle.js'
import { createPaymentAttempt, handleProviderEvent } from '../commercial/payments.js'
import { queueScheduledBillingNotices } from '../commercial/billing-notices.js'
import { cancelAtPeriodEnd, cancelNow, processCancellations, resumeCancelled } from '../commercial/cancellation.js'
import { endSubscriptionOn } from '../commercial/subscription-end.js'
import * as cancellationRules from '../commercial/cancellation-rules.js'
import { cancellationNotice as cancellationContent, sendCancellationNotices } from '../commercial/cancellation-notices.js'
import type { MailAdapter } from '../commercial/mail-adapter.js'
import { renderMail } from '../commercial/mail-layout.js'
const cancellationNotice = (...args: Parameters<typeof cancellationContent>) => renderMail(cancellationContent(...args))

const POLICY = '6f1c3d8e-0000-4000-8000-000000000002'
const suite = url ? describe : describe.skip

suite('a tenant cancels its paid subscription at the period end (owner decision 2026-11-13)', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  const api = client(pool)
  const reason = 'Cancellation acceptance'
  const placed = new Date('2026-11-12T09:00:00Z')
  const asked = new Date('2026-11-20T09:00:00Z')
  const adapter = new SimulatorAdapter()
  const origin = fixedReturnOrigin('https://liwan.test')
  let plan: any, bundle: any

  beforeAll(async () => {
    const { version } = await setup(pool)
    const release = (await api('POST', '/catalog/releases', { catalog_version: version, reason })).body
    const app = release.applications.find((a: any) => a.features.some((f: any) => f.key === 'projects.max_projects'))
    const b = await api('POST', '/bundles', { name: `Cancel bundle ${randomUUID()}`, description: 'Test', audience: { kind: 'public' },
      catalog_release_id: release.id, selections: [{ app_id: app.id, feature_keys: ['pmo.enabled'] }], domain_limits: { 'projects.max_projects': 10 },
      prices: [{ cadence: monthly, amount: money(19900) }] })
    const bv = await api('POST', `/bundles/${b.body.id}/validate`, { edit_revision: 1, reason })
    bundle = (await api('POST', `/bundles/${b.body.id}/publish`, { edit_revision: bv.body.edit_revision, reason })).body
    const p = await api('POST', '/plans', { name: `Cancel ${randomUUID()}`, audience: { kind: 'public' }, term_months: 12, currency: 'SAR',
      prices: [{ cadence: monthly, amount: money(0) }], platform_limits: {}, included_bundle_revision_ids: [], optional_bundle_revision_ids: [bundle.id],
      included_extra_branches: 1, extra_branch_prices: [{ cadence: monthly, amount: money(0) }], extra_branches_limit: null,
      included_users: 3, included_storage_mb: 20480, storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400,
      user_prices: [{ cadence: monthly, amount: money(2900) }], storage_prices: [{ cadence: monthly, amount: money(100) }],
      policy_revision_id: POLICY, trial_days: 14, grace_days: 7, auto_suspend: true, auto_renew_allowed: true })
    expect(p.status, JSON.stringify(p.body)).toBe(201)
    const pv = await api('POST', `/plans/${p.body.id}/validate`, { edit_revision: 1, reason })
    plan = (await api('POST', `/plans/${p.body.id}/publish`, { edit_revision: pv.body.edit_revision, reason })).body
  })
  afterAll(async () => { await pool.query("UPDATE billing_settings SET transfer_activation='on_record' WHERE singleton"); await pool.end() })

  const request = () => ({ kind: 'new' as const, plan_revision_id: plan.id, bundle_revision_ids: [bundle.id], cadence: monthly,
    requested_extra_branches: 0, requested_users: 3, requested_storage_mb: 20480 })
  const row = async (id: string) => (await pool.query('SELECT * FROM subscriptions WHERE id=$1', [id])).rows[0]
  const lockRow = async (id: string) => (await pool.query('SELECT *,period_start::text AS start FROM free_base_locks WHERE subscription_id=$1', [id])).rows[0]
  const audits = async (id: string, action: string) => (await pool.query('SELECT actor,reason,metadata FROM audit_events WHERE subject=$1 AND action=$2 ORDER BY created_at', [id, action])).rows
  const outbox = async (id: string, kind: string) => (await pool.query('SELECT payload,status FROM commercial_outbox WHERE aggregate_id=$1 AND kind=$2 ORDER BY created_at', [id, kind])).rows

  async function tenantFor(name: string) {
    const customer = randomUUID(), tenant = randomUUID()
    const slug = `t${tenant.replaceAll('-', '')}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,post_trial_supported,excess_supported) VALUES($1,$2,'saas','shared_managed',$3,true,true,true)", [tenant, name, slug])
    await pool.query('INSERT INTO customers(id,name,tenant_id,admin_name,admin_login) VALUES($1,$2,$3,$4,$5)', [customer, name, tenant, 'Manager', `${customer}@example.test`])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [tenant, slug, `${slug}.test`, `liwan_scratch_${slug.slice(1)}`])
    const principal = { actor_id: '7', kind: 'customer', customer_id: customer, tenant_id: tenant, capabilities: ['subscription.manage'] } as unknown as Principal
    return { customer, tenant, principal }
  }
  /** A customer who bought the paid configuration outright: paid and delivered, renewing on `renewal_at`. */
  async function paidCustomer() {
    const f = await tenantFor('Paid')
    const quote = await createQuoteForCustomer(pool, { customer_id: f.customer, request: request() }, placed)
    const input = { quote_id: quote.id, expected_subscription_revision: quote.expected_subscription_revision, idempotency_key: randomUUID() }
    const { order } = await transaction(pool, tx => acceptQuoteOn(tx, input, digestOf(input), quote, f.principal, placed))
    const attempt = await createPaymentAttempt(pool, { order_id: order.id, customer_id: f.customer, adapter, returnOrigin: origin })
    adapter.settle(attempt.provider_ref, 'succeeded')
    await handleProviderEvent(pool, { provider: 'simulator', rawBody: adapter.webhookBody(attempt.provider_ref), headers: {}, adapter })
    await pool.query(`UPDATE subscriptions s SET applied_revision_id=target_revision_id,target_revision_id=NULL,state='active',
      renewal_at=(r.snapshot->>'period_end')::date,revision=s.revision+1 FROM subscription_revisions r WHERE r.id=s.target_revision_id AND s.customer_id=$1`, [f.customer])
    await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE id=$1", [order.id])
    await pool.query("UPDATE commercial_outbox SET status='done' WHERE kind='fulfillment.enqueue' AND aggregate_id=$1", [order.id])
    const sub = (await pool.query('SELECT id,renewal_at::text AS renewal_on FROM subscriptions WHERE customer_id=$1', [f.customer])).rows[0]
    return { ...f, subscription: sub.id as string, order: order.id as string, renewalOn: sub.renewal_on as string }
  }
  type Fixture = Awaited<ReturnType<typeof paidCustomer>>
  const at = (renewalOn: string, hours = 9) => new Date(`${renewalOn}T0${hours}:00:00Z`)
  const vendor = (f: Fixture) => ({ subscription_id: f.subscription, by: 'vendor' as const, actor: 'vendor:7', reason: 'Asked by phone' })
  const customerAsks = (f: Fixture, now = asked) => ({ customer_id: f.customer, by: 'customer' as const, actor: '7', reason: null, now })

  async function freshUsage(f: { tenant: string; subscription: string }, when: Date) {
    const numeric = Object.entries((await pool.query('SELECT snapshot FROM subscription_revisions WHERE id=(SELECT applied_revision_id FROM subscriptions WHERE id=$1)', [f.subscription])).rows[0].snapshot.entitlement.features)
      .filter(([, value]) => typeof value === 'number').map(([key]) => key)
    await recordUsage(pool, { tenant_id: f.tenant, observed_at: when, source: 'cancel',
      metrics: Object.fromEntries(numeric.map(key => [key, 0])),
      limit_gates: Object.fromEntries(numeric.map(key => [key, key === 'projects.max_projects' ? ['pmo.enabled'] : []])) })
  }
  const invoiceStates = async (id: string) => (await pool.query('SELECT status FROM invoices WHERE subscription_id=$1 ORDER BY issued_at,id', [id])).rows.map(r => r.status)
  /** The scheduler's cancellation pass at `when`. */
  const endDue = (f: Fixture, when: Date) => processCancellations(pool, { now: when, subscription_id: f.subscription })
  async function changeOrder(f: Fixture, when = asked) {
    await freshUsage(f, when)
    const quote = await createQuoteForCustomer(pool, { customer_id: f.customer, request: { ...request(), kind: 'change', subscription_id: f.subscription, requested_users: 5 } }, when)
    const input = { quote_id: quote.id, expected_subscription_revision: quote.expected_subscription_revision, idempotency_key: randomUUID() }
    return (await transaction(pool, tx => acceptQuoteOn(tx, input, digestOf(input), quote, f.principal, when))).order
  }
  async function pay(f: Fixture, orderId: string) {
    const attempt = await createPaymentAttempt(pool, { order_id: orderId, customer_id: f.customer, adapter, returnOrigin: origin })
    adapter.settle(attempt.provider_ref, 'succeeded')
    await handleProviderEvent(pool, { provider: 'simulator', rawBody: adapter.webhookBody(attempt.provider_ref), headers: {}, adapter })
  }

  it('cancels and resumes idempotently, revisioned and audited with who asked', async () => {
    const f = await paidCustomer()
    const before = await row(f.subscription)
    const view = await cancelAtPeriodEnd(pool, customerAsks(f))
    expect(view.cancellation).toEqual({ requested_at: asked.toISOString(), requested_by: 'customer', effective_on: f.renewalOn })
    const cancelled = await row(f.subscription)
    expect(cancelled.revision).toBe(before.revision + 1)
    expect(cancelled).toMatchObject({ state: 'active', cancel_requested_by: 'customer' })
    expect(cancelled.renewal_at).toEqual(before.renewal_at)
    // Asking twice changes nothing: no revision, no second audit row, no second notice.
    await cancelAtPeriodEnd(pool, customerAsks(f, new Date(asked.getTime() + 3_600_000)))
    expect((await row(f.subscription)).revision).toBe(cancelled.revision)
    expect(await audits(f.subscription, 'subscription.cancel_requested')).toEqual([{ actor: '7', reason: '', metadata: { by: 'customer', effective_on: f.renewalOn } }])
    expect(await outbox(f.subscription, 'cancellation.notice')).toHaveLength(1)

    const resumed = await resumeCancelled(pool, customerAsks(f, new Date(asked.getTime() + 7_200_000)))
    expect(resumed.cancellation).toBeNull()
    const after = await row(f.subscription)
    expect(after).toMatchObject({ cancel_requested_at: null, cancel_requested_by: null, cancel_reason: null })
    expect(after.revision).toBe(cancelled.revision + 1)
    await resumeCancelled(pool, customerAsks(f))
    expect((await row(f.subscription)).revision).toBe(after.revision)
    expect(await audits(f.subscription, 'subscription.cancel_withdrawn')).toHaveLength(1)
  })

  it('generates no renewal and queues no upcoming notice while cancelled, and renews normally once resumed', async () => {
    const f = await paidCustomer()
    const eve = at(f.renewalOn, 6)
    eve.setUTCDate(eve.getUTCDate() - 2)
    await queueScheduledBillingNotices(pool, eve)
    const notices = async () => (await outbox(f.subscription, 'billing.notice')).filter(r => r.payload.type === 'renewal_upcoming')
    expect(await notices()).toHaveLength(1)
    await cancelAtPeriodEnd(pool, customerAsks(f))
    // The upcoming notice queued before the cancellation is closed, and the scan queues none for the same renewal.
    expect((await notices()).map(r => r.status)).toEqual(['done'])
    const nextDay = new Date(eve.getTime() + 86_400_000)
    await queueScheduledBillingNotices(pool, nextDay)
    expect(await notices()).toHaveLength(1)

    await generateRenewals(pool, { now: at(f.renewalOn), returnOrigin: origin, subscription_id: f.subscription })
    expect((await pool.query('SELECT 1 FROM renewals WHERE subscription_id=$1', [f.subscription])).rowCount).toBe(0)

    await resumeCancelled(pool, customerAsks(f))
    const renewals = await generateRenewals(pool, { now: at(f.renewalOn), returnOrigin: origin, subscription_id: f.subscription })
    expect(renewals).toHaveLength(1)
    expect((await pool.query('SELECT 1 FROM renewals WHERE subscription_id=$1', [f.subscription])).rowCount).toBe(1)
  })

  it('ends at the renewal date, read-only with nothing owed, and not a day before', async () => {
    const f = await paidCustomer()
    await cancelAtPeriodEnd(pool, customerAsks(f))
    await endDue(f, new Date(at(f.renewalOn).getTime() - 86_400_000))
    const before = await row(f.subscription)
    expect(before.state).toBe('active')
    await endDue(f, at(f.renewalOn))
    const after = await row(f.subscription)
    expect(after).toMatchObject({ state: 'cancelled', applied_revision_id: before.applied_revision_id, cancel_requested_at: null, cancel_requested_by: null, cancel_reason: null, auto_renew_enabled: false })
    expect(after.revision).toBeGreaterThan(before.revision)
    expect(after.left_service_at).not.toBeNull()
    expect(await lockRow(f.subscription)).toBeUndefined()
    expect(await getSubscription(pool, f.customer)).toMatchObject({ state: 'cancelled', cancellation: null, cancellable: false })
    expect(await audits(f.subscription, 'subscription.cancellation_effective')).toMatchObject([{ metadata: { cause: 'period_end', by: 'customer', previous_state: 'active' } }])
    expect((await outbox(f.subscription, 'cancellation.notice')).map(r => r.payload)).toContainEqual({ type: 'ended', cause: 'period_end', subscription_id: f.subscription, effective_on: f.renewalOn })
    // Ended is ended: it cannot be resumed, cancelled again, changed or renewed, and the next pass does nothing.
    await expect(resumeCancelled(pool, customerAsks(f))).rejects.toMatchObject({ code: 'cancel_already_effective' })
    await expect(cancelAtPeriodEnd(pool, customerAsks(f))).rejects.toMatchObject({ code: 'subscription_cancelled', status: 409 })
    await expect(changeOrder(f, at(f.renewalOn))).rejects.toMatchObject({ status: 409 })
    await generateRenewals(pool, { now: at(f.renewalOn), returnOrigin: origin, subscription_id: f.subscription })
    await endDue(f, at(f.renewalOn))
    expect((await row(f.subscription)).revision).toBe(after.revision)
    expect(await invoiceStates(f.subscription)).toEqual(['paid'])
  })

  it('one subscription that cannot be ended does not stop the others', async () => {
    const [a, b] = (await Promise.all([paidCustomer(), paidCustomer()])).sort((x, y) => (x.subscription < y.subscription ? -1 : 1)) as [Fixture, Fixture]
    for (const f of [a, b]) await cancelAtPeriodEnd(pool, customerAsks(f))
    const original = cancellationRules.deliveryInFlight
    const spy = vi.spyOn(cancellationRules, 'deliveryInFlight').mockImplementation(async (client, id) => {
      if (id === a.subscription) throw new Error('ending exploded')
      return original(client, id)
    })
    try {
      // The failing subscription is first in order; the failure is reported after the others ended.
      await expect(processCancellations(pool, { now: at(b.renewalOn) })).rejects.toThrow('ending exploded')
    } finally { spy.mockRestore() }
    expect((await row(b.subscription)).state).toBe('cancelled')
    expect((await row(a.subscription)).state).toBe('active')
    await processCancellations(pool, { now: at(b.renewalOn) })
    expect((await row(a.subscription)).state).toBe('cancelled')
  })
  it('voids the unpaid renewal invoice of the period the customer is leaving', async () => {
    const f = await paidCustomer()
    const when = at(f.renewalOn)
    await generateRenewals(pool, { now: when, returnOrigin: origin, subscription_id: f.subscription })
    expect(await invoiceStates(f.subscription)).toEqual(['paid', 'issued'])
    await cancelAtPeriodEnd(pool, customerAsks(f, when))
    await endDue(f, when)
    expect(await invoiceStates(f.subscription)).toEqual(['paid', 'void'])
    expect((await pool.query('SELECT status FROM renewals WHERE subscription_id=$1', [f.subscription])).rows).toEqual([{ status: 'superseded' }])
    expect((await row(f.subscription)).state).toBe('cancelled')
  })

  it('ends a cancelled subscription that went unpaid, and one the vendor suspended, whose suspension stays', async () => {
    const unpaid = await paidCustomer()
    await cancelAtPeriodEnd(pool, customerAsks(unpaid))
    await pool.query("UPDATE subscriptions SET state='suspended',revision=revision+1 WHERE id=$1", [unpaid.subscription])
    await endDue(unpaid, at(unpaid.renewalOn))
    expect((await row(unpaid.subscription)).state).toBe('cancelled')

    const held = await paidCustomer()
    await cancelAtPeriodEnd(pool, customerAsks(held))
    await suspendSubscription(pool, { subscription_id: held.subscription, reason: 'Abuse', actor: 'vendor:7' })
    await endDue(held, at(held.renewalOn))
    expect(await row(held.subscription)).toMatchObject({ state: 'cancelled', manual_suspension: true })
    await resumeSubscription(pool, { subscription_id: held.subscription, reason: 'Settled', actor: 'vendor:7' })
    expect(await row(held.subscription)).toMatchObject({ state: 'cancelled', manual_suspension: false })
  })

  it('cancels now: ended the same day, every unpaid invoice voided, a late capture returned, asking twice changes nothing', async () => {
    const f = await paidCustomer()
    const change = await changeOrder(f)
    const attempt = await createPaymentAttempt(pool, { order_id: change.id, customer_id: f.customer, adapter, returnOrigin: origin })
    expect(await invoiceStates(f.subscription)).toEqual(['paid', 'issued'])
    const view = await cancelNow(pool, { subscription_id: f.subscription, actor: 'vendor:7', reason: 'Left after a call', now: asked })
    expect(view).toMatchObject({ state: 'cancelled', cancellation: null })
    const ended = await row(f.subscription)
    expect(ended).toMatchObject({ state: 'cancelled', target_revision_id: null })
    expect(await invoiceStates(f.subscription)).toEqual(['paid', 'void'])
    expect(await audits(f.subscription, 'subscription.cancellation_effective')).toMatchObject([{ actor: 'vendor:7', reason: 'Left after a call', metadata: { cause: 'cancelled_now', by: 'vendor', voided_order_ids: [change.id] } }])
    expect((await outbox(f.subscription, 'cancellation.notice')).map(r => r.payload)).toEqual([{ type: 'ended', cause: 'cancelled_now', subscription_id: f.subscription, effective_on: '2026-11-20' }])
    await cancelNow(pool, { subscription_id: f.subscription, actor: 'vendor:7', reason: 'Left after a call', now: asked })
    expect((await row(f.subscription)).revision).toBe(ended.revision)
    adapter.settle(attempt.provider_ref, 'succeeded')
    await handleProviderEvent(pool, { provider: 'simulator', rawBody: adapter.webhookBody(attempt.provider_ref), headers: {}, adapter })
    expect((await pool.query('SELECT payment_state FROM orders WHERE id=$1', [change.id])).rows[0].payment_state).toBe('refund_pending')
    expect((await row(f.subscription)).state).toBe('cancelled')
  })

  it.each(['trialing', 'past_due', 'suspended'])('cancels a %s subscription now', async state => {
    const f = await paidCustomer()
    await pool.query("UPDATE subscriptions SET state=$2,grace_ends_at=now(),revision=revision+1 WHERE id=$1", [f.subscription, state])
    await cancelNow(pool, { subscription_id: f.subscription, actor: 'vendor:7', reason: 'Left', now: asked })
    expect(await row(f.subscription)).toMatchObject({ state: 'cancelled', grace_ends_at: null })
  })

  it('does not cancel now what never started, a paid change being delivered, a drop being delivered or an invoice under review', async () => {
    const now = (f: { subscription: string }) => cancelNow(pool, { subscription_id: f.subscription, actor: 'vendor:7', reason: 'Left', now: asked })
    const fresh = await tenantFor('Fresh')
    const quote = await createQuoteForCustomer(pool, { customer_id: fresh.customer, request: request() }, placed)
    const input = { quote_id: quote.id, expected_subscription_revision: quote.expected_subscription_revision, idempotency_key: randomUUID() }
    const { order } = await transaction(pool, tx => acceptQuoteOn(tx, input, digestOf(input), quote, fresh.principal, placed))
    await expect(now({ subscription: order.subscription_id })).rejects.toMatchObject({ code: 'subscription_required', status: 409 })

    const changing = await paidCustomer()
    await pay(changing, (await changeOrder(changing)).id)
    await expect(now(changing)).rejects.toMatchObject({ code: 'subscription_change_pending', status: 409 })

    await pool.query("UPDATE billing_settings SET transfer_activation='on_finance_confirm' WHERE singleton")
    const renewing = await paidCustomer()
    await generateRenewals(pool, { now: at(renewing.renewalOn), returnOrigin: origin, subscription_id: renewing.subscription })
    const renewal = (await pool.query('SELECT r.order_id,r.invoice_id,i.total_minor FROM renewals r JOIN invoices i ON i.id=r.invoice_id WHERE r.subscription_id=$1', [renewing.subscription])).rows[0]
    const { receipt } = await uploadReceipt(pool, { invoice_id: renewal.invoice_id, content: Buffer.from(`%PDF-1.7\n${randomUUID()}`), media_type: 'application/pdf', actor: 'vendor:8' })
    await recordSalesTransfer(pool, { invoice_id: renewal.invoice_id, actor: 'vendor:8', body: { receipt_id: receipt.id, reference: `TRF-${randomUUID()}`, amount: Number(renewal.total_minor), value_date: riyadhDate(new Date()) } })
    await expect(now(renewing)).rejects.toMatchObject({ code: 'transfer_review_pending', status: 409 })
    expect((await row(renewing.subscription)).state).toBe('active')
    expect(await invoiceStates(renewing.subscription)).toEqual(['paid', 'issued'])
    // The period end leaves it to the next run, without failing.
    await cancelAtPeriodEnd(pool, customerAsks(renewing))
    await endDue(renewing, at(renewing.renewalOn))
    expect((await row(renewing.subscription)).state).toBe('active')
    await reviewTransfer(pool, { invoice_id: renewal.invoice_id, reviewer: 'vendor:9', review: { decision: 'reject', reason_code: 'not_received' }, now: new Date() })
    await endDue(renewing, at(renewing.renewalOn))
    expect((await row(renewing.subscription)).state).toBe('cancelled')

    const locked = await paidCustomer()
    await pool.query("INSERT INTO free_base_locks(subscription_id,pre_lock_revision_id,period_start,trial_ended_at,cause,state,order_id) SELECT id,applied_revision_id,renewal_at,now(),'trial_end','ordered',(SELECT id FROM orders o WHERE o.subscription_id=s.id LIMIT 1) FROM subscriptions s WHERE id=$1", [locked.subscription])
    await expect(now(locked)).rejects.toMatchObject({ code: 'lock_pending', status: 409 })
    await pool.query("UPDATE free_base_locks SET state='pending' WHERE subscription_id=$1", [locked.subscription])
    await now(locked)
    expect(await lockRow(locked.subscription)).toMatchObject({ state: 'superseded' })
  })

  it('refuses a trial, a pending lock, a manual suspension, an overdue or ended subscription and a change in flight', async () => {
    const trial = await tenantFor('Trial')
    await startTrial(pool, { customer_id: trial.customer, request: request(), principal: trial.principal, now: placed })
    await pool.query('UPDATE subscriptions SET applied_revision_id=target_revision_id,target_revision_id=NULL,revision=revision+1 WHERE customer_id=$1', [trial.customer])
    await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE customer_id=$1", [trial.customer])
    await expect(cancelAtPeriodEnd(pool, { customer_id: trial.customer, by: 'customer', actor: '7', reason: null, now: asked })).rejects.toMatchObject({ code: 'cancel_trial_unsupported', status: 409 })

    const locked = await paidCustomer()
    await pool.query("INSERT INTO free_base_locks(subscription_id,pre_lock_revision_id,period_start,cause) SELECT id,applied_revision_id,renewal_at,'refund' FROM subscriptions WHERE id=$1", [locked.subscription])
    await expect(cancelAtPeriodEnd(pool, customerAsks(locked))).rejects.toMatchObject({ code: 'lock_pending' })

    const suspended = await paidCustomer()
    await suspendSubscription(pool, { subscription_id: suspended.subscription, reason: 'Abuse', actor: 'vendor:7' })
    await expect(cancelAtPeriodEnd(pool, customerAsks(suspended))).rejects.toMatchObject({ code: 'subscription_suspended' })

    const overdue = await paidCustomer()
    await pool.query("UPDATE subscriptions SET state='past_due',revision=revision+1 WHERE id=$1", [overdue.subscription])
    await expect(cancelAtPeriodEnd(pool, customerAsks(overdue))).rejects.toMatchObject({ code: 'subscription_past_due' })

    const ended = await paidCustomer()
    await pool.query("UPDATE subscriptions SET state='cancelled',revision=revision+1 WHERE id=$1", [ended.subscription])
    await expect(cancelAtPeriodEnd(pool, customerAsks(ended))).rejects.toMatchObject({ code: 'subscription_cancelled' })

    const pending = await paidCustomer()
    await freshUsage(pending, asked)
    const quote = await createQuoteForCustomer(pool, { customer_id: pending.customer,
      request: { ...request(), kind: 'change', subscription_id: pending.subscription, requested_users: 5 } }, asked)
    const input = { quote_id: quote.id, expected_subscription_revision: quote.expected_subscription_revision, idempotency_key: randomUUID() }
    await transaction(pool, tx => acceptQuoteOn(tx, input, digestOf(input), quote, pending.principal, asked))
    await expect(cancelAtPeriodEnd(pool, customerAsks(pending))).rejects.toMatchObject({ code: 'subscription_change_pending' })
  })

  it('refuses a paid change while cancelled and accepts it again after resuming', async () => {
    const f = await paidCustomer()
    await cancelAtPeriodEnd(pool, customerAsks(f))
    await freshUsage(f, asked)
    const quote = await createQuoteForCustomer(pool, { customer_id: f.customer,
      request: { ...request(), kind: 'change', subscription_id: f.subscription, requested_users: 5 } }, asked)
    const input = { quote_id: quote.id, expected_subscription_revision: quote.expected_subscription_revision, idempotency_key: randomUUID() }
    await expect(transaction(pool, tx => acceptQuoteOn(tx, input, digestOf(input), quote, f.principal, asked))).rejects.toMatchObject({ code: 'subscription_cancelling', status: 409 })
    await resumeCancelled(pool, customerAsks(f))
    const fresh = await createQuoteForCustomer(pool, { customer_id: f.customer,
      request: { ...request(), kind: 'change', subscription_id: f.subscription, requested_users: 5 } }, asked)
    const again = { quote_id: fresh.id, expected_subscription_revision: fresh.expected_subscription_revision, idempotency_key: randomUUID() }
    await expect(transaction(pool, tx => acceptQuoteOn(tx, again, digestOf(again), fresh, f.principal, asked))).resolves.toBeTruthy()
  })

  it('lets the vendor cancel and resume on the customer behalf, audited as the vendor', async () => {
    const f = await paidCustomer()
    const view = await cancelAtPeriodEnd(pool, { ...vendor(f), now: asked })
    expect(view.cancellation).toMatchObject({ requested_by: 'vendor', effective_on: f.renewalOn })
    expect(await audits(f.subscription, 'subscription.cancel_requested')).toEqual([{ actor: 'vendor:7', reason: 'Asked by phone', metadata: { by: 'vendor', effective_on: f.renewalOn } }])
    expect((await row(f.subscription)).cancel_reason).toBe('Asked by phone')
    await resumeCancelled(pool, { ...vendor(f), now: asked })
    expect(await audits(f.subscription, 'subscription.cancel_withdrawn')).toMatchObject([{ actor: 'vendor:7' }])
    expect((await row(f.subscription)).cancel_reason).toBeNull()
  })

  it('sends the confirmation, the reminder three days before the end and the resume confirmation once each', async () => {
    const f = await paidCustomer()
    const send = vi.fn(async () => ({ accepted: true, provider_message_id: 'm' }))
    const mail = { send } as unknown as MailAdapter
    const mine = () => (send.mock.calls as unknown as [{ to: string; subject: string; text: string }][]).map(call => call[0]).filter(message => message.to === `${f.customer}@example.test`)
    await cancelAtPeriodEnd(pool, customerAsks(f))
    await sendCancellationNotices(pool, { now: asked, mail, returnOrigin: origin })
    await sendCancellationNotices(pool, { now: asked, mail })
    expect(mine()).toHaveLength(1)
    expect(mine()[0]!.text).toContain('/subscription')
    expect(mine()[0]!.text).toContain(f.renewalOn)
    expect(mine()[0]!.subject).toBe(cancellationNotice({ type: 'cancelled', subscription_id: f.subscription, effective_on: f.renewalOn }, 0).subject)

    const threeDays = new Date(at(f.renewalOn).getTime() - 3 * 86_400_000)
    await sendCancellationNotices(pool, { now: threeDays, mail })
    await sendCancellationNotices(pool, { now: new Date(threeDays.getTime() + 86_400_000), mail })
    expect(mine()).toHaveLength(2)
    expect(mine()[1]!.text).toContain('3 days')

    await resumeCancelled(pool, customerAsks(f))
    await sendCancellationNotices(pool, { now: threeDays, mail })
    await sendCancellationNotices(pool, { now: threeDays, mail })
    expect(mine()).toHaveLength(3)
    expect(mine()[2]!.subject).toBe('استأنفنا اشتراكك | Your subscription is resumed')
    // No reminder for a cancellation that was withdrawn.
    await sendCancellationNotices(pool, { now: new Date(at(f.renewalOn).getTime() - 86_400_000), mail })
    expect(mine()).toHaveLength(3)

    await cancelNow(pool, { subscription_id: f.subscription, actor: 'vendor:7', reason: 'Left', now: threeDays })
    await sendCancellationNotices(pool, { now: threeDays, mail })
    await sendCancellationNotices(pool, { now: threeDays, mail })
    expect(mine()).toHaveLength(4)
    expect(mine()[3]!.subject).toBe('انتهى اشتراكك | Your subscription ended')
    for (const type of ['cancelled', 'ending_soon'] as const) expect(cancellationNotice({ type, subscription_id: f.subscription, effective_on: f.renewalOn }, 3).text).not.toMatch(/free base|القاعدة المجانية/)
  })

  it('tells the tenant the subscription ended and the workspace is read-only, naming the refund when that ended it', () => {
    const notice = (cause: 'period_end' | 'refund') => cancellationNotice({ type: 'ended', cause, subscription_id: 's', effective_on: '2026-12-12' }, 0)
    expect(notice('period_end').text).toContain('read-only')
    expect(notice('period_end').text).not.toContain('refund')
    expect(notice('refund').text).toContain('refund')
  })

  // The verifier's scenarios, round 2.
  const renewalOf = async (subscription: string) => (await pool.query(`SELECT o.*,i.id AS invoice_id,i.total_minor AS invoice_total FROM renewals r JOIN orders o ON o.id=r.order_id
    JOIN invoices i ON i.id=r.invoice_id WHERE r.subscription_id=$1 AND r.status<>'superseded' ORDER BY r.created_at DESC LIMIT 1`, [subscription])).rows[0]
  const due = async (f: Fixture) => {
    const when = at(f.renewalOn)
    await generateRenewals(pool, { now: when, returnOrigin: origin, subscription_id: f.subscription })
    return when
  }
  async function payRenewal(f: Fixture) {
    const order = await renewalOf(f.subscription)
    // A customer pays through the card form; the vendor's hosted link is the one flow these tests can settle by reference.
    await createPaymentAttempt(pool, { order_id: order.id, customer_id: f.customer, adapter, returnOrigin: origin })
    const attempt = (await pool.query("SELECT * FROM payment_attempts WHERE order_id=$1 AND status IN ('created','redirected','pending') ORDER BY created_at DESC LIMIT 1", [order.id])).rows[0]
    adapter.settle(attempt.provider_ref, 'succeeded')
    await handleProviderEvent(pool, { provider: 'simulator', rawBody: adapter.webhookBody(attempt.provider_ref), headers: {}, adapter })
    return { order, attempt }
  }
  /** What the shared worker leaves once a renewal is delivered: the period moved on a month. */
  async function applyRenewal(f: Fixture, orderId: string) {
    await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE id=$1", [orderId])
    await pool.query("UPDATE subscriptions SET renewal_at=renewal_at + interval '1 month',revision=revision+1 WHERE id=$1", [f.subscription])
  }

  it('A: a card payment in flight at cancel is voided at the end, and a late capture is refunded rather than kept', async () => {
    const f = await paidCustomer()
    const when = await due(f)
    const order = await renewalOf(f.subscription)
    await createPaymentAttempt(pool, { order_id: order.id, customer_id: f.customer, adapter, returnOrigin: origin })
    const attempt = (await pool.query('SELECT * FROM payment_attempts WHERE order_id=$1', [order.id])).rows[0]
    await cancelAtPeriodEnd(pool, customerAsks(f, when))
    await endDue(f, when)
    expect((await row(f.subscription)).state).toBe('cancelled')
    expect((await pool.query('SELECT cancelled,automatic_refund FROM orders WHERE id=$1', [order.id])).rows[0]).toEqual({ cancelled: true, automatic_refund: true })
    adapter.settle(attempt.provider_ref, 'succeeded')
    await handleProviderEvent(pool, { provider: 'simulator', rawBody: adapter.webhookBody(attempt.provider_ref), headers: {}, adapter })
    expect((await pool.query('SELECT payment_state FROM orders WHERE id=$1', [order.id])).rows[0].payment_state).toMatch(/refund/)
  })

  it('B: a renewal that is paid but not yet applied cannot be cancelled, and cancelling first then paying never ends a paid period', async () => {
    const paid = await paidCustomer()
    await due(paid)
    const { order } = await payRenewal(paid)
    expect((await pool.query('SELECT payment_state,fulfillment_state FROM orders WHERE id=$1', [order.id])).rows[0]).toMatchObject({ payment_state: 'paid' })
    await expect(cancelAtPeriodEnd(pool, customerAsks(paid))).rejects.toMatchObject({ code: 'renewal_in_progress', status: 409 })
    expect(await getSubscription(pool, paid.customer)).toMatchObject({ cancellable: false })

    // The mirror: the cancel was accepted while the invoice was open, then the invoice was paid before the end.
    const f = await paidCustomer()
    const when = await due(f)
    await cancelAtPeriodEnd(pool, customerAsks(f, when))
    const second = await payRenewal(f)
    await endDue(f, when)
    expect(await row(f.subscription)).toMatchObject({ state: 'active' })
    expect((await row(f.subscription)).cancel_requested_at).not.toBeNull()
    // Once the renewal applies the period moved on, and the cancellation means the end of the period just paid.
    await applyRenewal(f, second.order.id)
    await endDue(f, when)
    expect((await row(f.subscription)).state).toBe('active')
    const next = (await pool.query('SELECT renewal_at::text AS on FROM subscriptions WHERE id=$1', [f.subscription])).rows[0].on as string
    expect((await getSubscription(pool, f.customer)).cancellation?.effective_on).toBe(next)
    await endDue(f, at(next))
    expect((await row(f.subscription)).state).toBe('cancelled')
  })

  it('B2: a bank transfer confirmed after the cancel pays the period and the end waits; after the end it is refused, never paid and ended', async () => {
    // The value date is a Riyadh calendar day (UTC+3): the UTC date is yesterday there between 00:00 and 03:00.
    const today = new Date(Date.now() + 3 * 3_600_000).toISOString().slice(0, 10)
    const before = await paidCustomer()
    const when = await due(before)
    await cancelAtPeriodEnd(pool, customerAsks(before, when))
    const invoice = await renewalOf(before.subscription)
    await confirmBankTransfer(pool, { invoice_id: invoice.invoice_id, operator: 'vendor:7', reference: `TRF-${randomUUID()}`, amount: Number(invoice.invoice_total), value_date: today })
    expect((await pool.query('SELECT payment_state FROM orders WHERE id=$1', [invoice.id])).rows[0].payment_state).toBe('paid')
    await endDue(before, when)
    expect((await row(before.subscription)).state).toBe('active')

    const after = await paidCustomer()
    const day = await due(after)
    await cancelAtPeriodEnd(pool, customerAsks(after, day))
    await endDue(after, day)
    expect((await row(after.subscription)).state).toBe('cancelled')
    const voided = (await pool.query(`SELECT o.*,i.id AS invoice_id,i.total_minor AS invoice_total FROM renewals r JOIN orders o ON o.id=r.order_id JOIN invoices i ON i.id=r.invoice_id WHERE r.subscription_id=$1`, [after.subscription])).rows[0]
    await expect(confirmBankTransfer(pool, { invoice_id: voided.invoice_id, operator: 'vendor:7', reference: `TRF-${randomUUID()}`, amount: Number(voided.invoice_total), value_date: today }))
      .rejects.toMatchObject({ status: 409 })
    expect((await pool.query('SELECT payment_state FROM orders WHERE id=$1', [voided.id])).rows[0].payment_state).not.toBe('paid')
  })

  it('C: the scheduler down for two days still ends the subscription, and C2: a late resume before the end renews normally', async () => {
    const f = await paidCustomer()
    await cancelAtPeriodEnd(pool, customerAsks(f))
    const late = new Date(at(f.renewalOn).getTime() + 2 * 86_400_000)
    await endDue(f, late)
    expect(await row(f.subscription)).toMatchObject({ state: 'cancelled', cancel_requested_at: null })

    const g = await paidCustomer()
    await cancelAtPeriodEnd(pool, customerAsks(g))
    const afterDate = new Date(at(g.renewalOn).getTime() + 86_400_000)
    await resumeCancelled(pool, customerAsks(g, afterDate))
    const renewals = await generateRenewals(pool, { now: afterDate, returnOrigin: origin, subscription_id: g.subscription })
    expect(renewals).toHaveLength(1)
    await endDue(g, afterDate)
    expect((await row(g.subscription)).state).toBe('active')
  })

  it('D: an ended subscription is never offered as a trial reopen', async () => {
    const f = await paidCustomer()
    await pool.query("UPDATE subscriptions SET trial_outcome='free_base',revision=revision+1 WHERE id=$1", [f.subscription])
    await cancelNow(pool, { subscription_id: f.subscription, actor: 'vendor:7', reason: 'Left', now: asked })
    const sub = await row(f.subscription)
    expect(sub.trial_outcome).toBe('free_base')
    expect((await getSubscription(pool, f.customer)).trial_reopenable).toBe(false)
    expect(await settledTrialReopenSource(pool, sub)).toBeNull()
    await expect(trialEndPreview(pool, f.customer)).rejects.toMatchObject({ code: 'trial_not_active', status: 404 })
  })

  it('E: a refund before the cancelled period ends, ends it at once', async () => {
    const f = await paidCustomer()
    await cancelAtPeriodEnd(pool, customerAsks(f))
    await transaction(pool, async client => endSubscriptionOn(client, (await client.query('SELECT * FROM subscriptions WHERE id=$1 FOR UPDATE', [f.subscription])).rows[0],
      { cause: 'refund', by: 'vendor', actor: 'vendor:7', reason: 'Refunded', now: new Date(asked.getTime() + 86_400_000) }))
    expect(await row(f.subscription)).toMatchObject({ state: 'cancelled', cancel_requested_at: null })
    await endDue(f, at(f.renewalOn))
    expect(await audits(f.subscription, 'subscription.cancellation_effective')).toHaveLength(1)
    expect((await pool.query('SELECT 1 FROM renewals WHERE subscription_id=$1', [f.subscription])).rowCount).toBe(0)
  })

  it('F: the subscription and invoice views show the database dates in any server timezone', async () => {
    const f = await paidCustomer()
    const view = await getSubscription(pool, f.customer)
    expect(view.renewal_at).toBe(f.renewalOn)
    await cancelAtPeriodEnd(pool, customerAsks(f))
    const cancelled = await getSubscription(pool, f.customer)
    expect(cancelled.cancellation?.effective_on).toBe(cancelled.renewal_at)
    await due(f)
    const invoices = await listInvoices(pool, { customer_id: f.customer })
    const period = (await pool.query('SELECT period_start::text AS a,period_end::text AS b FROM invoices WHERE id=$1', [invoices.items[0]!.id])).rows[0]
    expect([invoices.items[0]!.period_start, invoices.items[0]!.period_end]).toEqual([period.a, period.b])
  })

  it('applies migration 56: the cancellation columns and the cancelled lock cause', async () => {
    expect((await pool.query('SELECT 1 FROM schema_migrations WHERE version=56')).rowCount).toBe(1)
    const f = await paidCustomer()
    await expect(pool.query("UPDATE subscriptions SET cancel_requested_at=now(),revision=revision+1 WHERE id=$1", [f.subscription])).rejects.toMatchObject({ constraint: 'subscriptions_cancel_request_check' })
    await expect(pool.query("UPDATE subscriptions SET cancel_requested_at=now(),cancel_requested_by='tenant',revision=revision+1 WHERE id=$1", [f.subscription])).rejects.toBeTruthy()
    await expect(pool.query("INSERT INTO free_base_locks(subscription_id,pre_lock_revision_id,period_start,cause) SELECT id,applied_revision_id,renewal_at,'bogus' FROM subscriptions WHERE id=$1", [f.subscription])).rejects.toMatchObject({ constraint: 'free_base_locks_cause_check' })
    await pool.query("INSERT INTO free_base_locks(subscription_id,pre_lock_revision_id,period_start,cause) SELECT id,applied_revision_id,renewal_at,'cancelled' FROM subscriptions WHERE id=$1", [f.subscription])
    await expect(pool.query("INSERT INTO free_base_locks(subscription_id,pre_lock_revision_id,period_start,cause) SELECT id,applied_revision_id,renewal_at,'trial_end' FROM subscriptions WHERE id=$1 ON CONFLICT(subscription_id) DO UPDATE SET cause='trial_end'", [f.subscription]))
      .rejects.toMatchObject({ constraint: 'free_base_locks_trial_ended_check' })
  })
})
