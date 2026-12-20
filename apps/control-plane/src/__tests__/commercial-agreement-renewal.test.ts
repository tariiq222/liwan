import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { claimBankTransfer } from '../commercial/bank-transfer.js'
import { appliedAgreement } from '../commercial/agreement-records.js'
import { attention } from '../commercial/attention.js'
import { sendBillingNotices } from '../commercial/billing-notices.js'
import { cancelNow } from '../commercial/cancellation.js'
import { failFulfillment } from '../commercial/fulfillment.js'
import { applyConfirmedEvent } from '../commercial/payments.js'
import { recoverPaidFulfillment } from '../commercial/paid-fulfillment-recovery.js'
import { url } from './commercial-helpers.js'
import { agreementStage, type AgreementStage } from './helpers/agreements.js'

vi.mock('../service-nonces.js', async original => ({ ...await original<typeof import('../service-nonces.js')>(), claimServiceNonce: async () => true }))

// What an agreement bills after the day it was signed, and what becomes of one that never runs. Amounts are halalas, dates Riyadh days.
const suite = url ? describe : describe.skip
suite('agreements after the first day', () => {
  const pool = new Pool({ connectionString: url, max: 12 })
  let s: AgreementStage
  beforeAll(async () => {
    process.env.LIWAN_PAYMENT_PROVIDER = 'simulator'; process.env.LIWAN_PAYMENT_RETURN_ORIGINS = 'https://liwan.test'
    s = await agreementStage(pool)
  })
  beforeEach(async () => { vi.useFakeTimers({ toFake: ['Date'], now: new Date() }); await s.setGuide() })
  afterEach(() => { vi.useRealTimers() })
  afterAll(async () => { await s?.close(); await pool.end(); delete process.env.LIWAN_PAYMENT_PROVIDER; delete process.env.LIWAN_PAYMENT_RETURN_ORIGINS })

  /** The newest sample of how many users the workspace has. */
  const uses = (tenant: string, users: number) => pool.query("INSERT INTO usage_snapshots(tenant_id,observed_at,freshness,metrics,limit_gates,source) VALUES($1,$2,'fresh',$3,$4,'fixture')",
    [tenant, new Date(), JSON.stringify({ 'users.limit': users, 'storage.limit_mb': 1 }), JSON.stringify({ 'users.limit': [], 'storage.limit_mb': [] })])
  const changes = async (customer: string) => (await s.ordersOf(customer)).filter(o => o.kind === 'change')
  const raised = async (customer: string) => (await attention(pool, true, customer)).items.map(item => item.kind)

  describe('the agreement that waits for the renewal day', () => {
    it('starts with an order that asks nothing, and the renewal is billed at its amount, once for two runs', async () => {
      await s.day('2027-03-01')
      const c = await s.running({ recurring_minor: 80000, users: 5 })
      await s.day('2027-03-20'); await uses(c.tenant, 3)
      const lower = await s.sell(c.id, { recurring_minor: 50000, users: 3, starts: 'renewal' })
      expect(lower.status, JSON.stringify(lower.body)).toBe(201)
      expect((await s.renewed(c.id)).orders).toEqual([])
      await s.day('2027-04-01'); await uses(c.tenant, 3)
      const sub = (await s.subscription(c.id)).id
      await Promise.all([s.renew(sub), s.renew(sub)]); await s.renew(sub)
      const [change, ...more] = await changes(c.id)
      expect(more).toEqual([])
      expect(change).toMatchObject({ payment_state: 'not_required', due_now_minor: '0' })
      expect(await s.invoiceOf(change.id)).toBeUndefined()
      expect((await s.renewed(c.id)).orders).toEqual([])
      await s.deliver(change.id)
      expect([await s.statusOf(c.agreement.id), await s.statusOf(lower.body.agreement.id)]).toEqual(['superseded', 'active'])
      await s.renew(sub); const { orders } = await s.renewed(c.id)
      expect(orders).toHaveLength(1)
      expect(await s.amounts(orders[0].id)).toEqual([{ kind: 'base', minor: 50000 }])
      expect(await s.row('SELECT period_start::text AS a,period_end::text AS b FROM renewals WHERE order_id=$1', orders[0].id)).toEqual({ a: '2027-04-01', b: '2027-05-01' })
    })

    it('is announced with the amount it starts at', async () => {
      await s.day('2027-03-01')
      const same = await s.running({ recurring_minor: 80000 }), c = await s.running({ recurring_minor: 80000 })
      expect((await s.sell(c.id, { recurring_minor: 50000, setup_fee_minor: 1000, starts: 'renewal' })).status).toBe(201)
      for (const { id } of [same, c]) await pool.query('UPDATE customers SET admin_login=$2 WHERE id=$1', [id, `${id}@example.test`])
      await s.day('2027-03-29')
      const sent: { to: string; text: string }[] = []
      await sendBillingNotices(pool, { now: new Date(), mail: { send: async (m: any) => { sent.push(m); return { accepted: true, provider_message_id: 'p' } } } as never })
      const textTo = (id: string) => sent.filter(m => m.to === `${id}@example.test` && m.text.includes('Your subscription renews on 2027-04-01')).map(m => m.text)
      expect(textTo(c.id)).toEqual([expect.stringContaining('Your new agreement starts that day, and the renewal invoice becomes 510.00 SAR.')])
      expect(textTo(same.id)).toEqual([expect.not.stringContaining('new agreement')])
    })

    it('renews at the old amount while the customer uses more than was agreed, says so, and starts it at a renewal it fits', async () => {
      await s.day('2027-03-01')
      const c = await s.running({ recurring_minor: 80000, users: 5 })
      await uses(c.tenant, 3)
      const lower = await s.sell(c.id, { recurring_minor: 50000, users: 3, setup_fee_minor: 7000, starts: 'renewal' })
      await s.day('2027-04-01'); await uses(c.tenant, 4)
      const first = (await s.renewed(c.id)).orders
      expect(await s.amounts(first[0].id)).toEqual([{ kind: 'base', minor: 80000 }])
      expect(await changes(c.id)).toEqual([])
      expect(await s.statusOf(lower.body.agreement.id)).toBe('issued')
      expect(await s.row("SELECT changes->'limit_key'->>'to' AS key,changes->'limit_used'->>'to' AS used,changes->'limit_agreed'->>'to' AS agreed FROM audit_events WHERE step='agreement.deferred' AND customer_id=$1", c.id))
        .toEqual({ key: 'users.limit', used: '4', agreed: '3' })
      expect((await attention(pool, true, c.id)).items).toContainEqual(expect.objectContaining({ kind: 'agreement_deferred', agreement_id: lower.body.agreement.id, detail: 'users.limit 4/3' }))
      await s.renewed(c.id)
      expect((await s.stepsOf(c.id)).filter(step => step === 'agreement.deferred')).toHaveLength(1)
      await s.pay(first[0].id); await s.rollOver()
      await s.day('2027-05-01'); await uses(c.tenant, 3)
      await s.renewed(c.id)
      await s.deliver((await changes(c.id))[0].id)
      // Its setup fee comes with the first renewal it causes, and never again.
      const second = (await s.renewed(c.id)).orders[1]
      expect(await s.amounts(second.id)).toEqual([{ kind: 'base', minor: 50000 }, { kind: 'onboarding', minor: 7000 }])
      expect(await raised(c.id)).not.toContain('agreement_deferred')
      await s.pay(second.id); await s.rollOver()
      await s.day('2027-06-01')
      expect(await s.amounts((await s.renewed(c.id)).orders[2].id)).toEqual([{ kind: 'base', minor: 50000 }])
    })
  })

  describe('the setup fee', () => {
    it('is billed at the end of a trial of a deal that costs nothing a cycle, and then nothing more', async () => {
      await s.day('2027-03-01')
      const c = await s.customer(), sold = await s.sell(c.id, { trial_days: 14, recurring_minor: 0, setup_fee_minor: 30000 })
      const approved = sold.status === 201 ? sold : await approve(c.id)
      await s.deliver(approved.body.order.id)
      await s.day('2027-03-08')
      const { orders: [first] } = await s.renewed(c.id)
      expect(await s.amounts(first.id)).toEqual([{ kind: 'base', minor: 0 }, { kind: 'onboarding', minor: 30000 }].filter(line => line.minor))
      await s.pay(first.id); await s.rollOver()
      await s.day('2027-04-15')
      const later = (await s.renewed(c.id)).orders.slice(1)
      for (const order of later) expect(order.due_now_minor).toBe('0')
    })
    it('comes with the order of a change that starts now, also when nothing else rises, and not again at the renewal', async () => {
      await s.day('2027-03-01')
      const c = await s.running()
      await s.day('2027-03-21')
      const up = await s.sell(c.id, { recurring_minor: 80000, setup_fee_minor: 20000 })
      expect(await s.amounts(up.body.order.id)).toEqual([{ kind: 'base', minor: 10645 }, { kind: 'onboarding', minor: 20000 }])
      await s.pay(up.body.order.id); await s.deliver(up.body.order.id)
      const flat = await s.sell(c.id, { recurring_minor: 80000, users: 4, setup_fee_minor: 5000 })
      expect(flat.body.order, JSON.stringify(flat.body)).toMatchObject({ payment_state: 'awaiting_payment', due_now: { minor: 5000 } })
      await s.pay(flat.body.order.id); await s.deliver(flat.body.order.id)
      await s.day('2027-04-01')
      expect(await s.amounts((await s.renewed(c.id)).orders[0].id)).toEqual([{ kind: 'base', minor: 80000 }])
    })
  })

  async function approve(customer: string) {
    const draft = await s.row("SELECT id,digest,edit_revision FROM agreements WHERE customer_id=$1 AND status='draft'", customer)
    const done = await s.owner('POST', `/agreements/${draft.id}/approve`, { edit_revision: draft.edit_revision, digest: draft.digest, reason: 'Agreed with the owner' })
    expect(done.status, JSON.stringify(done.body)).toBe(200)
    return s.issue(draft)
  }

  describe('what may be agreed', () => {
    it('needs the owner for an AI allowance above the default one', async () => {
      await pool.query('UPDATE ai_billing_settings SET monthly_allowance_minor=2000')
      const { ai_default_units } = (await s.owner('GET', '/guide-prices')).body, c = await s.customer()
      expect(ai_default_units).toBeGreaterThan(0)
      const above = await s.draft(c.id, { ai_allowance_units: ai_default_units + 1 })
      expect(above.body.needs_approval).toBe(true)
      expect(await s.issue(above.body)).toMatchObject({ status: 409, body: { code: 'approval_required' } })
      expect((await s.draft((await s.customer()).id, { ai_allowance_units: ai_default_units })).body.needs_approval).toBe(false)
      expect((await s.row("SELECT changes->'ai_allowance_units'->>'to' AS units FROM audit_events WHERE step='agreement.created' AND customer_id=$1", c.id)).units).toBe(String(ai_default_units + 1))
    })
    it.each([
      ['a first deal', {}, '2027-03-31', '2027-04-01'], ['a first deal after its trial', { trial_days: 14 }, '2027-04-14', '2027-04-15'],
    ])('lets %s end only after one full cycle', async (_name, over, early, enough) => {
      await s.day('2027-03-01')
      const c = await s.customer(), ends = (end_date: string) => s.draft(c.id, { ...over, term_months: null, end_date })
      expect(await ends(early)).toMatchObject({ status: 422, body: { code: 'agreement_end_too_early', field: 'end_date' } })
      expect((await ends(enough)).status).toBe(201)
    })
    it('counts the cycle of a change from the day it starts', async () => {
      await s.day('2027-03-01')
      const c = await s.running()
      await s.day('2027-03-20')
      expect(await s.draft(c.id, { term_months: null, end_date: '2027-04-30', starts: 'renewal' })).toMatchObject({ status: 422, body: { code: 'agreement_end_too_early' } })
      expect((await s.draft(c.id, { term_months: null, end_date: '2027-05-01', starts: 'renewal' })).status).toBe(201)
    })
    it('drafts, edits and approves nothing for a customer being deleted', async () => {
      const c = await s.customer(), made = await s.draft(c.id, { recurring_minor: 100 }), other = await s.customer()
      for (const { id } of [c, other]) await pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,deleting_at,plan,plan_digest,renewal_outcome,renewal_refusal)
        VALUES($1,$2,'deleting',now(),'7',now(),'7',now(),now(),now(),now(),'{}',$3,'cancelled',NULL)`, [randomUUID(), id, 'a'.repeat(64)])
      const { id, digest } = made.body, refused = { status: 409, body: { code: 'tenant_retiring' } }
      expect(await s.draft(other.id)).toMatchObject(refused)
      expect(await s.sales('PATCH', `/agreements/${id}`, { edit_revision: 1, terms: s.terms() })).toMatchObject(refused)
      expect(await s.owner('POST', `/agreements/${id}/approve`, { edit_revision: 1, digest, reason: 'Agreed with the owner' })).toMatchObject(refused)
    })
  })

  describe('a deal that never runs', () => {
    it('is not withdrawn while the customer says it transferred the money', async () => {
      const c = await s.customer(), { agreement, order } = (await s.sell(c.id)).body, invoice = await s.invoiceOf(order.id)
      await claimBankTransfer(pool, { invoice_id: invoice.id, customer_id: c.id, body: { value_date: new Date().toISOString().slice(0, 10) } })
      expect(await s.withdraw(agreement.id)).toMatchObject({ status: 409, body: { code: 'transfer_claimed' } })
      expect((await s.invoiceOf(order.id)).status).toBe('issued')
    })
    /** The payment provider gives the money of a paid order back by itself. */
    async function refundedAtProvider(orderId: string) {
      const attempt = await s.row('SELECT a.* FROM payment_attempts a JOIN orders o ON o.paid_attempt_id=a.id WHERE o.id=$1', orderId)
      const amount = { minor: Number(attempt.amount_minor), currency: attempt.currency, exponent: attempt.exponent }
      await applyConfirmedEvent(pool, { provider: attempt.provider, event_id: randomUUID(), provider_ref: attempt.provider_ref, payment_id: 'pay-back', status: 'refunded', amount, refunded: amount, live: attempt.mode === 'live' } as never)
    }
    it('can be withdrawn once its money went back undelivered, and the customer can be sold another', async () => {
      const c = await s.customer(), { agreement, order } = (await s.sell(c.id)).body
      await s.pay(order.id); await refundedAtProvider(order.id)
      expect((await s.row('SELECT payment_state FROM orders WHERE id=$1', order.id)).payment_state).toBe('refunded')
      expect(await s.withdraw(agreement.id)).toMatchObject({ status: 200, body: { status: 'withdrawn' } })
      const next = await s.sell(c.id, { recurring_minor: 70000 })
      expect(next.status, JSON.stringify(next.body)).toBe(201)
      await s.pay(next.body.order.id); await s.deliver(next.body.order.id)
      expect((await appliedAgreement(pool as never, (await s.subscription(c.id)).id))!.id).toBe(next.body.agreement.id)
    })
    it('never starts after the subscription ended: the paid change that failed goes back', async () => {
      const c = await s.running(), { agreement, order } = (await s.sell(c.id, { recurring_minor: 80000 })).body, sub = await s.subscription(c.id)
      await s.pay(order.id)
      await failFulfillment(pool, { order_id: order.id, code: 'shared_adapter_unavailable' })
      await cancelNow(pool, { subscription_id: sub.id, actor: 'account:1', reason: 'Closed the company', now: new Date() })
      expect([await s.statusOf(c.agreement.id), await s.statusOf(agreement.id)]).toEqual(['ended', 'withdrawn'])
      await recoverPaidFulfillment(pool, new Date(Date.now() + 1000))
      expect(await s.row('SELECT payment_state,cancelled FROM orders WHERE id=$1', order.id)).toEqual({ payment_state: 'refund_pending', cancelled: true })
      expect((await s.subscription(c.id))).toMatchObject({ state: 'cancelled', target_revision_id: null, applied_revision_id: sub.applied_revision_id })
      expect((await pool.query("SELECT 1 FROM invoice_adjustments a JOIN invoices i ON i.id=a.invoice_id WHERE i.order_id=$1 AND a.kind='credit_note'", [order.id])).rowCount).toBe(1)
    })
  })
})
