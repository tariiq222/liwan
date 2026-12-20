import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { getAnalytics } from '../commercial/analytics.js'
import { cancelNow } from '../commercial/cancellation.js'
import { getVendorInvoice } from '../commercial/invoices.js'
import { recoverPaidFulfillment } from '../commercial/paid-fulfillment-recovery.js'
import { closeAttemptsForDeletion, createPaymentAttempt, handleProviderEvent } from '../commercial/payments.js'
import { SimulatorAdapter } from '../commercial/payment-simulator.js'
import { processLog } from '../commercial/process-log.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { refundCreditNote, refundEligibility, requestInvoiceRefund } from '../commercial/settlements.js'
import { tenantStatusSql } from '../commercial/suspension.js'
import { getSubscription } from '../commercial/subscriptions.js'
import { extendTrial } from '../commercial/trial.js'
import { expireTrials } from '../commercial/trial-expiry.js'
import { sendVendorAlerts, VENDOR_ALERT_KIND } from '../commercial/vendor-alerts.js'
import { sendWorkspaceDelayNotices } from '../commercial/workspace-delay-notice.js'
import { seedCharge, url } from './commercial-helpers.js'
import { agreementStage, type AgreementStage } from './helpers/agreements.js'

vi.mock('../service-nonces.js', async original => ({ ...await original<typeof import('../service-nonces.js')>(), claimServiceNonce: async () => true }))

