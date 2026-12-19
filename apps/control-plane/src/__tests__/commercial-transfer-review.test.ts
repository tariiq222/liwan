import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { bankTransferInstructionsSchema, RECEIPT_MAX_BYTES, riyadhDate, type VendorRole } from '@liwan/commercial-contracts'
import { setup, client, money, monthly, seedPaymentMethod, url } from './commercial-helpers.js'
import { vendorSession, TEST_KEY as key } from './helpers/vendor-session.js'
import { createApp } from '../http.js'
import { acceptQuote } from '../commercial/orders.js'
import { createQuoteForCustomer } from '../commercial/quotes.js'
import { bankTransferInstructions, claimBankTransfer, confirmBankTransfer } from '../commercial/bank-transfer.js'
import { createPaymentAttempt, handleProviderEvent } from '../commercial/payments.js'
import { SimulatorAdapter } from '../commercial/payment-simulator.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { applyDunning, generateRenewals } from '../commercial/renewals.js'
import { attention } from '../commercial/attention.js'
import { sendBillingNotices } from '../commercial/billing-notices.js'
import { getVendorInvoice } from '../commercial/invoices.js'
import { chargeSavedCards } from '../commercial/saved-card-charges.js'
import { processRefundOutbox, requestInvoiceRefund, refundCreditNote } from '../commercial/settlements.js'
import { recordStep } from '../commercial/process-log.js'
import { uploadReceipt } from '../commercial/receipts.js'
import { recordSalesTransfer, reviewTransfer } from '../commercial/transfer-review.js'

