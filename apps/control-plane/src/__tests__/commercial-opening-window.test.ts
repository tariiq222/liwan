import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { allAttentionItems } from '../commercial/attention.js'
import { applyReceipt } from '../commercial/fulfillment.js'
import { recoverPaidFulfillment } from '../commercial/paid-fulfillment-recovery.js'
import { cancelNow } from '../commercial/cancellation.js'
import { sendVendorAlerts, VENDOR_ALERT_KIND } from '../commercial/vendor-alerts.js'
import { sendWorkspaceDelayNotices } from '../commercial/workspace-delay-notice.js'
import { uploadReceipt } from '../commercial/receipts.js'
import { recordSalesTransfer, reviewTransfer } from '../commercial/transfer-review.js'
import { riyadhDate } from '@liwan/commercial-contracts'
import { url } from './commercial-helpers.js'
import { agreementStage, type AgreementStage } from './helpers/agreements.js'

vi.mock('../service-nonces.js', async original => ({ ...await original<typeof import('../service-nonces.js')>(), claimServiceNonce: async () => true }))

// A deal paid to open a workspace that its setup does not reach is kept 72 hours from the confirmed payment, then refunded by itself (owner decision 2026-12-20).
const suite = url ? describe : describe.skip
suite('the window of a paid deal whose setup breaks', () => {
  const pool = new Pool({ connectionString: url, max: 12 })
  let s: AgreementStage
  beforeAll(async () => {
    process.env.LIWAN_PAYMENT_PROVIDER = 'simulator'; process.env.LIWAN_PAYMENT_RETURN_ORIGINS = 'https://liwan.test'
    s = await agreementStage(pool)
  })
  beforeEach(async () => { await s.setGuide() })
  afterAll(async () => { await s?.close(); await pool.end(); delete process.env.LIWAN_PAYMENT_PROVIDER; delete process.env.LIWAN_PAYMENT_RETURN_ORIGINS })

  const HOUR = 3_600_000
  /** A first deal paid `hoursAgo` hours ago whose setup failed with `code`, due for recovery now. */
  async function broken(code = 'retries_exhausted: shared_adapter_unavailable', hoursAgo = 1, customer?: { id: string; tenant: string }) {
    const c = customer ?? await s.customer()
    const sold = await s.sell(c.id)
    expect(sold.status, JSON.stringify(sold.body)).toBe(201)
    const order = sold.body.order, agreement = sold.body.agreement
    await s.pay(order.id)
    await pool.query("UPDATE invoices SET paid_at=now()-make_interval(hours => $2::int) WHERE order_id=$1", [order.id, hoursAgo])
    await pool.query("UPDATE orders SET fulfillment_state='failed',fulfillment_failure_code=$2,fulfillment_retries=3,fulfillment_retry_at=now()-interval '1 minute' WHERE id=$1", [order.id, code])
    return { c, order, agreement }
  }
  const orderOf = (id: string) => s.row('SELECT fulfillment_state,cancelled,payment_state FROM orders WHERE id=$1', id)
  const refunds = async (id: string) => (await s.row("SELECT count(*)::int AS n FROM commercial_outbox WHERE kind='reconcile.refund' AND aggregate_id=$1", id)).n
  const notes = async (id: string) => (await s.row("SELECT count(*)::int AS n FROM invoice_adjustments a JOIN invoices i ON i.id=a.invoice_id WHERE i.order_id=$1 AND a.kind='credit_note'", id)).n
  const later = (hours: number) => new Date(Date.now() + hours * HOUR)
  /** A delivery job that may have written: the workspace may hold the new entitlement. */
  async function mayHaveWritten(c: { tenant: string }, order: string) {
    const job = randomUUID()
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1) ON CONFLICT DO NOTHING',
      [c.tenant, `t${c.tenant.replaceAll('-', '')}`, `${c.tenant}.window.test`, `liwan_scratch_${c.tenant.replaceAll('-', '')}`])
    await pool.query("INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,journal) VALUES($1::uuid,$2,$1::text,$3,$4,'t',7,'r','needs_intervention',$5)",
      [job, c.tenant, { operation: 'reconfigure' }, 'a'.repeat(64), { stage: 'started', may_have_written: true }])
    await pool.query('INSERT INTO fulfillment_effects(id,order_id,operation_id,job_id) VALUES($1,$2,$3,$4) ON CONFLICT (order_id) DO UPDATE SET job_id=excluded.job_id', [randomUUID(), order, randomUUID(), job])
    await pool.query("UPDATE orders SET fulfillment_state='needs_intervention',fulfillment_failure_code='observed_mismatch' WHERE id=$1", [order])
  }

  it.each([5, 71])('tries the setup again %i hours after the payment, keeps the money, and delivers once it works', async hours => {
    const { c, order } = await broken(undefined, hours)
    await recoverPaidFulfillment(pool)
    expect(await orderOf(order.id)).toMatchObject({ cancelled: false, payment_state: 'paid' })
    expect((await orderOf(order.id)).fulfillment_state).not.toBe('failed')
    expect(await s.row("SELECT count(*)::int AS n FROM commercial_outbox WHERE aggregate_id=$1 AND dedupe_key LIKE 'retry:%'", order.id)).toEqual({ n: 1 })
    expect(await refunds(order.id)).toBe(0)
    await s.deliver(order.id)
    expect((await s.subscription(c.id)).state).toBe('active')
  })

  it('keeps a setup the gate refused, retries it once the operator repaired it, and refunds it once when the window closes with the server off meanwhile', async () => {
    const { order, agreement } = await broken('provision_needs_intervention', 2)
    // The quarantine is gone: the repair is picked up without a re-queue by hand.
    await recoverPaidFulfillment(pool)
    expect((await orderOf(order.id)).fulfillment_state).not.toBe('failed')
    await pool.query("UPDATE orders SET fulfillment_state='failed',fulfillment_retry_at=now()-interval '1 minute' WHERE id=$1", [order.id])
    // Nothing ran for days: the first pass after the window refunds, once.
    await recoverPaidFulfillment(pool, later(80))
    expect(await orderOf(order.id)).toEqual({ fulfillment_state: 'failed', cancelled: true, payment_state: 'refund_pending' })
    expect([await refunds(order.id), await notes(order.id)]).toEqual([1, 1])
    expect(await s.statusOf(agreement.id)).toBe('withdrawn')
    await recoverPaidFulfillment(pool, later(81))
    expect([await refunds(order.id), await notes(order.id)]).toEqual([1, 1])
  })

  it('refunds once when two sweeps meet the end of the window together', async () => {
    const { order } = await broken(undefined, 73)
    await Promise.all([recoverPaidFulfillment(pool), recoverPaidFulfillment(pool)])
    expect([await refunds(order.id), await notes(order.id)]).toEqual([1, 1])
    expect(await orderOf(order.id)).toMatchObject({ cancelled: true, payment_state: 'refund_pending' })
  })

  it('refuses a delivery that comes after the refund, and refunds nothing a delivery just before the end already gave', async () => {
    const refunded = await broken(undefined, 73)
    await recoverPaidFulfillment(pool)
    await expect(s.deliver(refunded.order.id)).rejects.toThrow('stale_target')
    expect((await s.subscription(refunded.c.id)).applied_revision_id).toBeNull()
    const delivered = await broken(undefined, 71)
    await recoverPaidFulfillment(pool)
    await s.deliver(delivered.order.id)
    await recoverPaidFulfillment(pool, later(3))
    expect([await refunds(delivered.order.id), (await orderOf(delivered.order.id)).fulfillment_state]).toEqual([0, 'applied'])
  })

  it('leaves a setup that may have written with the operator, even after the window', async () => {
    const { c, order } = await broken(undefined, 73)
    await mayHaveWritten(c, order.id)
    await recoverPaidFulfillment(pool)
    expect(await orderOf(order.id)).toMatchObject({ cancelled: false, payment_state: 'paid' })
    expect(await refunds(order.id)).toBe(0)
    // The list says no refund comes by itself any more.
    expect((await allAttentionItems(pool)).find(i => i.customer_id === c.id && i.kind === 'setup_delayed')).toMatchObject({ detail: null })
  })
  it('promises no refund day and offers no early refund while a setup may have written, inside its window', async () => {
    const { c, order, agreement } = await broken(undefined, 2)
    await mayHaveWritten(c, order.id)
    expect(await flowOf(agreement.id)).toMatchObject({ reason: 'setup_delayed', on: null })
  })

  it('refunds a paid return the same way', async () => {
    const back = await s.running()
    await cancelNow(pool, { subscription_id: (await s.subscription(back.id)).id, actor: 'account:7', reason: 'Closed for the season', now: new Date() })
    const { order } = await broken(undefined, 73, back)
    await recoverPaidFulfillment(pool)
    expect(await orderOf(order.id)).toMatchObject({ cancelled: true, payment_state: 'refund_pending' })
    expect((await s.subscription(back.id)).state).toBe('cancelled')
  })

  it('tells the owner and the seller at once and a day before the refund, once each, and names the day and hour', async () => {
    const { c, order } = await broken(undefined, 2)
    const mails: { to: string; text: string }[] = []
    const mail = { send: async (m: { to: string; text: string }) => { mails.push(m); return { accepted: true, provider_message_id: 'p' } } }
    const run = (now = new Date()) => sendVendorAlerts(pool, { now, env: { LIWAN_VENDOR_ALERT_EMAIL_TO: 'owner@example.test' }, mail, consoleOrigin: 'https://admin.liwan.test', log: () => {} } as never)
    const events = async () => (await pool.query("SELECT payload->>'event' AS event FROM commercial_outbox WHERE kind=$1 AND payload->>'customer_id'=$2 AND payload->>'event' LIKE 'setup%' ORDER BY created_at", [VENDOR_ALERT_KIND, c.id])).rows.map(r => r.event)
    await run(); await run()
    expect(await events()).toEqual(['setup_delayed'])
    const seller = (await s.row('SELECT email FROM vendor_accounts WHERE id=$1', (await s.row('SELECT seller_account_id FROM agreements WHERE customer_id=$1', c.id)).seller_account_id)).email
    const about = mails.filter(m => m.text.includes(c.id))
    expect(about.map(m => m.to).sort()).toEqual(['owner@example.test', seller].sort())
    expect(about[0]!.text).toMatch(/\d{2}\/\d{2}\/\d{4} \d{2}:\d{2}/)
    await run(later(50)); await run(later(51))
    expect(await events()).toEqual(['setup_delayed', 'setup_refund_soon'])
    expect(await refunds(order.id)).toBe(0)
  })

  it('tells the customer its payment is safe, and a day after it the day the money goes back, once each', async () => {
    const { order } = await broken(undefined, 25)
    const mails: { to: string; text: string; message_id: string }[] = []
    const mail = { send: async (m: { to: string; text: string; message_id: string }) => { mails.push(m); return { accepted: true, provider_message_id: 'p' } } }
    await sendWorkspaceDelayNotices(pool, { now: new Date(), mail }); await sendWorkspaceDelayNotices(pool, { now: new Date(), mail })
    const mine = mails.filter(m => m.message_id.includes(order.id))
    expect(mine).toHaveLength(2)
    const refundDay = (await s.row(`SELECT to_char((i.paid_at+interval '72 hours') AT TIME ZONE 'Asia/Riyadh','YYYY-MM-DD') AS day FROM invoices i WHERE i.order_id=$1`, order.id)).day
    expect(mine.some(m => m.text.includes(refundDay))).toBe(true)
  })

  it('shows the deal as delayed with its refund day, and tells the customer that day only after a day', async () => {
    const early = await broken(undefined, 2)
    const flow = async (agreement: string) => (await s.sales('GET', `/agreements/${agreement}`)).body.flow
    expect(await flow(early.agreement.id)).toMatchObject({ next: 'repair_delivery', reason: 'setup_delayed', on: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/) })
    expect((await s.tenant(early.c.tenant, '/v1/customer/agreement')).body.pending.flow).toMatchObject({ turn: 'vendor', next: 'wait', reason: 'setup_delayed', on: null })
    const day = await broken(undefined, 30)
    expect((await s.tenant(day.c.tenant, '/v1/customer/agreement')).body.pending.flow).toMatchObject({ reason: 'setup_delayed', on: (await flow(day.agreement.id)).on })
  })

  it('lets billing refund it sooner from the deal, through the refund request, and only billing', async () => {
    const { order, agreement } = await broken(undefined, 2)
    const invoice = (await s.invoiceOf(order.id)).id
    const ask = (who: typeof s.owner) => who('POST', `/invoices/${invoice}/refund-request`, { reason: 'The customer cannot wait' })
    expect((await ask(s.sales)).status).toBe(403)
    const done = await ask(s.owner)
    expect(done.status, JSON.stringify(done.body)).toBe(201)
    expect(await orderOf(order.id)).toMatchObject({ cancelled: true, payment_state: 'refund_pending' })
    expect([await refunds(order.id), await notes(order.id)]).toEqual([1, 1])
    expect(await s.statusOf(agreement.id)).toBe('withdrawn')
    // The sweep finds nothing left, and a setup that may have written is not refunded by hand either.
    await recoverPaidFulfillment(pool, later(80))
    expect([await refunds(order.id), await notes(order.id)]).toEqual([1, 1])
    const other = await broken(undefined, 2)
    await mayHaveWritten(other.c, other.order.id)
    expect((await s.owner('POST', `/invoices/${(await s.invoiceOf(other.order.id)).id}/refund-request`, { reason: 'The customer cannot wait' })).body).toMatchObject({ code: 'fulfillment_pending' })
  })

  /** A first deal paid by a transfer sales recorded: on_record opens it at once, and finance still has to confirm the money. */
  async function recordedTransfer(c = { id: '', tenant: '' }) {
    const customer = c.id ? c : await s.customer(), sold = (await s.sell(customer.id)).body
    await pool.query("UPDATE billing_settings SET transfer_activation='on_record'")
    const invoice = await s.invoiceOf(sold.order.id)
    const { receipt } = await uploadReceipt(pool, { invoice_id: invoice.id, content: Buffer.from(`%PDF-1.7\n${randomUUID()}`), media_type: 'application/pdf', actor: 'account:901' })
    await recordSalesTransfer(pool, { invoice_id: invoice.id, actor: 'account:901', body: { receipt_id: receipt.id, reference: `TRF-${randomUUID().slice(0, 12)}`, amount: Number(invoice.total_minor), value_date: riyadhDate(new Date()) } })
    await pool.query("UPDATE orders SET fulfillment_state='failed',fulfillment_failure_code='retries_exhausted: shared_adapter_unavailable',fulfillment_retries=3,fulfillment_retry_at=now()-interval '1 minute' WHERE id=$1", [sold.order.id])
    return { c: customer, order: sold.order, agreement: sold.agreement, invoice: invoice.id as string }
  }
  const flowOf = async (agreement: string) => (await s.sales('GET', `/agreements/${agreement}`)).body.flow

  it('names no refund day before finance confirmed the money, and counts the window from its confirmation', async () => {
    const { order, agreement, invoice } = await recordedTransfer()
    await pool.query("UPDATE invoices SET paid_at=now()-interval '80 hours' WHERE id=$1", [invoice])
    expect((await flowOf(agreement.id)).on).toBeNull()
    await recoverPaidFulfillment(pool)
    expect([await refunds(order.id), (await orderOf(order.id)).cancelled]).toEqual([0, false])
    await reviewTransfer(pool, { invoice_id: invoice, reviewer: 'account:902', review: { decision: 'approve' } as never })
    const approved = (await s.row("SELECT reviewed_at FROM payment_attempts WHERE invoice_id=$1 AND review_state='approved'", invoice)).reviewed_at as Date
    await pool.query("UPDATE orders SET fulfillment_state='failed',fulfillment_retry_at=now()-interval '1 minute' WHERE id=$1", [order.id])
    expect((await flowOf(agreement.id)).on).toBe(riyadhDate(new Date(approved.getTime() + 72 * HOUR)))
    await recoverPaidFulfillment(pool)
    expect(await refunds(order.id)).toBe(0)
  })

  it('names no refund day while the setup still runs, and brings one running past a day to the list and the alerts', async () => {
    const { c, order, agreement } = await broken(undefined, 30)
    await pool.query("UPDATE orders SET fulfillment_state='applying',created_at=now()-interval '30 hours' WHERE id=$1", [order.id])
    expect(await flowOf(agreement.id)).toMatchObject({ reason: 'setup_delayed', on: null })
    expect((await allAttentionItems(pool)).find(i => i.customer_id === c.id && i.kind === 'setup_delayed')).toMatchObject({ detail: null })
    await sendVendorAlerts(pool, { now: new Date(), env: { LIWAN_VENDOR_ALERT_EMAIL_TO: 'owner@example.test' }, log: () => {} } as never)
    expect((await pool.query("SELECT payload->'lines' AS lines FROM commercial_outbox WHERE kind=$1 AND dedupe_key=$2", [VENDOR_ALERT_KIND, `setup-delayed:${order.id}`])).rows[0].lines.join(' ')).toContain('لن يُعاد المبلغ تلقائيًا')
    await recoverPaidFulfillment(pool, later(80))
    expect(await refunds(order.id)).toBe(0)
  })

  it('tells both sides once when a held deal passes its window, and the customer reads that the team will contact it', async () => {
    const { c, order, agreement } = await broken(undefined, 73)
    await mayHaveWritten(c, order.id)
    expect(await flowOf(agreement.id)).toMatchObject({ reason: 'setup_overdue', on: null })
    expect((await s.tenant(c.tenant, '/v1/customer/agreement')).body.pending.flow).toMatchObject({ reason: 'setup_overdue', on: null })
    const mails: { to: string; text: string; message_id: string }[] = []
    const mail = { send: async (m: { to: string; text: string; message_id: string }) => { mails.push(m); return { accepted: true, provider_message_id: 'p' } } }
    for (let i = 0; i < 2; i++) {
      await sendVendorAlerts(pool, { now: new Date(), env: { LIWAN_VENDOR_ALERT_EMAIL_TO: 'owner@example.test' }, mail, log: () => {} } as never)
      await sendWorkspaceDelayNotices(pool, { now: new Date(), mail })
    }
    expect((await pool.query("SELECT 1 FROM commercial_outbox WHERE kind=$1 AND dedupe_key=$2", [VENDOR_ALERT_KIND, `setup-overdue:${order.id}`])).rowCount).toBe(1)
    expect(mails.filter(m => m.message_id === `workspace-overdue:${order.id}@liwan`)).toHaveLength(1)
    // No refund day was ever promised to it.
    expect(mails.some(m => m.message_id === `workspace-refund-day:${order.id}@liwan`)).toBe(false)
  })

  it('still refunds at once what waiting cannot set right', async () => {
    const { order } = await broken('workspace_slug_unavailable', 1)
    await recoverPaidFulfillment(pool)
    expect(await orderOf(order.id)).toMatchObject({ cancelled: true, payment_state: 'refund_pending' })
  })
})