// A cancelled customer returns on a new agreement: the same customer, workspace and subscription, and nothing of the life before it. Dates are Riyadh days.
const suite = url ? describe : describe.skip
suite('the return of a cancelled customer', () => {
  const pool = new Pool({ connectionString: url, max: 12 })
  let s: AgreementStage
  beforeAll(async () => {
    process.env.LIWAN_PAYMENT_PROVIDER = 'simulator'; process.env.LIWAN_PAYMENT_RETURN_ORIGINS = 'https://liwan.test'
    s = await agreementStage(pool)
  })
  beforeEach(async () => { vi.useFakeTimers({ toFake: ['Date'], now: new Date() }); await s.setGuide() })
  afterEach(() => { vi.useRealTimers() })
  afterAll(async () => { await s?.close(); await pool.end(); delete process.env.LIWAN_PAYMENT_PROVIDER; delete process.env.LIWAN_PAYMENT_RETURN_ORIGINS })

  const ORIGIN = fixedReturnOrigin('https://liwan.test')
  const OPERATOR = { issuer: 'vendor-test', actorUid: 7 }
  const end = async (customer: string) => cancelNow(pool, { subscription_id: (await s.subscription(customer)).id, actor: 'account:7', reason: 'Closed for the season', now: new Date() })
  /** Paid and ran from `from`, and was cancelled on `to`. */
  async function cancelled(over = {}, from = '2027-02-01', to = '2027-02-10') {
    await s.day(from)
    const c = await s.running(over)
    await s.day(to)
    await end(c.id)
    return c
  }
  const uses = (tenant: string, users: number) => pool.query("INSERT INTO usage_snapshots(tenant_id,observed_at,freshness,metrics,limit_gates,source) VALUES($1,$2,'fresh',$3,$4,'fixture')",
    [tenant, new Date(), JSON.stringify({ 'users.limit': users, 'storage.limit_mb': 1 }), JSON.stringify({ 'users.limit': [], 'storage.limit_mb': [] })])
  const workspace = async (customer: string) => (await s.row(`SELECT ${tenantStatusSql('s')} AS status FROM subscriptions s WHERE s.customer_id=$1`, customer)).status
  const counts = (customer: string) => s.row(`SELECT (SELECT count(*)::int FROM subscriptions WHERE customer_id=$1) AS subscriptions,
    (SELECT count(*)::int FROM commercial_branches b JOIN subscriptions s ON s.id=b.subscription_id WHERE s.customer_id=$1 AND b.kind='hq') AS head_offices,
    (SELECT count(*)::int FROM commercial_outbox x WHERE x.kind='invitation.issue' AND (x.aggregate_id=$1::text OR x.payload::text LIKE '%'||$1::text||'%')) AS invitations`, customer)
  const periods = async (customer: string) => (await pool.query(`SELECT r.period_start::text AS from,r.period_end::text AS to,r.kind,r.status FROM renewals r JOIN subscriptions s ON s.id=r.subscription_id
    WHERE s.customer_id=$1 AND r.status<>'superseded' ORDER BY r.period_start`, [customer])).rows
  const issuedStep = (agreement: string) => s.row("SELECT actor,changes,metadata FROM audit_events WHERE subject=$1 AND step='agreement.issued'", agreement)
  async function refund(orderId: string, reference = `REF-${randomUUID()}`) {
    const note = await requestInvoiceRefund(pool, { invoice_id: (await s.invoiceOf(orderId)).id, actor: OPERATOR, reason: 'Customer asked for the money back' })
    return refundCreditNote(pool, { adjustment_id: note.id, actor: OPERATOR, request: { external_reference: reference, reason: 'Refunded by transfer' } })
  }
  const flow = async (id: string) => (await s.sales('GET', `/agreements/${id}`)).body.flow

  describe('a paid return', () => {
    it('stays read-only until it is paid, then runs a full new period from that day', async () => {
      const c = await cancelled(), before = await s.subscription(c.id), had = await counts(c.id)
      await s.day('2027-03-10')
      const sold = await s.sell(c.id)
      expect(sold.status).toBe(201)
      const { agreement, order } = sold.body
      expect(await s.subscription(c.id)).toMatchObject({ id: before.id, tenant_id: before.tenant_id, state: 'cancelled', restarted_at: null })
      expect(await workspace(c.id)).toBe('suspended')
      expect(await s.row('SELECT kind,due_now_minor::int AS due FROM orders WHERE id=$1', order.id)).toEqual({ kind: 'new', due: 50000 })
      expect(await flow(agreement.id)).toMatchObject({ stage: 'issued', turn: 'customer', next: 'pay', amount: { minor: 50000 } })

      await s.day('2027-03-15')
      await s.pay(order.id)
      expect((await s.subscription(c.id)).state).toBe('cancelled')
      expect(await flow(agreement.id)).toMatchObject({ turn: 'system', next: 'deliver' })
      await s.deliver(order.id)
      const after = await s.subscription(c.id)
      expect(after).toMatchObject({ id: before.id, tenant_id: before.tenant_id, state: 'active', renews: '2027-04-15', trial_ends_at: null, auto_renew_enabled: false })
      expect(after.restarted_at).toEqual((await s.row('SELECT issued_at AS at FROM agreements WHERE id=$1', agreement.id)).at)
      expect(await workspace(c.id)).toBe('active')
      expect((await periods(c.id)).at(-1)).toMatchObject({ from: '2027-03-15', to: '2027-04-15', status: 'paid' })
      expect(await s.statusOf(agreement.id)).toBe('active')
      expect(await counts(c.id)).toEqual(had)
      expect((await s.row("SELECT changes FROM audit_events WHERE customer_id=$1 AND step='subscription.resumed'", c.id)).changes).toEqual({ subscription_state: { from: 'cancelled', to: 'active' } })
    })
    it('bills its next period as any customer, and only once', async () => {
      const c = await cancelled()
      await s.day('2027-03-15')
      const { order } = (await s.sell(c.id)).body
      await s.pay(order.id); await s.deliver(order.id)
      await s.day('2027-04-15')
      await s.renewed(c.id)
      const { orders } = await s.renewed(c.id)
      expect(orders).toHaveLength(1)
      expect((await periods(c.id)).at(-1)).toMatchObject({ from: '2027-04-15', to: '2027-05-15', kind: 'renewal' })
    })
    it('takes the days an earlier life had already paid for, without credit', async () => {
      const c = await cancelled({}, '2027-02-01', '2027-02-01')
      const { order } = (await s.sell(c.id)).body
      expect(Number((await s.invoiceOf(order.id)).total_minor)).toBe(50000)
      await s.pay(order.id); await s.deliver(order.id)
      expect(await periods(c.id)).toEqual([expect.objectContaining({ from: '2027-02-01', to: '2027-03-01', status: 'paid' })])
      expect((await s.subscription(c.id)).renews).toBe('2027-03-01')
    })
    it('leaves the debts of the earlier life void', async () => {
      await s.day('2027-02-01')
      const c = await s.running()
      await s.day('2027-03-01')
      const { orders: [owed] } = await s.renewed(c.id)
      await end(c.id)
      await s.day('2027-03-15')
      const { order } = (await s.sell(c.id)).body
      await s.pay(order.id); await s.deliver(order.id)
      expect((await s.invoiceOf(owed.id)).status).toBe('void')
      expect(await s.row("SELECT count(*)::int AS n FROM invoices WHERE customer_id=$1 AND status='issued'", c.id)).toEqual({ n: 0 })
    })
    it('is withdrawn unpaid, and the customer stays cancelled', async () => {
      const c = await cancelled()
      const { agreement } = (await s.sell(c.id)).body
      expect((await s.withdraw(agreement.id)).status).toBe(200)
      expect(await s.subscription(c.id)).toMatchObject({ state: 'cancelled', target_revision_id: null, restarted_at: null })
      expect((await s.sell(c.id)).status).toBe(201)
    })
    it('is delivered after a failed attempt, and not refunded as if it had ended', async () => {
      const c = await cancelled()
      const { order } = (await s.sell(c.id)).body
      await s.pay(order.id)
      await pool.query("UPDATE orders SET fulfillment_state='failed',fulfillment_failure_code='workspace_unavailable',fulfillment_retry_at=now()-interval '1 minute' WHERE id=$1", [order.id])
      // The window runs on the database's clock, which the days of this test do not move.
      await recoverPaidFulfillment(pool, (await s.row('SELECT now() AS at')).at)
      expect(await s.row('SELECT cancelled,payment_state,fulfillment_state,fulfillment_retries FROM orders WHERE id=$1', order.id)).toEqual({ cancelled: false, payment_state: 'paid', fulfillment_state: 'queued', fulfillment_retries: 1 })
      await s.deliver(order.id)
      expect((await s.subscription(c.id)).state).toBe('active')
    })
    it('opens at once when it asks for nothing', async () => {
      const c = await cancelled()
      const sold = await s.sell(c.id, { recurring_minor: 0 })
      const draft = sold.status === 201 ? sold : await (async () => {
        const open = await s.row("SELECT id,edit_revision FROM agreements WHERE customer_id=$1 AND status='draft'", c.id)
        const { digest } = (await s.owner('GET', `/agreements/${open.id}`)).body
        await s.owner('POST', `/agreements/${open.id}/approve`, { edit_revision: open.edit_revision, digest, reason: 'A gift' })
        return s.issue(open)
      })()
      expect(draft.status).toBe(201)
      await s.deliver(draft.body.order.id)
      expect((await s.subscription(c.id)).state).toBe('active')
    })
  })

  describe('a trial return', () => {
    it('opens at once and is invoiced 7 days before its end', async () => {
      const c = await cancelled()
      await s.day('2027-03-01')
      const sold = await s.sell(c.id, { trial_days: 14 })
      expect(sold.status).toBe(201)
      expect(await s.subscription(c.id)).toMatchObject({ state: 'trialing' })
      expect(await workspace(c.id)).toBe('active')
      await s.deliver(sold.body.order.id)
      expect(await s.subscription(c.id)).toMatchObject({ state: 'trialing', renews: '2027-03-15' })
      await s.day('2027-03-07')
      expect((await s.renewed(c.id)).orders).toHaveLength(0)
      await s.day('2027-03-08')
      const { orders: [first] } = await s.renewed(c.id)
      expect((await periods(c.id)).at(-1)).toMatchObject({ from: '2027-03-15', to: '2027-04-15' })
      await s.pay(first.id)
      expect((await s.subscription(c.id)).state).toBe('active')
    })
    it('ends read-only like any trial nobody paid for, whatever the earlier life paid', async () => {
      const c = await cancelled()
      await s.day('2027-03-01')
      const { order } = (await s.sell(c.id, { trial_days: 14 })).body
      await s.deliver(order.id)
      await s.day('2027-03-08'); await s.renewed(c.id)
      await s.day('2027-03-16')
      await expireTrials(pool, { now: new Date(), subscription_id: (await s.subscription(c.id)).id })
      expect((await s.subscription(c.id)).state).toBe('suspended')
    })
    it('is logged with who gave it, and that it is the second one', async () => {
      await s.day('2027-02-01')
      const c = await s.customer(), first = (await s.sell(c.id, { trial_days: 14 })).body
      await s.deliver(first.order.id)
      expect((await issuedStep(first.agreement.id)).changes).not.toHaveProperty('trial_number')
      await end(c.id)
      await s.day('2027-03-01')
      const second = (await s.sell(c.id, { trial_days: 14 })).body
      const step = await issuedStep(second.agreement.id)
      expect(step).toMatchObject({ actor: `account:${s.sales.account}`, changes: { trial_number: { from: null, to: 2 }, trial_days: { to: 14 } } })
      expect((await processLog(pool, c.id, 1)).items.find(item => item.step === 'agreement.issued')).toMatchObject({ actor: `account:${s.sales.account}`, changes: { trial_number: { to: 2 } } })
    })
    it('does not expire or take more time before the workspace runs it', async () => {
      const c = await cancelled()
      await s.day('2027-03-01')
      const { order } = (await s.sell(c.id, { trial_days: 14 })).body, id = (await s.subscription(c.id)).id
      await expect(extendTrial(pool, { subscription_id: id, days: 7, reason: 'Needs longer', actor: 'account:7' })).rejects.toMatchObject({ code: 'subscription_change_pending' })
      await s.day('2027-03-20')
      await expireTrials(pool, { now: new Date(), subscription_id: id })
      expect((await s.subscription(c.id)).state).toBe('trialing')
      await s.deliver(order.id)
      expect((await s.subscription(c.id)).state).toBe('trialing')
    })
    it('ended before it was delivered, it leaves the way open for another agreement', async () => {
      const c = await cancelled()
      const { order } = (await s.sell(c.id, { trial_days: 14 })).body
      await pool.query("UPDATE orders SET fulfillment_state='failed',fulfillment_failure_code='workspace_unavailable' WHERE id=$1", [order.id])
      await end(c.id)
      await recoverPaidFulfillment(pool, new Date(Date.now() + 1000))
      expect(await s.row('SELECT cancelled FROM orders WHERE id=$1', order.id)).toEqual({ cancelled: true })
      expect((await s.subscription(c.id)).state).toBe('cancelled')
      expect((await s.sell(c.id)).status).toBe(201)
    })
  })

  describe('what the earlier life left', () => {
    it('two issues at once make one order', async () => {
      const c = await cancelled(), made = (await s.draft(c.id)).body
      const answers = await Promise.all([s.issue(made), s.issue(made)])
      expect(answers.map(a => a.status).sort()).toEqual([201, 409])
      expect(await s.row("SELECT count(*)::int AS n FROM orders WHERE customer_id=$1 AND kind='new' AND NOT cancelled", c.id)).toEqual({ n: 2 })
    })
    it('a late payment of an old invoice goes back, and opens nothing', async () => {
      await s.day('2027-02-01')
      const c = await s.running()
      await s.day('2027-03-01')
      const { orders: [owed] } = await s.renewed(c.id), adapter = new SimulatorAdapter()
      const attempt = await createPaymentAttempt(pool, { order_id: owed.id, customer_id: c.id, adapter, returnOrigin: ORIGIN })
      await end(c.id)
      const { order } = (await s.sell(c.id)).body
      adapter.settle(attempt.provider_ref, 'succeeded')
      await handleProviderEvent(pool, { provider: 'simulator', rawBody: adapter.webhookBody(attempt.provider_ref), headers: {}, adapter })
      expect((await s.subscription(c.id)).state).toBe('cancelled')
      expect(await s.row("SELECT count(*)::int AS n FROM commercial_outbox WHERE kind='reconcile.refund' AND aggregate_id=$1", owed.id)).toEqual({ n: 1 })
      await s.pay(order.id); await s.deliver(order.id)
      expect((await s.subscription(c.id)).state).toBe('active')
    })
    it.each([['a paid', {}], ['a trial', { trial_days: 14 }]])('a refund of the old first payment does not end %s return', async (_, over) => {
      const c = await cancelled()
      const { order } = (await s.sell(c.id, over)).body
      if (!('trial_days' in over)) await s.pay(order.id)
      await s.deliver(order.id)
      const { state } = await s.subscription(c.id)
      expect((await getVendorInvoice(pool, (await s.invoiceOf(c.order.id)).id))!.refund.locks_subscription).toBe(false)
      await refund(c.order.id)
      expect((await s.subscription(c.id)).state).toBe(state)
      expect(await s.row("SELECT count(*)::int AS n FROM audit_events WHERE action='subscription.cancellation_effective' AND metadata->>'cause'='refund' AND subject=$1", (await s.subscription(c.id)).id)).toEqual({ n: 1 })
    })
    it('counts the refund window from the new first payment, and ends the new life when it is returned', async () => {
      const c = await cancelled()
      await s.day('2027-03-15')
      const { order } = (await s.sell(c.id)).body
      await s.pay(order.id); await s.deliver(order.id)
      const invoice = (await s.invoiceOf(order.id)).id
      expect(await refundEligibility(pool, c.id, invoice)).toMatchObject({ refundable: true, first_payment: true })
      expect(await refundEligibility(pool, c.id, (await s.invoiceOf(c.order.id)).id)).toMatchObject({ refundable: false, first_payment: true })
      expect((await getVendorInvoice(pool, invoice))!.refund).toMatchObject({ refundable: true, locks_subscription: false })
      await refund(order.id)
      expect((await s.subscription(c.id)).state).toBe('cancelled')
    })
    it('cancels, returns, cancels and returns again', async () => {
      const c = await cancelled()
      for (const [back, gone, renews] of [['2027-03-15', '2027-03-20', '2027-04-15'], ['2027-05-01', '2027-05-05', '2027-06-01'], ['2027-05-10', null, '2027-06-10']] as const) {
        await s.day(back)
        const { order } = (await s.sell(c.id)).body
        await s.pay(order.id); await s.deliver(order.id)
        expect(await s.subscription(c.id)).toMatchObject({ state: 'active', renews })
        if (gone) { await s.day(gone); await end(c.id); expect(await workspace(c.id)).toBe('suspended') }
      }
      expect(await s.row("SELECT count(*)::int AS n FROM subscriptions WHERE customer_id=$1", c.id)).toEqual({ n: 1 })
      expect((await s.row("SELECT array_agg(status ORDER BY version) AS all FROM agreements WHERE customer_id=$1", c.id)).all).toEqual(['ended', 'ended', 'ended', 'active'])
    })
  })

  describe('a deletion', () => {
    const asked = (c: { id: string }, state: string) => pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,code_seq,confirmed_at,confirmed_by,due_at,renewal_outcome,renewal_refusal)
      SELECT $1,$2,$3,now(),'customer:1',1,c,CASE WHEN c IS NOT NULL THEN 'customer:1' END,c+interval '30 days',CASE WHEN c IS NOT NULL THEN 'not_cancellable' END,CASE WHEN c IS NOT NULL THEN 'subscription_cancelled' END FROM (SELECT CASE WHEN $3::text<>'requested' THEN now() END AS c) confirmed`, [randomUUID(), c.id, state])
    it.each(['requested', 'confirmed'])('%s between the draft and the issue refuses the issue', async state => {
      const c = await cancelled(), made = (await s.draft(c.id)).body
      await asked(c, state)
      expect(await s.issue(made)).toMatchObject({ status: 409, body: { code: 'deletion_pending' } })
      expect(await s.row("SELECT count(*)::int AS n FROM orders WHERE customer_id=$1", c.id)).toEqual({ n: 1 })
      await pool.query("UPDATE tenant_deletion_requests SET state='withdrawn',withdrawn_at=now(),withdrawn_by='customer',withdrawn_actor='customer:1' WHERE customer_id=$1", [c.id])
      expect((await s.issue(made)).status).toBe(201)
    })
    it('confirmed after the issue takes no payment until it is withdrawn', async () => {
      const c = await cancelled(), { agreement, order } = (await s.sell(c.id)).body
      await asked(c, 'confirmed')
      expect(await flow(agreement.id)).toMatchObject({ turn: 'none', next: 'none', reason: 'ending' })
      const adapter = new SimulatorAdapter()
      const pay = () => createPaymentAttempt(pool, { order_id: order.id, customer_id: c.id, adapter, returnOrigin: ORIGIN })
      await expect(pay()).rejects.toMatchObject({ code: 'deletion_pending', status: 409 })
      await pool.query("UPDATE tenant_deletion_requests SET state='withdrawn',withdrawn_at=now(),withdrawn_by='customer',withdrawn_actor='customer:1' WHERE customer_id=$1", [c.id])
      expect(await flow(agreement.id)).toMatchObject({ turn: 'customer', next: 'pay' })
      await expect(pay()).resolves.toMatchObject({ order_id: order.id })
    })
  })

  describe('what the workspace still holds', () => {
    /** Extra branches the workspace runs. */
    async function branches(customer: string, n: number, state = 'active', order: string | null = null) {
      const { id, tenant_id } = await s.subscription(customer)
      for (let i = 0; i < n; i++) await pool.query("INSERT INTO commercial_branches(id,subscription_id,tenant_id,name,kind,billing,state,odoo_company_id,order_id) VALUES($1,$2,$3,$4,'extra','paid',$5,$6,$7)",
        [randomUUID(), id, tenant_id, `Branch ${state} ${i}`, state, state === 'pending' ? null : 10 + i, order])
    }
    const states = async (customer: string) => (await pool.query("SELECT b.state FROM commercial_branches b JOIN subscriptions s ON s.id=b.subscription_id WHERE s.customer_id=$1 AND b.kind='extra' ORDER BY b.state", [customer])).rows.map(r => r.state)
    it('keeps the branches that were live and counts them against the new number', async () => {
      await s.day('2027-02-01')
      const c = await s.running({ extra_branches: 3, recurring_minor: 80000 })
      await branches(c.id, 2)
      await end(c.id)
      expect(await states(c.id)).toEqual(['active', 'active'])
      const made = (await s.draft(c.id, { extra_branches: 1, recurring_minor: 80000 })).body
      expect(await s.issue(made)).toMatchObject({ status: 422, body: { code: 'downgrade_below_usage', field: 'branches.extra_limit', detail: { used: '2' } } })
      expect(await s.row("SELECT count(*)::int AS n FROM orders WHERE customer_id=$1", c.id)).toEqual({ n: 1 })
      const edited = await s.sales('PATCH', `/agreements/${made.id}`, { edit_revision: made.edit_revision, terms: s.terms({ extra_branches: 2, recurring_minor: 80000 }) })
      expect(edited.status).toBe(200)
      const { order } = (await s.issue(edited.body)).body
      await s.pay(order.id); await s.deliver(order.id)
      expect(await states(c.id)).toEqual(['active', 'active'])
    })
    it('refuses a deal below the live users by name with their count', async () => {
      const c = await cancelled({ users: 5, recurring_minor: 80000 })
      const made = (await s.draft(c.id, { users: 3 })).body
      expect(await s.issue(made)).toMatchObject({ status: 409, body: { code: 'usage_unavailable', field: 'users.limit' } })
      await uses(c.tenant, 4)
      expect(await s.issue(made)).toMatchObject({ status: 422, body: { code: 'downgrade_below_usage', field: 'users.limit', detail: { used: '4' } } })
      await s.day('2027-02-11'); await uses(c.tenant, 3)
      expect((await s.issue(made)).status).toBe(201)
    })
    it.each(['paid', 'awaiting_payment'])('an old branch order left %s neither rides along nor blocks the return', async payment => {
      await s.day('2027-02-01')
      const c = await s.running({ extra_branches: 3, recurring_minor: 80000 }), sub = await s.subscription(c.id)
      const revision = randomUUID(), old = randomUUID()
      await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,charge_id,agreement_id) SELECT $1,subscription_id,revision+1,snapshot,charge_id,agreement_id FROM subscription_revisions WHERE id=$2', [revision, sub.applied_revision_id])
      await pool.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,charge_id,target_revision_id,expected_applied_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent)
        VALUES($1,$2,$3,'branch_add',$9,$4,$5,$6,$7,$8,'fixture',5750,'SAR',2)`, [old, c.id, sub.id, revision, sub.applied_revision_id, payment, payment === 'paid' ? 'failed' : 'not_started', randomUUID(), await seedCharge(pool, sub.id)])
      await pool.query(`INSERT INTO invoices(id,customer_id,subscription_id,order_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,due_at)
        VALUES($1,$2,$3,$4,'change',$5,'SAR',2,5000,750,5750,'2027-02-01','2027-03-01',now())`, [randomUUID(), c.id, sub.id, old, payment === 'paid' ? 'paid' : 'issued'])
      await pool.query('UPDATE subscriptions SET target_revision_id=$2,revision=revision+1 WHERE id=$1', [sub.id, revision])
      await branches(c.id, 1, 'pending', old)
      await end(c.id)
      if (payment === 'paid') {
        expect((await s.sell(c.id, { extra_branches: 3, recurring_minor: 80000 })).body.code).toBe('subscription_change_pending')
        await recoverPaidFulfillment(pool, new Date(Date.now() + 1000))
      }
      expect(await s.row('SELECT cancelled FROM orders WHERE id=$1', old)).toEqual({ cancelled: true })
      const open = await s.row("SELECT id,edit_revision FROM agreements WHERE customer_id=$1 AND status='draft'", c.id)
      const sold = open ? await s.issue(open) : await s.sell(c.id, { extra_branches: 3, recurring_minor: 80000 })
      expect(sold.status).toBe(201)
      await s.pay(sold.body.order.id); await s.deliver(sold.body.order.id)
      expect((await s.subscription(c.id)).state).toBe('active')
      expect(await states(c.id)).not.toContain('active')
      expect(await states(c.id)).not.toContain('pending')
    })
  })

  it('counts a life that ended as churn and the return as a new customer', async () => {
    await pool.query('TRUNCATE customers CASCADE')
    vi.useRealTimers()
    const day = (offset: number) => new Date(Date.now() + offset * 86_400_000).toISOString().slice(0, 10), period = { from: day(-5), to: day(5) }
    const c = await s.running()
    const first = await getAnalytics(pool, period)
    await end(c.id)
    const { order } = (await s.sell(c.id, { recurring_minor: 60000 })).body
    const gone = await getAnalytics(pool, period)
    expect(gone.current.customers).toMatchObject({ active: { value: 0 }, churned: { value: 1 } })
    await s.pay(order.id); await s.deliver(order.id)
    const back = await getAnalytics(pool, period)
    expect(first.current.customers).toMatchObject({ active: { value: 1 }, new: { value: 1 }, churned: { value: 0 } })
    expect(back.current.customers).toMatchObject({ active: { value: 1 }, new: { value: 2 }, churned: { value: 1 } })
    expect(back.current.revenue).toMatchObject({ mrr: { value: { minor: 60000 } }, churned_mrr: { value: { minor: 50000 } }, new_mrr: { value: { minor: 110000 } } })
    // The old purchase is returned late: it is no revenue any more, and the new one still is.
    await refund(c.order.id)
    expect((await getAnalytics(pool, period)).current.revenue).toMatchObject({ mrr: { value: { minor: 60000 } }, churned_mrr: { value: { minor: 0 } }, new_mrr: { value: { minor: 60000 } } })
  })

  describe('what the review found', () => {
    /** A return the customer paid for, on its way to the workspace. */
    async function paidReturn(over = {}) {
      const c = await cancelled(over)
      await s.day('2027-03-15')
      const { order, agreement } = (await s.sell(c.id)).body
      await s.pay(order.id)
      return { c, order, agreement }
    }
    it.each([['with no time it left service', 'NULL'], ['that left after the issue', "now()+interval '1 day'"]])('opens a subscription %s', async (_, at) => {
      const { c, order } = await paidReturn()
      await pool.query(`UPDATE subscriptions SET left_service_at=${at} WHERE customer_id=$1`, [c.id])
      await s.deliver(order.id)
      expect((await s.subscription(c.id)).state).toBe('active')
    })
    it('gives the earlier life back the paid days a refunded return had taken', async () => {
      const c = await cancelled({}, '2027-02-01', '2027-02-01')
      const { order } = (await s.sell(c.id)).body
      await s.pay(order.id)
      expect(await periods(c.id)).toEqual([expect.objectContaining({ from: '2027-02-01', status: 'paid' })])
      await pool.query("UPDATE orders SET fulfillment_state='failed',fulfillment_failure_code='stale_target',fulfillment_retry_at=now()-interval '1 minute' WHERE id=$1", [order.id])
      await recoverPaidFulfillment(pool, new Date(Date.now() + 1000))
      expect(await s.row('SELECT payment_state,cancelled FROM orders WHERE id=$1', order.id)).toEqual({ payment_state: 'refund_pending', cancelled: true })
      const kept = (await pool.query("SELECT r.order_id FROM renewals r JOIN subscriptions s ON s.id=r.subscription_id WHERE s.customer_id=$1 AND r.status='paid'", [c.id])).rows
      expect(kept).toEqual([{ order_id: c.order.id }])
    })
    it('asks for the consent to automatic renewal again, and takes none while ended', async () => {
      const c = await cancelled()
      await pool.query('UPDATE subscriptions SET auto_renew_consent_at=now()-interval \'30 days\',revision=revision+1 WHERE customer_id=$1', [c.id])
      const asked = await s.tenant(c.tenant, '/v1/customer/auto-renew', ['subscription.read', 'subscription.manage'], { enabled: true, consent_text_version: '2026-11-14' })
      expect(asked).toMatchObject({ status: 409, body: { code: 'subscription_cancelled' } })
      await s.day('2027-03-15')
      const { order } = (await s.sell(c.id)).body
      await s.pay(order.id)
      // An old consent that still stood is not the consent to this agreement.
      await pool.query("UPDATE subscriptions SET auto_renew_enabled=true,revision=revision+1 WHERE customer_id=$1", [c.id])
      await s.deliver(order.id)
      expect(await s.subscription(c.id)).toMatchObject({ state: 'active', auto_renew_enabled: false })
    })
    it('lets the first payment of a return that was not delivered be refunded, as its own life', async () => {
      const { c, order } = await paidReturn()
      await pool.query("UPDATE orders SET fulfillment_state='failed',fulfillment_failure_code='workspace_unavailable' WHERE id=$1", [order.id])
      const invoice = (await s.invoiceOf(order.id)).id
      expect(await refundEligibility(pool, c.id, invoice)).toMatchObject({ refundable: true, first_payment: true })
      expect(await refundEligibility(pool, c.id, (await s.invoiceOf(c.order.id)).id)).toMatchObject({ first_payment: true })
      expect((await getVendorInvoice(pool, invoice))!.refund).toMatchObject({ refundable: true })
    })
    it('closes the open payment of a return once a deletion is confirmed, and sends back what is paid all the same', async () => {
      const c = await cancelled(), { order } = (await s.sell(c.id)).body
      const adapter = new SimulatorAdapter()
      const attempt = await createPaymentAttempt(pool, { order_id: order.id, customer_id: c.id, adapter, returnOrigin: ORIGIN })
      await pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,code_seq,confirmed_at,confirmed_by,due_at,renewal_outcome,renewal_refusal)
        VALUES($1,$2,'confirmed',now(),'customer:1',1,now(),'customer:1',now()+interval '30 days','not_cancellable','subscription_cancelled')`, [randomUUID(), c.id])
      await closeAttemptsForDeletion(pool, adapter, c.id)
      expect(await s.row('SELECT status FROM payment_attempts WHERE id=$1', attempt.id)).toEqual({ status: 'canceled' })
      adapter.settle(attempt.provider_ref, 'succeeded')
      await handleProviderEvent(pool, { provider: 'simulator', rawBody: adapter.webhookBody(attempt.provider_ref), headers: {}, adapter })
      expect(await s.row('SELECT cancelled,payment_state FROM orders WHERE id=$1', order.id)).toEqual({ cancelled: true, payment_state: 'refund_pending' })
      expect(await s.row("SELECT count(*)::int AS n FROM commercial_outbox WHERE kind='reconcile.refund' AND aggregate_id=$1", order.id)).toEqual({ n: 1 })
      expect((await s.subscription(c.id)).state).toBe('cancelled')
      // Money finance finds in the bank is recorded too, and goes back the same way.
      const other = await cancelled()
      const back = (await s.sell(other.id)).body
      await pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,code_seq,confirmed_at,confirmed_by,due_at,renewal_outcome,renewal_refusal)
        VALUES($1,$2,'confirmed',now(),'customer:1',1,now(),'customer:1',now()+interval '30 days','not_cancellable','subscription_cancelled')`, [randomUUID(), other.id])
      await s.pay(back.order.id)
      expect(await s.row('SELECT cancelled,payment_state FROM orders WHERE id=$1', back.order.id)).toEqual({ cancelled: true, payment_state: 'refund_pending' })
      expect(await s.row("SELECT count(*)::int AS n FROM commercial_outbox WHERE kind='reconcile.refund' AND aggregate_id=$1", back.order.id)).toEqual({ n: 1 })
      expect(await s.row("SELECT count(*)::int AS n FROM payment_attempts WHERE order_id=$1 AND status='succeeded'", back.order.id)).toEqual({ n: 1 })
      expect((await s.subscription(other.id)).state).toBe('cancelled')
    })
    it('leaves a returning trial whose delivery may have written with the operator, past its window', async () => {
      const c = await cancelled()
      const { order } = (await s.sell(c.id, { trial_days: 14 })).body
      const job = randomUUID(), tenant = c.tenant
      await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1) ON CONFLICT DO NOTHING', [tenant, `t${tenant.replaceAll('-', '')}`, `${tenant}.return.test`, `liwan_scratch_${tenant.replaceAll('-', '')}`])
      await pool.query("INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state) VALUES($1::uuid,$2,$1::text,$3,$4,'t',7,'r','needs_intervention')", [job, tenant, { operation: 'reconfigure' }, 'a'.repeat(64)])
      await pool.query('INSERT INTO fulfillment_effects(id,order_id,operation_id,job_id) VALUES($1,$2,$3,$4)', [randomUUID(), order.id, randomUUID(), job])
      await pool.query("UPDATE orders SET fulfillment_state='needs_intervention',fulfillment_failure_code='observed_mismatch',created_at=now()-interval '73 hours',fulfillment_retry_at=now()-interval '1 minute' WHERE id=$1", [order.id])
      const dbNow = (await s.row('SELECT now() AS at')).at as Date
      await recoverPaidFulfillment(pool, dbNow)
      expect(await s.subscription(c.id)).toMatchObject({ state: 'trialing', target_revision_id: order.target_revision_id })
      expect(await s.row('SELECT cancelled FROM orders WHERE id=$1', order.id)).toEqual({ cancelled: false })
    })
    it('tells both sides a returning trial is late, and ends it read-only when its window closes', async () => {
      const c = await cancelled()
      const { order, agreement } = (await s.sell(c.id, { trial_days: 14 })).body
      await pool.query("UPDATE orders SET fulfillment_state='failed',fulfillment_failure_code='provision_needs_intervention',fulfillment_retry_at=now()-interval '1 minute',created_at=now()-interval '1 hour' WHERE id=$1", [order.id])
      const mails: { to: string; text: string }[] = []
      const mail = { send: async (m: { to: string; text: string }) => { mails.push(m); return { accepted: true, provider_message_id: 'p' } } }
      await sendWorkspaceDelayNotices(pool, { now: new Date(), mail } as never)
      expect(mails.filter(m => m.to === 'agreement@example.test').map(m => m.text).join()).toContain('بحسابك المعتاد')
      // The alerts compare the database's times, which the fixed test clock does not move.
      const dbNow = (await s.row('SELECT now() AS at')).at as Date
      await sendVendorAlerts(pool, { now: dbNow, env: { LIWAN_VENDOR_ALERT_EMAIL_TO: 'ops@example.test' }, mail, consoleOrigin: 'https://admin.liwan.test', log: () => {} } as never)
      expect((await pool.query("SELECT payload->>'event' AS event FROM commercial_outbox WHERE kind=$1 AND payload->>'customer_id'=$2", [VENDOR_ALERT_KIND, c.id])).rows).toContainEqual({ event: 'workspace_late' })
      await recoverPaidFulfillment(pool, dbNow)
      expect((await s.subscription(c.id)).state).toBe('trialing')
      // Each try fails again, until the window closes.
      await pool.query("UPDATE orders SET fulfillment_state='failed',created_at=now()-interval '73 hours',fulfillment_retry_at=now()-interval '1 minute' WHERE id=$1", [order.id])
      await recoverPaidFulfillment(pool, dbNow)
      expect(await s.subscription(c.id)).toMatchObject({ state: 'cancelled', trial_ends_at: null, target_revision_id: null })
      expect(await workspace(c.id)).toBe('suspended')
      expect(await s.row("SELECT metadata->>'cause' AS cause FROM audit_events WHERE action='subscription.cancellation_effective' AND subject=$1 ORDER BY created_at DESC LIMIT 1", (await s.subscription(c.id)).id)).toEqual({ cause: 'return_undelivered' })
      await recoverPaidFulfillment(pool, new Date(dbNow.getTime() + 1000))
      expect(await s.row('SELECT cancelled FROM orders WHERE id=$1', order.id)).toEqual({ cancelled: true })
      expect(await s.statusOf(agreement.id)).toBe('withdrawn')
      // The trial it never got is none to give more time to.
      expect((await getSubscription(pool, c.id)).trial_reopenable).toBe(false)
    })
  })
})
