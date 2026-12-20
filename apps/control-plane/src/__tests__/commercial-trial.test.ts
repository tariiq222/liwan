import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { daysBetween, riyadhDate, type Agreement, type AgreementTerms } from '@liwan/commercial-contracts'
import { url } from './commercial-helpers.js'
import { dealDesk, type DealDesk } from './helpers/agreements.js'
import { approveAgreement, issueAgreement } from '../commercial/agreements.js'
import { extendTrial } from '../commercial/trial.js'
import { routesB } from '../commercial/routes-b.js'
import { getSubscription } from '../commercial/subscriptions.js'
import { expireTrials } from '../commercial/trial-expiry.js'
import { generateRenewals } from '../commercial/renewals.js'
import { sendTrialNotices } from '../commercial/trial-notices.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'

const suite = url ? describe : describe.skip
suite('commercial trial', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  let desk: DealDesk, customer: string
  const now = new Date('2026-10-25T09:00:00Z')
  /** A 14-day trial of 300.00 a month. */
  const TRIAL_DAYS = 14, trial: Partial<AgreementTerms> = { recurring_minor: 30000, trial_days: TRIAL_DAYS }
  const start = (id: string, at = now) => desk.sell(id, trial, { now: at })
  const owned = new Set<string>() // customers this file created: the only rows it may write to, other files share the database
  async function newCustomer() {
    customer = randomUUID()
    owned.add(customer)
    const ownTenant = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Trial customer','saas','dedicated_managed',$2,true)", [ownTenant, `trial-${ownTenant}`])
    await pool.query('INSERT INTO customers(id,name,tenant_id,admin_login) VALUES($1,$2,$3,$4)', [customer, 'Trial customer', ownTenant, `${customer}@example.test`])
    const slug = `t${ownTenant.replaceAll('-', '')}`
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [ownTenant, slug, `${slug}.trial.test`, `liwan_scratch_${slug.slice(1)}`])
    return { id: customer }
  }
  beforeAll(async () => { desk = await dealDesk(pool) })
  afterAll(async () => { await pool.end() })

  it('creates a zero-due order and sets trialing with trial_ends_at', async () => {
    const c = await newCustomer()
    const customerId = c.id
    const result = await start(c.id)
    expect(result.order.due_now.minor).toBe(0)
    expect(result.order.payment_state).toBe('not_required')
    expect(result.order.fulfillment_state).toBe('queued')
    const sub = await getSubscription(pool, customerId)
    expect(sub.state).toBe('trialing')
    expect(daysBetween(riyadhDate(now), riyadhDate(new Date(sub.trial_ends_at!)))).toBe(14)
    expect((await pool.query('SELECT count(*)::int AS n FROM invoices WHERE customer_id=$1', [customerId])).rows[0].n).toBe(0)
  })
  it('starts a trial for a customer whose subscription row has moved past revision 0 without applying anything', async () => {
    const c = await newCustomer()
    await pool.query('INSERT INTO subscriptions(id,customer_id,tenant_id,revision) SELECT $1,id,tenant_id,2 FROM customers WHERE id=$2', [randomUUID(), c.id])
    const result = await start(c.id)
    expect(result.order.fulfillment_state).toBe('queued')
    expect((await getSubscription(pool, c.id)).state).toBe('trialing')
  })
  it('refuses a trial for a customer with no administrator the fulfilment can reach, and starts nothing', async () => {
    const lone = randomUUID()
    owned.add(lone)
    await pool.query('INSERT INTO customers(id,name) VALUES($1,$2)', [lone, 'No administrator'])
    await expect(start(lone)).rejects.toMatchObject({ status: 422, code: 'admin_login_required' })
    expect((await pool.query('SELECT 1 FROM orders WHERE customer_id=$1', [lone])).rowCount).toBe(0)
  })
  it('replays a resent start after the trial order was fulfilled', async () => {
    const c = await newCustomer(), key = randomUUID()
    const first = await desk.sell(c.id, trial, { now, key })
    await desk.settle(first.order.id)
    const resent = await issueAgreement(pool, first.agreement.id, { edit_revision: first.agreement.edit_revision, idempotency_key: key }, desk.sales, now)
    expect(resent).toMatchObject({ replay: true, order: { id: first.order.id } })
    expect((await getSubscription(pool, c.id)).state).toBe('trialing')
    expect((await pool.query('SELECT 1 FROM orders WHERE customer_id=$1', [c.id])).rowCount).toBe(1)
  })
  // The notice sender scans every trialing subscription and has no filter: park this file's earlier trials so only
  // `customerId` is due, and leave every row another file owns untouched.
  async function onlyTrial(customerId: string) {
    await pool.query("UPDATE subscriptions SET state='past_due',revision=revision+1 WHERE state='trialing' AND customer_id=ANY($1::uuid[]) AND customer_id<>$2", [[...owned], customerId])
  }
  async function trialAt(at: Date, daysLeft: number) {
    const c = await newCustomer()
    await start(c.id, new Date(at.getTime() - (TRIAL_DAYS - daysLeft) * 86_400_000))
    // Fulfillment is exercised by its own suite; here the trial is applied so expiry and renewals can see it.
    await pool.query('UPDATE subscriptions SET applied_revision_id=target_revision_id,target_revision_id=NULL,revision=revision+1 WHERE customer_id=$1', [c.id])
    await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE subscription_id=(SELECT id FROM subscriptions WHERE customer_id=$1)", [c.id])
    return c
  }
  it('keeps the billing block when the run finds a usable origin but generates no order', async () => {
    const c = await trialAt(now, 1)
    const sub = await getSubscription(pool, c.id)
    await expect(generateRenewals(pool, { now, returnOrigin: fixedReturnOrigin('http://billing.example.com'), subscription_id: sub.id }))
      .rejects.toMatchObject({ code: 'return_url_forbidden' })
    const blockedAt = async () => (await pool.query('SELECT billing_blocked_at FROM subscriptions WHERE id=$1', [sub.id])).rows[0].billing_blocked_at
    expect(await blockedAt()).toBeInstanceOf(Date)
    // The release it runs on is gone: the transaction fails after the origin resolved, so no order exists and the flag stays.
    const snapshot = (await pool.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [sub.applied?.id])).rows[0].snapshot
    await pool.query('ALTER TABLE subscription_revisions DISABLE TRIGGER USER')
    await pool.query("UPDATE subscription_revisions SET snapshot=jsonb_set(snapshot,'{entitlement,catalog_release_id}',to_jsonb($2::text)) WHERE id=$1", [sub.applied?.id, randomUUID()])
    await expect(generateRenewals(pool, { now, returnOrigin: fixedReturnOrigin('https://liwan.test'), subscription_id: sub.id })).rejects.toMatchObject({ code: 'release_missing' })
    expect(await blockedAt()).toBeInstanceOf(Date)
    expect((await pool.query('SELECT count(*)::int AS n FROM renewals WHERE subscription_id=$1', [sub.id])).rows[0].n).toBe(0)
    await pool.query('UPDATE subscription_revisions SET snapshot=$2 WHERE id=$1', [sub.applied?.id, snapshot])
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
    // Nothing stopped it: its invoice was never issued, which is for the vendor to see.
    expect((await getSubscription(pool, c.id)).state).toBe('trialing')
    await generateRenewals(pool, { now, returnOrigin: fixedReturnOrigin('https://liwan.test'), subscription_id: sub.id })
    // Issued late, it still gives days to pay.
    const due = { ...args, now: new Date(now.getTime() + 3.1 * 86_400_000) }
    expect((await expireTrials(pool, args)).ended).toEqual([])
    expect((await expireTrials(pool, due)).ended).toEqual([sub.id])
    expect((await expireTrials(pool, due)).ended).toEqual([])
    expect((await pool.query('SELECT 1 FROM invoices WHERE customer_id=$1', [c.id])).rowCount).toBe(1)
    expect((await pool.query("SELECT 1 FROM audit_events WHERE step='subscription.suspended' AND subject=$1", [sub.id])).rowCount).toBe(1)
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
  async function vendorPost(path: string, body: Record<string, unknown>, stepUpFresh = true) {
    return routesB(pool, { method: 'POST', pathname: `/v1/commercial${path}`, raw: JSON.stringify(body), issuer: 'trial-test', actor: 1,
      capabilities: ['vendor.subscriptions.manage'], stepUpFresh }, new URL(`http://localhost/v1/commercial${path}`))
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
  })
  it('refuses an extension without a reason or a recent identity check', async () => {
    const c = await trialAt(now, 5)
    const sub = await getSubscription(pool, c.id)
    await expect(vendorPost(`/trials/${sub.id}/extend`, { days: 7 })).rejects.toMatchObject({ status: 422 })
    await expect(vendorPost(`/trials/${sub.id}/extend`, { days: 7, reason: 'promised more time' }, false)).rejects.toMatchObject({ code: 'step_up_required' })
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
  it('extends a trial whose workspace is still on its way', async () => {
    const c = await newCustomer()
    await start(c.id)
    const sub = (await pool.query('SELECT id FROM subscriptions WHERE customer_id=$1', [c.id])).rows[0]
    const extended = await extendTrial(pool, { subscription_id: sub.id, days: 3, reason: 'pending', actor: 'vendor', now })
    expect(daysBetween(riyadhDate(now), riyadhDate(extended.trial_ends_at))).toBe(17)
  })
  it('does not grant a trial for an application the customer did not choose', async () => {
    const c = await newCustomer()
    await start(c.id)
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
    /** Sales drafts and issues the trial over the console's routes; the owner approves it in between when its price asks for it. */
    async function startAs(id: string, capabilities: string[], over: Partial<AgreementTerms> = {}) {
      const send = async (path: string, body: unknown) => (await routesB(pool, { method: 'POST', pathname: `/v1/commercial${path}`, raw: JSON.stringify(body), issuer: 'trial-test', actor: desk.seller, capabilities: capabilities as any, stepUpFresh: true },
        new URL(`http://localhost/v1/commercial${path}`)))!
      const draft = (await send('/agreements', { customer_id: id, terms: desk.terms({ ...trial, ...over }) })).data as Agreement, { edit_revision } = draft
      if (draft.needs_approval) await approveAgreement(pool, draft.id, { edit_revision, digest: draft.digest, reason: 'Trial acceptance' }, { account: desk.seller, principal: desk.sales })
      const answer = { edit_revision, idempotency_key: randomUUID() }
      return { first: await send(`/agreements/${draft.id}/issue`, answer), resend: () => send(`/agreements/${draft.id}/issue`, answer) }
    }
    afterEach(() => { vi.unstubAllEnvs() })
    it('starts a trial with a zero-due order queued for fulfilment', async () => {
      const id = await tenantless()
      const { first: response } = await startAs(id, ['vendor.subscriptions.manage', 'vendor.tenants.manage'])
      expect(response.status).toBe(201)
      const sub = await getSubscription(pool, id)
      expect(sub.state).toBe('trialing')
      expect(sub.trial_ends_at).toBeTruthy()
      const order = (await pool.query('SELECT payment_state,fulfillment_state,due_now_minor FROM orders WHERE customer_id=$1', [id])).rows[0]
      expect(order).toMatchObject({ payment_state: 'not_required', fulfillment_state: 'queued' })
      expect(Number(order.due_now_minor)).toBe(0)
      expect((await pool.query("SELECT 1 FROM commercial_outbox WHERE kind='fulfillment.enqueue' AND aggregate_id=$1", [(response.data as any).order.id])).rowCount).toBe(1)
      expect((await pool.query("SELECT actor FROM audit_events WHERE action='trial.started' AND subject=$1", [id])).rows).toEqual([{ actor: `account:${desk.seller}` }])
    })
    it('replays a resent start and refuses a second trial beside it', async () => {
      const id = await tenantless()
      const caps = ['vendor.subscriptions.manage', 'vendor.tenants.manage']
      const { first, resend } = await startAs(id, caps), resent = await resend()
      expect(resent.status).toBe(200)
      expect((resent.data as any).order.id).toBe((first.data as any).order.id)
      expect((await getSubscription(pool, id)).state).toBe('trialing')
      expect((await pool.query('SELECT 1 FROM orders WHERE customer_id=$1', [id])).rowCount).toBe(1)
      await expect(startAs(id, caps, { users: 4 })).rejects.toMatchObject({ code: 'agreement_open' })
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
    async function paidFirstOrder(id: string, mode: string) {
      vi.stubEnv('LIWAN_TENANCY_MODE', mode)
      return (await startAs(id, ['vendor.subscriptions.manage', 'vendor.tenants.manage'], { trial_days: 0 })).first as { status: number; data: any }
    }
    it('accepts a paid first order in shared mode (release 1) and leaves the tenant decision to fulfilment', async () => {
      // Owner decision 2026-11-06: a vendor-added customer starts paid. Issue #143's invariant is kept in fulfilment:
      // a customer with no tenant never has its order applied, so a payment can never be stranded.
      const id = await tenantless()
      const response = await paidFirstOrder(id, 'shared')
      expect(response.status).toBe(201)
      expect(response.data.order.payment_state).toBe('awaiting_payment')
    })
    it('allows the same paid first order in dedicated mode', async () => {
      const response = await paidFirstOrder(await tenantless(), 'dedicated')
      expect(response.status).toBe(201)
      expect(response.data.order.due_now.minor).toBeGreaterThan(0)
    })
    it('allows a paid order in shared mode once the customer has an enabled tenant binding', async () => {
      const c = await newCustomer()
      const response = await paidFirstOrder(c.id, 'shared')
      expect(response.status).toBe(201)
    })
    it('does not treat a paid change of an applied subscription as a first order', async () => {
      // An applied subscription whose tenant has no enabled binding (e.g. during a restore) is not a first order.
      const c = await newCustomer()
      await pool.query('UPDATE shared_registry_bindings SET enabled=false,registry_revision=registry_revision+1 WHERE control_tenant_id=(SELECT tenant_id FROM customers WHERE id=$1)', [c.id])
      await desk.settle((await start(c.id)).order.id)
      await pool.query("UPDATE subscriptions SET state='active',trial_ends_at=NULL,revision=revision+1 WHERE customer_id=$1", [c.id])
      vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
      const { order } = await desk.sell(c.id, { recurring_minor: 90000 }, { now })
      expect(order).toMatchObject({ kind: 'change', payment_state: 'awaiting_payment' })
      expect(order.due_now.minor).toBeGreaterThan(0)
    })
    it('allows the zero-due trial order in shared mode', async () => {
      vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
      const { first: response } = await startAs(await tenantless(), ['vendor.subscriptions.manage', 'vendor.tenants.manage'])
      expect(response.status).toBe(201)
    })
  })
})
