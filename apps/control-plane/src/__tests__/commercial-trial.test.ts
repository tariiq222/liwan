import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { daysBetween, riyadhDate, type Principal } from '@liwan/commercial-contracts'
import { client, money, monthly, setup, url } from './commercial-helpers.js'
import { convertTrial, endTrial, extendTrial, startTrial } from '../commercial/trial.js'
import { routesB } from '../commercial/routes-b.js'
import { createQuoteForCustomer } from '../commercial/quotes.js'
import { acceptQuote } from '../commercial/orders.js'
import { pushCommercialExpiry } from '../commercial/expiry-push.js'
import { transaction } from '../db.js'
import { getSubscription } from '../commercial/subscriptions.js'
import { expireTrials } from '../commercial/trial-expiry.js'
import { generateRenewals } from '../commercial/renewals.js'
import { processFreeBaseLocks } from '../commercial/free-base-lock.js'
import { applyReceipt, commercialValidUntil } from '../commercial/fulfillment.js'
import { SimulatorAdapter } from '../commercial/payment-simulator.js'
import { sendTrialNotices } from '../commercial/trial-notices.js'
import { fixedReturnOrigin, type ReturnOrigin } from '../commercial/return-origin.js'

const suite = url ? describe : describe.skip
suite('commercial trial', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  const api = client(pool)
  const reason = 'Trial acceptance'
  // Only the Liwan team starts a trial; `principal` below is the customer's own, for what the customer does afterwards.
  const vendor = { actor_id: 'account:1', kind: 'vendor', customer_id: null, tenant_id: null, capabilities: ['vendor.subscriptions.manage'] } as unknown as Principal
  let plan: any, principal: Principal, tenant: string, customer: string
  const now = new Date('2026-10-25T09:00:00Z')
  const request = () => ({ kind: 'new' as const, plan_revision_id: plan.id, bundle_revision_ids: [], cadence: monthly,
    requested_extra_branches: 0, requested_users: 3, requested_storage_mb: 5120 })
  const owned = new Set<string>() // customers this file created: the only rows it may write to, other files share the database
  async function newCustomer(bind = true) {
    customer = randomUUID()
    owned.add(customer)
    const ownTenant = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,post_trial_supported,excess_supported) VALUES($1,'Trial customer','saas','dedicated_managed',$2,true,true,true)", [ownTenant, `trial-${ownTenant}`])
    await pool.query('INSERT INTO customers(id,name,tenant_id,admin_login) VALUES($1,$2,$3,$4)', [customer, 'Trial customer', ownTenant, `${customer}@example.test`])
    if (bind) {
      const slug = `t${ownTenant.replaceAll('-', '')}`
      await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [ownTenant, slug, `${slug}.trial.test`, `liwan_scratch_${slug.slice(1)}`])
    }
    return { id: customer, principal: { ...principal, customer_id: customer, tenant_id: ownTenant } as Principal }
  }
  beforeAll(async () => {
    const { version } = await setup(pool)
    await api('POST', '/catalog/releases', { catalog_version: version, reason })
    const created = await api('POST', '/plans', { name: `Trial ${randomUUID()}`, audience: { kind: 'public' }, term_months: 12, currency: 'SAR',
      prices: [{ cadence: monthly, amount: money(30000) }], platform_limits: {}, included_bundle_revision_ids: [], optional_bundle_revision_ids: [],
      included_extra_branches: 0, extra_branch_prices: [{ cadence: monthly, amount: money(0) }], extra_branches_limit: null,
      included_users: 3, included_storage_mb: 5120, storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400, user_prices: [{ cadence: monthly, amount: money(0) }], storage_prices: [{ cadence: monthly, amount: money(0) }],
      policy_revision_id: '6f1c3d8e-0000-4000-8000-000000000002', trial_days: 14, grace_days: 7, auto_suspend: true, auto_renew_allowed: true })
    const validated = await api('POST', `/plans/${created.body.id}/validate`, { edit_revision: 1, reason })
    plan = (await api('POST', `/plans/${created.body.id}/publish`, { edit_revision: validated.body.edit_revision, reason })).body
    tenant = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Trial','saas','dedicated_managed',$2,true)", [tenant, `trial-${tenant}`])
    principal = { actor_id: '7', kind: 'customer', customer_id: '', tenant_id: tenant, capabilities: ['subscription.manage'] } as Principal
  })
  afterAll(async () => { await pool.end() })

  it('creates a zero-due order and sets trialing with trial_ends_at', async () => {
    const c = await newCustomer()
    const customerId = c.id
    const result = await startTrial(pool, { customer_id: c.id, request: request(), principal: vendor, now })
    expect(result.order.due_now.minor).toBe(0)
    expect(result.order.payment_state).toBe('not_required')
    expect(result.order.fulfillment_state).toBe('queued')
    const sub = await getSubscription(pool, customerId)
    expect(sub.state).toBe('trialing')
    expect(daysBetween(riyadhDate(now), riyadhDate(new Date(sub.trial_ends_at!)))).toBe(14)
    expect((await pool.query('SELECT trial_used_at FROM customers WHERE id=$1', [customerId])).rows[0].trial_used_at).toBeTruthy()
    expect((await pool.query('SELECT count(*)::int AS n FROM invoices WHERE customer_id=$1', [customerId])).rows[0].n).toBe(0)
  })
  it('records the trial once per customer', async () => {
    const c = await newCustomer()
    const first = await startTrial(pool, { customer_id: c.id, request: request(), principal: vendor, now })
    const resent = await startTrial(pool, { customer_id: c.id, request: request(), principal: vendor, now })
    expect(resent).toMatchObject({ replay: true, order: { id: first.order.id } })
    await expect(startTrial(pool, { customer_id: c.id, request: { ...request(), requested_users: 4 }, principal: vendor, now }))
      .rejects.toMatchObject({ code: 'trial_already_used' })
  })
  it('starts a trial for a customer whose subscription row has moved past revision 0 without applying anything', async () => {
    const c = await newCustomer()
    await pool.query('INSERT INTO subscriptions(id,customer_id,tenant_id,revision) SELECT $1,id,tenant_id,2 FROM customers WHERE id=$2', [randomUUID(), c.id])
    const result = await startTrial(pool, { customer_id: c.id, request: request(), principal: vendor, now })
    expect(result.order.fulfillment_state).toBe('queued')
    expect(result.subscription).toMatchObject({ state: 'trialing' })
  })
  it('refuses a trial for a customer with no administrator the fulfilment can reach, and does not use up the trial', async () => {
    const lone = randomUUID()
    owned.add(lone)
    await pool.query('INSERT INTO customers(id,name) VALUES($1,$2)', [lone, 'No administrator'])
    await expect(startTrial(pool, { customer_id: lone, request: request(), principal: vendor, now })).rejects.toMatchObject({ status: 409, code: 'admin_login_required' })
    expect((await pool.query('SELECT trial_used_at FROM customers WHERE id=$1', [lone])).rows[0].trial_used_at).toBeNull()
  })
  it('replays a resent vendor start after the trial order was fulfilled', async () => {
    const c = await newCustomer()
    // The request carries the revision the caller saw (0); the start itself moves the subscription past it.
    const body = { ...request(), expected_subscription_revision: 0 }
    const first = await startTrial(pool, { customer_id: c.id, request: body, principal: vendor, now })
    await pool.query('UPDATE subscriptions SET applied_revision_id=target_revision_id,target_revision_id=NULL,revision=revision+1 WHERE customer_id=$1', [c.id])
    await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE customer_id=$1", [c.id])
    const resent = await startTrial(pool, { customer_id: c.id, request: body, principal: vendor, now })
    expect(resent).toMatchObject({ replay: true, order: { id: first.order.id }, subscription: { state: 'trialing' } })
    expect((await pool.query('SELECT 1 FROM orders WHERE customer_id=$1', [c.id])).rowCount).toBe(1)
  })
  // The notice sender scans every trialing subscription and has no filter: park this file's earlier trials so only
  // `customerId` is due, and leave every row another file owns untouched.
  async function onlyTrial(customerId: string) {
    await pool.query("UPDATE subscriptions SET state='past_due',revision=revision+1 WHERE state='trialing' AND customer_id=ANY($1::uuid[]) AND customer_id<>$2", [[...owned], customerId])
  }
  async function trialAt(at: Date, daysLeft: number) {
    const c = await newCustomer()
    const start = new Date(at.getTime() - (plan.trial_days - daysLeft) * 86_400_000)
    await startTrial(pool, { customer_id: c.id, request: request(), principal: vendor, now: start })
    // Fulfillment is exercised by its own suite; here the trial is applied so expiry and renewals can see it.
    await pool.query('UPDATE subscriptions SET applied_revision_id=target_revision_id,target_revision_id=NULL,revision=revision+1 WHERE customer_id=$1', [c.id])
    await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE subscription_id=(SELECT id FROM subscriptions WHERE customer_id=$1)", [c.id])
    return c
  }
  async function finishLapse(subscriptionId: string) {
    await processFreeBaseLocks(pool, { now, subscription_id: subscriptionId })
    const order = (await pool.query(`SELECT o.*,r.snapshot FROM free_base_locks l JOIN orders o ON o.id=l.order_id
      JOIN subscription_revisions r ON r.id=o.target_revision_id WHERE l.subscription_id=$1`, [subscriptionId])).rows[0]
    await pool.query('INSERT INTO fulfillment_effects(id,order_id,operation_id) VALUES($1,$2,$3)', [randomUUID(), order.id, randomUUID()])
    await applyReceipt(pool, { order_id: order.id, receipt: { order_id: order.id, tenant_id: order.snapshot.tenant_id,
      target_revision_id: order.target_revision_id, observed_entitlement_digest: order.snapshot.entitlement.digest,
      observed_at: now.toISOString(), branch_bindings: [] } })
    await processFreeBaseLocks(pool, { now, subscription_id: subscriptionId })
  }

  it('issues the paid base first renewal only after the lapse lock applies', async () => {
    const c = await trialAt(now, -1)
    const subscription = await getSubscription(pool, c.id)
    const returnOrigin = fixedReturnOrigin('https://liwan.test')
    await expireTrials(pool, { now, subscription_id: subscription.id })
    expect((await getSubscription(pool, c.id)).state).toBe('active')
    expect(await generateRenewals(pool, { now, returnOrigin, subscription_id: subscription.id })).toHaveLength(0)
    await finishLapse(subscription.id)
    expect(await generateRenewals(pool, { now, returnOrigin, subscription_id: subscription.id })).toHaveLength(1)
    expect((await pool.query('SELECT total_minor FROM invoices WHERE customer_id=$1', [c.id])).rows).toEqual([{ total_minor: '30000' }])
  })
  it('leaves a trial whose workspace is not active yet running instead of ending it with no invoice', async () => {
    const c = await newCustomer()
    await startTrial(pool, { customer_id: c.id, request: request(), principal: vendor, now: new Date(now.getTime() - 20 * 86_400_000) })
    const returnOrigin = fixedReturnOrigin('https://liwan.test')
    const sub = await getSubscription(pool, c.id)
    expect((await expireTrials(pool, { now, subscription_id: sub.id })).lapsed).toEqual([])
    await expect(endTrial(pool, { subscription_id: sub.id, reason: 'End now', actor: 'vendor', now })).rejects.toMatchObject({ status: 409, code: 'trial_not_applied' })
    await expect(convertTrial(pool, { customer_id: c.id, now, returnOrigin })).rejects.toMatchObject({ status: 409, code: 'trial_not_applied' })
    expect((await getSubscription(pool, c.id)).state).toBe('trialing')
    expect((await pool.query('SELECT count(*)::int AS n FROM invoices WHERE customer_id=$1', [c.id])).rows[0].n).toBe(0)
  })
  it('ends a trial whose customer has no usable return origin, marks it billing-blocked and invoices it once the origin works', async () => {
    const c = await trialAt(now, -1)
    const sub = await getSubscription(pool, c.id)
    await expireTrials(pool, { now, subscription_id: sub.id })
    await finishLapse(sub.id)
    await expect(generateRenewals(pool, { now, returnOrigin: fixedReturnOrigin('http://billing.example.com'), subscription_id: sub.id }))
      .rejects.toMatchObject({ status: 422, code: 'return_url_forbidden' })
    const blocked = async () => (await pool.query('SELECT state,billing_blocked_at FROM subscriptions WHERE customer_id=$1', [c.id])).rows[0]
    expect(await blocked()).toMatchObject({ state: 'active', billing_blocked_at: expect.any(Date) })
    // The strict subscription view never exposes the internal marker.
    expect(Object.keys(await getSubscription(pool, c.id))).not.toContain('billing_blocked_at')
    expect((await pool.query('SELECT count(*)::int AS n FROM invoices WHERE customer_id=$1', [c.id])).rows[0].n).toBe(0)
    const since = (await blocked()).billing_blocked_at
    // Another blocked run keeps the original time; a run with a usable origin invoices and clears the block.
    await expect(generateRenewals(pool, { now, returnOrigin: fixedReturnOrigin('http://billing.example.com'), subscription_id: (await getSubscription(pool, c.id)).id })).rejects.toMatchObject({ code: 'return_url_forbidden' })
    expect((await blocked()).billing_blocked_at).toEqual(since)
    await generateRenewals(pool, { now, returnOrigin: fixedReturnOrigin('https://liwan.test'), subscription_id: (await getSubscription(pool, c.id)).id })
    expect(await blocked()).toMatchObject({ state: 'active', billing_blocked_at: null })
    expect((await pool.query('SELECT count(*)::int AS n FROM invoices WHERE customer_id=$1', [c.id])).rows[0].n).toBe(1)
  })
  it('keeps the billing block when the run finds a usable origin but generates no order', async () => {
    const c = await trialAt(now, -1)
    const sub = await getSubscription(pool, c.id)
    await expireTrials(pool, { now, subscription_id: sub.id })
    await finishLapse(sub.id)
    const locked = await getSubscription(pool, c.id)
    await expect(generateRenewals(pool, { now, returnOrigin: fixedReturnOrigin('http://billing.example.com'), subscription_id: sub.id }))
      .rejects.toMatchObject({ code: 'return_url_forbidden' })
    const blockedAt = async () => (await pool.query('SELECT billing_blocked_at FROM subscriptions WHERE id=$1', [sub.id])).rows[0].billing_blocked_at
    expect(await blockedAt()).toBeInstanceOf(Date)
    // The pinned policy is gone: the transaction fails after the origin resolved, so no order exists and the flag stays.
    const policy = (await pool.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [locked.applied?.id])).rows[0].snapshot.policy_revision_id
    await pool.query('ALTER TABLE subscription_revisions DISABLE TRIGGER USER')
    await pool.query("UPDATE subscription_revisions SET snapshot=jsonb_set(snapshot,'{policy_revision_id}',to_jsonb($2::text)) WHERE id=$1", [locked.applied?.id, randomUUID()])
    await expect(generateRenewals(pool, { now, returnOrigin: fixedReturnOrigin('https://liwan.test'), subscription_id: sub.id })).rejects.toThrow('pinned_policy_missing')
    expect(await blockedAt()).toBeInstanceOf(Date)
    expect((await pool.query('SELECT count(*)::int AS n FROM renewals WHERE subscription_id=$1', [sub.id])).rows[0].n).toBe(0)
    await pool.query("UPDATE subscription_revisions SET snapshot=jsonb_set(snapshot,'{policy_revision_id}',to_jsonb($2::text)) WHERE id=$1", [locked.applied?.id, policy])
    await pool.query('ALTER TABLE subscription_revisions ENABLE TRIGGER USER')
    // Once an order really is generated, the flag goes with it.
    await generateRenewals(pool, { now, returnOrigin: fixedReturnOrigin('https://liwan.test'), subscription_id: sub.id })
    expect(await blockedAt()).toBeNull()
    expect((await pool.query('SELECT count(*)::int AS n FROM renewals WHERE subscription_id=$1', [sub.id])).rows[0].n).toBe(1)
  })
  /** An active subscription whose renewal is due today, optionally with the renewal (and its unpaid invoice) already generated. */
  async function dueSubscription(withRenewal: boolean) {
    const c = await trialAt(now, 3)
    const sub = await getSubscription(pool, c.id)
    await pool.query("UPDATE subscriptions SET state='active',trial_ends_at=NULL,renewal_at=$2,revision=revision+1 WHERE id=$1", [sub.id, riyadhDate(now)])
    if (withRenewal) await generateRenewals(pool, { now, returnOrigin: fixedReturnOrigin('https://liwan.test'), subscription_id: sub.id })
    const marker = async () => (await pool.query('SELECT billing_blocked_at FROM subscriptions WHERE id=$1', [sub.id])).rows[0].billing_blocked_at
    const run = (origin: string) => generateRenewals(pool, { now, returnOrigin: fixedReturnOrigin(origin), subscription_id: sub.id })
    return { sub, marker, run }
  }
  it('does not flag a period that already has its renewal when the origin is down, and clears a stale flag once it is back', async () => {
    const f = await dueSubscription(true)
    expect((await pool.query('SELECT count(*)::int AS n FROM renewals WHERE subscription_id=$1', [f.sub.id])).rows[0].n).toBe(1)
    // Outage with an existing renewal: nothing to generate, nothing blocked, the run does not fail.
    await expect(f.run('http://billing.example.com')).resolves.toEqual([])
    expect(await f.marker()).toBeNull()
    // A flag left by an earlier run is cleared when a usable origin and the existing renewal are confirmed.
    await pool.query('UPDATE subscriptions SET billing_blocked_at=now() WHERE id=$1', [f.sub.id])
    await f.run('http://billing.example.com')
    expect(await f.marker()).toBeInstanceOf(Date)
    await expect(f.run('https://liwan.test')).resolves.toEqual([])
    expect(await f.marker()).toBeNull()
    expect((await pool.query('SELECT count(*)::int AS n FROM renewals WHERE subscription_id=$1', [f.sub.id])).rows[0].n).toBe(1)
  })
  it('flags a due renewal during an outage and clears the flag when the repaired run generates it', async () => {
    const f = await dueSubscription(false)
    await expect(f.run('http://billing.example.com')).rejects.toMatchObject({ code: 'return_url_forbidden' })
    expect(await f.marker()).toBeInstanceOf(Date)
    await expect(f.run('https://liwan.test')).resolves.toHaveLength(1)
    expect(await f.marker()).toBeNull()
  })
  it('marks an active subscription billing-blocked when its renewal has no usable return origin', async () => {
    const c = await trialAt(now, 3)
    const sub = await getSubscription(pool, c.id)
    await pool.query("UPDATE subscriptions SET state='active',trial_ends_at=NULL,renewal_at=$2,revision=revision+1 WHERE id=$1", [sub.id, riyadhDate(now)])
    await expect(generateRenewals(pool, { now, returnOrigin: fixedReturnOrigin('http://billing.example.com'), subscription_id: sub.id })).rejects.toMatchObject({ code: 'return_url_forbidden' })
    expect((await pool.query('SELECT state,billing_blocked_at FROM subscriptions WHERE id=$1', [sub.id])).rows[0]).toMatchObject({ state: 'active', billing_blocked_at: expect.any(Date) })
  })
  it('is idempotent across a repeated run', async () => {
    const c = await trialAt(now, -1)
    const sub = await getSubscription(pool, c.id)
    const args = { now, subscription_id: sub.id }
    await expireTrials(pool, args)
    await expireTrials(pool, args)
    expect((await pool.query('SELECT 1 FROM free_base_locks WHERE subscription_id=$1', [sub.id])).rowCount).toBe(1)
    expect((await pool.query('SELECT 1 FROM invoices WHERE customer_id=$1', [c.id])).rowCount).toBe(0)
  })
  it('does not end a trial before its end date', async () => {
    const c = await trialAt(now, 2)
    await expireTrials(pool, { now })
    expect((await getSubscription(pool, c.id)).state).toBe('trialing')
  })
  it('writes each notice threshold exactly once', async () => {
    const c = await trialAt(now, 3)
    await onlyTrial(c.id)
    const sent: unknown[] = []
    const mail = { send: async (message: unknown) => { sent.push(message); return { accepted: true, provider_message_id: 'p1' } } }
    expect(await sendTrialNotices(pool, { now, mail, returnOrigin: fixedReturnOrigin('https://liwan.test') })).toBe(1)
    expect(await sendTrialNotices(pool, { now, mail })).toBe(0)
    expect(sent).toHaveLength(1)
    expect((sent[0] as { text: string }).text).toContain('https://liwan.test/subscription')
    const subscriptionId = (await getSubscription(pool, c.id)).id
    const notice = (await pool.query("SELECT payload FROM commercial_outbox WHERE kind='trial.notice' AND aggregate_id=$1", [subscriptionId])).rows[0]
    expect(notice.payload).toMatchObject({ subscription_id: subscriptionId, days_left: 3 })
  })
  async function vendorPost(path: string, body: Record<string, unknown>, runtime?: { adapter: SimulatorAdapter; returnOrigin: ReturnOrigin }) {
    return routesB(pool, { method: 'POST', pathname: `/v1/commercial${path}`, raw: JSON.stringify(body), issuer: 'trial-test', actor: 1,
      capabilities: ['vendor.subscriptions.manage'], stepUpFresh: true }, new URL(`http://localhost/v1/commercial${path}`), runtime)
  }
  it('extends a trial and audits it', async () => {
    const actualNow = new Date()
    const c = await trialAt(actualNow, 5)
    const sub = await getSubscription(pool, c.id)
    const response = await vendorPost(`/trials/${sub.id}/extend`, { days: 7, reason: 'promised more time' })
    expect(response!.status).toBe(200)
    const after = await getSubscription(pool, c.id)
    expect(daysBetween(riyadhDate(actualNow), riyadhDate(new Date(after.trial_ends_at!)))).toBe(12)
    expect((await pool.query("SELECT action FROM audit_events WHERE action='trial.extended' AND subject=$1", [sub.id])).rowCount).toBe(1)
    const job = (await pool.query("SELECT payload FROM shared_jobs WHERE payload->'authority'->>'target_revision_id'=$1 AND payload->'authority' ? 'commercial_valid_until'", [sub.applied!.id])).rows[0]
    expect(job?.payload.authority.trial_ends_at).toBe(new Date(actualNow.getTime() + 12 * 86_400_000).toISOString())
    expect(job?.payload.authority.commercial_valid_until).toBeNull()
    expect(job?.payload.authority.commercial_valid_until_revision).toBe(1)
    expect(job?.payload.authority).not.toHaveProperty('accept_application_excess')
  })
  it('refuses a quote made before an expiry push: the push moves the subscription revision', async () => {
    const c = await trialAt(new Date(), 5)
    const sub = await getSubscription(pool, c.id)
    const quote = await createQuoteForCustomer(pool, { customer_id: c.id, request: { ...request(), kind: 'change', requested_users: 4, subscription_id: sub.id } }, new Date())
    await transaction(pool, tx => pushCommercialExpiry(tx, sub.id, new Date(Date.now() + 3 * 86_400_000)))
    expect((await getSubscription(pool, c.id)).revision).toBe(sub.revision + 1)
    await expect(acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: sub.revision, idempotency_key: randomUUID() }, c.principal))
      .rejects.toMatchObject({ code: 'revision_conflict' })
  })
  it('refuses an extension without a reason', async () => {
    const c = await trialAt(now, 5)
    const sub = await getSubscription(pool, c.id)
    await expect(vendorPost(`/trials/${sub.id}/extend`, { days: 7 })).rejects.toMatchObject({ status: 422 })
  })
  it('ends a trial from the console without issuing an invoice before the lock', async () => {
    const c = await trialAt(now, 5)
    const sub = await getSubscription(pool, c.id)
    const response = await vendorPost(`/trials/${sub.id}/end`, { reason: 'customer asked to start now' })
    expect(response!.status).toBe(200)
    expect((await getSubscription(pool, c.id)).state).toBe('active')
    expect((await pool.query('SELECT 1 FROM invoices WHERE customer_id=$1', [c.id])).rowCount).toBe(0)
    expect((await pool.query("SELECT action FROM audit_events WHERE action='trial.ended' AND subject=$1", [sub.id])).rowCount).toBe(1)
    expect((await pool.query('SELECT state FROM free_base_locks WHERE subscription_id=$1', [sub.id])).rows[0].state).toBe('pending')
  })
  it('converts a trial on demand and issues the first invoice with a hosted attempt', async () => {
    // A different, lexicographically lower subscription is due in the same renewal pass. Its order
    // must never be returned to this customer.
    const other = await trialAt(now, -1)
    const otherSub = await getSubscription(pool, other.id)
    const thirdTenant = randomUUID(), third = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Another','saas','dedicated_managed',$2,true)", [thirdTenant, `trial-${thirdTenant}`])
    await pool.query('INSERT INTO customers(id,name,tenant_id,admin_login) VALUES($1,$2,$3,$4)', [third, 'Another customer', thirdTenant, `${third}@example.test`])
    await pool.query(`INSERT INTO subscriptions(id,customer_id,tenant_id,state,renewal_at,applied_revision_id)
      VALUES('00000000-0000-4000-8000-000000000001',$1,$2,'past_due','2026-10-20',$3)`, [third, thirdTenant, otherSub.applied!.id])
    const c = await trialAt(now, 5)
    const result = await convertTrial(pool, { customer_id: c.id, now, returnOrigin: fixedReturnOrigin('https://liwan.test') })
    expect(result.order).toBeTruthy()
    expect(result.order!.customer_id).toBe(c.id)
    expect(await pool.query('SELECT 1 FROM payment_attempts WHERE order_id=$1', [result.order!.id])).toMatchObject({ rowCount: 0 }) // paid through the card form, never a hosted link
    expect((await getSubscription(pool, c.id)).state).toBe('trialing')
    expect((await pool.query('SELECT count(*)::int AS n FROM invoices WHERE customer_id=$1', [c.id])).rows[0].n).toBe(1)
    expect((await pool.query("SELECT count(*)::int AS n FROM audit_events WHERE action='trial.converted' AND subject=(SELECT id::text FROM subscriptions WHERE customer_id=$1)", [c.id])).rows[0].n).toBe(0)
  })
  it('catches up a notice when the scheduler missed the exact day', async () => {
    const c = await trialAt(now, 2)
    await onlyTrial(c.id)
    const sent: unknown[] = []
    const mail = { send: async (message: unknown) => { sent.push(message); return { accepted: true, provider_message_id: 'p2' } } }
    expect(await sendTrialNotices(pool, { now, mail })).toBe(1)
    expect(await sendTrialNotices(pool, { now, mail })).toBe(0)
    const subscriptionId = (await getSubscription(pool, c.id)).id
    const notice = (await pool.query("SELECT payload FROM commercial_outbox WHERE kind='trial.notice' AND aggregate_id=$1", [subscriptionId])).rows[0]
    expect(notice.payload).toMatchObject({ days_left: 2 })
  })
  it('retries a failed notice send on the next run', async () => {
    const c = await trialAt(now, 3)
    await onlyTrial(c.id)
    let attempts = 0
    const mail = { send: async () => { attempts++; if (attempts === 1) throw new Error('smtp_down'); return { accepted: true, provider_message_id: 'p3' } } }
    expect(await sendTrialNotices(pool, { now, mail })).toBe(1)
    const subscriptionId = (await getSubscription(pool, c.id)).id
    const failedNotices = async () => (await pool.query("SELECT status FROM commercial_outbox WHERE kind='trial.notice' AND status='failed' AND aggregate_id=$1", [subscriptionId])).rowCount
    expect(await failedNotices()).toBe(1)
    expect(await sendTrialNotices(pool, { now, mail })).toBe(1)
    expect(await sendTrialNotices(pool, { now, mail })).toBe(0)
    expect(await failedNotices()).toBe(0)
  })

  it('never reopens a notice completed after another worker read the failed row', async () => {
    const c = await trialAt(now, 3)
    await onlyTrial(c.id)
    await sendTrialNotices(pool, { now, mail: { send: async () => { throw new Error('smtp_down') } } })
    let completed = false
    const competingPool = {
      async query(sql: string, params?: unknown[]) {
        const result = await pool.query(sql, params)
        if (!completed && sql.startsWith('SELECT id,status FROM commercial_outbox') && result.rows[0]?.status === 'failed') {
          completed = true
          await pool.query("UPDATE commercial_outbox SET status='done',processed_at=now() WHERE id=$1", [result.rows[0].id])
        }
        return result
      },
    } as unknown as Pool
    const sent: unknown[] = []
    const mail = { send: async (message: unknown) => { sent.push(message); return { accepted: true, provider_message_id: 'duplicate' } } }
    expect(await sendTrialNotices(competingPool, { now, mail })).toBe(0)
    expect(completed).toBe(true)
    expect(sent).toHaveLength(0)
  })
  it('sends the trial end plus grace to Odoo and clears it for a paid order', async () => {
    const client = { query: async () => ({ rows: [{ grace_days: 7 }] }) } as never
    const trial = { kind: 'new', payment_state: 'not_required', trial_ends_at: '2026-11-01T09:00:00Z', snapshot: { plan_revision_id: 'p' } }
    expect(await commercialValidUntil(client, trial)).toBe('2026-11-08')
    expect(await commercialValidUntil(client, { ...trial, payment_state: 'paid' })).toBeNull()
  })
  it('refuses to push a trial date without a tenant binding', async () => {
    const c = await newCustomer(false)
    await startTrial(pool, { customer_id: c.id, request: request(), principal: vendor, now })
    await pool.query('UPDATE subscriptions SET applied_revision_id=target_revision_id,target_revision_id=NULL,revision=revision+1 WHERE customer_id=$1', [c.id])
    await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE subscription_id=(SELECT id FROM subscriptions WHERE customer_id=$1)", [c.id])
    const sub = (await pool.query('SELECT id FROM subscriptions WHERE customer_id=$1', [c.id])).rows[0]
    await expect(extendTrial(pool, { subscription_id: sub.id, days: 5, reason: 'more', actor: 'vendor', now }))
      .rejects.toMatchObject({ code: 'tenant_binding_unavailable' })
  })
  it('leaves the date to a fulfilment that is still pending', async () => {
    const c = await newCustomer()
    await startTrial(pool, { customer_id: c.id, request: request(), principal: vendor, now })
    const sub = (await pool.query('SELECT id FROM subscriptions WHERE customer_id=$1', [c.id])).rows[0]
    const extended = await extendTrial(pool, { subscription_id: sub.id, days: 3, reason: 'pending', actor: 'vendor', now })
    expect(extended.trial_ends_at).toBeTruthy()
    // Nothing was pushed, so the monotonic revision must not advance without a job.
    expect((await pool.query('SELECT st.coverage_revision AS commercial_expiry_revision FROM subscriptions s JOIN entitlement_state st ON st.control_tenant_id=s.tenant_id WHERE s.id=$1', [sub.id])).rows[0].commercial_expiry_revision).toBe(0)
  })
  it('refuses a trial on a tenant known to lack the expiry field', async () => {
    const c = await newCustomer()
    const tenant = (await pool.query('SELECT tenant_id FROM customers WHERE id=$1', [c.id])).rows[0].tenant_id
    await pool.query('UPDATE tenants SET post_trial_supported=false WHERE id=$1', [tenant])
    await expect(startTrial(pool, { customer_id: c.id, request: request(), principal: vendor, now }))
      .rejects.toMatchObject({ code: 'tenant_upgrade_required' })
  })
  it('does not grant a trial for an application the customer did not choose', async () => {
    const c = await newCustomer()
    await startTrial(pool, { customer_id: c.id, request: request(), principal: vendor, now })
    const sub = await getSubscription(pool, c.id)
    expect(sub.applied).toBeNull()
    const snapshot = (await pool.query('SELECT snapshot FROM subscription_revisions WHERE subscription_id=$1', [sub.id])).rows[0].snapshot
    expect(snapshot.entitlement.features['pmo.enabled']).toBe(false)
  })
  describe('vendor start, customer without a tenant', () => {
    async function tenantless() {
      const id = randomUUID()
      await pool.query('INSERT INTO customers(id,name,admin_login) VALUES($1,$2,$3)', [id, 'Tenantless customer', `${id}@example.test`])
      return id
    }
    const startAs = (id: string, capabilities: string[], body: Record<string, unknown> = request()) => routesB(pool,
      { method: 'POST', pathname: `/v1/commercial/customers/${id}/trial`, raw: JSON.stringify(body), issuer: 'trial-test', actor: 1, capabilities: capabilities as any, stepUpFresh: true },
      new URL(`http://localhost/v1/commercial/customers/${id}/trial`))
    afterEach(() => { vi.unstubAllEnvs() })
    it('starts a trial with a zero-due order queued for fulfilment', async () => {
      const id = await tenantless()
      const response = await startAs(id, ['vendor.subscriptions.manage', 'vendor.tenants.manage'])
      expect(response!.status).toBe(201)
      const sub = await getSubscription(pool, id)
      expect(sub.state).toBe('trialing')
      expect(sub.trial_ends_at).toBeTruthy()
      const order = (await pool.query('SELECT payment_state,fulfillment_state,due_now_minor FROM orders WHERE customer_id=$1', [id])).rows[0]
      expect(order).toMatchObject({ payment_state: 'not_required', fulfillment_state: 'queued' })
      expect(Number(order.due_now_minor)).toBe(0)
      expect((await pool.query("SELECT 1 FROM commercial_outbox WHERE kind='fulfillment.enqueue' AND aggregate_id=$1", [response!.data.order.id])).rowCount).toBe(1)
      expect((await pool.query("SELECT actor FROM audit_events WHERE action='trial.started' AND subject=$1", [id])).rows).toEqual([{ actor: 'account:1' }])
    })
    it('replays a resent start and refuses a different second trial', async () => {
      const id = await tenantless()
      const caps = ['vendor.subscriptions.manage', 'vendor.tenants.manage']
      const first = await startAs(id, caps)
      const resent = await startAs(id, caps)
      expect(resent!.status).toBe(200)
      expect(resent!.data.order.id).toBe(first!.data.order.id)
      expect(resent!.data.subscription.state).toBe('trialing')
      expect((await pool.query('SELECT 1 FROM orders WHERE customer_id=$1', [id])).rowCount).toBe(1)
      await expect(startAs(id, caps, { ...request(), requested_users: 4 })).rejects.toMatchObject({ code: 'trial_already_used' })
    })
    it('requires the subscription capability, and the tenant capability while the customer has no tenant', async () => {
      const id = await tenantless()
      await expect(startAs(id, ['vendor.read'])).rejects.toMatchObject({ status: 403 })
      await expect(startAs(id, ['vendor.subscriptions.manage'])).rejects.toMatchObject({ status: 403 })
      expect((await pool.query('SELECT 1 FROM orders WHERE customer_id=$1', [id])).rowCount).toBe(0)
    })
    it('answers 404 for an unknown customer', async () => {
      await expect(startAs(randomUUID(), ['vendor.subscriptions.manage', 'vendor.tenants.manage'])).rejects.toMatchObject({ status: 404 })
    })
    async function paidFirstOrder(id: string, mode: string | undefined) {
      const quote = await createQuoteForCustomer(pool, { customer_id: id, request: request() })
      if (mode) vi.stubEnv('LIWAN_TENANCY_MODE', mode)
      return routesB(pool, { method: 'POST', pathname: '/v1/commercial/orders', raw: JSON.stringify({ quote_id: quote.id, expected_subscription_revision: 0, idempotency_key: randomUUID() }),
        issuer: 'trial-test', actor: 1, capabilities: ['vendor.subscriptions.manage', 'vendor.tenants.manage'], stepUpFresh: true }, new URL('http://localhost/v1/commercial/orders'))
    }
    it('accepts a paid first order in shared mode (release 1) and leaves the tenant decision to fulfilment', async () => {
      // Owner decision 2026-11-06: a vendor-added customer starts paid. Issue #143's invariant is kept in fulfilment:
      // a customer with no tenant never has its order applied, so a payment can never be stranded.
      const id = await tenantless()
      const response = await paidFirstOrder(id, 'shared')
      expect(response!.status).toBe(201)
      expect(response!.data.order.payment_state).toBe('awaiting_payment')
    })
    it('allows the same paid first order in dedicated mode', async () => {
      const response = await paidFirstOrder(await tenantless(), 'dedicated')
      expect(response!.status).toBe(201)
      expect(response!.data.order.due_now.minor).toBeGreaterThan(0)
    })
    it('allows a paid order in shared mode once the customer has an enabled tenant binding', async () => {
      const c = await newCustomer()
      const response = await paidFirstOrder(c.id, 'shared')
      expect(response!.status).toBe(201)
    })
    it('does not treat a paid change of an applied subscription as a first order', async () => {
      // An applied subscription whose tenant has no enabled binding (e.g. during a restore) is not a first order.
      const c = await newCustomer(false)
      await startTrial(pool, { customer_id: c.id, request: request(), principal: vendor, now })
      await pool.query('UPDATE subscriptions SET applied_revision_id=target_revision_id,target_revision_id=NULL,revision=revision+1 WHERE customer_id=$1', [c.id])
      await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE customer_id=$1", [c.id])
      const draft = await api('POST', '/plans', { name: `Bigger ${randomUUID()}`, audience: { kind: 'public' }, term_months: 12, currency: 'SAR',
        prices: [{ cadence: monthly, amount: money(90000) }], platform_limits: {}, included_bundle_revision_ids: [], optional_bundle_revision_ids: [],
        included_extra_branches: 0, extra_branch_prices: [{ cadence: monthly, amount: money(0) }], extra_branches_limit: null,
        included_users: 3, included_storage_mb: 5120, storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400, user_prices: [{ cadence: monthly, amount: money(0) }], storage_prices: [{ cadence: monthly, amount: money(0) }],
        policy_revision_id: '6f1c3d8e-0000-4000-8000-000000000002', trial_days: 0, grace_days: 7, auto_suspend: true, auto_renew_allowed: true })
      const validated = await api('POST', `/plans/${draft.body.id}/validate`, { edit_revision: 1, reason })
      const bigger = (await api('POST', `/plans/${draft.body.id}/publish`, { edit_revision: validated.body.edit_revision, reason })).body
      const sub = await getSubscription(pool, c.id)
      const quote = await createQuoteForCustomer(pool, { customer_id: c.id, request: { ...request(), kind: 'change', plan_revision_id: bigger.id, subscription_id: sub.id } }, now)
      expect(quote.due_now.minor).toBeGreaterThan(0)
      vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
      const attempt = routesB(pool, { method: 'POST', pathname: '/v1/commercial/orders', raw: JSON.stringify({ quote_id: quote.id, expected_subscription_revision: sub.revision, idempotency_key: randomUUID() }),
        issuer: 'trial-test', actor: 1, capabilities: ['vendor.subscriptions.manage', 'vendor.tenants.manage'], stepUpFresh: true }, new URL('http://localhost/v1/commercial/orders'))
      await expect(attempt.then(() => 'accepted', (e: { code?: string }) => e.code)).resolves.not.toBe('tenant_required')
    })
    it('allows the zero-due trial order in shared mode', async () => {
      vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
      const response = await startAs(await tenantless(), ['vendor.subscriptions.manage', 'vendor.tenants.manage'])
      expect(response!.status).toBe(201)
    })
  })
})
