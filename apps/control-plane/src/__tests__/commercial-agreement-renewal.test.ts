import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { riyadhDate } from '@liwan/commercial-contracts'
import { claimBankTransfer } from '../commercial/bank-transfer.js'
import { transaction } from '../db.js'
import { appliedAgreement } from '../commercial/agreement-records.js'
import { attention } from '../commercial/attention.js'
import { queueScheduledBillingNotices, sendBillingNotices } from '../commercial/billing-notices.js'
import { cancelNow } from '../commercial/cancellation.js'
import { failFulfillment } from '../commercial/fulfillment.js'
import { getSubscription } from '../commercial/subscriptions.js'
import { applyConfirmedEvent } from '../commercial/payments.js'
import { processRefundOutbox, refundCreditNote, refundEndingInvoices, requestInvoiceRefund } from '../commercial/settlements.js'
import { recoverPaidFulfillment } from '../commercial/paid-fulfillment-recovery.js'
import { DEFERRED_NOTICE_HOLD_HOURS } from '../commercial/notice-timings.js'
import { SimulatorAdapter } from '../commercial/payment-simulator.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { chargeSavedCards } from '../commercial/saved-card-charges.js'
import { seedCharge, seedPaymentMethod, url } from './commercial-helpers.js'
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
  afterEach(async () => { vi.useRealTimers(); await pool.query('UPDATE ai_billing_settings SET monthly_allowance_minor=0') })
  afterAll(async () => { await s?.close(); await pool.end(); delete process.env.LIWAN_PAYMENT_PROVIDER; delete process.env.LIWAN_PAYMENT_RETURN_ORIGINS })

  /** The newest sample of how many users the workspace has. */
  const uses = (tenant: string, users: number) => pool.query("INSERT INTO usage_snapshots(tenant_id,observed_at,freshness,metrics,limit_gates,source) VALUES($1,$2,'fresh',$3,$4,'fixture')",
    [tenant, new Date(), JSON.stringify({ 'users.limit': users, 'storage.limit_mb': 1 }), JSON.stringify({ 'users.limit': [], 'storage.limit_mb': [] })])
  const changes = async (customer: string) => (await s.ordersOf(customer)).filter(o => o.kind === 'change')
  const raised = async (customer: string) => (await attention(pool, true, customer)).items.map(item => item.kind)

  /** The payment provider gives the money of a paid order back by itself: all of it, or so much of it in total. */
  async function refundedAtProvider(orderId: string, minor?: number) {
    const attempt = await s.row('SELECT a.* FROM payment_attempts a JOIN orders o ON o.paid_attempt_id=a.id WHERE o.id=$1', orderId)
    const amount = { minor: Number(attempt.amount_minor), currency: attempt.currency, exponent: attempt.exponent }
    await applyConfirmedEvent(pool, { provider: attempt.provider, event_id: randomUUID(), provider_ref: attempt.provider_ref, payment_id: 'pay-back', status: 'refunded', amount, refunded: { ...amount, minor: minor ?? amount.minor }, live: attempt.mode === 'live' } as never)
  }
  /** The provider's refund worker credits what was given back. */
  const notes = async (orderId: string) => (await pool.query("SELECT a.amount_minor::int AS minor,a.status,i.status AS invoice FROM invoice_adjustments a JOIN invoices i ON i.id=a.invoice_id WHERE i.order_id=$1 AND a.kind='credit_note'", [orderId])).rows
  /** Sends the due notices of the customers a test gave an address. Everyone else in the shared database is left out: one run takes fifty and reads a renewal for each. */
  async function sendNotices() {
    const sent: { to: string; text: string }[] = []
    await queueScheduledBillingNotices(pool, new Date())
    await pool.query(`UPDATE commercial_outbox SET status='done' WHERE kind='billing.notice' AND status='pending'
      AND aggregate_id NOT IN (SELECT b.id::text FROM subscriptions b JOIN customers c ON c.id=b.customer_id WHERE c.admin_login=c.id||'@example.test')`)
    await sendBillingNotices(pool, { now: new Date(), mail: { send: async (m: any) => { sent.push(m); return { accepted: true, provider_message_id: 'p' } } } as never })
    return sent
  }
  /** What the notices sent now tell this customer about an agreement that did not start. */
  async function mailed(customer: string) {
    await pool.query('UPDATE customers SET admin_login=$2 WHERE id=$1', [customer, `${customer}@example.test`])
    const sent = await sendNotices()
    return sent.filter(m => m.to === `${customer}@example.test` && m.text.includes('Your new agreement has not started yet')).map(m => m.text)
  }
  /** Hands the order to the shared worker and lets the workspace fail it. */
  async function failDelivery(orderId: string, tenant: string, code: string, may_have_written: boolean) {
    const host = `t${tenant.replaceAll('-', '')}`
    await pool.query(`INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision)
      VALUES($1,$2,$2||'.test','liwan_scratch_'||$2,'liwan_scratch_'||$2,true,1) ON CONFLICT DO NOTHING`, [tenant, host])
    await s.rollOver()
    const effect = await s.row('SELECT job_id,operation_id FROM fulfillment_effects WHERE order_id=$1', orderId)
    await pool.query("UPDATE shared_jobs SET state='needs_intervention',journal=$2 WHERE id=$1", [effect.job_id, { stage: 'needs_intervention', operation_id: effect.operation_id, error_code: code, may_have_written }])
    await failFulfillment(pool, { order_id: orderId, code })
    await recoverPaidFulfillment(pool, new Date(Date.now() + 1000))
    return effect.job_id as string
  }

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
      const sent = await sendNotices()
      const textTo = (id: string) => sent.filter(m => m.to === `${id}@example.test` && m.text.includes('Your subscription renews on 2027-04-01')).map(m => m.text)
      expect(textTo(c.id)).toEqual([expect.stringContaining('Your new agreement starts that day, and the renewal invoice becomes 510.00 SAR.')])
      expect(textTo(same.id)).toEqual([expect.not.stringContaining('new agreement')])
    })

    it.each([['2027-03-25', 'in 7 days'], ['2027-03-29', 'in 3 days'], ['2027-03-31', 'in 1 day']])('names one amount on %s: the running one while the customer is above the new agreement, and charges no other', async (on, when) => {
      await s.day('2027-03-01')
      const sold = async (over = {}) => {
        const c = await s.running({ recurring_minor: 80000, users: 5 })
        await uses(c.tenant, 3)
        const { body: draft } = await s.draft(c.id, { recurring_minor: 50000, users: 3, starts: 'renewal', ...over })
        if (draft.needs_approval) await s.owner('POST', `/agreements/${draft.id}/approve`, { edit_revision: 1, digest: draft.digest, reason: 'Agreement tests' })
        expect((await s.issue(draft)).status).toBe(201)
        await seedPaymentMethod(pool, c.id, `token_${randomUUID()}`)
        await pool.query('UPDATE subscriptions SET auto_renew_enabled=true,auto_renew_consent_at=now(),revision=revision+1 WHERE customer_id=$1', [c.id])
        await pool.query('UPDATE customers SET admin_login=$2 WHERE id=$1', [c.id, `${c.id}@example.test`])
        return c
      }
      const above = await sold(), fits = await sold(), stale = await sold(), free = await sold({ recurring_minor: 0 })
      await s.day(on)
      await uses(above.tenant, 4); await uses(free.tenant, 4); await uses(fits.tenant, 3)
      await pool.query("UPDATE usage_snapshots SET observed_at=$2,metrics=jsonb_set(metrics,'{users.limit}','4') WHERE tenant_id=$1", [stale.tenant, new Date(Date.now() - 25 * 3_600_000)])
      const sent = await sendNotices()
      const textTo = (id: string) => { const [mail, ...more] = sent.filter(m => m.to === `${id}@example.test` && m.text.includes('renews on')); expect(more).toEqual([]); return mail!.text }
      const amounts = (text: string) => [...new Set(text.match(/\d+\.\d{2}/g))]
      for (const c of [above, free]) {
        const text = textTo(c.id)
        expect(text).toContain(`Your subscription renews on 2027-04-01 (${when}).`)
        expect(text).toContain('Your usage (users: 4) is above what your new agreement allows (3); if it stays so, the renewal invoice is 800.00 SAR, as in your current agreement. The new agreement starts that day once your usage fits it.')
        expect(text).toContain('استخدامك (عدد المستخدمين: 4) أعلى مما يسمح به اتفاقك الجديد (3)، فإن بقي كذلك تكون فاتورة التجديد 800.00 ر.س. حسب اتفاقك الحالي.')
        expect(text).toContain('800.00 SAR is charged automatically')
        expect(amounts(text)).toEqual(['800.00'])
      }
      for (const c of [fits, stale]) {
        expect(textTo(c.id)).toContain('Your new agreement starts that day, and the renewal invoice becomes 500.00 SAR.')
        expect(textTo(c.id)).toContain('500.00 SAR is charged automatically')
        expect(amounts(textTo(c.id))).toEqual(['500.00'])
      }
    })

    it('waits one day for a usage sample, then renews at the running amount and says so', async () => {
      await s.day('2027-03-01')
      const c = await s.running({ recurring_minor: 80000, users: 5 })
      await uses(c.tenant, 3)
      const lower = (await s.sell(c.id, { recurring_minor: 50000, users: 3, starts: 'renewal' })).body.agreement
      for (const at of ['2027-04-01T00:05:00+03:00', '2027-04-01T23:59:00+03:00']) {
        vi.setSystemTime(new Date(at))
        await expect(s.renewed(c.id)).rejects.toMatchObject({ code: 'usage_unavailable' })
      }
      expect((await attention(pool, true, c.id)).items).toContainEqual(expect.objectContaining({ kind: 'renewal_failed', detail: 'usage_unavailable' }))
      vi.setSystemTime(new Date('2027-04-02T00:05:00+03:00'))
      const { orders } = await s.renewed(c.id)
      expect(orders).toHaveLength(1)
      expect(await s.amounts(orders[0].id)).toEqual([{ kind: 'base', minor: 80000 }])
      expect(await s.row('SELECT period_start::text AS a,period_end::text AS b FROM renewals WHERE order_id=$1', orders[0].id)).toEqual({ a: '2027-04-01', b: '2027-05-01' })
      expect([await s.statusOf(lower.id), await changes(c.id)]).toEqual(['issued', []])
      expect((await attention(pool, true, c.id)).items).toContainEqual(expect.objectContaining({ kind: 'agreement_deferred', agreement_id: lower.id, detail: 'usage_unavailable' }))
      expect(await raised(c.id)).not.toContain('renewal_failed')
      expect(await mailed(c.id)).toEqual([expect.stringContaining('This renewal invoice is 800.00 SAR')])
      await s.renewed(c.id)
      expect((await s.stepsOf(c.id)).filter(step => step === 'agreement.deferred')).toHaveLength(1)
      await s.pay(orders[0].id); await s.rollOver()
      await s.day('2027-05-01'); await uses(c.tenant, 3)
      await s.renewed(c.id)
      expect(await changes(c.id)).toHaveLength(1)
    })

    it('counts that day from its first attempt without a sample, so days without a run bill nothing at the old amount', async () => {
      await s.day('2027-03-01')
      const c = await s.running({ recurring_minor: 80000, users: 5 })
      await uses(c.tenant, 3)
      await s.sell(c.id, { recurring_minor: 50000, users: 3, starts: 'renewal' })
      const awaited = async () => (await s.subscription(c.id)).usage_awaited_since?.toISOString() ?? null
      const without = async (at: string) => { vi.setSystemTime(new Date(at)); await expect(s.renewed(c.id)).rejects.toMatchObject({ code: 'usage_unavailable' }) }
      // Another failure came first and the worker was down on the renewal day: neither counts.
      await pool.query("UPDATE subscriptions SET renewal_failure='earlier',renewal_failed_at='2027-03-20T00:00:00Z' WHERE customer_id=$1", [c.id])
      await without('2027-04-03T09:00:00+03:00'); await without('2027-04-04T08:59:00+03:00')
      expect(await awaited()).toBe('2027-04-03T06:00:00.000Z')
      await uses(c.tenant, 3)
      await s.renewed(c.id)
      expect(await changes(c.id)).toHaveLength(1)
      expect(await awaited()).toBeNull()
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
      const told = await mailed(c.id)
      expect(told).toHaveLength(1)
      expect(told[0]).toContain('For users you have 4 and the new agreement allows 3.'); expect(told[0]).toContain('This renewal invoice is 800.00 SAR')
      expect(told[0]).toContain('عدد المستخدمين: لديك 4، والاتفاق الجديد يسمح بـ 3.')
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

    it('charges no card for the renewal that goes on before the customer was told, and waits for failing mail one day only', async () => {
      /** A customer with a saved card whose new agreement did not start, so the old amount was billed in this run. */
      async function deferred() {
        await s.day('2027-03-01')
        const c = await s.running({ recurring_minor: 80000, users: 5 }), token = `token_${randomUUID()}`, sub = (await s.subscription(c.id)).id
        await seedPaymentMethod(pool, c.id, token)
        await pool.query('UPDATE subscriptions SET auto_renew_enabled=true,auto_renew_consent_at=now(),revision=revision+1 WHERE id=$1', [sub])
        await uses(c.tenant, 3)
        await s.sell(c.id, { recurring_minor: 50000, users: 3, starts: 'renewal' })
        await s.day('2027-04-01'); await uses(c.tenant, 4)
        const { orders: [order] } = await s.renewed(c.id), adapter = new SimulatorAdapter().addToken(token)
        const charge = () => chargeSavedCards(pool, { now: new Date(), adapter, returnOrigin: fixedReturnOrigin('https://liwan.test'), subscription_id: sub })
        const charged = async () => { await charge(); return (await pool.query("SELECT amount_minor::int AS minor FROM payment_attempts WHERE order_id=$1 AND kind='saved_card'", [order.id])).rows }
        return { ...c, sub, charged }
      }
      const told = await deferred()
      expect(await told.charged()).toEqual([])
      expect(await mailed(told.id)).toHaveLength(1)
      expect(await told.charged()).toEqual([{ minor: 80000 }])

      const unreachable = await deferred()
      const age = (hours: number) => pool.query("UPDATE commercial_outbox SET created_at=now()-make_interval(hours=>$2) WHERE aggregate_id=$1 AND payload->>'type'='agreement_deferred'", [unreachable.sub, hours])
      await age(DEFERRED_NOTICE_HOLD_HOURS - 1)
      expect(await unreachable.charged()).toEqual([])
      await age(DEFERRED_NOTICE_HOLD_HOURS + 1)
      expect(await unreachable.charged()).toEqual([{ minor: 80000 }])
    })

    /** A customer on its renewal day, whose lower agreement fits the last sample and was ordered. */
    async function placed() {
      await s.day('2027-03-01')
      const c = await s.running({ recurring_minor: 80000, users: 5 })
      await uses(c.tenant, 3)
      const lower = (await s.sell(c.id, { recurring_minor: 50000, users: 3, starts: 'renewal' })).body.agreement
      await s.day('2027-04-01'); await uses(c.tenant, 3)
      expect((await s.renewed(c.id)).orders).toEqual([])
      return { ...c, lower, change: (await changes(c.id))[0] }
    }
    it('that the workspace refuses before writing is taken back: the renewal is billed as before, the customer is told first, and the next renewal tries again', async () => {
      const c = await placed()
      const job = await failDelivery(c.change.id, c.tenant, 'downgrade_below_usage', false)
      expect(await s.row('SELECT cancelled,fulfillment_state FROM orders WHERE id=$1', c.change.id)).toEqual({ cancelled: true, fulfillment_state: 'failed' })
      expect((await s.row('SELECT state FROM shared_jobs WHERE id=$1', job)).state).toBe('failed')
      expect((await s.subscription(c.id)).target_revision_id).toBeNull()
      expect([await s.statusOf(c.agreement.id), await s.statusOf(c.lower.id)]).toEqual(['active', 'issued'])
      expect((await attention(pool, true, c.id)).items).toContainEqual(expect.objectContaining({ kind: 'agreement_deferred', agreement_id: c.lower.id, detail: 'downgrade_below_usage' }))
      // The notice leaves before the renewal exists.
      const [told] = await mailed(c.id)
      expect(told).toContain('because you use more than it allows'); expect(told).toContain('This renewal invoice is 800.00 SAR'); expect(told).toContain('800.00 ر.س.')
      const { orders: [first] } = await s.renewed(c.id)
      expect(await s.amounts(first.id)).toEqual([{ kind: 'base', minor: 80000 }])
      await s.renewed(c.id)
      expect(await changes(c.id)).toHaveLength(1)
      expect((await s.stepsOf(c.id)).filter(step => step === 'agreement.deferred')).toHaveLength(1)
      await s.pay(first.id); await s.rollOver()
      await s.day('2027-05-01'); await uses(c.tenant, 3)
      await s.renewed(c.id)
      const again = (await changes(c.id))[1]
      expect(again).toMatchObject({ cancelled: false, payment_state: 'not_required' })
      expect(await raised(c.id)).not.toContain('agreement_deferred')
      await s.deliver(again.id)
      expect(await s.statusOf(c.lower.id)).toBe('active')
      expect(await s.amounts((await s.renewed(c.id)).orders[1].id)).toEqual([{ kind: 'base', minor: 50000 }])
    })
    it('names the limit when a sample taken since shows it', async () => {
      const c = await placed()
      await s.day('2027-04-01'); vi.setSystemTime(new Date(Date.now() + 60_000)); await uses(c.tenant, 4)
      await failDelivery(c.change.id, c.tenant, 'downgrade_below_usage', false)
      expect((await attention(pool, true, c.id)).items).toContainEqual(expect.objectContaining({ kind: 'agreement_deferred', detail: 'users.limit 4/3' }))
      expect(await mailed(c.id)).toEqual([expect.stringContaining('For users you have 4 and the new agreement allows 3.')])
    })
    it('holds the renewal, and says so, while the workspace may have been changed', async () => {
      const c = await placed()
      await failDelivery(c.change.id, c.tenant, 'observed_mismatch', true)
      expect((await s.row('SELECT cancelled FROM orders WHERE id=$1', c.change.id)).cancelled).toBe(false)
      await pool.query("UPDATE orders SET fulfillment_state='needs_intervention' WHERE id=$1", [c.change.id])
      await expect(s.renewed(c.id)).rejects.toMatchObject({ code: 'scheduled_start_unsettled' })
      expect((await attention(pool, true, c.id)).items).toContainEqual(expect.objectContaining({ kind: 'renewal_failed', detail: 'scheduled_start_unsettled' }))
      await pool.query("UPDATE orders SET fulfillment_state='queued' WHERE id=$1", [c.change.id]); await s.deliver(c.change.id)
      expect(await s.amounts((await s.renewed(c.id)).orders[0].id)).toEqual([{ kind: 'base', minor: 50000 }])
      expect(await raised(c.id)).not.toContain('renewal_failed')
    })
  })

  describe('a renewal after its first period', () => {
    it('moves the period the subscription view answers, which a change is billed for', async () => {
      await s.day('2027-03-01')
      const c = await s.running({ recurring_minor: 80000 })
      expect((await getSubscription(pool, c.id))!.current_period).toEqual({ start: '2027-03-01', end: '2027-04-01' })
      await s.day('2027-04-01')
      await s.pay((await s.renewed(c.id)).orders[0].id); await s.rollOver()
      const view = (await getSubscription(pool, c.id))!
      expect(view.applied!.period_end).toBe('2027-04-01')
      expect(view.current_period).toEqual({ start: '2027-04-01', end: '2027-05-01' })
    })
    it('is billed again when its money went back before it was delivered, and credited once', async () => {
      await s.day('2027-03-01')
      const c = await s.running({ recurring_minor: 80000 })
      await s.day('2027-04-01')
      const { orders: [first] } = await s.renewed(c.id)
      await s.pay(first.id); await refundedAtProvider(first.id)
      for (let i = 0; i < 2; i++) await processRefundOutbox(pool)
      expect(await notes(first.id)).toEqual([{ minor: 80000, status: 'pending', invoice: 'credit_pending' }])
      await s.rollOver()
      const again = (await s.renewed(c.id)).orders
      expect(again).toHaveLength(2)
      expect(again[0]).toMatchObject({ cancelled: true, payment_state: 'refunded' })
      await s.pay(again[1].id); await s.rollOver()
      expect((await s.subscription(c.id)).renews).toBe('2027-05-01')
    })
  })

  describe('a payment that goes back before its order is delivered', () => {
    const state = (id: string) => s.row('SELECT payment_state,cancelled FROM orders WHERE id=$1', id)
    const credits = async (id: string) => (await notes(id)).map(note => note.minor).sort((a, b) => a - b)
    const partial = async (customer: string) => (await raised(customer)).filter(kind => kind === 'refund_partial').length
    /** Each cumulative figure reaches the server twice, as two events. */
    async function back(orderId: string, ...figures: number[]) {
      for (const minor of figures) for (let i = 0; i < 2; i++) { await refundedAtProvider(orderId, minor); await processRefundOutbox(pool) }
    }
    const WHOLE = [['in two parts', 20000], ['at once', null]] as const
    const figuresOf = (first: number | null, total: number) => first ? [first, total] : [total]
    const creditsOf = (first: number | null, total: number) => first ? [first, total - first].sort((a, b) => a - b) : [total]

    it('in part: a first deal stays paid, starts, and renews for its next period only', async () => {
      await s.day('2027-03-01')
      const c = await s.customer(), { agreement, order } = (await s.sell(c.id)).body
      await s.pay(order.id); await back(order.id, 20000)
      expect(await state(order.id)).toEqual({ payment_state: 'paid', cancelled: false })
      expect(await notes(order.id)).toEqual([{ minor: 20000, status: 'pending', invoice: 'credit_pending' }])
      expect(await partial(c.id)).toBe(1)
      expect((await attention(pool, false, c.id)).items.some(item => item.kind === 'refund_partial')).toBe(false)
      expect(await s.withdraw(agreement.id)).toMatchObject({ status: 409, body: { code: 'agreement_paid' } })
      await s.deliver(order.id)
      expect(await s.statusOf(agreement.id)).toBe('active')
      expect((await s.renewed(c.id)).orders).toEqual([])
      await s.day('2027-04-01')
      const { orders } = await s.renewed(c.id)
      expect(orders).toHaveLength(1)
      expect(await s.amounts(orders[0].id)).toEqual([{ kind: 'base', minor: 50000 }])
      expect(await credits(order.id)).toEqual([20000])
      await pool.query("UPDATE invoice_adjustments SET status='refunded',refund_reference=$2,refunded_by='account:1',refunded_at=now() WHERE invoice_id=$1", [(await s.invoiceOf(order.id)).id, randomUUID()])
      expect(await partial(c.id)).toBe(0)
    })
    it.each(WHOLE)('whole, %s: a first deal can be withdrawn and bills nothing', async (_, first) => {
      await s.day('2027-03-01')
      const c = await s.customer(), { agreement, order } = (await s.sell(c.id)).body
      await s.pay(order.id); await back(order.id, ...figuresOf(first, 50000))
      expect((await state(order.id)).payment_state).toBe('refunded')
      expect(await credits(order.id)).toEqual(creditsOf(first, 50000))
      expect(await partial(c.id)).toBe(0)
      expect((await s.withdraw(agreement.id)).status).toBe(200)
      await s.day('2027-04-01')
      expect((await s.renewed(c.id)).orders).toEqual([])
    })

    /** A customer half way through its month, that paid for a higher agreement. */
    async function raisedDeal() {
      await s.day('2027-03-01')
      const c = await s.running({ recurring_minor: 50000 })
      await s.day('2027-03-16')
      const { agreement, order } = (await s.sell(c.id, { recurring_minor: 150000 })).body
      await s.pay(order.id)
      return { ...c, next: agreement, change: order, total: Number((await s.invoiceOf(order.id)).total_minor) }
    }
    /** The log steps that took the new agreement back. */
    const withdrawn = async (c: { id: string; next: { id: string } }) => (await pool.query("SELECT actor,reason,changes->'agreement_status' AS status FROM audit_events WHERE step='agreement.withdrawn' AND customer_id=$1 AND subject=$2", [c.id, c.next.id])).rows
    it('in part: a change stays paid, is delivered, and the next renewal bills the new amount', async () => {
      const c = await raisedDeal()
      await back(c.change.id, 20000)
      expect(await state(c.change.id)).toEqual({ payment_state: 'paid', cancelled: false })
      expect(await credits(c.change.id)).toEqual([20000])
      expect(await partial(c.id)).toBe(1)
      expect(await s.withdraw(c.next.id)).toMatchObject({ status: 409, body: { code: 'agreement_paid' } })
      await s.deliver(c.change.id)
      await s.day('2027-04-01')
      const { orders } = await s.renewed(c.id)
      expect(orders).toHaveLength(1)
      expect(await s.amounts(orders[0].id)).toEqual([{ kind: 'base', minor: 150000 }])
    })
    it.each(WHOLE)('whole, %s: a change closes by itself, and the renewal bills the agreement that runs', async (_, first) => {
      const c = await raisedDeal()
      await back(c.change.id, ...figuresOf(first, c.total))
      expect(await state(c.change.id)).toEqual({ payment_state: 'refunded', cancelled: true })
      expect(await credits(c.change.id)).toEqual(creditsOf(first, c.total))
      expect(await withdrawn(c)).toEqual([{ actor: 'system:billing', reason: 'recorded', status: { from: 'issued', to: 'withdrawn' } }])
      expect([await s.statusOf(c.agreement.id), await s.statusOf(c.next.id)]).toEqual(['active', 'withdrawn'])
      expect(await s.withdraw(c.next.id)).toMatchObject({ status: 409, body: { code: 'agreement_not_issued' } })
      await s.rollOver()
      expect((await appliedAgreement(pool as never, (await s.subscription(c.id)).id))!.id).toBe(c.agreement.id)
      await s.day('2027-04-01')
      await s.renewed(c.id)
      const { orders } = await s.renewed(c.id)
      expect(orders).toHaveLength(1)
      expect(await s.amounts(orders[0].id)).toEqual([{ kind: 'base', minor: 50000 }])
    })
    it.each([['branch_add', true], ['branch_restore', true], ['branch_add', false], ['branch_restore', false]] as const)('whole: a paid %s closes by itself, its branch takes no place, and the renewal bills the agreement that runs (its own agreement: %s)', async (kind, own) => {
      const c = await raisedDeal(), branch = randomUUID(), restored = kind === 'branch_restore'
      const { id: subscription } = await s.subscription(c.id)
      // As a branch order placed before agreements stands after the upgrade.
      await transaction(pool, async client => {
        await client.query('SET LOCAL session_replication_role=replica')
        await client.query('UPDATE orders SET kind=$2 WHERE id=$1', [c.change.id, kind])
        if (!own) {
          await client.query('UPDATE subscription_revisions SET agreement_id=$2 WHERE id=(SELECT target_revision_id FROM orders WHERE id=$1)', [c.change.id, c.agreement.id])
          await client.query("UPDATE agreements SET status='withdrawn' WHERE id=$1", [c.next.id])
        }
      })
      await pool.query("INSERT INTO commercial_branches(id,subscription_id,tenant_id,name,kind,billing,state,odoo_company_id,order_id) VALUES($1,$2,$3,'North','extra','paid','pending',$4,$5)", [branch, subscription, c.tenant, restored ? 77 : null, c.change.id])
      await back(c.change.id, c.total)
      expect(await state(c.change.id)).toEqual({ payment_state: 'refunded', cancelled: true })
      expect((await s.row('SELECT state FROM commercial_branches WHERE id=$1', branch)).state).toBe(restored ? 'archived' : 'failed')
      expect((await s.subscription(c.id)).target_revision_id).toBeNull()
      expect([await s.statusOf(c.agreement.id), await s.statusOf(c.next.id)]).toEqual(['active', 'withdrawn'])
      await s.day('2027-04-01')
      const { orders } = await s.renewed(c.id)
      expect(await Promise.all(orders.map(o => s.amounts(o.id)))).toEqual([[{ kind: 'base', minor: 50000 }]])
    })
    it('whole: a branch order whose delivery failed is closed by recovery', async () => {
      const c = await raisedDeal()
      await pool.query("UPDATE orders SET kind='branch_add',payment_state='refunded',fulfillment_state='failed' WHERE id=$1", [c.change.id])
      await recoverPaidFulfillment(pool, new Date(Date.now() + 3_600_000))
      expect(await state(c.change.id)).toEqual({ payment_state: 'refunded', cancelled: true })
      expect(await s.statusOf(c.next.id)).toBe('withdrawn')
    })
    it.each([['wrote nothing: the change closes and the renewal bills the agreement that runs', false], ['may have written: the change stays for a person', true]] as const)('whole, during a delivery that %s', async (_, wrote) => {
      const c = await raisedDeal()
      const job = await failDelivery(c.change.id, c.tenant, 'runtime_unavailable', wrote)
      await back(c.change.id, c.total)
      expect(await state(c.change.id)).toEqual({ payment_state: 'refunded', cancelled: false })
      expect(await s.statusOf(c.next.id)).toBe('issued')
      // The worker takes the job again and is refused, because the order is paid no longer.
      await pool.query(`UPDATE shared_jobs SET state='needs_intervention',journal=journal||'{"error_code":"order_not_released"}' WHERE id=$1`, [job])
      await failFulfillment(pool, { order_id: c.change.id, code: 'order_not_released' })
      for (let i = 0; i < 2; i++) await recoverPaidFulfillment(pool, new Date(Date.now() + 3_600_000))
      expect(await state(c.change.id)).toEqual({ payment_state: 'refunded', cancelled: !wrote })
      expect(await s.statusOf(c.next.id)).toBe(wrote ? 'issued' : 'withdrawn')
      expect(await withdrawn(c)).toHaveLength(wrote ? 0 : 1)
      expect(await credits(c.change.id)).toEqual([c.total])
      await s.day('2027-04-01')
      const { orders } = await s.renewed(c.id)
      expect(await Promise.all(orders.map(o => s.amounts(o.id)))).toEqual(wrote ? [] : [[{ kind: 'base', minor: 50000 }]])
    })

    async function paidRenewal() {
      await s.day('2027-03-01')
      const c = await s.running({ recurring_minor: 80000 })
      await s.day('2027-04-01')
      const { orders: [order] } = await s.renewed(c.id)
      await s.pay(order.id)
      return { ...c, renewal: order }
    }
    it('in part: a renewal keeps its period, which is never billed again', async () => {
      const c = await paidRenewal()
      await back(c.renewal.id, 20000)
      expect(await state(c.renewal.id)).toEqual({ payment_state: 'paid', cancelled: false })
      expect(await credits(c.renewal.id)).toEqual([20000])
      expect(await partial(c.id)).toBe(1)
      expect((await s.renewed(c.id)).orders).toHaveLength(1)
      await s.rollOver()
      expect((await s.subscription(c.id)).renews).toBe('2027-05-01')
      expect((await s.renewed(c.id)).orders).toHaveLength(1)
      await s.day('2027-05-01')
      const { orders } = await s.renewed(c.id)
      expect(orders).toHaveLength(2)
      expect(await s.amounts(orders[1].id)).toEqual([{ kind: 'base', minor: 80000 }])
    })
    it.each(WHOLE)('whole, %s: a renewal is closed and its period billed again, once', async (_, first) => {
      const c = await paidRenewal()
      await back(c.renewal.id, ...figuresOf(first, 80000))
      expect(await state(c.renewal.id)).toEqual({ payment_state: 'refunded', cancelled: true })
      expect(await credits(c.renewal.id)).toEqual(creditsOf(first, 80000))
      await s.renewed(c.id)
      const { orders } = await s.renewed(c.id)
      expect(orders).toHaveLength(2)
      expect(await s.amounts(orders[1].id)).toEqual([{ kind: 'base', minor: 80000 }])
      expect((await s.subscription(c.id)).renews).toBe('2027-04-01')
      await s.pay(orders[1].id); await s.rollOver()
      expect((await s.subscription(c.id)).renews).toBe('2027-05-01')
    })
  })

  describe('the end of an agreement', () => {
    const ending = async (customer: string, mayDeal = true) => (await attention(pool, true, customer, false, mayDeal)).items.filter(item => item.kind === 'agreement_ending')
    it('stops no renewal, at the same amount', async () => {
      await s.day('2027-03-01')
      const c = await s.running({ recurring_minor: 80000, term_months: null, end_date: '2027-04-15' })
      for (const date of ['2027-04-01', '2027-05-01']) {
        await s.day(date)
        const order = (await s.renewed(c.id)).orders.at(-1)
        expect(await s.amounts(order.id)).toEqual([{ kind: 'base', minor: 80000 }])
        await s.pay(order.id); await s.rollOver()
      }
    })
    it('is raised to sales from 30 days before it until something follows it', async () => {
      const c = await s.running({ recurring_minor: 80000 }), on = (days: number) => riyadhDate(new Date(Date.now() + days * 86_400_000))
      /** Runs the same agreement with another end, as if that many days were left. */
      const endsIn = async (days: number) => {
        const id = randomUUID()
        await pool.query(`INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,charge_id,agreement_id)
          SELECT $2,r.subscription_id,s.revision+1,jsonb_set(r.snapshot,'{term_end}',to_jsonb($3::text)),r.charge_id,r.agreement_id
          FROM subscription_revisions r JOIN subscriptions s ON s.applied_revision_id=r.id WHERE s.customer_id=$1`, [c.id, id, on(days)])
        await pool.query('UPDATE subscriptions SET applied_revision_id=$2,revision=revision+1 WHERE customer_id=$1', [c.id, id])
      }
      await endsIn(31)
      expect(await ending(c.id)).toEqual([])
      await endsIn(30)
      expect(await ending(c.id)).toEqual([expect.objectContaining({ agreement_id: c.agreement.id, customer_id: c.id, detail: on(30) })])
      expect(await ending(c.id, false)).toEqual([])
      await endsIn(-20)
      expect(await ending(c.id)).toHaveLength(1)
      const next = (await s.draft(c.id, { recurring_minor: 90000 })).body
      expect(await ending(c.id)).toHaveLength(1)
      await s.issue(next); expect(await ending(c.id)).toEqual([])
      await s.withdraw(next.id); expect(await ending(c.id)).toHaveLength(1)
      await pool.query("UPDATE subscriptions SET cancel_requested_at=now(),cancel_requested_by='customer',revision=revision+1 WHERE customer_id=$1", [c.id])
      expect(await ending(c.id)).toEqual([])
    })
  })

  describe('a staff refund', () => {
    const STAFF = { issuer: 'vendor-test', actorUid: 7 }
    const ends = async (invoice: string) => (await refundEndingInvoices(pool, [invoice])).has(invoice)
    const refund = async (invoice: string) => {
      const note = await requestInvoiceRefund(pool, { invoice_id: invoice, actor: STAFF, reason: 'Staff agreed to refund' })
      return refundCreditNote(pool, { adjustment_id: note.id, actor: STAFF, request: { external_reference: `REF-${randomUUID()}`, reason: 'Refunded by transfer' } })
    }
    /** Paid on 1 March, renewed and paid on 1 April and 1 May, and seen on 10 May: three paid periods, the third running. */
    async function threePeriods() {
      await s.day('2027-03-01')
      const c = await s.running({ recurring_minor: 80000 })
      for (const day of ['2027-04-01', '2027-05-01']) { await s.day(day); await s.pay((await s.renewed(c.id)).orders.at(-1).id); await s.rollOver() }
      await s.day('2027-05-10')
      const invoices = (await pool.query("SELECT i.id FROM invoices i JOIN orders o ON o.id=i.order_id WHERE i.customer_id=$1 AND i.kind IN ('initial','renewal') ORDER BY i.period_start", [c.id])).rows.map(r => r.id as string)
      expect(invoices).toHaveLength(3)
      return { c, invoices }
    }
    it('of the period running now ends the subscription, and the console says so before it is asked', async () => {
      const { c, invoices: [first, second, running] } = await threePeriods()
      expect([await ends(first!), await ends(second!), await ends(running!)]).toEqual([false, false, true])
      await refund(running!)
      expect((await s.subscription(c.id)).state).toBe('cancelled')
    })
    it('of an older, finished period is money back only', async () => {
      const { c, invoices: [, second] } = await threePeriods()
      await refund(second!)
      expect((await s.subscription(c.id)).state).toBe('active')
    })
    it('of a change invoice never ends a subscription, even one whose life paid nothing else', async () => {
      await s.day('2027-03-01')
      const c = await s.customer(), { order } = (await s.sell(c.id, { trial_days: 14 })).body
      await s.deliver(order.id)
      const sub = (await s.subscription(c.id)).id
      await pool.query("UPDATE subscriptions SET state='active',revision=revision+1 WHERE id=$1", [sub])
      const changeOrder = randomUUID(), invoice = randomUUID()
      await pool.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,charge_id,target_revision_id,payment_state,fulfillment_state,effective_at,idempotency_key,request_digest,due_now_minor,currency,exponent)
        SELECT $1,customer_id,subscription_id,'change',$3,target_revision_id,'paid','applied',now(),$4,'d',30000,currency,exponent FROM orders WHERE id=$2`, [changeOrder, order.id, await seedCharge(pool, sub), `k-${changeOrder}`])
      await pool.query(`INSERT INTO invoices(id,number,customer_id,subscription_id,order_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,paid_at,issued_at)
        SELECT $1::uuid,'INV-C-'||left($1::text,8),customer_id,subscription_id,$2,'change','paid',currency,exponent,30000,0,30000,'2027-03-01','2027-04-01',now(),now() FROM orders WHERE id=$2`, [invoice, changeOrder])
      await pool.query(`INSERT INTO invoice_lines(id,invoice_id,position,key,kind,timing,description,quantity,unit_minor,amount_minor,currency,exponent,period_start,period_end,source_revision_id)
        SELECT $1,$2,0,'base','base','now','Change',1,30000,30000,'SAR',2,'2027-03-01','2027-04-01',target_revision_id FROM orders WHERE id=$3`, [randomUUID(), invoice, changeOrder])
      await pool.query(`INSERT INTO invoice_adjustments(id,invoice_id,customer_id,kind,reason,amount_minor,currency,exponent,status,created_by,origin,cause)
        VALUES($1,$2,$3,'credit_note','Staff refund',30000,'SAR',2,'pending','vendor:7','vendor','vendor_refund')`, [randomUUID(), invoice, c.id])
      expect(await ends(invoice)).toBe(false)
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
      await claimBankTransfer(pool, { invoice_id: invoice.id, customer_id: c.id, body: { value_date: riyadhDate(new Date()) } })
      expect(await s.withdraw(agreement.id)).toMatchObject({ status: 409, body: { code: 'transfer_claimed' } })
      expect((await s.invoiceOf(order.id)).status).toBe('issued')
    })
    it('can be withdrawn once its money went back undelivered, and the customer can be sold another', async () => {
      const c = await s.customer(), { agreement, order } = (await s.sell(c.id)).body
      await s.pay(order.id); await refundedAtProvider(order.id)
      expect((await s.row('SELECT payment_state FROM orders WHERE id=$1', order.id)).payment_state).toBe('refunded')
      await processRefundOutbox(pool)
      expect(await notes(order.id)).toEqual([{ minor: 50000, status: 'pending', invoice: 'credit_pending' }])
      expect(await s.withdraw(agreement.id)).toMatchObject({ status: 200, body: { status: 'withdrawn' } })
      const next = await s.sell(c.id, { recurring_minor: 70000 })
      expect(next.status, JSON.stringify(next.body)).toBe(201)
      await s.pay(next.body.order.id); await s.deliver(next.body.order.id)
      expect((await appliedAgreement(pool as never, (await s.subscription(c.id)).id))!.id).toBe(next.body.agreement.id)
    })
    it('is offered for withdrawal exactly while the server takes it back', async () => {
      const c = await s.customer(), made = (await s.draft(c.id)).body
      const offered = async () => (await s.sales('GET', `/agreements/${made.id}`)).body.withdrawable
      expect(made.withdrawable).toBe(false)
      const { body: { order } } = await s.issue(made)
      expect(await offered()).toBe(true)
      await s.pay(order.id)
      expect(await offered()).toBe(false)
      expect(await s.withdraw(made.id)).toMatchObject({ status: 409, body: { code: 'agreement_paid' } })
      await pool.query("UPDATE orders SET payment_state='refunded',fulfillment_state='applying' WHERE id=$1", [order.id])
      expect(await offered()).toBe(false)
      expect(await s.withdraw(made.id)).toMatchObject({ status: 409, body: { code: 'subscription_change_pending' } })
      await pool.query("UPDATE orders SET fulfillment_state='failed' WHERE id=$1", [order.id])
      expect(await offered()).toBe(true)
      expect((await s.withdraw(made.id)).status).toBe(200)
      expect(await offered()).toBe(false)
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