const DAY_MS = 86_400_000
const suite = url ? describe : describe.skip
suite('receipts, recorded transfers, their review and the process log', () => {
  const pool = new Pool({ connectionString: url, max: 10 }), api = client(pool)
  const issuer = 'vendor-scratch'
  const config = { installationId: issuer, key, inventoryPath: '', repositoryRoot: '/nonexistent', python: 'python3', stateDir: '/nonexistent-state' }
  const vendor: any = { actor_id: '7', kind: 'vendor', customer_id: null, tenant_id: null, capabilities: ['vendor.subscriptions.manage', 'vendor.billing.manage'] }
  const operator = { issuer: 'vendor-test', actorUid: 7 }
  const today = riyadhDate(new Date())
  const SALES = 'account:901', FINANCE = 'account:902'
  const sessions = {} as Record<VendorRole, Awaited<ReturnType<typeof vendorSession>>>
  let server: ReturnType<ReturnType<typeof createApp>['listen']>, origin = '', plan: any

  beforeAll(async () => {
    const { version } = await setup(pool)
    await api('POST', '/catalog/releases', { catalog_version: version, reason: 'Transfer acceptance' })
    // A long grace and no automatic suspension: the read-only step below can only come from the replacement invoice's own due date.
    const c = await api('POST', '/plans', { name: `Transfer ${randomUUID()}`, audience: { kind: 'public' }, term_months: 12, currency: 'SAR', prices: [{ cadence: monthly, amount: money(10000) }], platform_limits: {},
      included_bundle_revision_ids: [], optional_bundle_revision_ids: [], included_extra_branches: 1, extra_branch_prices: [{ cadence: monthly, amount: money(5000) }], extra_branches_limit: null,
      included_users: 1, included_storage_mb: 0, storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400, user_prices: [{ cadence: monthly, amount: money(0) }],
      storage_prices: [{ cadence: monthly, amount: money(0) }], policy_revision_id: '6f1c3d8e-0000-4000-8000-000000000002', trial_days: 0, grace_days: 7, auto_suspend: false, auto_renew_allowed: true })
    const v = await api('POST', `/plans/${c.body.id}/validate`, { edit_revision: 1, reason: 'Transfer acceptance' })
    plan = (await api('POST', `/plans/${c.body.id}/publish`, { edit_revision: v.body.edit_revision, reason: 'Transfer acceptance' })).body
    for (const role of ['owner', 'sales_manager', 'finance', 'product', 'operations', 'support'] as const) sessions[role] = await vendorSession(pool, issuer, [role])
    server = createApp(pool, config).listen(0, '127.0.0.1')
    await new Promise<void>(resolve => server.once('listening', resolve))
    origin = `http://127.0.0.1:${(server.address() as { port: number }).port}`
  })
  const setting = (value: string) => pool.query('UPDATE billing_settings SET transfer_activation=$1 WHERE singleton', [value])
  beforeEach(async () => { await pool.query('TRUNCATE customers CASCADE'); await pool.query('TRUNCATE commercial_outbox'); await setting('on_record') })
  afterAll(async () => {
    await setting('on_record'); await pool.query('TRUNCATE customers CASCADE'); await pool.query('TRUNCATE commercial_outbox')
    await new Promise<void>(resolve => server.close(() => resolve())); await pool.end()
  })

  async function unpaid() {
    const customer = randomUUID(), tenant = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Customer','saas','dedicated_managed',$2,true)", [tenant, `c-${tenant}`])
    await pool.query('INSERT INTO customers(id,name,tenant_id,admin_name,admin_login) VALUES($1,$2,$3,$4,$5)', [customer, 'Transfer customer', tenant, 'Manager', `${customer}@example.test`])
    const quote = await createQuoteForCustomer(pool, { customer_id: customer, request: { kind: 'new', plan_revision_id: plan.id, bundle_revision_ids: [], cadence: monthly, requested_extra_branches: 0, requested_users: 1, requested_storage_mb: 0 } })
    const { order } = await acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: 0, idempotency_key: randomUUID() }, vendor)
    return { customer, order, invoice: (await pool.query("SELECT * FROM invoices WHERE order_id=$1 AND status='issued'", [order.id])).rows[0] }
  }
  type Deal = Awaited<ReturnType<typeof unpaid>>
  const pdf = (text = randomUUID()) => Buffer.from(`%PDF-1.7\n${text}`)
  const receipt = async (invoice: any, content = pdf()) => (await uploadReceipt(pool, { invoice_id: invoice.id, content, media_type: 'application/pdf', actor: SALES })).receipt
  const reference = () => `TRF-${randomUUID().slice(0, 12)}`
  const transfer = async (invoice: any, over: Record<string, unknown> = {}) => ({ receipt_id: (over.receipt_id as string) ?? (await receipt(invoice)).id, reference: reference(), amount: Number(invoice.total_minor), value_date: today, ...over })
  const record = async (invoice: any, over: Record<string, unknown> = {}) => recordSalesTransfer(pool, { invoice_id: invoice.id, actor: SALES, body: await transfer(invoice, over) })
  const reject = (invoiceId: string, now = new Date(), reviewer = FINANCE) => reviewTransfer(pool, { invoice_id: invoiceId, reviewer, review: { decision: 'reject', reason_code: 'not_received' }, now })
  const approve = (invoiceId: string, reviewer = FINANCE) => reviewTransfer(pool, { invoice_id: invoiceId, reviewer, review: { decision: 'approve' } })
  const one = async (sql: string, id: string) => (await pool.query(sql, [id])).rows[0]
  const orderRow = (id: string) => one('SELECT * FROM orders WHERE id=$1', id)
  const invoiceRow = (id: string) => one('SELECT * FROM invoices WHERE id=$1', id)
  const subRow = (deal: Deal) => one('SELECT * FROM subscriptions WHERE id=$1', deal.order.subscription_id)
  const steps = async (deal: Deal) => (await pool.query('SELECT step FROM audit_events WHERE customer_id=$1 AND step IS NOT NULL ORDER BY created_at,id', [deal.customer])).rows.map(r => r.step)
  /** What the delivery receipt leaves behind. */
  async function delivered(deal: Deal) {
    await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE id=$1", [deal.order.id])
    await pool.query("UPDATE subscriptions SET applied_revision_id=target_revision_id,target_revision_id=NULL,state='active',renewal_at=current_date+60,revision=revision+1 WHERE id=$1", [deal.order.subscription_id])
  }
  async function activated() { const deal = await unpaid(); await record(deal.invoice); await delivered(deal); return deal }
  const replacementOf = async (result: { replacement_invoice_id: string | null }) => invoiceRow(result.replacement_invoice_id!)
  /** An active customer whose renewal is invoiced. */
  async function renewed() {
    const deal = await unpaid()
    await confirmBankTransfer(pool, { invoice_id: deal.invoice.id, operator: FINANCE, reference: reference(), amount: Number(deal.invoice.total_minor), value_date: today })
    await delivered(deal)
    await pool.query('UPDATE subscriptions SET renewal_at=current_date-1,revision=revision+1 WHERE id=$1', [deal.order.subscription_id])
    await generateRenewals(pool, { now: new Date(), returnOrigin: fixedReturnOrigin('https://liwan.test') } as never)
    return { ...deal, renewal: await one("SELECT * FROM renewals WHERE subscription_id=$1 AND status='invoiced'", deal.order.subscription_id) }
  }
  /** One more unpaid invoice of the same subscription, long overdue. */
  async function extraInvoice(deal: Deal) {
    const invoice = randomUUID()
    await pool.query(`INSERT INTO invoices(id,number,customer_id,order_id,subscription_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,due_at,seller)
      SELECT $2::uuid,$2::uuid::text,customer_id,NULL,subscription_id,kind,'issued',currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,now()-interval '40 days',seller FROM invoices WHERE id=$1`, [deal.invoice.id, invoice])
    return invoice
  }

  describe('receipt files', () => {
    it('refuses a wrong type, mismatched bytes, an empty file and more than 5 MB, and takes exactly 5 MB', async () => {
      const { invoice } = await unpaid()
      const upload = (content: Buffer, media_type: string | undefined) => uploadReceipt(pool, { invoice_id: invoice.id, content, media_type, actor: SALES })
      for (const type of ['text/html', 'image/svg+xml', undefined]) await expect(upload(pdf(), type)).rejects.toMatchObject({ status: 422, code: 'receipt_type_unsupported' })
      await expect(upload(pdf(), 'image/png')).rejects.toMatchObject({ status: 422, code: 'receipt_content_mismatch' })
      await expect(upload(Buffer.from('<html>'), 'application/pdf')).rejects.toMatchObject({ code: 'receipt_content_mismatch' })
      await expect(upload(Buffer.alloc(0), 'application/pdf')).rejects.toMatchObject({ code: 'receipt_content_mismatch' })
      const largest = Buffer.concat([pdf(), Buffer.alloc(RECEIPT_MAX_BYTES)]).subarray(0, RECEIPT_MAX_BYTES)
      await expect(upload(Buffer.concat([largest, Buffer.from('x')]), 'application/pdf')).rejects.toMatchObject({ status: 413 })
      expect((await pool.query('SELECT 1 FROM payment_receipts')).rowCount).toBe(0)
      expect((await upload(largest, 'application/pdf; charset=binary')).receipt.size_bytes).toBe(RECEIPT_MAX_BYTES)
    })
    it('the same file sent many times at once for one invoice is one receipt and one step', async () => {
      const deal = await unpaid(), content = pdf()
      const all = await Promise.all(Array.from({ length: 5 }, () => uploadReceipt(pool, { invoice_id: deal.invoice.id, content, media_type: 'application/pdf', actor: SALES })))
      expect(new Set(all.map(r => r.receipt.id)).size).toBe(1)
      expect(all.filter(r => !r.replay)).toHaveLength(1)
      expect(await steps(deal)).toEqual(['receipt.uploaded'])
    })
    it('the database refuses to change or delete a receipt or a log step', async () => {
      const { invoice } = await unpaid(), file = await receipt(invoice)
      for (const sql of ["UPDATE payment_receipts SET media_type='image/png' WHERE id=$1", "UPDATE payment_receipts SET content='x' WHERE id=$1", 'UPDATE payment_receipts SET uploaded_by=uploaded_by WHERE id=$1',
        "UPDATE payment_receipts SET content=NULL,content_deleted_at=now(),sha256=repeat('0',64) WHERE id=$1", 'DELETE FROM payment_receipts WHERE id=$1'])
        await expect(pool.query(sql, [file.id]), sql).rejects.toThrow('payment_receipts_immutable')
      for (const sql of ["UPDATE audit_events SET changes='{}' WHERE receipt_id=$1", 'UPDATE audit_events SET invoice_id=NULL WHERE receipt_id=$1', "UPDATE audit_events SET actor='x' WHERE receipt_id=$1", 'DELETE FROM audit_events WHERE receipt_id=$1'])
        await expect(pool.query(sql, [file.id]), sql).rejects.toThrow()
      expect((await pool.query('SELECT 1 FROM audit_events WHERE receipt_id=$1', [file.id])).rowCount).toBe(1)
    })
    it('the writer refuses a change field outside its step', async () => {
      await expect(recordStep(pool, { step: 'receipt.uploaded', actor: SALES, customer_id: randomUUID(), subject: 'x', reason: 'recorded', changes: { amount_minor: { from: null, to: 1 } } })).rejects.toThrow('process_step_field_refused')
    })
  })

  describe('on_record', () => {
    it('activates at once with the review pending, and the same recording sent concurrently pays once', async () => {
      const deal = await unpaid(), body = await transfer(deal.invoice)
      const all = await Promise.all(Array.from({ length: 4 }, () => recordSalesTransfer(pool, { invoice_id: deal.invoice.id, actor: SALES, body })))
      expect(all.filter(r => !r.replay)).toHaveLength(1)
      expect(all.every(r => r.state === 'activated')).toBe(true)
      expect(await orderRow(deal.order.id)).toMatchObject({ payment_state: 'paid', fulfillment_state: 'queued' })
      expect((await pool.query('SELECT review_state,recorded_by,receipt_id FROM payment_attempts WHERE order_id=$1', [deal.order.id])).rows).toEqual([{ review_state: 'pending', recorded_by: SALES, receipt_id: body.receipt_id }])
      expect((await pool.query("SELECT 1 FROM commercial_outbox WHERE kind='fulfillment.enqueue' AND aggregate_id=$1", [deal.order.id])).rowCount).toBe(1)
      expect((await pool.query('SELECT 1 FROM invoice_adjustments WHERE invoice_id=$1', [deal.invoice.id])).rowCount).toBe(0)
      expect(await steps(deal)).toEqual(['receipt.uploaded', 'transfer.recorded'])
    })
    it('one reference, or one receipt file, recorded for two invoices at once pays one of them', async () => {
      for (const shared of ['reference', 'file'] as const) {
        const a = await unpaid(), b = await unpaid(), content = pdf(), ref = reference()
        const bodies = await Promise.all([a, b].map(async d => transfer(d.invoice, shared === 'file' ? { receipt_id: (await receipt(d.invoice, content)).id } : { reference: ref })))
        const results = await Promise.allSettled([a, b].map((d, i) => recordSalesTransfer(pool, { invoice_id: d.invoice.id, actor: SALES, body: bodies[i]! })))
        expect(results.filter(r => r.status === 'fulfilled'), shared).toHaveLength(1)
        expect((results.find(r => r.status === 'rejected') as PromiseRejectedResult).reason).toMatchObject({ status: 409, code: shared === 'file' ? 'receipt_in_use' : 'transfer_reference_in_use' })
      }
    })
    it('refuses a receipt of another invoice, a wrong amount and a second transfer of a paid invoice, without a refund row', async () => {
      const a = await unpaid(), b = await unpaid()
      await expect(record(a.invoice, { receipt_id: (await receipt(b.invoice)).id })).rejects.toMatchObject({ status: 422, code: 'receipt_not_found' })
      await expect(record(a.invoice, { amount: 1 })).rejects.toMatchObject({ code: 'transfer_amount_mismatch' })
      expect((await orderRow(a.order.id)).payment_state).toBe('awaiting_payment')
      await record(a.invoice)
      await expect(record(a.invoice)).rejects.toMatchObject({ status: 409, code: 'order_not_payable' })
      await expect(confirmBankTransfer(pool, { invoice_id: a.invoice.id, operator: FINANCE, reference: reference(), amount: Number(a.invoice.total_minor), value_date: today })).rejects.toMatchObject({ status: 409, code: 'transfer_review_pending' })
      expect((await pool.query('SELECT 1 FROM invoice_adjustments')).rowCount).toBe(0)
      expect((await pool.query("SELECT 1 FROM commercial_outbox WHERE kind='reconcile.refund'")).rowCount).toBe(0)
    })
    it('one transfer has one recording: neither team records again what the other recorded', async () => {
      const a = await unpaid(), b = await unpaid(), first = reference(), second = reference()
      const byFinance = (invoice: any, ref: string) => confirmBankTransfer(pool, { invoice_id: invoice.id, operator: FINANCE, reference: ref, amount: Number(invoice.total_minor), value_date: today })
      await byFinance(a.invoice, first)
      await expect(record(a.invoice, { reference: first })).rejects.toMatchObject({ status: 409, code: 'transfer_already_recorded' })
      await record(b.invoice, { reference: second })
      await expect(byFinance(b.invoice, second)).rejects.toMatchObject({ status: 409, code: 'transfer_review_pending' })
    })
    it('a card payment and a recorded transfer racing on one invoice settle it once', async () => {
      for (let round = 0; round < 6; round++) {
        const deal = await unpaid(), adapter = new SimulatorAdapter(), body = await transfer(deal.invoice)
        const attempt = await createPaymentAttempt(pool, { order_id: deal.order.id, customer_id: deal.customer, adapter, returnOrigin: fixedReturnOrigin('https://liwan.test') })
        adapter.settle(attempt.provider_ref)
        const [card, bank] = await Promise.allSettled([handleProviderEvent(pool, { provider: 'simulator', adapter, rawBody: adapter.webhookBody(attempt.provider_ref), headers: {} }),
          recordSalesTransfer(pool, { invoice_id: deal.invoice.id, actor: SALES, body })])
        expect(card.status).toBe('fulfilled')
        expect(await orderRow(deal.order.id)).toMatchObject({ payment_state: 'paid', fulfillment_state: 'queued' })
        expect((await pool.query("SELECT 1 FROM commercial_outbox WHERE kind='fulfillment.enqueue' AND aggregate_id=$1", [deal.order.id])).rowCount).toBe(1)
        // Whichever lost is either refused (the transfer) or written down as a duplicate to pay back (the card's real money).
        const duplicates = (await pool.query("SELECT 1 FROM commercial_outbox WHERE kind='reconcile.refund' AND aggregate_id=$1", [deal.order.id])).rowCount
        if (bank.status === 'rejected') { expect(bank.reason).toMatchObject({ status: 409 }); expect(duplicates).toBe(0) } else expect(duplicates).toBe(1)
      }
    })
    it('approves once, and never by the recorder', async () => {
      const deal = await unpaid(); await record(deal.invoice)
      await expect(approve(deal.invoice.id, SALES)).rejects.toMatchObject({ status: 403, code: 'transfer_self_review' })
      await expect(reject(deal.invoice.id, new Date(), SALES)).rejects.toMatchObject({ status: 403 })
      await expect(pool.query("UPDATE payment_attempts SET review_state='approved',reviewed_by=recorded_by,reviewed_at=now() WHERE order_id=$1", [deal.order.id])).rejects.toThrow('payment_attempts_other_reviewer')
      const decided = await Promise.allSettled([approve(deal.invoice.id), approve(deal.invoice.id)])
      expect(decided.filter(r => r.status === 'fulfilled')).toHaveLength(1)
      await expect(reject(deal.invoice.id)).rejects.toMatchObject({ status: 409, code: 'transfer_not_pending_review' })
      expect(await steps(deal)).toEqual(['receipt.uploaded', 'transfer.recorded', 'transfer.approved'])
    })
  })

  describe('rejection', () => {
    it('reverses the order, credits the invoice with nothing to pay out, and asks for the same amount within 3 days', async () => {
      const deal = await activated(), now = new Date(), result = await reject(deal.invoice.id, now)
      expect(new Date(result.due_at!).getTime()).toBe(now.getTime() + 3 * DAY_MS)
      expect((await orderRow(deal.order.id)).payment_state).toBe('reversed')
      expect((await invoiceRow(deal.invoice.id)).status).toBe('credit_pending')
      const note = (await pool.query('SELECT * FROM invoice_adjustments WHERE invoice_id=$1', [deal.invoice.id])).rows
      expect(note).toHaveLength(1)
      expect(note[0]).toMatchObject({ status: 'applied', cause: 'transfer_rejected', amount_minor: deal.invoice.total_minor })
      expect((await pool.query("SELECT 1 FROM commercial_outbox WHERE kind LIKE 'refund%' OR kind LIKE '%refund%'")).rowCount).toBe(0)
      const next = await replacementOf(result)
      expect(next).toMatchObject({ status: 'issued', total_minor: deal.invoice.total_minor })
      expect(next.number).not.toBe(deal.invoice.number)
      expect(await orderRow(next.order_id)).toMatchObject({ payment_state: 'awaiting_payment', replaces_order_id: deal.order.id })
      expect((await subRow(deal)).state).toBe('active')
      expect(await steps(deal)).toEqual(['receipt.uploaded', 'transfer.recorded', 'transfer.rejected', 'invoice.replaced'])
      // Neither refund path takes the reversed order, and the database keeps it reversed.
      const before = (await pool.query('SELECT count(*)::int AS n FROM commercial_outbox')).rows[0].n
      await expect(requestInvoiceRefund(pool, { invoice_id: deal.invoice.id, actor: operator, reason: 'Refund it' })).rejects.toMatchObject({ status: 409 })
      await expect(refundCreditNote(pool, { adjustment_id: note[0].id, actor: operator, request: { external_reference: 'R-1234', reason: 'Refund it' } })).rejects.toMatchObject({ status: 409, code: 'credit_note_not_pending' })
      expect((await pool.query('SELECT count(*)::int AS n FROM commercial_outbox')).rows[0].n).toBe(before)
      for (const state of ['paid', 'refund_pending', 'refunded']) await expect(pool.query('UPDATE orders SET payment_state=$2 WHERE id=$1', [deal.order.id, state]), state).rejects.toThrow('order_reversal_invalid')
    })
    it('card money that arrives on the reversed order is written down to pay back, and the order stays reversed', async () => {
      const deal = await unpaid(), adapter = new SimulatorAdapter()
      const attempt = await createPaymentAttempt(pool, { order_id: deal.order.id, customer_id: deal.customer, adapter, returnOrigin: fixedReturnOrigin('https://liwan.test') })
      await record(deal.invoice); await delivered(deal); await reject(deal.invoice.id)
      adapter.settle(attempt.provider_ref)
      await handleProviderEvent(pool, { provider: 'simulator', adapter, rawBody: adapter.webhookBody(attempt.provider_ref), headers: {} })
      await processRefundOutbox(pool)
      expect((await pool.query("SELECT cause,status FROM invoice_adjustments WHERE invoice_id=$1 ORDER BY created_at", [deal.invoice.id])).rows)
        .toEqual([{ cause: 'transfer_rejected', status: 'applied' }, { cause: 'duplicate_payment', status: 'pending' }])
      expect((await orderRow(deal.order.id)).payment_state).toBe('reversed')
    })
    it('two rejections at once reverse once', async () => {
      const deal = await activated()
      const results = await Promise.allSettled([reject(deal.invoice.id), reject(deal.invoice.id), approve(deal.invoice.id)])
      expect(results.filter(r => r.status === 'fulfilled')).toHaveLength(1)
      expect((await pool.query('SELECT count(*)::int AS n FROM orders WHERE customer_id=$1 AND replaces_order_id IS NOT NULL', [deal.customer])).rows[0].n).toBe(results[2]!.status === 'fulfilled' ? 0 : 1)
    })
    it('unpaid after 3 days it goes read-only, not before, and a late payment reopens it once', async () => {
      const deal = await activated(), now = new Date(), next = await replacementOf(await reject(deal.invoice.id, now))
      await applyDunning(pool, { now: new Date(now.getTime() + 3 * DAY_MS - 60_000) })
      expect((await subRow(deal)).state).toBe('active')
      const late = new Date(now.getTime() + 3 * DAY_MS + 60_000)
      await applyDunning(pool, { now: late }); await applyDunning(pool, { now: late })
      expect((await subRow(deal)).state).toBe('suspended')
      const body = { invoice_id: next.id, operator: FINANCE, reference: reference(), amount: Number(next.total_minor), value_date: today }
      await Promise.all([confirmBankTransfer(pool, body), confirmBankTransfer(pool, body)])
      expect((await subRow(deal)).state).toBe('active')
      // The purchase was delivered before the rejection: paying for it delivers nothing again.
      expect(await orderRow(next.order_id)).toMatchObject({ payment_state: 'paid', fulfillment_state: 'applied' })
      expect((await pool.query("SELECT 1 FROM commercial_outbox WHERE kind='fulfillment.enqueue' AND aggregate_id=$1", [next.order_id])).rowCount).toBe(0)
      const log = await steps(deal)
      expect(log.filter(s => s === 'subscription.suspended')).toHaveLength(1)
      expect(log.filter(s => s === 'subscription.resumed')).toHaveLength(1)
    })
    it('paid within the 3 days it stays active', async () => {
      const deal = await activated(), now = new Date(), next = await replacementOf(await reject(deal.invoice.id, now))
      await confirmBankTransfer(pool, { invoice_id: next.id, operator: FINANCE, reference: reference(), amount: Number(next.total_minor), value_date: today })
      await applyDunning(pool, { now: new Date(now.getTime() + 10 * DAY_MS) })
      expect((await subRow(deal)).state).toBe('active')
      expect(await steps(deal)).not.toContain('subscription.suspended')
    })
    it('a second rejection keeps the first due date, and the rejected reference can be used again', async () => {
      const deal = await unpaid(), ref = reference(); await record(deal.invoice, { reference: ref }); await delivered(deal)
      const now = new Date(), first = await reject(deal.invoice.id, now), next = await replacementOf(first)
      await record(next, { reference: ref })
      const second = await reject(next.id, new Date(now.getTime() + 2 * DAY_MS))
      expect(second.due_at).toBe(first.due_at)
      await applyDunning(pool, { now: new Date(now.getTime() + 3 * DAY_MS + 60_000) })
      expect((await subRow(deal)).state).toBe('suspended')
    })
    it('a trial that ends after the 3 days sets the due date', async () => {
      const deal = await unpaid(), end = new Date(Date.now() + 9 * DAY_MS)
      await pool.query('UPDATE subscriptions SET trial_ends_at=$2,revision=revision+1 WHERE id=$1', [deal.order.subscription_id, end])
      await record(deal.invoice)
      await pool.query('UPDATE subscriptions SET trial_ends_at=NULL,revision=revision+1 WHERE id=$1', [deal.order.subscription_id]); await delivered(deal)
      expect((await reject(deal.invoice.id)).due_at).toBe(end.toISOString())
    })
    it('waits for the delivery, and refuses a refund while the review is open', async () => {
      const deal = await unpaid(); await record(deal.invoice)
      await expect(reject(deal.invoice.id)).rejects.toMatchObject({ status: 409, code: 'fulfillment_pending' })
      await delivered(deal)
      await expect(requestInvoiceRefund(pool, { invoice_id: deal.invoice.id, actor: operator, reason: 'Refund it' })).rejects.toMatchObject({ status: 409, code: 'transfer_review_pending' })
    })
    it('a rejected renewal moves its period to the replacement and is not invoiced again', async () => {
      const deal = await activated(); await approve(deal.invoice.id)
      await pool.query('UPDATE subscriptions SET renewal_at=current_date-1,revision=revision+1 WHERE id=$1', [deal.order.subscription_id])
      const args = { now: new Date(), returnOrigin: fixedReturnOrigin('https://liwan.test') }
      await generateRenewals(pool, args as never)
      const renewal = (await pool.query("SELECT * FROM renewals WHERE subscription_id=$1 AND status='invoiced'", [deal.order.subscription_id])).rows[0]
      await record(await invoiceRow(renewal.invoice_id))
      await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE id=$1", [renewal.order_id])
      const next = await replacementOf(await reject(renewal.invoice_id))
      await generateRenewals(pool, args as never)
      const periods = (await pool.query("SELECT order_id,invoice_id FROM renewals WHERE subscription_id=$1 AND status<>'superseded'", [deal.order.subscription_id])).rows
      expect(periods).toEqual([{ order_id: next.order_id, invoice_id: next.id }])
    })
  })

  describe('on_finance_confirm', () => {
    beforeEach(() => setting('on_finance_confirm'))
    it('activates nothing before finance confirms, then once', async () => {
      const deal = await unpaid(), body = await transfer(deal.invoice)
      const send = () => recordSalesTransfer(pool, { invoice_id: deal.invoice.id, actor: SALES, body })
      expect((await Promise.all([send(), send()])).map(r => [r.state, r.replay]).sort()).toEqual([['awaiting_review', false], ['awaiting_review', true]])
      expect((await orderRow(deal.order.id)).payment_state).toBe('awaiting_payment')
      expect((await pool.query('SELECT 1 FROM payment_attempts WHERE order_id=$1', [deal.order.id])).rowCount).toBe(0)
      expect((await pool.query("SELECT 1 FROM commercial_outbox WHERE kind='fulfillment.enqueue'")).rowCount).toBe(0)
      await expect(record(deal.invoice, { receipt_id: body.receipt_id })).rejects.toMatchObject({ status: 409, code: 'transfer_review_pending' })
      await expect(approve(deal.invoice.id, SALES)).rejects.toMatchObject({ status: 403 })
      const decided = await Promise.allSettled([approve(deal.invoice.id), approve(deal.invoice.id)])
      expect(decided.filter(r => r.status === 'fulfilled')).toHaveLength(1)
      expect(await orderRow(deal.order.id)).toMatchObject({ payment_state: 'paid', fulfillment_state: 'queued' })
      expect(await steps(deal)).toEqual(['receipt.uploaded', 'transfer.recorded', 'transfer.approved'])
    })
    const extension = (invoiceId: string) => one('SELECT * FROM invoice_due_extensions WHERE invoice_id=$1', invoiceId)
    const loggedDue = async (deal: Deal) => (await pool.query("SELECT changes->'due_at' AS due FROM audit_events WHERE customer_id=$1 AND step='transfer.rejected' ORDER BY created_at", [deal.customer])).rows.map(r => r.due)
    it('a rejected claim leaves the same invoice payable for at least 3 days, once, and never changes the issued invoice', async () => {
      const deal = await unpaid(), now = new Date(new Date(deal.invoice.due_at).getTime() - DAY_MS); await record(deal.invoice)
      const due = new Date(now.getTime() + 3 * DAY_MS).toISOString()
      expect(await reject(deal.invoice.id, now)).toEqual({ invoice_id: deal.invoice.id, decision: 'reject', replacement_invoice_id: null, due_at: due })
      const after = await invoiceRow(deal.invoice.id)
      expect(after.status).toBe('issued'); expect(after.due_at).toEqual(deal.invoice.due_at)
      expect((await getVendorInvoice(pool, deal.invoice.id))!.due_at).toBe(due)
      await record(deal.invoice)
      expect((await reject(deal.invoice.id, new Date(now.getTime() + 2 * DAY_MS))).due_at).toBe(due)
      expect(await loggedDue(deal)).toEqual([{ from: new Date(deal.invoice.due_at).toISOString(), to: due }, null])
      expect(await extension(deal.invoice.id)).toMatchObject({ created_by: FINANCE })
    })
    it('keeps a due date that is already later, and then activating and rejecting gives no second grace', async () => {
      const deal = await unpaid(); await record(deal.invoice)
      const now = new Date(new Date(deal.invoice.due_at).getTime() - 10 * DAY_MS)
      expect((await reject(deal.invoice.id, now)).due_at).toBe(new Date(deal.invoice.due_at).toISOString())
      expect(await loggedDue(deal)).toEqual([null])
      await setting('on_record'); await record(deal.invoice); await delivered(deal)
      expect((await reject(deal.invoice.id, new Date(now.getTime() + 30 * DAY_MS))).due_at).toBe(new Date(deal.invoice.due_at).toISOString())
    })
    it('the database refuses a date before the invoice, a second one, a change and an invoice that is not issued', async () => {
      const deal = await unpaid(), add = (due: Date) => pool.query('INSERT INTO invoice_due_extensions(invoice_id,due_at,created_by) VALUES($1,$2,$3)', [deal.invoice.id, due, FINANCE])
      const own = new Date(deal.invoice.due_at).getTime()
      await expect(add(new Date(own - 1000))).rejects.toThrow('invoice_due_extension_invalid')
      await add(new Date(own + DAY_MS))
      await expect(add(new Date(own + 2 * DAY_MS))).rejects.toThrow('duplicate key')
      for (const sql of ['UPDATE invoice_due_extensions SET due_at=now() WHERE invoice_id=$1', 'DELETE FROM invoice_due_extensions WHERE invoice_id=$1']) await expect(pool.query(sql, [deal.invoice.id])).rejects.toThrow()
      await expect(pool.query("UPDATE invoices SET due_at=due_at+interval '1 day' WHERE id=$1", [deal.invoice.id])).rejects.toThrow()
      const paid = await unpaid(); await record(paid.invoice); await approve(paid.invoice.id)
      await expect(pool.query("INSERT INTO invoice_due_extensions(invoice_id,due_at,created_by) VALUES($1,now()+interval '90 days','x')", [paid.invoice.id])).rejects.toThrow('invoice_due_extension_invalid')
    })
    it('an active account is not read-only before the new date, whatever else is unpaid, and is after it', async () => {
      const deal = await renewed(), renewal = await invoiceRow(deal.renewal.invoice_id), other = await extraInvoice(deal)
      await record(renewal)
      const now = new Date(new Date(renewal.due_at).getTime() + 5 * DAY_MS), due = now.getTime() + 3 * DAY_MS
      expect((await reject(renewal.id, now)).due_at).toBe(new Date(due).toISOString())
      await pool.query("UPDATE subscriptions SET grace_ends_at=$2,state='past_due',revision=revision+1 WHERE id=$1", [deal.order.subscription_id, new Date(due - DAY_MS)])
      await applyDunning(pool, { now: new Date(due - 60_000) })
      expect((await subRow(deal)).state).toBe('past_due')
      await pool.query("UPDATE invoices SET status='void' WHERE id=$1", [other])
      await applyDunning(pool, { now: new Date(due + 60_000) })
      expect((await subRow(deal)).state).toBe('suspended')
    })
    it('the customer reads its own claim and that a receipt is under review, never what sales typed', async () => {
      await pool.query("UPDATE billing_settings SET bank_account_name='Liwan',bank_account_number='123',bank_iban='SA0000000000000000000000' WHERE singleton")
      const deal = await unpaid(), ref = reference(), read = async () => bankTransferInstructionsSchema.parse(await bankTransferInstructions(pool, { invoice_id: deal.invoice.id, customer_id: deal.customer }))
      const claim = (sender_reference: string) => claimBankTransfer(pool, { invoice_id: deal.invoice.id, customer_id: deal.customer, body: { value_date: today, sender_reference } })
      expect(await read()).toMatchObject({ claim: null, transfer_under_review: false })
      await record(deal.invoice, { reference: ref })
      const sales = await read()
      expect(sales).toMatchObject({ claim: null, transfer_under_review: true })
      expect(JSON.stringify(sales)).not.toContain(ref)
      // The customer's own word is kept beside the recording, whichever came first.
      expect(await claim('Ahmed')).toMatchObject({ value_date: today, sender_reference: 'Ahmed' })
      expect(await read()).toMatchObject({ claim: { sender_reference: 'Ahmed' }, transfer_under_review: true })
      await approve(deal.invoice.id)
      expect((await pool.query('SELECT provider_ref FROM payment_attempts WHERE order_id=$1', [deal.order.id])).rows).toEqual([{ provider_ref: ref }])
      const other = await unpaid()
      await claimBankTransfer(pool, { invoice_id: other.invoice.id, customer_id: other.customer, body: { value_date: today, sender_reference: 'Sara' } })
      await record(other.invoice)
      expect((await bankTransferInstructions(pool, { invoice_id: other.invoice.id })).claim).toMatchObject({ sender_reference: 'Sara' })
      await pool.query("UPDATE billing_settings SET bank_account_name='',bank_account_number='',bank_iban='' WHERE singleton")
    })
    it('approving and rejecting at the same moment decide once', async () => {
      for (let round = 0; round < 4; round++) {
        const deal = await unpaid(); await record(deal.invoice)
        const results = await Promise.allSettled([approve(deal.invoice.id), reject(deal.invoice.id)])
        expect(results.filter(r => r.status === 'fulfilled')).toHaveLength(1)
        expect((await orderRow(deal.order.id)).payment_state).toBe(results[0]!.status === 'fulfilled' ? 'paid' : 'awaiting_payment')
      }
    })
  })

  describe('what the customer and finance see', () => {
    const mailbox = () => { const sent: any[] = []; return { sent, mail: { send: async (m: any) => { sent.push(m); return { accepted: true, provider_message_id: 'p' } } } } }
    const send = (mail: any) => sendBillingNotices(pool, { now: new Date(), mail, returnOrigin: fixedReturnOrigin('https://acme.liwan.test') })
    it('each rejection tells the customer once, with the reason, the amount, the due date and the link, and nothing sensitive', async () => {
      for (const mode of ['on_record', 'on_finance_confirm']) {
        await setting(mode); await pool.query('TRUNCATE commercial_outbox')
        const deal = await unpaid(), ref = reference(); await record(deal.invoice, { reference: ref }); if (mode === 'on_record') await delivered(deal)
        const results = await Promise.allSettled([reject(deal.invoice.id), reject(deal.invoice.id)])
        const result = (results.find(r => r.status === 'fulfilled') as PromiseFulfilledResult<Awaited<ReturnType<typeof reject>>>).value
        const payable = result.replacement_invoice_id ?? deal.invoice.id, { sent, mail } = mailbox()
        await pool.query("UPDATE commercial_outbox SET status='done' WHERE kind='billing.notice' AND payload->>'type'<>'transfer_rejected'")
        expect(await send(mail), mode).toBe(1); expect(await send(mail), mode).toBe(0)
        expect(sent[0].to).toBe(`${deal.customer}@example.test`)
        for (const part of ['لم يصل المبلغ إلى حسابنا', 'the amount did not reach our account', riyadhDate(new Date(result.due_at!)), (Number(deal.invoice.total_minor) / 100).toFixed(2), `https://acme.liwan.test/subscription/invoices/${payable}`]) expect(sent[0].text, mode).toContain(part)
        for (const secret of [ref, SALES, FINANCE]) expect(JSON.stringify(sent[0])).not.toContain(secret)
        if (mode === 'on_finance_confirm') {
          await record(deal.invoice); await reject(deal.invoice.id)
          expect(await send(mail)).toBe(1)
          await record(deal.invoice); await reject(deal.invoice.id)
          await confirmBankTransfer(pool, { invoice_id: deal.invoice.id, operator: FINANCE, reference: reference(), amount: Number(deal.invoice.total_minor), value_date: today })
          await pool.query("UPDATE commercial_outbox SET status='done' WHERE kind='billing.notice' AND payload->>'type'<>'transfer_rejected'")
          expect(await send(mail)).toBe(0)
        }
      }
    })
    it('a transfer waiting for review is an attention item for billing only, until it is decided', async () => {
      const kinds = async (billing = true) => (await attention(pool, billing)).items.filter(i => ['transfer_review_pending', 'bank_transfer_claimed'].includes(i.kind)).map(i => [i.kind, i.invoice_id, i.detail])
      for (const mode of ['on_record', 'on_finance_confirm']) {
        await setting(mode)
        const deal = await unpaid(); await record(deal.invoice)
        expect(await kinds(), mode).toEqual([['transfer_review_pending', deal.invoice.id, today]])
        expect(await kinds(false), mode).toEqual([])
        await approve(deal.invoice.id)
        expect(await kinds(), mode).toEqual([])
      }
    })
  })

  describe('automatic renewal after a rejected transfer', () => {
    const origins = fixedReturnOrigin('https://liwan.test')
    async function rejectedRenewal(before?: (deal: Awaited<ReturnType<typeof renewed>>, adapter: SimulatorAdapter) => Promise<unknown>) {
      const deal = await renewed(), token = `token_secret_${randomUUID()}`, adapter = new SimulatorAdapter().addToken(token)
      await seedPaymentMethod(pool, deal.customer, token)
      await pool.query('UPDATE subscriptions SET auto_renew_enabled=true,auto_renew_consent_at=now(),revision=revision+1 WHERE id=$1', [deal.order.subscription_id])
      await before?.(deal, adapter)
      await record(await invoiceRow(deal.renewal.invoice_id))
      await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE id=$1", [deal.renewal.order_id])
      const next = await replacementOf(await reject(deal.renewal.invoice_id)), charge = vi.spyOn(adapter, 'chargeToken')
      return { deal, next, adapter, charge, run: () => chargeSavedCards(pool, { now: new Date(), adapter, returnOrigin: origins }) }
    }
    it('charges the replacement once, however many runs meet', async () => {
      const f = await rejectedRenewal()
      await Promise.all([f.run(), f.run(), f.run()]); await f.run()
      expect(f.charge).toHaveBeenCalledTimes(1)
      expect((await pool.query("SELECT order_id FROM payment_attempts WHERE kind='saved_card'")).rows).toEqual([{ order_id: f.next.order_id }])
    })
    it('a charge and a newly recorded transfer of the replacement never both take it', async () => {
      for (let round = 0; round < 4; round++) {
        await pool.query('TRUNCATE customers CASCADE')
        for (const mode of ['on_record', 'on_finance_confirm']) {
          await setting('on_record')
          const f = await rejectedRenewal(); await setting(mode)
          const body = await transfer(f.next)
          const [, recorded] = await Promise.allSettled([f.run(), recordSalesTransfer(pool, { invoice_id: f.next.id, actor: SALES, body })])
          expect(f.charge.mock.calls.length + (recorded.status === 'fulfilled' ? 1 : 0), mode).toBe(1)
          if (recorded.status === 'rejected') expect(recorded.reason).toMatchObject({ status: 409, code: 'payment_in_progress' })
        }
      }
    })
    it('is not charged while card money of the replaced order is here or may still come', async () => {
      const open = (deal: any, adapter: SimulatorAdapter, method: 'form' | 'hosted_invoice') => createPaymentAttempt(pool, { order_id: deal.renewal.order_id, customer_id: deal.customer, adapter, returnOrigin: origins,
        ...(method === 'form' ? { actor: '7', request: { method: 'form', save_card: false } } : {}) } as never) as Promise<any>
      const form = await rejectedRenewal((deal, adapter) => open(deal, adapter, 'form'))
      await form.run(); expect(form.charge).not.toHaveBeenCalled()
      await pool.query("UPDATE payment_attempts SET updated_at=now()-interval '25 hours' WHERE kind='form' AND order_id=$1", [form.deal.renewal.order_id])
      await form.run(); expect(form.charge).toHaveBeenCalledTimes(1)
      await pool.query('TRUNCATE customers CASCADE')
      let attempt: any
      const late = await rejectedRenewal(async (deal, adapter) => { attempt = await open(deal, adapter, 'hosted_invoice') })
      late.adapter.settle(attempt.provider_ref)
      await handleProviderEvent(pool, { provider: 'simulator', adapter: late.adapter, rawBody: late.adapter.webhookBody(attempt.provider_ref), headers: {} })
      await pool.query("UPDATE payment_attempts SET updated_at=now()-interval '25 hours' WHERE id=$1", [attempt.id])
      await late.run(); expect(late.charge).not.toHaveBeenCalled()
    })
    it('a card refused as a duplicate on the replaced order is not charged for its replacement', async () => {
      const f = await rejectedRenewal(deal => pool.query(`INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,'system','payment.saved_card_charge_refused',$2,'refused','{"code":"duplicate_transaction"}')`, [randomUUID(), deal.renewal.order_id]))
      await f.run(); expect(f.charge).not.toHaveBeenCalled()
    })
  })

  describe('over HTTP', () => {
    async function call(role: VendorRole, method: string, path: string, body?: unknown, type = 'application/json') {
      const raw = Buffer.isBuffer(body) ? body : Buffer.from(body === undefined ? '' : JSON.stringify(body))
      return fetch(origin + path, { method, headers: { ...sessions[role].headers(method, path, raw), 'content-type': type }, body: raw.length ? new Uint8Array(raw) : undefined })
    }
    it('each route refuses each role that lacks its capability', async () => {
      const deal = await unpaid(), file = await receipt(deal.invoice), base = `/v1/commercial/invoices/${deal.invoice.id}`
      const routes = [
        { method: 'POST', path: `${base}/receipts`, body: pdf(), type: 'application/pdf', allowed: ['owner', 'sales_manager', 'finance'] },
        { method: 'GET', path: `/v1/commercial/receipts/${file.id}`, allowed: ['owner', 'sales_manager', 'finance'] },
        { method: 'GET', path: `/v1/commercial/customers/${deal.customer}/process-log`, allowed: ['owner', 'sales_manager', 'finance'] },
        { method: 'POST', path: `${base}/recorded-transfer`, body: {}, allowed: ['owner', 'sales_manager'] },
        { method: 'POST', path: `${base}/transfer-review`, body: {}, allowed: ['owner', 'finance'] },
      ]
      for (const route of routes) for (const role of Object.keys(sessions) as VendorRole[]) {
        const status = (await call(role, route.method, route.path, route.body, route.type)).status
        if (route.allowed.includes(role)) expect([200, 201, 422], `${role} ${route.path}`).toContain(status)
        else expect(status, `${role} ${route.path}`).toBe(403)
      }
    })
    it('carries a binary file both ways, as a download only, and refuses an oversize body', async () => {
      const deal = await unpaid(), content = Buffer.concat([pdf(), Buffer.from(Array.from({ length: 70_000 }, (_, i) => i % 256))]), path = `/v1/commercial/invoices/${deal.invoice.id}/receipts`
      const created = await call('sales_manager', 'POST', path, content, 'application/pdf')
      expect(created.status).toBe(201)
      const row = await created.json() as any
      expect(row).toMatchObject({ invoice_id: deal.invoice.id, size_bytes: content.length, uploaded_by: `account:${sessions.sales_manager.accountId}` })
      const file = await call('finance', 'GET', `/v1/commercial/receipts/${row.id}`)
      expect(Buffer.from(await file.arrayBuffer()).equals(content)).toBe(true)
      expect(Object.fromEntries(['content-type', 'content-disposition', 'x-content-type-options', 'cache-control'].map(h => [h, file.headers.get(h)])))
        .toEqual({ 'content-type': 'application/pdf', 'content-disposition': `attachment; filename="receipt-${row.id}.pdf"`, 'x-content-type-options': 'nosniff', 'cache-control': 'no-store' })
      // The server may close the socket while the rest of an oversize body is still being sent.
      const oversize = await call('sales_manager', 'POST', path, Buffer.concat([pdf(), Buffer.alloc(RECEIPT_MAX_BYTES)]), 'application/pdf').then(r => r.status, () => 'closed')
      expect([413, 'closed']).toContain(oversize)
      expect((await call('sales_manager', 'POST', `/v1/commercial/invoices/${deal.invoice.id}/recorded-transfer`, { pad: 'x'.repeat(70_000) }).then(r => r.status, () => 'closed'))).not.toBe(201)
      expect((await pool.query('SELECT 1 FROM payment_receipts')).rowCount).toBe(1)
    })
    it('refuses a recording without a receipt, then records, shows the review and logs every step with its actor', async () => {
      const deal = await unpaid(), base = `/v1/commercial/invoices/${deal.invoice.id}`, body = { reference: reference(), amount: Number(deal.invoice.total_minor), value_date: today }
      expect((await call('sales_manager', 'POST', `${base}/recorded-transfer`, body)).status).toBe(422)
      expect((await orderRow(deal.order.id)).payment_state).toBe('awaiting_payment')
      const file = await (await call('sales_manager', 'POST', `${base}/receipts`, pdf(), 'application/pdf')).json() as any
      const recorded = await call('sales_manager', 'POST', `${base}/recorded-transfer`, { ...body, receipt_id: file.id })
      expect(recorded.status).toBe(201)
      expect(await recorded.json()).toEqual({ invoice_id: deal.invoice.id, order_id: deal.order.id, state: 'activated', replay: false })
      const view = await (await call('finance', 'GET', base)).json() as any
      expect((view.invoice ?? view).transfer_review).toMatchObject({ state: 'pending', activated: true, receipt_id: file.id, recorded_by: `account:${sessions.sales_manager.accountId}`, recorded_by_name: 'Test vendor', reviewed_by: null })
      expect((await call('finance', 'POST', `${base}/transfer-review`, { decision: 'approve' })).status).toBe(200)
      const log = await (await call('finance', 'GET', `/v1/commercial/customers/${deal.customer}/process-log`)).json() as any
      expect(log.total).toBe(3)
      expect(log.items.map((i: any) => i.step)).toEqual(['transfer.approved', 'transfer.recorded', 'receipt.uploaded'])
      expect(log.items[0]).toMatchObject({ reason_code: 'confirmed', actor: `account:${sessions.finance.accountId}`, actor_name: 'Test vendor', invoice_id: deal.invoice.id, changes: { review_state: { from: 'pending', to: 'approved' } } })
      expect(JSON.stringify(log)).not.toContain(body.reference)
      expect((await call('finance', 'GET', `/v1/commercial/customers/${randomUUID()}/process-log`)).status).toBe(404)
    })
  })
})
