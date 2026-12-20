import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { transaction } from '../db.js'
import { SimulatorAdapter } from '../commercial/payment-simulator.js'
import { enqueueOutbox } from '../commercial/outbox.js'
import { attention } from '../commercial/attention.js'
import { getVendorInvoice } from '../commercial/invoices.js'
import { PaymentError } from '../commercial/payment-adapter.js'
import { processRefundOutbox, recordFulfillmentFailure, refundCreditNote } from '../commercial/settlements.js'
import { setup, url, seedAgreement, seedCharge } from './commercial-helpers.js'

const suite = url ? describe : describe.skip
suite('automatic refund that cannot finish is handed to the operator on PostgreSQL', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  beforeAll(async () => { await setup(pool) })
  beforeEach(async () => { await pool.query('TRUNCATE customers CASCADE'); await pool.query('TRUNCATE commercial_outbox') })
  afterAll(async () => { await pool.end() })

  /** An order cancelled by trial expiry whose payment arrived late: refund_pending, an automatic refund row, and the invoice state the case needs. */
  async function lateOrder(options: { provider?: string; undelivered?: boolean; vendorNote?: boolean; automatic?: boolean; kind?: 'form' | 'saved_card' } = {}) {
    const customer = randomUUID(), sub = randomUUID(), revision = randomUUID(), order = randomUUID(), invoice = randomUUID(), attempt = randomUUID()
    return transaction(pool, async c => {
      await c.query('INSERT INTO customers(id,name) VALUES($1,$2)', [customer, 'Handoff test'])
      await c.query('INSERT INTO subscriptions(id,customer_id) VALUES($1,$2)', [sub, customer])
      await c.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,charge_id,agreement_id) VALUES($1,$2,1,$3,$4,$5)', [revision, sub, '{}', await seedCharge(c, sub), await seedAgreement(c, sub)])
      await c.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,charge_id,target_revision_id,payment_state,fulfillment_state,cancelled,automatic_refund,
        idempotency_key,request_digest,due_now_minor,currency,exponent) VALUES($1,$2,$3,'change',$4,$5,'refund_pending','not_started',true,true,$6,'fixture',11500,'SAR',2)`,
      [order, customer, sub, await seedCharge(c, sub), revision, randomUUID()])
      await c.query(`INSERT INTO invoices(id,customer_id,subscription_id,order_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,due_at)
        VALUES($1,$2,$3,$4,'change',$5,'SAR',2,10000,1500,11500,'2026-01-01','2026-02-01',now())`, [invoice, customer, sub, order, options.undelivered || options.vendorNote ? 'paid' : 'void'])
      await c.query(`INSERT INTO payment_attempts(id,order_id,invoice_id,provider,mode,provider_ref,amount_minor,currency,exponent,status,succeeded_at,kind)
        VALUES($1,$2,$3,$4,$5,$6,11500,'SAR',2,'succeeded',now(),COALESCE($7::text,CASE WHEN $4::text='bank_transfer' THEN 'bank_transfer' ELSE 'hosted_invoice' END))`, [attempt, order, invoice, options.provider ?? 'moyasar', options.provider === 'simulator' ? 'simulator' : 'live', `ref-${attempt}`, options.kind ?? null])
      await c.query('UPDATE orders SET paid_attempt_id=$2 WHERE id=$1', [order, attempt])
      let note = ''
      if (options.undelivered) note = (await recordFulfillmentFailure(c, { order_id: order, reason: 'Fulfillment failed permanently', actor: 'commercial-fulfillment' }))[0]!
      if (options.vendorNote) {
        note = randomUUID()
        await c.query(`INSERT INTO invoice_adjustments(id,invoice_id,customer_id,kind,reason,amount_minor,currency,exponent,status,created_by,origin,cause)
          VALUES($1,$2,$3,'credit_note','Customer asked for the money back',11500,'SAR',2,'pending','vendor:1','vendor','vendor_refund')`, [note, invoice, customer])
      }
      await enqueueOutbox(c, { kind: 'reconcile.refund', aggregate_id: order, dedupe_key: options.undelivered ? 'fulfillment-undelivered' : randomUUID(),
        payload: { attempt_id: attempt, automatic: options.automatic ?? true } })
      return { customer, order, invoice, attempt, note }
    })
  }
  const outbox = async (order: string) => (await pool.query('SELECT status,attempts,payload FROM commercial_outbox WHERE aggregate_id=$1', [order])).rows[0]
  const notes = async (invoice: string) => (await pool.query('SELECT id,status,reason,origin,amount_minor::int AS minor FROM invoice_adjustments WHERE invoice_id=$1 ORDER BY created_at', [invoice])).rows
  const orderState = async (order: string) => (await pool.query('SELECT payment_state FROM orders WHERE id=$1', [order])).rows[0].payment_state
  const operatorRefund = (adjustment_id: string) => refundCreditNote(pool, { adjustment_id, actor: { issuer: 'vendor-test', actorUid: 7 },
    request: { external_reference: `BANK-${adjustment_id}`, reason: 'Refunded by bank transfer' } })

  it('F1 hands a late-payment refund to one manual credit note when no payment adapter is configured', async () => {
    const f = await lateOrder()
    expect(await processRefundOutbox(pool)).toBe(1)
    expect(await outbox(f.order)).toMatchObject({ status: 'failed', payload: { automatic: true, error: 'provider_refund_unavailable' } })
    expect(await notes(f.invoice)).toEqual([expect.objectContaining({ status: 'pending', reason: 'payment after cancellation — manual review', origin: 'system', minor: 11500 })])
    expect(await orderState(f.order)).toBe('refund_pending')
    expect((await pool.query("SELECT 1 FROM audit_events WHERE action='payment.refund_rejected' AND subject=$1", [f.order])).rowCount).toBe(1)
    // The worker makes no second note, and the operator's refund finishes the order.
    await processRefundOutbox(pool)
    const [note] = await notes(f.invoice)
    expect(await notes(f.invoice)).toHaveLength(1)
    await operatorRefund(note.id)
    expect(await orderState(f.order)).toBe('refunded')
  })

  it('F1 hands a payment the provider cannot refund to the operator on the first try', async () => {
    const f = await lateOrder()
    expect(await processRefundOutbox(pool, new SimulatorAdapter())).toBe(1)
    expect(await outbox(f.order)).toMatchObject({ status: 'failed', payload: { error: 'provider_refund_unavailable' } })
    expect(await notes(f.invoice)).toHaveLength(1)
  })

  it('F1 retries a transient refund failure with backoff, then closes it for operator verification once the attempts are used', async () => {
    const f = await lateOrder({ provider: 'simulator' }) // the simulator does not know this ref: the lookup fails
    const adapter = new SimulatorAdapter()
    await processRefundOutbox(pool, adapter)
    expect(await outbox(f.order)).toMatchObject({ status: 'pending', attempts: 1 })
    expect(await notes(f.invoice)).toHaveLength(0)
    await pool.query('UPDATE commercial_outbox SET attempts=5,next_attempt_at=now() WHERE aggregate_id=$1', [f.order])
    await processRefundOutbox(pool, adapter)
    expect(await outbox(f.order)).toMatchObject({ status: 'failed' })
    // A transient error may follow a refund the provider made: no note, the operator verifies the provider first.
    expect(await notes(f.invoice)).toHaveLength(0)
    expect((await attention(pool, true)).items.filter(i => i.kind === 'refund_not_sent' && i.customer_id === f.customer)).toHaveLength(1)
  })

  it.each(['form', 'saved_card'] as const)('F1 reads a %s payment by its payment id, never as an invoice', async kind => {
    const f = await lateOrder({ provider: 'simulator', kind })
    const adapter = new SimulatorAdapter()
    const byPayment = vi.spyOn(adapter, 'lookupPayment'), byInvoice = vi.spyOn(adapter, 'lookupAttempt')
    await processRefundOutbox(pool, adapter)
    expect(byPayment).toHaveBeenCalledWith(`ref-${f.attempt}`)
    expect(byInvoice).not.toHaveBeenCalled()
    // A hosted invoice is the opposite: its reference is an invoice id.
    const hosted = await lateOrder({ provider: 'simulator' })
    await processRefundOutbox(pool, adapter)
    expect(byInvoice).toHaveBeenCalledWith(`ref-${hosted.attempt}`)
  })

  it('F1 keeps the single fulfilment note of an undelivered order when its refund is handed over', async () => {
    const f = await lateOrder({ undelivered: true })
    await processRefundOutbox(pool)
    expect(await outbox(f.order)).toMatchObject({ status: 'failed', payload: { automatic: true, attempt_id: f.attempt } })
    expect(await notes(f.invoice)).toEqual([expect.objectContaining({ id: f.note, status: 'pending', minor: 11500 })])
    // The pending note already covers the invoice: the operator works that note, no rejection is left unseen.
    expect((await attention(pool, true)).items.filter(i => i.kind === 'refund_not_sent' && i.customer_id === f.customer)).toHaveLength(0)
    await operatorRefund(f.note)
    expect(await orderState(f.order)).toBe('refunded')
  })

  it('F4 a provider refund closes the customer pending refund request for the same invoice', async () => {
    const f = await lateOrder({ vendorNote: true })
    const adapter = new SimulatorAdapter()
    const created = await adapter.createAttempt({ attempt_id: f.attempt, order_id: f.order, amount: { minor: 11500, currency: 'SAR', exponent: 2 },
      description: 'x', success_url: '', back_url: '', callback_url: '' })
    adapter.settle(created.provider_ref)
    await pool.query("UPDATE payment_attempts SET provider='simulator',mode='simulator',provider_ref=$2 WHERE id=$1", [f.attempt, created.provider_ref])
    expect(await processRefundOutbox(pool, adapter)).toBe(1)
    expect(await outbox(f.order)).toMatchObject({ status: 'done' })
    expect(await notes(f.invoice)).toEqual([expect.objectContaining({ id: f.note, status: 'refunded', origin: 'vendor' })])
    expect(await orderState(f.order)).toBe('refunded')
  })
  const viewOf = async (invoice: string, note: string) => (await getVendorInvoice(pool, invoice))!.adjustments.find(a => a.id === note)!
  /** An undelivered order whose payment is a real simulator payment, so the worker can look it up and refund it. */
  async function simulatorLate(options: Parameters<typeof lateOrder>[0] = {}) {
    const f = await lateOrder({ undelivered: true, ...options })
    const adapter = new SimulatorAdapter()
    const created = await adapter.createAttempt({ attempt_id: f.attempt, order_id: f.order, amount: { minor: 11500, currency: 'SAR', exponent: 2 },
      description: 'x', success_url: '', back_url: '', callback_url: '' })
    adapter.settle(created.provider_ref)
    await pool.query("UPDATE payment_attempts SET provider='simulator',mode='simulator',provider_ref=$2 WHERE id=$1", [f.attempt, created.provider_ref])
    return { ...f, adapter }
  }

  it('F5 an undelivered order whose recording keeps failing after the provider refunded is never handed over and records once the fault clears', async () => {
    const { adapter, ...f } = await simulatorLate()
    const refund = vi.spyOn(adapter, 'refund')
    await pool.query(`CREATE OR REPLACE FUNCTION refund_test_block() RETURNS trigger AS $$ BEGIN RAISE EXCEPTION 'recording_blocked'; END $$ LANGUAGE plpgsql`)
    await pool.query('CREATE TRIGGER refund_test_block BEFORE UPDATE OF payment_state ON orders FOR EACH ROW WHEN (NEW.payment_state=\'refunded\') EXECUTE FUNCTION refund_test_block()')
    try {
      await pool.query('UPDATE commercial_outbox SET attempts=5 WHERE aggregate_id=$1', [f.order])
      for (let i = 0; i < 3; i++) {
        await pool.query('UPDATE commercial_outbox SET next_attempt_at=now() WHERE aggregate_id=$1', [f.order])
        await processRefundOutbox(pool, adapter)
      }
      expect(refund).toHaveBeenCalledTimes(1)
      expect(await outbox(f.order)).toMatchObject({ status: 'pending', payload: expect.objectContaining({ provider_refund: 'returned', error: expect.stringContaining('recording_blocked') }) })
      // The row has no adjustment_id, yet its note is the system's: the form is closed and the view says the money is back.
      await expect(operatorRefund(f.note)).rejects.toMatchObject({ status: 409, code: 'refund_in_progress' })
      expect(await viewOf(f.invoice, f.note)).toMatchObject({ status: 'pending', automatic_refund: { state: 'refunded_recording' }, manual_record_allowed: false })
    } finally {
      await pool.query('DROP TRIGGER refund_test_block ON orders')
      await pool.query('DROP FUNCTION refund_test_block()')
    }
    await pool.query('UPDATE commercial_outbox SET next_attempt_at=now() WHERE aggregate_id=$1', [f.order])
    await processRefundOutbox(pool, adapter)
    expect(refund).toHaveBeenCalledTimes(1)
    expect(await outbox(f.order)).toMatchObject({ status: 'done' })
    expect(await orderState(f.order)).toBe('refunded')
    expect(await notes(f.invoice)).toEqual([expect.objectContaining({ id: f.note, status: 'refunded' })])
  })
  it('F6 the manual form is closed while an automatic undelivered refund is still running, and open when the row is the operator\'s', async () => {
    const running = await lateOrder({ undelivered: true })
    await expect(operatorRefund(running.note)).rejects.toMatchObject({ status: 409, code: 'refund_in_progress' })
    expect(await viewOf(running.invoice, running.note)).toMatchObject({ automatic_refund: { state: 'in_progress' }, manual_record_allowed: false })
    // A row that is not automatic is meant for the operator: the note stays recordable and shows no automatic refund.
    await pool.query('TRUNCATE customers CASCADE')
    const manual = await lateOrder({ undelivered: true, automatic: false })
    expect(await viewOf(manual.invoice, manual.note)).toMatchObject({ automatic_refund: null, manual_record_allowed: true })
    await expect(operatorRefund(manual.note)).resolves.toMatchObject({ status: 'refunded' })
  })

  it('F6 an undelivered refund the provider proves it did not make is handed over, and the note is recordable', async () => {
    const f = await simulatorLate()
    const refund = vi.spyOn(f.adapter, 'refund').mockRejectedValue(new PaymentError('provider_error', 'http 422'))
    await pool.query('UPDATE commercial_outbox SET attempts=5 WHERE aggregate_id=$1', [f.order])
    await processRefundOutbox(pool, f.adapter)
    expect(refund).toHaveBeenCalledTimes(1)
    expect(await outbox(f.order)).toMatchObject({ status: 'failed' })
    expect(await viewOf(f.invoice, f.note)).toMatchObject({ automatic_refund: { state: 'failed' }, manual_record_allowed: true })
    await expect(operatorRefund(f.note)).resolves.toMatchObject({ status: 'refunded' })
    expect(await orderState(f.order)).toBe('refunded')
  })

  it('F6 a duplicate-payment note on the same invoice is other money and stays recordable', async () => {
    const f = await lateOrder({ undelivered: true })
    const duplicate = randomUUID()
    await pool.query(`INSERT INTO invoice_adjustments(id,invoice_id,customer_id,kind,reason,amount_minor,currency,exponent,status,created_by,origin,cause)
      VALUES($1,$2,$3,'credit_note','duplicate payment — manual review (attempt x)',5000,'SAR',2,'pending','system','system','duplicate_payment')`, [duplicate, f.invoice, f.customer])
    await enqueueOutbox(pool, { kind: 'reconcile.refund', aggregate_id: f.order, dedupe_key: 'dup-1', payload: { attempt_id: randomUUID(), duplicate: true } })
    expect(await viewOf(f.invoice, duplicate)).toMatchObject({ automatic_refund: null, manual_record_allowed: true })
    expect(await viewOf(f.invoice, f.note)).toMatchObject({ automatic_refund: { state: 'in_progress' }, manual_record_allowed: false })
    await expect(operatorRefund(duplicate)).resolves.toMatchObject({ status: 'refunded' })
  })
  it('F6 a bank-transfer payment is never the system\'s to refund: its note stays recordable, and the worker cannot pay it out a second time', async () => {
    const f = await lateOrder({ undelivered: true, provider: 'bank_transfer' })
    expect(await viewOf(f.invoice, f.note)).toMatchObject({ automatic_refund: null, manual_record_allowed: true })
    // The operator records first; the worker then picks the still-pending automatic row up and asks the provider for nothing.
    await expect(operatorRefund(f.note)).resolves.toMatchObject({ status: 'refunded' })
    const adapter = new SimulatorAdapter()
    const refund = vi.spyOn(adapter, 'refund')
    await pool.query('UPDATE commercial_outbox SET status=\'pending\',next_attempt_at=now() WHERE aggregate_id=$1', [f.order])
    await processRefundOutbox(pool, adapter)
    expect(refund).not.toHaveBeenCalled()
    expect((await outbox(f.order)).payload.provider_refund).toBeUndefined()
    expect(await orderState(f.order)).toBe('refunded')
  })
})
