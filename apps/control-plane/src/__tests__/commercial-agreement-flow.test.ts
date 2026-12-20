import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { agreementSchema, customerAgreementAnswerSchema, riyadhDate, type AgreementFlow, type CustomerAgreementFlow } from '@liwan/commercial-contracts'
import { attention } from '../commercial/attention.js'
import { claimBankTransfer } from '../commercial/bank-transfer.js'
import { cancelAtPeriodEnd, resumeCancelled } from '../commercial/cancellation.js'
import { uploadReceipt } from '../commercial/receipts.js'
import { applyConfirmedEvent } from '../commercial/payments.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { generateRenewals } from '../commercial/renewals.js'
import { recordSalesTransfer, reviewTransfer } from '../commercial/transfer-review.js'
import { sendVendorAlerts } from '../commercial/vendor-alerts.js'
import { url } from './commercial-helpers.js'
import { agreementStage, type AgreementStage } from './helpers/agreements.js'

vi.mock('../service-nonces.js', async original => ({ ...await original<typeof import('../service-nonces.js')>(), claimServiceNonce: async () => true }))

// Where a deal stands, for every case a deal can be in, through the signed routes. Dates are Riyadh days.
const suite = url ? describe : describe.skip
suite('the flow of an agreement', () => {
  const pool = new Pool({ connectionString: url, max: 12 })
  let s: AgreementStage
  beforeAll(async () => {
    process.env.LIWAN_PAYMENT_PROVIDER = 'simulator'; process.env.LIWAN_PAYMENT_RETURN_ORIGINS = 'https://liwan.test'
    s = await agreementStage(pool)
  })
  beforeEach(async () => { vi.useFakeTimers({ toFake: ['Date'], now: new Date() }); await s.setGuide() })
  afterEach(async () => { vi.useRealTimers(); await pool.query("UPDATE billing_settings SET transfer_activation='on_record'") })
  afterAll(async () => { await s?.close(); await pool.end(); delete process.env.LIWAN_PAYMENT_PROVIDER; delete process.env.LIWAN_PAYMENT_RETURN_ORIGINS })

  /** `on` is for a day the case itself decides, such as the one an invoice falls due. */
  type Made = { customer: string; tenant: string; agreement: string; since: Date; on?: string | null }
  const at = async (sql: string, ...params: unknown[]): Promise<Date> => (await s.row(sql, ...params)).at
  const issuedAt = (id: string) => at('SELECT issued_at AS at FROM agreements WHERE id=$1', id)
  const termsAt = (id: string) => at('SELECT terms_at AS at FROM agreements WHERE id=$1', id)
  /** The open invoice of the order asks since it was issued, until the day it falls due. */
  const asked = async (orderId: string) => { const { since, day } = await s.row(`SELECT i.issued_at AS since,(COALESCE(x.due_at,i.due_at) AT TIME ZONE 'Asia/Riyadh')::date::text AS day
    FROM invoices i LEFT JOIN invoice_due_extensions x ON x.invoice_id=i.id WHERE i.order_id=$1`, orderId); return { since: since as Date, on: day as string } }
  const paidAt = (orderId: string) => at('SELECT paid_at AS at FROM invoices WHERE order_id=$1', orderId)
  /** Nothing ends for an agreement before it was written. */
  const later = async (end: Date, id: string) => { const written = await at('SELECT created_at AS at FROM agreements WHERE id=$1', id); return end > written ? end : written }
  const stepAt = (id: string, step: string) => at('SELECT max(created_at) AS at FROM audit_events WHERE subject=$1 AND step=$2', id, step)
  const appliedAt = (orderId: string) => at('SELECT applied_at AS at FROM fulfillment_effects WHERE order_id=$1', orderId)
  const decide = (who: AgreementStage['owner'], a: any, step: 'approve' | 'return', reason = 'Raise the amount') => who('POST', `/agreements/${a.id}/${step}`, { edit_revision: a.edit_revision, digest: a.digest, reason })
  const uses = (tenant: string, users: number, observed_at = new Date()) => pool.query("INSERT INTO usage_snapshots(tenant_id,observed_at,freshness,metrics,limit_gates,source) VALUES($1,$2,'fresh',$3,$4,'fixture')",
    [tenant, observed_at, JSON.stringify({ 'users.limit': users, 'storage.limit_mb': 1 }), JSON.stringify({ 'users.limit': [], 'storage.limit_mb': [] })])

  async function drafted(over = {}) { const c = await s.customer(); return { customer: c.id, tenant: c.tenant, draft: (await s.draft(c.id, over)).body } }
  const UNDER_FLOOR = { recurring_minor: 39999 }
  async function sold(over = {}) {
    const c = await s.customer(), { agreement, order } = (await s.sell(c.id, over)).body
    return { customer: c.id, tenant: c.tenant, agreement: agreement.id as string, order }
  }
  /** Sales records a transfer with its receipt; the account waits for finance to confirm it, unless `activation` says otherwise. */
  async function recorded(orderId: string, activation = 'on_finance_confirm') {
    await pool.query('UPDATE billing_settings SET transfer_activation=$1', [activation])
    const invoice = await s.invoiceOf(orderId)
    const { receipt } = await uploadReceipt(pool, { invoice_id: invoice.id, content: Buffer.from(`%PDF-1.7\n${randomUUID()}`), media_type: 'application/pdf', actor: 'account:901' })
    await recordSalesTransfer(pool, { invoice_id: invoice.id, actor: 'account:901', body: { receipt_id: receipt.id, reference: `TRF-${randomUUID().slice(0, 12)}`, amount: Number(invoice.total_minor), value_date: riyadhDate(new Date()) } })
    return invoice.id as string
  }
  /** A customer that pays 800.00 for 5 users and agreed on 500.00 for 3 from 2027-04-01, ten days ahead. */
  async function scheduled() {
    await s.day('2027-03-01')
    const c = await s.running({ recurring_minor: 80000, users: 5 })
    await s.day('2027-03-22'); await uses(c.tenant, 3)
    const { agreement } = (await s.sell(c.id, { recurring_minor: 50000, users: 3, starts: 'renewal' })).body
    return { customer: c.id, tenant: c.tenant, agreement: agreement.id as string, since: await issuedAt(agreement.id), running: c.agreement.id as string }
  }
  async function trial() {
    await s.day('2027-03-01')
    const c = await s.customer(), { agreement, order } = (await s.sell(c.id, { trial_days: 14 })).body
    await s.deliver(order.id)
    return { customer: c.id, tenant: c.tenant, agreement: agreement.id as string, order }
  }
  /** The workspace refuses the start of the scheduled agreement with this code before it wrote anything. */
  async function refusedWith(code: string) {
    const c = await scheduled()
    await s.day('2027-04-01')
    await pool.query(`INSERT INTO audit_events(id,actor,action,step,subject,reason,metadata,customer_id,changes,created_at) VALUES($1,'system:billing','agreement.deferred','agreement.deferred',$2,'recorded',$3,$4,'{}',now())`,
      [randomUUID(), c.agreement, { refusal: code }, c.customer])
    return { ...c, since: await stepAt(c.agreement, 'agreement.deferred') }
  }

  /** The customer asks for the end of its period: from 2027-04-01 nothing runs. */
  async function cancels(customer: string) {
    await cancelAtPeriodEnd(pool, { customer_id: customer, by: 'customer', actor: 'customer:1', reason: null, now: new Date() })
    return (await s.subscription(customer)).cancel_requested_at as Date
  }
  /** A deletion of the workspace in this state, whose last day is 2027-05-10 whether it ends in the morning or at midnight. */
  async function deletes(customer: string, state: 'confirmed' | 'deleting', end = '2027-05-10T09:00:00+03:00') {
    const confirmed = new Date('2027-03-25T09:00:00+03:00'), last = new Date(end)
    await pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,deleting_at,plan,plan_digest,renewal_outcome)
      VALUES($1,$2,$3,$4,'customer:1',$4,'customer:1',$5,$6,$6,$6,CASE WHEN $6::timestamptz IS NOT NULL THEN '{}'::jsonb END,CASE WHEN $6::timestamptz IS NOT NULL THEN repeat('a',64) END,'cancelled')`, [randomUUID(), customer, state, confirmed, last, state === 'deleting' ? last : null])
    return confirmed
  }
  /** An unpaid renewal invoice of the running agreement. */
  async function renewed() {
    await s.day('2027-03-01')
    const c = await s.running()
    await s.day('2027-04-01')
    const { orders: [order] } = await s.renewed(c.id)
    return { customer: c.id, tenant: c.tenant, agreement: c.agreement.id as string, order }
  }
  const pendingSince = (invoice: string) => at("SELECT created_at AS at FROM payment_attempts WHERE invoice_id=$1 AND review_state='pending'", invoice)
  /** A first deal whose recorded transfer opened the account at once, while finance still looks at it. */
  async function onRecord() {
    const c = await sold(), invoice = await recorded(c.order.id, 'on_record')
    return { ...c, invoice, since: await pendingSince(invoice) }
  }

  /** An increase paid beside the agreement in force. */
  async function increased() {
    await s.day('2027-03-01'); const c = await s.running()
    await s.day('2027-03-10'); const { agreement, order } = (await s.sell(c.id, { recurring_minor: 80000 })).body
    await s.pay(order.id)
    return { customer: c.id, tenant: c.tenant, agreement: agreement.id as string, order, running: c.agreement.id as string, first: c.order.id as string }
  }
  const returned = (orderId: string, fulfillment: string) => pool.query("UPDATE orders SET payment_state='refunded',fulfillment_state=$2 WHERE id=$1", [orderId, fulfillment])
  /** The provider gives the whole payment of an order back. */
  async function refundedAtProvider(orderId: string) {
    const attempt = await s.row('SELECT a.* FROM payment_attempts a JOIN orders o ON o.paid_attempt_id=a.id WHERE o.id=$1', orderId)
    const amount = { minor: Number(attempt.amount_minor), currency: attempt.currency, exponent: attempt.exponent }
    await applyConfirmedEvent(pool, { provider: attempt.provider, event_id: randomUUID(), provider_ref: attempt.provider_ref, payment_id: 'pay-back', status: 'refunded', amount, refunded: amount, live: attempt.mode === 'live' } as never)
  }

  type Expected = Pick<AgreementFlow, 'stage' | 'turn' | 'next' | 'reason'> & { on?: string }
  type Told = (Pick<CustomerAgreementFlow, 'turn' | 'next' | 'reason'>) | null
  const row = (stage: Expected['stage'], turn: Expected['turn'], next: Expected['next'], reason: Expected['reason'] = null, on?: string): Expected => ({ stage, turn, next, reason, ...(on ? { on } : {}) })
  const told = (turn: 'customer' | 'vendor' | 'none', next: 'pay' | 'wait' | 'fit_usage' | 'none', reason: NonNullable<Told>['reason'] = null): Told => ({ turn, next, reason })
  const CASES: [string, () => Promise<Made>, Expected, Told][] = [
    ['a draft', async () => { const { draft, ...c } = await drafted(); return { ...c, agreement: draft.id, since: await termsAt(draft.id) } }, row('draft', 'seller', 'issue'), null],
    ['a draft under the floor', async () => { const { draft, ...c } = await drafted(UNDER_FLOOR); return { ...c, agreement: draft.id, since: await termsAt(draft.id) } }, row('awaiting_approval', 'owner', 'approve', 'below_floor'), null],
    ['a draft with no guide price', async () => { await s.setGuide([]); const { draft, ...c } = await drafted(); return { ...c, agreement: draft.id, since: await termsAt(draft.id) } }, row('awaiting_approval', 'owner', 'approve', 'no_guide_price'), null],
    ['a draft with more AI than the default', async () => { const { draft, ...c } = await drafted({ ai_allowance_units: 1_000_000 }); return { ...c, agreement: draft.id, since: await termsAt(draft.id) } }, row('awaiting_approval', 'owner', 'approve', 'ai_above_default'), null],
    ['a draft the owner sent back', async () => { const { draft, ...c } = await drafted(UNDER_FLOOR); await decide(s.owner, draft, 'return')
      return { ...c, agreement: draft.id, since: await at('SELECT returned_at AS at FROM agreements WHERE id=$1', draft.id) } }, row('draft', 'seller', 'revise', 'returned'), null],
    ['a draft the owner approved', async () => { const { draft, ...c } = await drafted(UNDER_FLOOR); await decide(s.owner, draft, 'approve')
      return { ...c, agreement: draft.id, since: await at('SELECT approved_at AS at FROM agreements WHERE id=$1', draft.id) } }, row('draft', 'seller', 'issue', 'approved'), null],
    ['a discarded draft', async () => { const { draft, ...c } = await drafted(); await s.sales('POST', `/agreements/${draft.id}/discard`, { edit_revision: 1 })
      return { ...c, agreement: draft.id, since: await stepAt(draft.id, 'agreement.discarded') } }, row('withdrawn', 'none', 'none'), null],
    ['a first deal nobody paid', async () => { const c = await sold(); return { ...c, ...await asked(c.order.id) } }, row('issued', 'customer', 'pay'), told('customer', 'pay')],
    ['a first deal paid and on its way', async () => { const c = await sold(); await s.pay(c.order.id); return { ...c, since: await paidAt(c.order.id) } }, row('issued', 'system', 'deliver'), told('vendor', 'wait')],
    // Paid to open a workspace: kept until its money goes back by itself, a day the customer is told only from a day after the payment.
    ['a first deal whose delivery failed', async () => { const c = await sold(); await s.pay(c.order.id); await pool.query("UPDATE orders SET fulfillment_state='failed' WHERE id=$1", [c.order.id])
      return { ...c, since: await paidAt(c.order.id), on: (await pool.query("SELECT to_char((paid_at+interval '72 hours') AT TIME ZONE 'Asia/Riyadh','YYYY-MM-DD') AS day FROM invoices WHERE order_id=$1", [c.order.id])).rows[0].day } },
      row('issued', 'seller', 'repair_delivery', 'setup_delayed'), told('vendor', 'wait', 'setup_delayed')],
    ['a first deal whose money went back', async () => { const c = await sold(); await s.pay(c.order.id); await pool.query("UPDATE orders SET payment_state='refunded' WHERE id=$1", [c.order.id]); return { ...c, since: await paidAt(c.order.id) } },
      row('issued', 'seller', 'withdraw', 'refunded'), told('vendor', 'wait', 'refunded')],
    ['an increase whose money went back while its delivery runs', async () => { const c = await increased(); await returned(c.order.id, 'applying'); return { ...c, since: await paidAt(c.order.id) } },
      row('issued', 'seller', 'repair_delivery', 'refunded'), told('vendor', 'wait', 'refunded')],
    ['the agreement in force beside it', async () => { const c = await increased(); await returned(c.order.id, 'applying'); return { ...c, agreement: c.running, since: await appliedAt(c.first) } },
      row('active', 'system', 'none', null, '2027-04-01'), told('none', 'none')],
    ['a transfer the customer reported', async () => { const c = await sold(), invoice = await s.invoiceOf(c.order.id)
      await claimBankTransfer(pool, { invoice_id: invoice.id, customer_id: c.customer, body: { value_date: riyadhDate(new Date()) } })
      return { ...c, since: await at('SELECT claimed_at AS at FROM bank_transfer_claims WHERE invoice_id=$1', invoice.id) } }, row('issued', 'finance', 'review_transfer', 'transfer_under_review'), told('vendor', 'wait', 'under_review')],
    ['a transfer sales recorded', async () => { const c = await sold(), invoice = await recorded(c.order.id)
      return { ...c, since: await at('SELECT recorded_at AS at FROM bank_transfer_claims WHERE invoice_id=$1', invoice) } }, row('issued', 'finance', 'review_transfer', 'transfer_under_review'), told('vendor', 'wait', 'under_review')],
    ['a transfer finance rejected', async () => { const c = await sold(), invoice = await recorded(c.order.id)
      await reviewTransfer(pool, { invoice_id: invoice, reviewer: 'account:902', review: { decision: 'reject', reason_code: 'not_received' }, now: new Date() })
      const { id } = await s.row('SELECT o.id FROM orders o JOIN invoices i ON i.order_id=o.id WHERE o.customer_id=$1 AND NOT o.cancelled AND i.status=$2', c.customer, 'issued')
      return { ...c, on: (await asked(id)).on, since: await at('SELECT GREATEST(o.created_at,x.created_at) AS at FROM orders o JOIN subscriptions b ON b.id=o.subscription_id JOIN invoices i ON i.order_id=o.id LEFT JOIN invoice_due_extensions x ON x.invoice_id=i.id WHERE b.customer_id=$1 AND NOT o.cancelled ORDER BY o.created_at DESC LIMIT 1', c.customer) } },
      row('issued', 'customer', 'pay', 'transfer_rejected'), told('customer', 'pay')],
    ['an increase nobody paid', async () => { await s.day('2027-03-01'); const c = await s.running(); await s.day('2027-03-10'); const { agreement, order } = (await s.sell(c.id, { recurring_minor: 80000 })).body
      return { customer: c.id, tenant: c.tenant, agreement: agreement.id, ...await asked(order.id) } }, row('issued', 'customer', 'pay'), told('customer', 'pay')],
    ['a running trial', async () => { const c = await trial(); return { ...c, since: await appliedAt(c.order.id) } }, row('active', 'system', 'first_invoice', 'trial', '2027-03-15'), told('none', 'none')],
    ['a trial whose first invoice is out', async () => { const c = await trial(); await s.day('2027-03-09'); await s.renew((await s.subscription(c.customer)).id)
      return { ...c, since: await at("SELECT i.issued_at AS at FROM invoices i JOIN orders o ON o.id=i.order_id WHERE o.customer_id=$1 AND o.kind='renewal'", c.customer) } }, row('active', 'customer', 'pay', 'trial', '2027-03-15'), told('customer', 'pay')],
    ['a decrease that fits', scheduled, row('scheduled', 'system', 'start_at_renewal', null, '2027-04-01'), told('none', 'wait')],
    ['a decrease with no recent sample', async () => { const c = await scheduled(); await s.day('2027-03-24'); return c }, row('scheduled', 'system', 'start_at_renewal', 'usage_unknown', '2027-04-01'), told('none', 'wait')],
    ['a decrease below usage', async () => { const c = await scheduled(); await uses(c.tenant, 4); return c }, row('scheduled', 'customer', 'fit_usage', 'above_usage', '2027-04-01'), told('customer', 'fit_usage', 'above_usage')],
    ['a decrease deferred for usage', async () => { const c = await scheduled(); await s.day('2027-04-01'); await uses(c.tenant, 4); await s.renewed(c.customer); return { ...c, since: await stepAt(c.agreement, 'agreement.deferred') } },
      row('scheduled', 'customer', 'fit_usage', 'deferred', '2027-05-01'), told('customer', 'fit_usage', 'deferred')],
    ['a deferred decrease that fits again', async () => { const c = await scheduled(); await s.day('2027-04-01'); await uses(c.tenant, 4); await s.renewed(c.customer); await s.day('2027-04-02'); await uses(c.tenant, 3)
      return { ...c, since: await stepAt(c.agreement, 'agreement.deferred') } }, row('scheduled', 'system', 'start_at_renewal', 'deferred', '2027-05-01'), told('none', 'wait', 'deferred')],
    ['a decrease the workspace refused', () => refusedWith('unsupported_entitlement'), row('scheduled', 'seller', 'withdraw', 'deferred', '2027-04-01'), told('vendor', 'wait', 'deferred')],
    ['a decrease the workspace found above an unnamed limit', () => refusedWith('downgrade_below_usage'), row('scheduled', 'customer', 'fit_usage', 'deferred', '2027-04-01'), told('customer', 'fit_usage', 'deferred')],
    ['a decrease being delivered', async () => { const c = await scheduled(); await s.day('2027-04-01'); await uses(c.tenant, 3); await s.renewed(c.customer)
      return { ...c, since: await at("SELECT max(created_at) AS at FROM orders WHERE customer_id=$1 AND kind='change'", c.customer) } }, row('scheduled', 'system', 'deliver', null, '2027-04-01'), told('vendor', 'wait')],
    ['a running agreement', async () => { await s.day('2027-03-01'); const c = await s.running(); return { customer: c.id, tenant: c.tenant, agreement: c.agreement.id, since: await appliedAt(c.order.id) } },
      row('active', 'system', 'none', null, '2027-04-01'), told('none', 'none')],
    ['a paid transfer finance still reviews', onRecord, row('issued', 'finance', 'review_transfer', 'transfer_under_review'), told('vendor', 'wait', 'under_review')],
    ['the same once it was delivered', async () => { const c = await onRecord(); await s.deliver(c.order.id); return c }, row('active', 'finance', 'review_transfer', 'transfer_under_review'), told('vendor', 'wait', 'under_review')],
    ['a delivered deal whose transfer was rejected', async () => { const c = await onRecord(); await s.deliver(c.order.id)
      await reviewTransfer(pool, { invoice_id: c.invoice, reviewer: 'account:902', review: { decision: 'reject', reason_code: 'not_received' }, now: new Date() })
      const next = await s.row('SELECT id,created_at FROM orders WHERE replaces_order_id=$1', c.order.id)
      return { ...c, on: (await asked(next.id)).on, since: next.created_at } }, row('active', 'customer', 'pay', 'transfer_rejected'), told('customer', 'pay')],
    ['an unpaid renewal', async () => { const c = await renewed(); return { ...c, ...await asked(c.order.id) } }, row('active', 'customer', 'pay'), told('customer', 'pay')],
    ['a renewal whose transfer is under review', async () => { const c = await renewed(), invoice = await recorded(c.order.id, 'on_record'); return { ...c, since: await pendingSince(invoice) } },
      row('active', 'finance', 'review_transfer', 'transfer_under_review'), told('vendor', 'wait', 'under_review')],
    ['an unpaid renewal beside the review of a transfer already paid', async () => { await s.day('2027-03-01'); const c = await onRecord(); await s.deliver(c.order.id)
      await s.day('2027-04-01'); const { orders: [order] } = await s.renewed(c.customer); return { ...c, ...await asked(order.id) } }, row('active', 'customer', 'pay'), told('customer', 'pay')],
    ['an active agreement beside an unpaid increase', async () => { await s.day('2027-03-01'); const c = await s.running(); await s.day('2027-03-10'); await s.sell(c.id, { recurring_minor: 80000 })
      return { customer: c.id, tenant: c.tenant, agreement: c.agreement.id, since: await appliedAt(c.order.id) } }, row('active', 'system', 'none', null, '2027-04-01'), told('none', 'none')],
    ['an active agreement that ends with its period', async () => { await s.day('2027-03-01'); const c = await s.running(); return { customer: c.id, tenant: c.tenant, agreement: c.agreement.id, since: await later(await cancels(c.id), c.agreement.id) } },
      row('active', 'none', 'none', 'ending', '2027-03-31'), told('none', 'none', 'ending')],
    ['a scheduled agreement whose subscription ends', async () => { const c = await scheduled(); return { ...c, since: await later(await cancels(c.customer), c.agreement) } }, row('scheduled', 'none', 'none', 'ending', '2027-03-31'), told('none', 'none', 'ending')],
    ['one above usage whose subscription ends', async () => { const c = await scheduled(); await uses(c.tenant, 4); return { ...c, since: await later(await cancels(c.customer), c.agreement) } }, row('scheduled', 'none', 'none', 'ending', '2027-03-31'), told('none', 'none', 'ending')],
    ['a draft whose subscription ends', async () => { await s.day('2027-03-01'); const c = await s.running(), draft = (await s.draft(c.id, { recurring_minor: 80000 })).body
      return { customer: c.id, tenant: c.tenant, agreement: draft.id, since: await later(await cancels(c.id), draft.id) } }, row('draft', 'none', 'none', 'ending', '2027-03-31'), null],
    ['a draft for the owner whose customer is being deleted', async () => { const { draft, ...c } = await drafted(UNDER_FLOOR); return { ...c, agreement: draft.id, since: await later(await deletes(c.customer, 'confirmed'), draft.id) } },
      row('awaiting_approval', 'none', 'none', 'ending', '2027-05-10'), null],
    ['a scheduled agreement whose customer is being deleted', async () => { const c = await scheduled(); return { ...c, since: await later(await deletes(c.customer, 'confirmed'), c.agreement) } },
      row('scheduled', 'none', 'none', 'ending', '2027-05-10'), told('none', 'none', 'ending')],
    ['one whose customer is being deleted at midnight', async () => { const c = await scheduled(); return { ...c, since: await later(await deletes(c.customer, 'confirmed', '2027-05-11T00:00:00+03:00'), c.agreement) } },
      row('scheduled', 'none', 'none', 'ending', '2027-05-10'), told('none', 'none', 'ending')],
    ['an unpaid renewal before the deletion runs', async () => { const c = await renewed(); await deletes(c.customer, 'confirmed'); return { ...c, ...await asked(c.order.id) } }, row('active', 'customer', 'pay'), told('customer', 'pay')],
    ['an unpaid renewal once the deletion runs', async () => { const c = await renewed(); return { ...c, since: await later(await deletes(c.customer, 'deleting'), c.agreement) } }, row('active', 'none', 'none', 'ending', '2027-05-10'), told('none', 'none', 'ending')],
    ['a superseded agreement', async () => { const c = await scheduled(); await s.day('2027-04-01'); await uses(c.tenant, 3); await s.renewed(c.customer)
      await s.deliver((await s.ordersOf(c.customer)).find(o => o.kind === 'change').id); return { ...c, agreement: c.running, since: await stepAt(c.agreement, 'agreement.activated') } }, row('superseded', 'none', 'none'), null],
    ['a withdrawn agreement', async () => { const c = await sold(); await s.withdraw(c.agreement); return { ...c, since: await stepAt(c.agreement, 'agreement.withdrawn') } }, row('withdrawn', 'none', 'none'), null],
  ]
  it.each(CASES)('%s', async (_name, make, { on = null, ...expected }, customer) => {
    const c = await make(), day = c.on ?? on
    const { status, body } = await s.sales('GET', `/agreements/${c.agreement}`)
    expect(status, JSON.stringify(body)).toBe(200)
    const { flow, withdrawable } = agreementSchema.parse(body)
    expect(flow).toMatchObject({ ...expected, on: day, since: c.since.toISOString() })
    expect(withdrawable).toBe(flow.next !== 'review_transfer' && ['issued', 'scheduled'].includes(flow.stage) && !['deliver', 'repair_delivery'].includes(flow.next))
    expect(flow.amount !== null).toBe(['pay', 'review_transfer', 'deliver', 'repair_delivery'].includes(flow.next) || flow.reason === 'refunded')
    expect((await s.sales('GET', `/agreements?customer_id=${c.customer}`)).body.items.find((a: any) => a.id === c.agreement).flow).toEqual(body.flow)
    const own = customerAgreementAnswerSchema.parse((await s.tenant(c.tenant, '/v1/customer/agreement')).body)
    const shown = [own.active, own.pending].find(a => a?.id === c.agreement)
    if (!customer) expect(shown).toBeUndefined()
    else expect(shown!.flow).toEqual({ ...customer, on: customer.reason === 'setup_delayed' ? null : day, since: flow.since, amount: flow.amount, order_id: flow.order_id, invoice_id: flow.invoice_id, limit: flow.limit })
  })

  it('tells the customer its money was returned by the provider: on a first deal until sales withdraws it, and an increase leaves the agreement in force alone', async () => {
    const own = async (tenant: string) => customerAgreementAnswerSchema.parse((await s.tenant(tenant, '/v1/customer/agreement')).body)
    const first = await sold(); await s.pay(first.order.id)
    expect((await own(first.tenant)).pending!.flow.reason).toBeNull()
    await refundedAtProvider(first.order.id)
    expect(await own(first.tenant)).toMatchObject({ active: null, pending: { flow: { turn: 'vendor', next: 'wait', reason: 'refunded', on: null, amount: first.order.due_now, order_id: first.order.id } } })
    await s.withdraw(first.agreement)
    expect((await own(first.tenant)).pending).toBeNull()

    const change = await increased(), before = (await own(change.tenant)).active
    await refundedAtProvider(change.order.id)
    expect(await own(change.tenant)).toEqual({ active: before, pending: null })
  })

  describe('the amount an issued agreement asks', () => {
    /** What the console, the tenant and the open invoice say of one agreement. */
    const said = async (c: { customer: string; tenant: string }, agreement: string) => {
      const { active, pending } = (await s.tenant(c.tenant, '/v1/customer/agreement')).body
      const invoice = await s.row("SELECT i.* FROM invoices i JOIN orders o ON o.id=i.order_id WHERE o.customer_id=$1 AND NOT o.cancelled AND i.status='issued'", c.customer)
      const { flow } = (await s.sales('GET', `/agreements/${agreement}`)).body
      // The order and the invoice are those of the amount.
      if (invoice) expect([flow.order_id, flow.invoice_id]).toEqual([invoice.order_id, invoice.id])
      return { page: flow.amount, customer: [active, pending].find(a => a?.id === agreement).flow.amount,
        invoice: invoice && { currency: invoice.currency, exponent: invoice.exponent, minor: Number(invoice.total_minor) } }
    }
    const one = (minor: number) => { const amount = { currency: 'SAR', exponent: 2, minor }; return { page: amount, customer: amount, invoice: amount } }

    it('stays the one of its invoice ten days after an increase was issued', async () => {
      await s.day('2027-03-01'); const { id: customer, tenant } = await s.running()
      await s.day('2027-03-10'); const { agreement, order } = (await s.sell(customer, { recurring_minor: 80000 })).body
      expect(order.due_now.minor).toBeGreaterThan(0)
      await s.day('2027-03-20')
      expect(await said({ customer, tenant }, agreement.id)).toEqual(one(order.due_now.minor))
      await s.pay(order.id)
      expect((await said({ customer, tenant }, agreement.id)).page).toEqual(order.due_now)
    })
    it('is the first invoice once a trial has one, and nothing before', async () => {
      const c = await trial()
      expect(await said(c, c.agreement)).toMatchObject({ page: null, customer: null })
      await s.day('2027-03-09'); await s.renew((await s.subscription(c.customer)).id)
      expect(await said(c, c.agreement)).toEqual(one(Number((await s.row("SELECT total_minor FROM invoices i JOIN orders o ON o.id=i.order_id WHERE o.customer_id=$1 AND o.kind='renewal'", c.customer)).total_minor)))
    })
    it('is the replacement invoice after a rejected transfer', async () => {
      const c = await onRecord(); await s.deliver(c.order.id)
      await reviewTransfer(pool, { invoice_id: c.invoice, reviewer: 'account:902', review: { decision: 'reject', reason_code: 'not_received' }, now: new Date() })
      expect(await said(c, c.agreement)).toEqual(one(c.order.due_now.minor))
    })
  })

  it('asks nobody about the agreements of a subscription that ends, and asks again when it goes on', async () => {
    const c = await scheduled()
    await s.day('2027-03-30'); await uses(c.tenant, 4)
    const kinds = async (customer: string) => (await s.owner('GET', `/attention?customer_id=${customer}`)).body.items.map((i: any) => i.kind).filter((kind: string) => kind.startsWith('agreement_') && kind !== 'agreement_ending')
    expect(await kinds(c.customer)).toEqual(['agreement_above_usage'])
    await cancels(c.customer)
    expect(await kinds(c.customer)).toEqual([])
    await resumeCancelled(pool, { customer_id: c.customer, by: 'customer', actor: 'customer:1', reason: null, now: new Date() })
    expect(await kinds(c.customer)).toEqual(['agreement_above_usage'])
    const waiting = await drafted(UNDER_FLOOR), back = await drafted(UNDER_FLOOR)
    await decide(s.owner, back.draft, 'return')
    expect([await kinds(waiting.customer), await kinds(back.customer)]).toEqual([['agreement_approval'], ['agreement_returned']])
    for (const d of [waiting, back]) await deletes(d.customer, 'confirmed')
    expect([await kinds(waiting.customer), await kinds(back.customer)]).toEqual([[], []])
  })

  it('names the limit a scheduled agreement is above, what is used and when it was counted', async () => {
    const c = await scheduled(); await uses(c.tenant, 4)
    expect((await s.sales('GET', `/agreements/${c.agreement}`)).body.flow.limit).toEqual({ key: 'users.limit', used: 4, agreed: 3, observed_at: new Date().toISOString() })
  })

  describe('sending a draft back', () => {
    const items = async (customer: string, who = s.owner) => (await who('GET', `/attention?customer_id=${customer}`)).body.items.filter((i: any) => i.kind.startsWith('agreement_'))
    it('takes it off the owner\'s list and puts it on that of sales, with the reason, once', async () => {
      const { draft, customer } = await drafted(UNDER_FLOOR), back = await decide(s.owner, draft, 'return', 'Raise it to 400')
      expect(back).toMatchObject({ status: 200, body: { status: 'draft', needs_approval: true, flow: { returned: { by: { id: s.owner.account }, reason: 'Raise it to 400' } } } })
      expect(await decide(s.owner, draft, 'return', 'Said again')).toEqual(back)
      expect((await items(customer, s.sales)).map((i: any) => [i.kind, i.agreement_id])).toEqual([['agreement_returned', draft.id]])
      expect((await items(customer)).map((i: any) => i.kind)).toEqual(['agreement_returned'])
      expect((await attention(pool, true, customer)).items.map(i => i.kind)).not.toContain('agreement_returned')
      expect(await s.stepsOf(customer)).toEqual(['agreement.created', 'agreement.returned'])
      expect((await s.row("SELECT metadata FROM audit_events WHERE step='agreement.returned' AND subject=$1", draft.id)).metadata).toEqual({ operator_reason: 'Raise it to 400' })
      expect(await s.issue(draft)).toMatchObject({ status: 409, body: { code: 'approval_required' } })
    })
    it('ends with an edit, which asks the owner again, or with an approval', async () => {
      const { draft, customer } = await drafted(UNDER_FLOOR)
      await decide(s.owner, draft, 'return')
      const edited = (await s.sales('PATCH', `/agreements/${draft.id}`, { edit_revision: 1, terms: s.terms({ recurring_minor: 39998 }) })).body
      expect(edited.flow).toMatchObject({ stage: 'awaiting_approval', returned: null })
      expect((await items(customer)).map((i: any) => i.kind)).toEqual(['agreement_approval'])
      await decide(s.owner, edited, 'return')
      expect((await decide(s.owner, edited, 'approve')).body).toMatchObject({ flow: { reason: 'approved', returned: null } })
      expect(await items(customer)).toEqual([])
      expect((await s.issue(edited)).status).toBe(201)
    })
    it('alerts the owner again once the returned draft is edited, and never of the return itself', async () => {
      const { draft } = await drafted(UNDER_FLOOR)
      const alerts = async () => { await sendVendorAlerts(pool, { now: new Date(), env: {} } as never)
        return (await pool.query("SELECT dedupe_key FROM commercial_outbox WHERE kind='vendor.alert' AND payload->>'customer_id'=$1 AND dedupe_key LIKE 'attention:agreement%'", [draft.customer_id])).rows.map(r => r.dedupe_key.split(':')[1]) }
      expect(await alerts()).toEqual(['agreement_approval'])
      await decide(s.owner, draft, 'return')
      expect(await alerts()).toEqual(['agreement_approval'])
      await new Promise(resolve => setTimeout(resolve, 1100)) // the list dates an item to the second
      await s.sales('PATCH', `/agreements/${draft.id}`, { edit_revision: 1, terms: s.terms({ recurring_minor: 39998 }) })
      expect(await alerts()).toEqual(['agreement_approval', 'agreement_approval'])
    })
    it('is refused for what does not wait for the owner, what moved, and whoever may not approve', async () => {
      const { draft } = await drafted(), { draft: waiting } = await drafted(UNDER_FLOOR)
      expect(await decide(s.owner, draft, 'return')).toMatchObject({ status: 409, body: { code: 'approval_not_required' } })
      expect(await decide(s.owner, { ...waiting, digest: draft.digest }, 'return')).toMatchObject({ status: 409, body: { code: 'revision_conflict' } })
      expect(await decide(s.owner, { ...waiting, edit_revision: 2 }, 'return')).toMatchObject({ status: 409, body: { code: 'revision_conflict' } })
      await decide(s.owner, waiting, 'approve')
      expect(await decide(s.owner, waiting, 'return')).toMatchObject({ status: 409, body: { code: 'approval_not_required' } })
      const path = `/agreements/${waiting.id}/return`
      expect(await s.sales('POST', path, undefined, '{not json')).toMatchObject({ status: 403, body: { code: 'forbidden' } })
      expect(await (await s.vendor(['owner'], false))('POST', path, undefined, '{not json')).toMatchObject({ status: 403, body: { code: 'step_up_required' } })
    })
    it('never reaches the tenant', async () => {
      const c = await s.running(), draft = (await s.draft(c.id, { recurring_minor: 100, users: 4 })).body
      await decide(s.owner, draft, 'return', 'Secret words for sales')
      const own = await s.tenant(c.tenant, '/v1/customer/agreement')
      expect(own.body.pending).toBeNull()
      expect(JSON.stringify(own.body)).not.toMatch(/Secret|return|seller|stage/)
    })
  })

  describe('discarding a draft', () => {
    it('frees the customer for another deal and is written in the log, once', async () => {
      const { draft, customer, tenant } = await drafted(UNDER_FLOOR)
      await decide(s.owner, draft, 'return')
      const discard = (edit_revision = 1) => s.sales('POST', `/agreements/${draft.id}/discard`, { edit_revision })
      expect(await discard(2)).toMatchObject({ status: 409, body: { code: 'revision_conflict' } })
      expect(await discard()).toMatchObject({ status: 200, body: { status: 'withdrawn', issued_at: null, flow: { stage: 'withdrawn' } } })
      expect(await discard()).toMatchObject({ status: 409, body: { code: 'agreement_not_draft' } })
      expect(await s.stepsOf(customer)).toEqual(['agreement.created', 'agreement.returned', 'agreement.discarded'])
      expect((await s.tenant(tenant, '/v1/customer/agreement')).body).toEqual({ active: null, pending: null })
      expect((await s.row('SELECT returned_at,return_reason FROM agreements WHERE id=$1', draft.id))).toEqual({ returned_at: null, return_reason: null })
      expect((await s.draft(customer)).status).toBe(201)
    })
    it('touches nothing that was issued, and is not for who may not deal', async () => {
      const c = await sold(), path = `/agreements/${c.agreement}/discard`
      expect(await s.sales('POST', path, { edit_revision: 1 })).toMatchObject({ status: 409, body: { code: 'agreement_not_draft' } })
      expect(await (await s.vendor(['finance']))('POST', path, undefined, '{not json')).toMatchObject({ status: 403 })
    })
  })

  it('warns sales of a decrease below usage in the week before it starts, until it fits or its day comes', async () => {
    const c = await scheduled()
    const warned = async () => (await attention(pool, true, c.customer)).items.filter(i => i.kind === 'agreement_above_usage')
    await uses(c.tenant, 4)
    expect(await warned()).toEqual([]) // ten days ahead
    await s.day('2027-03-25'); await uses(c.tenant, 4)
    const first = await warned()
    expect(first).toEqual([expect.objectContaining({ agreement_id: c.agreement, detail: 'users.limit 4/3', since: '2027-03-24T21:00:00Z' })])
    await s.day('2027-03-28'); await uses(c.tenant, 5)
    expect(await warned()).toEqual([{ ...first[0], detail: 'users.limit 5/3' }])
    vi.setSystemTime(new Date(Date.now() + 60_000)); await uses(c.tenant, 3)
    expect(await warned()).toEqual([])
    await s.day('2027-03-31'); await uses(c.tenant, 4)
    expect(await warned()).toHaveLength(1)
    await s.day('2027-04-01'); await uses(c.tenant, 4)
    expect(await warned()).toEqual([])
    await generateRenewals(pool, { now: new Date(), returnOrigin: fixedReturnOrigin('https://liwan.test'), subscription_id: (await s.subscription(c.customer)).id })
    expect((await attention(pool, true, c.customer)).items.map(i => i.kind)).toContain('agreement_deferred')
  })
  it('stops warning once the agreement is withdrawn', async () => {
    const c = await scheduled()
    await s.day('2027-03-30'); await uses(c.tenant, 4)
    const kinds = async () => (await attention(pool, true, c.customer)).items.map(i => i.kind)
    expect(await kinds()).toContain('agreement_above_usage')
    expect((await s.withdraw(c.agreement)).status).toBe(200)
    expect(await kinds()).not.toContain('agreement_above_usage')
  })
})
