import { randomUUID } from 'node:crypto'
import { describe, expect, it } from 'vitest'
import { AUDIT_ACTIONS, bankTransferInstructionsSchema, dismissTransferClaimRequestSchema, nextOrderState, PROCESS_STEPS, processChangesSchema, processLogItemSchema, recordedTransferRequestSchema, transferReviewRequestSchema } from '../index.js'

describe('recorded transfer contracts', () => {
  const body = { receipt_id: randomUUID(), reference: 'TRF-1', amount: 9900, value_date: '2026-12-19' }
  it('needs a receipt on a transfer recorded by sales', () => {
    expect(recordedTransferRequestSchema.safeParse(body).success).toBe(true)
    const { receipt_id: _receipt, ...without } = body
    expect(recordedTransferRequestSchema.safeParse(without).success).toBe(false)
  })
  it("tells the customer its own claim and that a receipt is under review, with no room for what sales typed", () => {
    const view = { invoice_id: 'i1', status: 'issued', reference: 'INV-1', amount_minor: 9900, currency: 'SAR', exponent: 2,
      bank: { account_name: 'Liwan', account_number: '1', iban: 'SA00', instructions_ar: '', instructions_en: '' }, claim: null, transfer_under_review: true }
    expect(bankTransferInstructionsSchema.safeParse(view).success).toBe(true)
    expect(bankTransferInstructionsSchema.safeParse({ ...view, claim: { value_date: '2026-12-19', sender_reference: 'Ahmed', claimed_at: '2026-12-19T00:00:00.000Z' } }).success).toBe(true)
    expect(bankTransferInstructionsSchema.safeParse({ ...view, recorded_reference: 'TRF-1' }).success).toBe(false)
    const { transfer_under_review: _flag, ...without } = view
    expect(bankTransferInstructionsSchema.safeParse(without).success).toBe(false)
  })
  it('needs a reason code on a rejection and takes none on an approval', () => {
    expect(transferReviewRequestSchema.safeParse({ decision: 'reject', reason_code: 'not_received' }).success).toBe(true)
    expect(transferReviewRequestSchema.safeParse({ decision: 'reject' }).success).toBe(false)
    expect(transferReviewRequestSchema.safeParse({ decision: 'reject', reason_code: 'the customer lied' }).success).toBe(false)
    expect(transferReviewRequestSchema.safeParse({ decision: 'approve', reason_code: 'not_received' }).success).toBe(false)
  })
  it('needs a reason code to dismiss what the customer said it transferred', () => {
    expect(dismissTransferClaimRequestSchema.safeParse({ reason_code: 'not_received' }).success).toBe(true)
    expect(dismissTransferClaimRequestSchema.safeParse({}).success).toBe(false)
  })
  it('never moves a reversed order on a payment or a refund event', () => {
    for (const type of ['payment_succeeded', 'payment_refunded'] as const)
      expect(nextOrderState({ payment_state: 'reversed', fulfillment_state: 'applied' }, { type })).toMatchObject({ payment_state: 'reversed', ignored: true, reconcile: false })
  })
})

describe('process log contracts', () => {
  it('keeps every step an audit action', () => {
    for (const step of PROCESS_STEPS) expect(AUDIT_ACTIONS).toContain(step)
  })
  it('refuses a change outside the whitelist and a free-text reason', () => {
    expect(processChangesSchema.safeParse({ amount_minor: { from: null, to: 9900 } }).success).toBe(true)
    expect(processChangesSchema.safeParse({ email: { from: null, to: 'a@example.test' } }).success).toBe(false)
    const item = { id: randomUUID(), step: 'transfer.recorded', reason_code: 'recorded', changes: {}, actor: 'account:7', actor_name: null,
      invoice_id: null, receipt_id: null, created_at: '2026-12-19T00:00:00.000Z' }
    expect(processLogItemSchema.safeParse(item).success).toBe(true)
    expect(processLogItemSchema.safeParse({ ...item, reason_code: 'customer asked by phone' }).success).toBe(false)
  })
})
