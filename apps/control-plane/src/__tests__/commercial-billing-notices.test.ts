import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { setup, client, money, monthly, seedPaymentMethod, url } from './commercial-helpers.js'
import { acceptQuote } from '../commercial/orders.js'
import { createQuoteForCustomer } from '../commercial/quotes.js'
import { SimulatorAdapter } from '../commercial/payment-simulator.js'
import { generateRenewals, applyDunning } from '../commercial/renewals.js'
import { verifyReturnedAttempt } from '../commercial/payments.js'
import { cadenceText, countText, daysText, formatMoney, sendBillingNotices, billingNotice as billingContent, storageText } from '../commercial/billing-notices.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { riyadhDate } from '@liwan/commercial-contracts'
import { chargeSavedCards } from '../commercial/saved-card-charges.js'
import { renderMail } from '../commercial/mail-layout.js'
const billingNotice = (...args: Parameters<typeof billingContent>) => renderMail(billingContent(...args))

const suite = url ? describe : describe.skip
suite('live PostgreSQL billing notices', () => {
  const pool = new Pool({ connectionString: url, max: 6 }), api = client(pool)
  const vendor: any = { actor_id: '7', kind: 'vendor', customer_id: null, tenant_id: null, capabilities: ['vendor.subscriptions.manage'] }
  const now = new Date('2026-10-02T08:00:00Z')
  let suspend: any, free: any, noRenew: any, shortGrace: any
  async function plan(auto_suspend: boolean, grace_days: number, price = 10000, autoRenew = true) {
    const c = await api('POST', '/plans', { name: `Notice ${randomUUID()}`, audience: { kind: 'public' }, term_months: 12, currency: 'SAR', prices: [{ cadence: monthly, amount: money(price) }], platform_limits: {},
      included_bundle_revision_ids: [], optional_bundle_revision_ids: [], included_extra_branches: 1, extra_branch_prices: [{ cadence: monthly, amount: money(5000) }], extra_branches_limit: null,
      included_users: 1, included_storage_mb: 0, storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400, user_prices: [{ cadence: monthly, amount: money(0) }],
      storage_prices: [{ cadence: monthly, amount: money(0) }], policy_revision_id: '6f1c3d8e-0000-4000-8000-000000000001', trial_days: 0, grace_days, auto_suspend, auto_renew_allowed: autoRenew })
    const v = await api('POST', `/plans/${c.body.id}/validate`, { edit_revision: 1, reason: 'Notice acceptance' })
    return (await api('POST', `/plans/${c.body.id}/publish`, { edit_revision: v.body.edit_revision, reason: 'Notice acceptance' })).body
  }
  beforeAll(async () => {
    const { version } = await setup(pool)
    await api('POST', '/catalog/releases', { catalog_version: version, reason: 'Notice acceptance' })
    suspend = await plan(true, 7); free = await plan(true, 7, 0); noRenew = await plan(true, 7, 10000, false); shortGrace = await plan(true, 1)
  })
  beforeEach(async () => { await pool.query('TRUNCATE customers CASCADE'); await pool.query('TRUNCATE commercial_outbox') })
  afterAll(async () => { await pool.end() })
  async function subscription(renewalAt: string, p = suspend) {
    const customer = randomUUID()
    await pool.query('INSERT INTO customers(id,name,admin_name,admin_login) VALUES($1,$2,$3,$4)', [customer, 'Notice customer', 'Manager', `${customer}@example.test`])
    const quote = await createQuoteForCustomer(pool, { customer_id: customer, request: { kind: 'new', plan_revision_id: p.id, bundle_revision_ids: [], cadence: monthly, requested_extra_branches: 0, requested_users: 1, requested_storage_mb: 0 } })
    const { order } = await acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: 0, idempotency_key: randomUUID() }, vendor)
    await pool.query("UPDATE orders SET payment_state='paid',fulfillment_state='applied' WHERE id=$1", [order.id])
    await pool.query("UPDATE invoices SET status='paid',paid_at=now() WHERE order_id=$1", [order.id])
    await pool.query("UPDATE subscriptions SET applied_revision_id=target_revision_id,target_revision_id=NULL,state='active',renewal_at=$2,revision=revision+1 WHERE id=$1", [order.subscription_id, renewalAt])
    return { customer, id: order.subscription_id as string }
  }
  const mailbox = () => { const sent: any[] = []; return { sent, mail: { send: async (m: any) => { sent.push(m); return { accepted: true, provider_message_id: 'p' } } } } }
  const rows = async (type?: string) => (await pool.query("SELECT status,payload FROM commercial_outbox WHERE kind='billing.notice' AND ($1::text IS NULL OR payload->>'type'=$1) ORDER BY created_at", [type ?? null])).rows
  const returnOrigin = fixedReturnOrigin('https://liwan.test')

  it('sends the renewal notice once, links the subscription page and sends a missed threshold late', async () => {
    const s = await subscription('2026-10-05') // 3 days left
    const { sent, mail } = mailbox()
    expect(await sendBillingNotices(pool, { now, mail, returnOrigin })).toBe(1)
    expect(await sendBillingNotices(pool, { now, mail, returnOrigin })).toBe(0)
    expect(sent).toHaveLength(1)
    expect(sent[0].to).toBe(`${s.customer}@example.test`)
    expect(sent[0].text).toContain('https://liwan.test/subscription')
    expect(sent[0].text).toContain('https://liwan.test/\n')
    // Next day nothing is queued for threshold 3 again, but the missed threshold 1 is sent late (a day of downtime skipped 2 days).
    expect(await sendBillingNotices(pool, { now: new Date('2026-10-04T08:00:00Z'), mail, returnOrigin })).toBe(1)
    expect((await rows('renewal_upcoming')).map(r => r.status)).toEqual(['done', 'done'])
  })
  it('sends nothing for a renewal further than 7 days, due today, held by a lock or owing nothing', async () => {
    await subscription('2026-10-20')
    await subscription('2026-10-02')
    await subscription('2026-10-04', free)
    const { sent, mail } = mailbox()
    expect(await sendBillingNotices(pool, { now, mail, returnOrigin })).toBe(0)
    expect(sent).toHaveLength(0)
    expect(await rows()).toHaveLength(0)
  })
  it('sends no renewal notice to a subscription held by a free-base lock', async () => {
    const s = await subscription('2026-10-05')
    const revision = (await pool.query('SELECT applied_revision_id FROM subscriptions WHERE id=$1', [s.id])).rows[0].applied_revision_id
    await pool.query(`INSERT INTO free_base_locks(subscription_id,pre_lock_revision_id,period_start,trial_ended_at,cause,state)
      VALUES($1,$2,'2026-10-01',now(),'trial_end','pending')`, [s.id, revision])
    const { sent, mail } = mailbox()
    expect(await sendBillingNotices(pool, { now, mail, returnOrigin })).toBe(0)
    expect(sent).toHaveLength(0)
    expect(await rows()).toHaveLength(0)
  })
  it('reads the day count correctly in Arabic and English', () => {
    expect([1, 2, 3, 10, 11, 30].map(n => daysText(n, 'ar'))).toEqual(['يوم واحد', 'يومان', '3 أيام', '10 أيام', '11 يومًا', '30 يومًا'])
    expect([1, 2, 7].map(n => daysText(n, 'en'))).toEqual(['1 day', '2 days', '7 days'])
    const text = billingNotice({ type: 'renewal_upcoming', subscription_id: randomUUID(), renewal_on: '2026-10-03' }, 1).text
    expect(text).toContain('(بعد يوم واحد)')
    expect(text).toContain('(in 1 day)')
    expect(text).not.toContain('https://')
    const named = billingNotice({ type: 'payment_received', subscription_id: randomUUID() }, 0, { origin: 'https://t1.liwan.test', name: 'Acme' }).text
    expect(named).toContain('Acme\nhttps://t1.liwan.test/')
    expect(named).toContain('https://t1.liwan.test/subscription')
  })
  it('says a suspended workspace is read-only until payment, in both languages', () => {
    const text = billingNotice({ type: 'suspended', subscription_id: randomUUID(), grace_ends_on: '2026-10-05' }, 0).text
    expect(text).toContain('للقراءة والتصدير فقط')
    expect(text).toContain('your workspace is read-only')
    for (const notice of [{ type: 'suspension_warning', subscription_id: randomUUID(), grace_ends_on: '2026-10-05' }, { type: 'overdue', subscription_id: randomUUID(), grace_ends_on: '2026-10-05' }] as const) {
      const warning = billingNotice(notice, 2).text
      expect(warning).toContain('للقراءة والتصدير فقط')
      expect(warning).toContain('read-only')
    }
  })
  it('does not send a renewal notice that stopped being true', async () => {
    const s = await subscription('2026-10-05')
    const { sent, mail } = mailbox()
    // Queue it, then cancel before the send: queue via a failing mail so the row stays pending.
    await sendBillingNotices(pool, { now, mail: { send: async () => { throw new Error('smtp_down') } }, returnOrigin })
    await pool.query("UPDATE subscriptions SET state='cancelled',revision=revision+1 WHERE id=$1", [s.id])
    await pool.query("UPDATE commercial_outbox SET next_attempt_at=now()")
    expect(await sendBillingNotices(pool, { now, mail, returnOrigin })).toBe(0)
    expect(sent).toHaveLength(0)
    expect((await rows('renewal_upcoming'))[0]!.status).toBe('done')
  })
  it('keeps the row retryable when the mail fails', async () => {
    await subscription('2026-10-05')
    const { sent, mail } = mailbox()
    expect(await sendBillingNotices(pool, { now, mail: { send: async () => { throw new Error('smtp_down') } }, returnOrigin })).toBe(0)
    const [row] = await rows('renewal_upcoming')
    expect(row).toMatchObject({ status: 'pending', payload: { error: 'smtp_down' } })
    await pool.query("UPDATE commercial_outbox SET next_attempt_at=now()")
    expect(await sendBillingNotices(pool, { now, mail, returnOrigin })).toBe(1)
    expect(sent).toHaveLength(1)
  })
  it('queues overdue and suspended notices in the dunning transaction and warns before suspension', async () => {
    const s = await subscription('2026-10-01')
    await generateRenewals(pool, { now, returnOrigin })
    const due = new Date((await pool.query('SELECT max(due_at) AS at FROM invoices WHERE subscription_id=$1', [s.id])).rows[0].at)
    const pastDue = new Date(due.getTime() + 1000)
    await applyDunning(pool, { now: pastDue })
    await applyDunning(pool, { now: pastDue })
    expect((await rows('overdue'))).toHaveLength(1)
    expect(await rows('suspended')).toHaveLength(0)
    const { sent, mail } = mailbox()
    expect(await sendBillingNotices(pool, { now: pastDue, mail, returnOrigin })).toBe(1)
    expect(sent[0].subject).toContain('لم تُسدَّد')
    // Grace is 7 days: 3 days before it ends, the warning goes once.
    const warn = new Date(due.getTime() + 4.5 * 86_400_000)
    expect(await sendBillingNotices(pool, { now: warn, mail, returnOrigin })).toBe(1)
    expect(await sendBillingNotices(pool, { now: warn, mail, returnOrigin })).toBe(0)
    expect((await rows('suspension_warning'))).toHaveLength(1)
    const after = new Date(due.getTime() + 8 * 86_400_000)
    await applyDunning(pool, { now: after })
    expect((await rows('suspended'))).toHaveLength(1)
    expect(await sendBillingNotices(pool, { now: after, mail, returnOrigin })).toBe(1)
    await applyDunning(pool, { now: after })
    expect(await rows('suspended')).toHaveLength(1)
  })
  it('does not send overdue or suspended notices once the invoice is paid', async () => {
    const s = await subscription('2026-10-01')
    await generateRenewals(pool, { now, returnOrigin })
    const due = new Date((await pool.query('SELECT max(due_at) AS at FROM invoices WHERE subscription_id=$1', [s.id])).rows[0].at)
    await applyDunning(pool, { now: new Date(due.getTime() + 1000) })
    await pool.query("UPDATE invoices SET status='paid',paid_at=now() WHERE subscription_id=$1", [s.id])
    await pool.query("UPDATE subscriptions SET state='active',grace_ends_at=NULL,revision=revision+1 WHERE id=$1", [s.id])
    const { sent, mail } = mailbox()
    expect(await sendBillingNotices(pool, { now, mail, returnOrigin })).toBe(0)
    expect(sent).toHaveLength(0)
  })
  it('acknowledges a paid subscription invoice once', async () => {
    const s = await subscription('2026-10-01')
    await seedPaymentMethod(pool, s.customer, 'token')
    await pool.query('UPDATE subscriptions SET auto_renew_enabled=true,auto_renew_consent_at=$2,revision=revision+1 WHERE id=$1', [s.id, now])
    const adapter = new SimulatorAdapter().addToken('token')
    await generateRenewals(pool, { now, returnOrigin })
    await chargeSavedCards(pool, { now: new Date(), adapter, returnOrigin })
    const attempt = (await pool.query('SELECT a.id FROM payment_attempts a JOIN orders o ON o.id=a.order_id WHERE o.subscription_id=$1', [s.id])).rows[0]
    await pool.query("UPDATE payment_attempts SET updated_at=now()-interval '10 seconds' WHERE id=$1", [attempt.id])
    await verifyReturnedAttempt(pool, { attempt_id: attempt.id, customer_id: s.customer, adapter })
    await verifyReturnedAttempt(pool, { attempt_id: attempt.id, customer_id: s.customer, adapter })
    expect(await rows('payment_received')).toHaveLength(1)
    const { sent, mail } = mailbox()
    expect(await sendBillingNotices(pool, { now, mail, returnOrigin })).toBe(1)
    expect(sent[0].subject).toBe('استلمنا دفعتك | We received your payment')
    expect(sent[0].text).toContain('115.00 SAR')
  })
  /** A subscription with a saved card and automatic renewal on; `card` overrides the card's expiry. */
  async function withCard(renewalAt: string, card: { exp_month?: number; exp_year?: number } = {}, autoRenew = true) {
    const s = await subscription(renewalAt)
    const token = `token_secret_${randomUUID()}`
    const method = await seedPaymentMethod(pool, s.customer, token)
    if (card.exp_month) await pool.query('UPDATE payment_methods SET exp_month=$2,exp_year=$3 WHERE id=$1', [method, card.exp_month, card.exp_year])
    if (autoRenew) await pool.query('UPDATE subscriptions SET auto_renew_enabled=true,auto_renew_consent_at=$2,revision=revision+1 WHERE id=$1', [s.id, now])
    return { ...s, token, method, adapter: new SimulatorAdapter().addToken(token) }
  }
  it('names the card and the amount when automatic renewal will charge, and says to pay by hand when it will not', async () => {
    const on = await withCard('2026-10-05')
    const off = await withCard('2026-10-05', {}, false)
    const { sent, mail } = mailbox()
    expect(await sendBillingNotices(pool, { now, mail, returnOrigin })).toBe(2)
    const auto = sent.find(m => m.to.startsWith(on.customer))!, manual = sent.find(m => m.to.startsWith(off.customer))!
    expect(auto.text).toContain('visa')
    expect(auto.text).toContain('4242')
    expect(auto.text).toContain('115.00 SAR')
    expect(auto.text).toContain('your visa card ending 4242')
    expect(auto.text).not.toMatch(/token_secret|\b\d{12,19}\b/)
    expect(manual.text).toContain('Automatic renewal is off.')
    expect(manual.text).toContain('التجديد التلقائي غير مفعّل')
    expect(manual.text).not.toContain('4242')
  })
  it('does not promise a charge to a card that is expired on the renewal day', async () => {
    await withCard('2026-10-05', { exp_month: 10, exp_year: 2026 }) // valid through 31 October, renewal on the 5th
    const expired = await withCard('2026-11-05', { exp_month: 10, exp_year: 2026 })
    const { sent, mail } = mailbox()
    await sendBillingNotices(pool, { now: new Date('2026-11-02T08:00:00Z'), mail, returnOrigin })
    const text = sent.find(m => m.to.startsWith(expired.customer))!.text
    expect(text).toContain('We will not charge the renewal invoice automatically because your saved card cannot be charged')
  })
  it('tells the customer a charge failed, with the next try or that there will be none, never more than the brand and last four', async () => {
    const soft = await withCard('2026-10-01')
    await generateRenewals(pool, { now, returnOrigin })
    soft.adapter.scriptTokenCharge(soft.token, { outcome: 'declined', message: 'INSUFFICIENT FUNDS' })
    const issued = riyadhDate((await pool.query('SELECT created_at FROM invoices WHERE subscription_id=$1', [soft.id])).rows[0].created_at)
    const at = (plus: number) => new Date(Date.parse(`${issued}T09:00:00+03:00`) + plus * 86_400_000)
    await chargeSavedCards(pool, { now: at(0), adapter: soft.adapter, returnOrigin })
    const { sent, mail } = mailbox()
    // The renewal-upcoming notice is no longer true (the renewal day has come); only the failure goes out.
    await sendBillingNotices(pool, { now: at(0), mail, returnOrigin })
    const failed = sent.filter(m => m.subject.includes('تعذّر خصم'))
    expect(failed).toHaveLength(1)
    expect(failed[0]!.text).toContain(`سنعيد المحاولة تلقائيًا في ${riyadhDate(at(1))}`)
    expect(failed[0]!.text).toContain(`We try again automatically on ${riyadhDate(at(1))}`)
    expect(failed[0]!.text).toMatch(/visa.*4242/)
    expect(failed[0]!.text).not.toMatch(/token_secret|\b\d{12,19}\b/)
    const hard = await withCard('2026-10-01')
    hard.adapter.scriptTokenCharge(hard.token, { outcome: 'declined', message: 'DECLINED: STOLEN CARD' })
    await generateRenewals(pool, { now, returnOrigin })
    await chargeSavedCards(pool, { now: at(0), adapter: hard.adapter, returnOrigin, subscription_id: hard.id })
    await sendBillingNotices(pool, { now: at(0), mail, returnOrigin })
    const none = sent.filter(m => m.subject.includes('تعذّر خصم') && m.to.startsWith(hard.customer))
    expect(none).toHaveLength(1)
    expect(none[0]!.text).toContain('لن نعيد المحاولة تلقائيًا')
    expect(none[0]!.text).toContain('We will not try again automatically')
    // The invoice paid by hand before the notice goes out: it is no longer true, so it is closed unsent.
    const paid = await withCard('2026-10-01')
    paid.adapter.scriptTokenCharge(paid.token, { outcome: 'declined', message: 'INSUFFICIENT FUNDS' })
    await generateRenewals(pool, { now, returnOrigin })
    await chargeSavedCards(pool, { now: at(0), adapter: paid.adapter, returnOrigin, subscription_id: paid.id })
    await pool.query("UPDATE invoices SET status='paid',paid_at=now() WHERE subscription_id=$1", [paid.id])
    const before = sent.length
    await sendBillingNotices(pool, { now: at(0), mail, returnOrigin })
    expect(sent.slice(before).filter(m => m.to.startsWith(paid.customer))).toEqual([])
  })
  it('warns 30 and 7 days before the default card expires, once each, only while it is the card automatic renewal uses', async () => {
    const s = await withCard('2026-11-30', { exp_month: 10, exp_year: 2026 })
    const off = await withCard('2026-11-30', { exp_month: 10, exp_year: 2026 }, false)
    const { sent, mail } = mailbox()
    const mails = () => sent.filter(m => m.subject.includes('ستنتهي قريبًا') && m.to.startsWith(s.customer))
    await sendBillingNotices(pool, { now, mail, returnOrigin }) // 29 days left: the 30-day warning
    await sendBillingNotices(pool, { now, mail, returnOrigin })
    expect(mails()).toHaveLength(1)
    expect(mails()[0]!.text).toContain('صالحة حتى 2026-10-31')
    expect(mails()[0]!.text).toContain('is valid until 2026-10-31')
    expect(mails()[0]!.text).toMatch(/visa.*4242/)
    await sendBillingNotices(pool, { now: new Date('2026-10-20T08:00:00Z'), mail, returnOrigin }) // 11 days: still only the 30-day threshold, already sent
    expect(mails()).toHaveLength(1)
    await sendBillingNotices(pool, { now: new Date('2026-10-26T08:00:00Z'), mail, returnOrigin }) // 5 days: the 7-day warning
    expect(mails()).toHaveLength(2)
    await sendBillingNotices(pool, { now: new Date('2026-11-02T08:00:00Z'), mail, returnOrigin }) // expired: nothing more
    expect(mails()).toHaveLength(2)
    expect(sent.filter(m => m.to.startsWith(off.customer) && m.subject.includes('ستنتهي'))).toEqual([])
    expect((await rows('card_expiring')).map(r => r.payload.payment_method_id).filter(Boolean).length).toBeGreaterThan(0)
  })
  it('does not send a card-expiry warning for a card that was replaced or removed before it went out', async () => {
    const s = await withCard('2026-11-30', { exp_month: 10, exp_year: 2026 })
    await sendBillingNotices(pool, { now, mail: { send: async () => { throw new Error('smtp_down') } }, returnOrigin })
    await pool.query("UPDATE payment_methods SET status='removed',is_default=false,provider_token=NULL,token_fingerprint=NULL,removed_at=now(),removed_by='customer' WHERE id=$1", [s.method])
    await pool.query("UPDATE commercial_outbox SET next_attempt_at=now()")
    const { sent, mail } = mailbox()
    await sendBillingNotices(pool, { now, mail, returnOrigin })
    expect(sent.filter(m => m.to.startsWith(s.customer))).toEqual([])
  })

  describe('what a notice promises is judged on live state', () => {
    const origin = fixedReturnOrigin('https://liwan.test')
    const target = { provider: 'simulator', mode: 'simulator' }
    async function declined(p = suspend, message = 'INSUFFICIENT FUNDS') {
      const s = await subscription('2026-10-01', p)
      const token = `token_secret_${randomUUID()}`
      const method = await seedPaymentMethod(pool, s.customer, token)
      await pool.query('UPDATE subscriptions SET auto_renew_enabled=true,auto_renew_consent_at=$2,revision=revision+1 WHERE id=$1', [s.id, now])
      const adapter = new SimulatorAdapter().addToken(token)
      adapter.scriptTokenCharge(token, { outcome: 'declined', message })
      await generateRenewals(pool, { now, returnOrigin: origin })
      const issued = riyadhDate((await pool.query('SELECT created_at FROM invoices WHERE subscription_id=$1', [s.id])).rows[0].created_at)
      const at = (plus: number) => new Date(Date.parse(`${issued}T09:00:00+03:00`) + plus * 86_400_000)
      await chargeSavedCards(pool, { now: at(0), adapter, returnOrigin: origin })
      return { ...s, token, method, adapter, issued, at }
    }
    const failedMail = (sent: any[], customer: string) => sent.filter(m => m.to.startsWith(customer) && m.subject.includes('تعذّر خصم'))

    it('promises the next try while it can happen, and not when automatic renewal was switched off or the card became unusable after the decline', async () => {
      const keep = await declined(), off = await declined(), gone = await declined()
      await pool.query('UPDATE subscriptions SET auto_renew_enabled=false,revision=revision+1 WHERE id=$1', [off.id])
      await pool.query("UPDATE payment_methods SET status='inactive' WHERE id=$1", [gone.method])
      const { sent, mail } = mailbox()
      await sendBillingNotices(pool, { now: keep.at(0), mail, returnOrigin, chargeTarget: target })
      expect(failedMail(sent, keep.customer)[0]!.text).toContain(`We try again automatically on ${riyadhDate(keep.at(1))}`)
      for (const f of [off, gone]) expect(failedMail(sent, f.customer)[0]!.text).toContain('We will not try again automatically')
    })
    it('does not promise a try that dunning would pre-empt by suspending the subscription', async () => {
      process.env.LIWAN_INVOICE_DUE_DAYS = '0'
      try {
        const f = await declined(shortGrace) // due the day it is issued, one day of grace: suspended on the day of the next try
        const { sent, mail } = mailbox()
        await sendBillingNotices(pool, { now: f.at(0), mail, returnOrigin, chargeTarget: target })
        expect(failedMail(sent, f.customer)[0]!.text).toContain('We will not try again automatically')
      } finally { delete process.env.LIWAN_INVOICE_DUE_DAYS }
    })
    it('a card the provider cannot charge any more: one notice, no contradictory retry date', async () => {
      const f = await declined()
      f.adapter.scriptTokenCharge(f.token, { outcome: 'token_unusable' })
      await chargeSavedCards(pool, { now: f.at(1), adapter: f.adapter, returnOrigin })
      const { sent, mail } = mailbox()
      await sendBillingNotices(pool, { now: f.at(1), mail, returnOrigin, chargeTarget: target })
      const mails = failedMail(sent, f.customer)
      expect(mails).toHaveLength(1)
      expect(mails[0]!.text).toContain('We will not try again automatically')
      expect(mails[0]!.text).not.toContain('We try again')
    })
    it('says the renewal is paid by hand, and why, when the promised automatic charge is impossible', async () => {
      const wrongPlan = await withCard('2026-10-05'), other = await withCard('2026-10-05')
      await pool.query("UPDATE payment_methods SET provider='moyasar',mode='live' WHERE id=$1", [other.method])
      const forbidden = await subscription('2026-10-05', noRenew)
      await seedPaymentMethod(pool, forbidden.customer, `token_secret_${randomUUID()}`)
      await pool.query('UPDATE subscriptions SET auto_renew_enabled=true,auto_renew_consent_at=$2,revision=revision+1 WHERE id=$1', [forbidden.id, now])
      const { sent, mail } = mailbox()
      await sendBillingNotices(pool, { now, mail, returnOrigin, chargeTarget: target })
      const text = (customer: string) => sent.find(m => m.to.startsWith(customer))!.text
      expect(text(forbidden.customer)).toContain('does not allow automatic renewal')
      expect(text(other.customer)).toContain('We will not charge the renewal invoice automatically because your saved card cannot be charged')
      expect(text(wrongPlan.customer)).toContain('is charged automatically')
    })
    it('tells the customer once, when the charge is due, that the invoice is paid by hand and why', async () => {
      const f = await withCard('2026-10-01')
      await pool.query("UPDATE payment_methods SET provider='moyasar',mode='live' WHERE id=$1", [f.method])
      await generateRenewals(pool, { now, returnOrigin })
      const issued = riyadhDate((await pool.query('SELECT created_at FROM invoices WHERE subscription_id=$1', [f.id])).rows[0].created_at)
      for (const plus of [0, 0, 1]) await chargeSavedCards(pool, { now: new Date(Date.parse(`${issued}T09:00:00+03:00`) + plus * 86_400_000), adapter: f.adapter, returnOrigin })
      const { sent, mail } = mailbox()
      await sendBillingNotices(pool, { now: new Date(`${issued}T09:00:00+03:00`), mail, returnOrigin, chargeTarget: target })
      const skipped = sent.filter(m => m.to.startsWith(f.customer) && m.subject.includes('بنفسك'))
      expect(skipped).toHaveLength(1)
      expect(skipped[0]!.text).toContain('your saved card cannot be charged')
    })
  })
  it('writes counts, sizes, cadences and amounts in correct Arabic and English', () => {
    const counts = [0, 1, 2, 3, 10, 11, 99, 100, 101, 102, 103, 111, 200]
    expect(counts.map(n => countText(n, 'user', 'ar'))).toEqual(['بلا مستخدمين', 'مستخدم واحد', 'مستخدمان', '3 مستخدمين', '10 مستخدمين', '11 مستخدمًا', '99 مستخدمًا',
      '100 مستخدم', '101 مستخدم', '102 مستخدم', '103 مستخدمين', '111 مستخدمًا', '200 مستخدم'])
    expect(counts.map(n => daysText(n, 'ar'))).toEqual(['أقل من يوم', 'يوم واحد', 'يومان', '3 أيام', '10 أيام', '11 يومًا', '99 يومًا', '100 يوم', '101 يوم', '102 يوم', '103 أيام', '111 يومًا', '200 يوم'])
    expect(counts.slice(0, 5).map(n => countText(n, 'branch', 'ar'))).toEqual(['بلا فروع إضافية', 'فرع إضافي واحد', 'فرعان إضافيان', '3 فروع إضافية', '10 فروع إضافية'])
    expect(countText(11, 'branch', 'ar')).toBe('11 فرعًا إضافيًا')
    expect([0, 1, 5].map(n => countText(n, 'branch', 'en'))).toEqual(['no extra branches', '1 extra branch', '5 extra branches'])
    expect(daysText(0, 'en')).toBe('less than a day')
    expect([2, 3, 11, 12].map(count => cadenceText({ unit: 'month', count }, 'ar'))).toEqual(['كل شهرين', 'كل 3 أشهر', 'كل 11 شهرًا', 'كل 12 شهرًا'])
    expect([1, 3].map(n => countText(n, 'user', 'en'))).toEqual(['1 user', '3 users'])
    expect([1, 2, 5, 12].map(n => countText(n, 'branch', 'ar'))).toEqual(['فرع إضافي واحد', 'فرعان إضافيان', '5 فروع إضافية', '12 فرعًا إضافيًا'])
    expect([1, 3].map(n => countText(n, 'day', 'en'))).toEqual(['1 day', '3 days'])
    expect([20480, 1024, 1500].map(mb => storageText(mb, 'ar'))).toEqual(['20 جيجابايت', '1 جيجابايت', '1500 ميجابايت'])
    expect([20480, 1500].map(mb => storageText(mb, 'en'))).toEqual(['20 GB', '1500 MB'])
    expect(cadenceText({ unit: 'month', count: 1 }, 'ar')).toBe('شهريًا')
    expect(cadenceText({ unit: 'year', count: 1 }, 'en')).toBe('yearly')
    expect(cadenceText({ unit: 'month', count: 3 }, 'ar')).toBe('كل 3 أشهر')
    expect(formatMoney({ minor: 34900, currency: 'SAR', exponent: 2 }, 'ar')).toBe('349.00 ر.س.')
    expect(formatMoney({ minor: 34900, currency: 'SAR', exponent: 2 }, 'en')).toBe('349.00 SAR')
  })

  it('names the invoice number, the covered period and the amounts in the receipt', () => {
    const sar = (minor: number) => ({ minor, currency: 'SAR', exponent: 2 })
    const receipt = billingNotice({ type: 'payment_received', subscription_id: randomUUID(), amount: sar(11500) }, 0,
      { invoice: { number: 'INV-2026-0042', period_start: '2026-10-02', period_end: '2026-11-02', subtotal: sar(10000), tax: sar(1500), total: sar(11500) } }).text
    expect(receipt).toContain('رقم الفاتورة / Invoice: INV-2026-0042')
    expect(receipt).toContain('الفترة / Period: 2026-10-02 → 2026-11-02')
    expect(receipt).toContain('قبل الضريبة / Before tax: 100.00 SAR')
    expect(receipt).toContain('الضريبة / Tax: 15.00 SAR')
    expect(receipt).toContain('الإجمالي / Total: 115.00 SAR')
    expect(billingNotice({ type: 'payment_received', subscription_id: randomUUID(), amount: sar(11500) }, 0).text).not.toContain('الفاتورة')
  })

  it('sends the receipt of a paid renewal with its invoice number and period, read live when it is sent', async () => {
    const s = await subscription('2026-10-05')
    const invoice = (await pool.query('SELECT id,number,period_start::text AS start,period_end::text AS "end" FROM invoices WHERE subscription_id=$1', [s.id])).rows[0]
    await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload) VALUES($1,'billing.notice',$2,$3,$4)",
      [randomUUID(), s.id, `payment_received:${invoice.id}`, JSON.stringify({ type: 'payment_received', subscription_id: s.id, invoice_id: invoice.id, amount: { minor: 10000, currency: 'SAR', exponent: 2 } })])
    const { sent, mail } = mailbox()
    await sendBillingNotices(pool, { now, mail, returnOrigin })
    const receipt = sent.find(m => m.subject === 'استلمنا دفعتك | We received your payment')
    expect(receipt.text).toContain(`الفترة / Period: ${invoice.start} → ${invoice.end}`)
    if (invoice.number) expect(receipt.text).toContain(`رقم الفاتورة / Invoice: ${invoice.number}`)
  })

  it('tells the customer a refund was recorded, and that a reverted trial checkout leaves the trial running', () => {
    const sar = (minor: number) => ({ minor, currency: 'SAR', exponent: 2 })
    const plain = billingNotice({ type: 'payment_refunded', subscription_id: randomUUID(), amount: sar(22885) }, 0).text
    expect(plain).toContain('سجّلنا استرداد دفعتك بقيمة 228.85 ر.س.')
    expect(plain).not.toContain('تجربتك')
    const trial = billingNotice({ type: 'payment_refunded', subscription_id: randomUUID(), amount: sar(22885), trial_reverted: true }, 0, { trialEnds: '2026-11-25' }).text
    expect(trial).toContain('تجربتك مستمرة حتى 2026-11-25')
    expect(trial).toContain('Your trial continues until 2026-11-25')
  })
})
