import { describe, expect, it } from 'vitest'
import { CUSTOMER_INVOICE_MAX_PAGE, customerInvoiceListQuerySchema, invoiceSchema, paymentAttemptSchema, paymentEventRecordSchema, adjustmentSchema, refundCreditNoteRequestSchema, customerInvoiceExtrasSchema, sellerIdentitySchema, voidBlockSchema, voidRenewalInvoiceRequestSchema, invoiceExportSchema, INVOICE_EXPORT_MAX_ROWS, releaseRefundHoldRequestSchema, recordReturnedRefundRequestSchema, stuckRefundSchema } from '../commercial/index.js'

const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
const sar = (minor: number) => ({ currency: 'SAR', exponent: 2, minor })
const line = { key: 'base', kind: 'base', timing: 'now', description: 'x', quantity: 1, unit_amount: sar(10000), amount: sar(10000), period_start: '2026-10-01', period_end: '2026-10-31', source_revision_id: id(1) }
const inv = { id: 'i', number: 'INV-1', customer_id: 'c', subscription_id: 's', order_id: 'o', kind: 'initial', status: 'issued', currency: 'SAR', lines: [line],
  subtotal: sar(10000), tax: sar(1500), total: sar(11500), period_start: '2026-10-01', period_end: '2026-10-31', issued_at: 'x', due_at: null, paid_at: null,
  tax_label: 'VAT 15% exclusive', official_tax_invoice: false }

const note = { id: 'a', invoice_id: 'i', customer_id: 'c', kind: 'credit_note', origin: 'system', reason: 'late activation', amount: sar(500), created_at: 'x', created_by: 'v', refund_reference: null, refunded_at: null, refunded_by: null }

describe('the query of the customer invoice list', () => {
  it('answers the first page of 50 without a query and reads whole numbers from the address', () => {
    expect(customerInvoiceListQuerySchema.parse({})).toEqual({ page: 1, limit: 50 })
    expect(customerInvoiceListQuerySchema.parse({ page: '3', limit: '100' })).toEqual({ page: 3, limit: 100 })
    expect(customerInvoiceListQuerySchema.parse({ page: String(CUSTOMER_INVOICE_MAX_PAGE) }).page).toBe(CUSTOMER_INVOICE_MAX_PAGE)
  })
  it.each([
    { page: '0' }, { page: '-1' }, { page: '1.5' }, { page: '1e2' }, { page: ' 2' }, { page: '' }, { page: 'x' }, { page: String(CUSTOMER_INVOICE_MAX_PAGE + 1) },
    { limit: '0' }, { limit: '101' }, { limit: '0x10' }, { offset: '50' },
  ])('refuses %j', query => {
    expect(customerInvoiceListQuerySchema.safeParse(query).success).toBe(false)
  })
})

describe('invoice', () => {
  it('parses; never an official tax invoice', () => {
    expect(invoiceSchema.parse(inv).official_tax_invoice).toBe(false)
    expect(invoiceSchema.safeParse({ ...inv, official_tax_invoice: true }).success).toBe(false)
    expect(invoiceSchema.safeParse({ ...inv, tax_label: 'VAT' }).success).toBe(false)
  })
  it('number only when issued', () => {
    expect(invoiceSchema.safeParse({ ...inv, status: 'draft', number: null }).success).toBe(true)
    expect(invoiceSchema.safeParse({ ...inv, status: 'draft', number: 'INV-2' }).success).toBe(false)
    expect(invoiceSchema.safeParse({ ...inv, number: null }).success).toBe(false)
  })
  it('adjustments are separate documents', () => {
    expect(adjustmentSchema.safeParse({ ...note, status: 'pending' }).success).toBe(true)
  })
  it('an adjustment says who raised it: the vendor or the system, nothing else', () => {
    expect(adjustmentSchema.safeParse({ ...note, origin: 'vendor', status: 'pending' }).success).toBe(true)
    expect(adjustmentSchema.safeParse({ ...note, origin: 'customer', status: 'pending' }).success).toBe(false)
    const { origin: _origin, ...withoutOrigin } = note
    expect(adjustmentSchema.safeParse({ ...withoutOrigin, status: 'pending' }).success).toBe(false)
  })
  it('refund details exist exactly when the note is refunded', () => {
    const refund = { refund_reference: 'MOY-REF-1', refunded_at: '2026-10-27T10:00:00.000Z', refunded_by: 'account:7' }
    expect(adjustmentSchema.safeParse({ ...note, status: 'refunded', ...refund }).success).toBe(true)
    expect(adjustmentSchema.safeParse({ ...note, status: 'refunded' }).success).toBe(false)
    expect(adjustmentSchema.safeParse({ ...note, status: 'pending', ...refund }).success).toBe(false)
    expect(adjustmentSchema.safeParse({ ...note, status: 'refunded', ...refund, refunded_by: null }).success).toBe(false)
  })
  it('the refund request needs a reference and a reason, and nothing else', () => {
    const ok = { external_reference: 'MOY-REF-1', reason: 'Refunded in the provider dashboard' }
    expect(refundCreditNoteRequestSchema.parse({ ...ok, external_reference: '  MOY-REF-1  ' }).external_reference).toBe('MOY-REF-1')
    for (const bad of [{ ...ok, external_reference: 'ab' }, { ...ok, reason: 'no' }, { ...ok, external_reference: 'x'.repeat(201) }, { ...ok, reason: 'x'.repeat(1001) }, { ...ok, amount: 1 }, { reason: ok.reason }, { external_reference: ok.external_reference }])
      expect(refundCreditNoteRequestSchema.safeParse(bad).success).toBe(false)
  })
})
describe('payment records', () => {
  const att = { id: 'a', order_id: 'o', invoice_id: 'i', provider: 'moyasar', mode: 'test', kind: 'hosted_invoice', provider_ref: null, amount: sar(11500), status: 'created', redirect_url: null, created_at: 'x', updated_at: 'x' }
  it('attempt parses; unknown provider rejected', () => {
    expect(paymentAttemptSchema.parse(att).status).toBe('created')
    expect(paymentAttemptSchema.safeParse({ ...att, provider: 'stripe' }).success).toBe(false)
    expect(paymentAttemptSchema.safeParse({ ...att, status: 'paid' }).success).toBe(false)
    expect(paymentAttemptSchema.safeParse({ ...att, kind: 'form' }).success).toBe(true)
    expect(paymentAttemptSchema.safeParse({ ...att, kind: 'token' }).success).toBe(false)
    expect(paymentAttemptSchema.safeParse({ ...att, kind: undefined }).success).toBe(false)
  })
  it('rejected events need a reason', () => {
    const ev = { id: 'e', provider: 'moyasar', provider_event_id: 'E', attempt_id: 'a', status: 'succeeded', amount: sar(1), verified: true, confirmed: false, outcome: 'rejected', reason: null, received_at: 'x' }
    expect(paymentEventRecordSchema.safeParse(ev).success).toBe(false)
    expect(paymentEventRecordSchema.safeParse({ ...ev, reason: 'amount_mismatch' }).success).toBe(true)
  })
})

describe('customer invoice extras', () => {
  const seller = { legal_name_ar: 'ليوان', legal_name_en: 'Liwan', commercial_registration: '', address: '', city: 'Riyadh', country: 'SA', email: '', phone: '' }
  const credit = { id: 'a', amount: sar(500), cause: 'vendor_refund', status: 'refunded', created_at: 'x', refunded_at: 'y', refund_reference: 'R-1' }
  it('carries the seller, the buyer name and the credit notes a customer may see', () => {
    expect(customerInvoiceExtrasSchema.parse({ customer_name: 'شركة', seller, credit_notes: [credit] }).credit_notes).toHaveLength(1)
    expect(customerInvoiceExtrasSchema.safeParse({ customer_name: 'شركة', seller: null, credit_notes: [] }).success).toBe(true)
  })
  it('never carries operator names, the free-text reason or a tax number', () => {
    expect(customerInvoiceExtrasSchema.safeParse({ customer_name: 'x', seller: null, credit_notes: [{ ...credit, created_by: 'op' }] }).success).toBe(false)
    expect(customerInvoiceExtrasSchema.safeParse({ customer_name: 'x', seller: null, credit_notes: [{ ...credit, reason: 'internal' }] }).success).toBe(false)
    expect(sellerIdentitySchema.safeParse({ ...seller, vat_number: '300' }).success).toBe(false)
  })
})

import { formPaymentSessionSchema, paymentAttemptRequestSchema } from '../commercial/billing.js'

describe('payment attempt request', () => {
  it('defaults to the card form and keeps no card', () => {
    expect(paymentAttemptRequestSchema.parse({})).toEqual({ method: 'form', save_card: false })
    expect(paymentAttemptRequestSchema.parse({ method: 'hosted_invoice' })).toEqual({ method: 'hosted_invoice', save_card: false })
    expect(paymentAttemptRequestSchema.parse({ method: 'form' })).toEqual({ method: 'form', save_card: false })
  })
  it('saving the card needs the form and the consent text version', () => {
    expect(paymentAttemptRequestSchema.parse({ method: 'form', save_card: true, consent_text_version: 'v1' })).toMatchObject({ save_card: true, consent_text_version: 'v1' })
    expect(paymentAttemptRequestSchema.safeParse({ method: 'form', save_card: true }).success).toBe(false)
    expect(paymentAttemptRequestSchema.safeParse({ method: 'form', save_card: true, consent_text_version: '' }).success).toBe(false)
    expect(paymentAttemptRequestSchema.safeParse({ method: 'hosted_invoice', save_card: true, consent_text_version: 'v1' }).success).toBe(false)
    expect(paymentAttemptRequestSchema.safeParse({ method: 'form', consent_text_version: 'v1' }).success).toBe(false)
  })
  it('refuses a consent time from the caller, an unknown method and an idempotency key (the live attempt makes a repeat safe)', () => {
    expect(paymentAttemptRequestSchema.safeParse({ method: 'form', consent_at: '2026-01-01T00:00:00Z' }).success).toBe(false)
    expect(paymentAttemptRequestSchema.safeParse({ method: 'saved_card' }).success).toBe(false)
    expect(paymentAttemptRequestSchema.safeParse({ idempotency_key: id(1) }).success).toBe(false)
  })
})

describe('form payment session', () => {
  const session = { attempt_id: id(1), intent: { id: 'intent_1', client_secret: 'secret_1' }, publishable_key: 'pk_test_x', amount: sar(11500), expires_at: '2026-11-13T20:00:00.000Z' }
  it('carries the intent, the publishable key and the amount, and nothing more', () => {
    expect(formPaymentSessionSchema.parse(session)).toEqual(session)
    expect(formPaymentSessionSchema.safeParse({ ...session, secret_key: 'sk_test_x' }).success).toBe(false)
    expect(formPaymentSessionSchema.safeParse({ ...session, intent: { id: 'i' } }).success).toBe(false)
  })
})

describe('void renewal invoice', () => {
  it('needs a reason of 3 to 1000 characters and one of the two outcomes, and nothing else', () => {
    expect(voidRenewalInvoiceRequestSchema.parse({ reason: '  Customer will not pay  ', outcome: 'end' })).toEqual({ reason: 'Customer will not pay', outcome: 'end' })
    expect(voidRenewalInvoiceRequestSchema.safeParse({ reason: 'ok!', outcome: 'rebill' }).success).toBe(true)
    for (const bad of [{ reason: 'ab', outcome: 'end' }, { reason: 'x'.repeat(1001), outcome: 'end' }, { reason: 'fine reason' }, { outcome: 'end' },
      { reason: 'fine reason', outcome: 'waive' }, { reason: 'fine reason', outcome: 'end', invoice_id: id(1) }])
      expect(voidRenewalInvoiceRequestSchema.safeParse(bad).success, JSON.stringify(bad)).toBe(false)
  })
  it('names the reasons an invoice cannot be voided now', () => {
    expect(voidBlockSchema.options).toEqual(['payment_reconciliation_required', 'transfer_claimed', 'renewal_in_progress', 'lock_pending', 'tenant_retiring'])
  })
})

describe('invoice export audit request', () => {
  it('carries the filters and the number of rows exported, nothing else', () => {
    expect(INVOICE_EXPORT_MAX_ROWS).toBe(5000)
    expect(invoiceExportSchema.parse({ customer_id: id(1), status: 'issued', row_count: 260 })).toEqual({ customer_id: id(1), status: 'issued', row_count: 260 })
    expect(invoiceExportSchema.parse({ row_count: 0 })).toEqual({ row_count: 0 })
    expect(invoiceExportSchema.parse({ row_count: INVOICE_EXPORT_MAX_ROWS }).row_count).toBe(5000)
  })
  it.each([{ row_count: -1 }, { row_count: 5001 }, { row_count: 1.5 }, {}, { row_count: 1, status: 'bogus' }, { row_count: 1, customer_id: 'x' }, { row_count: 1, reason: 'free text' }])('refuses %j', (body) => {
    expect(invoiceExportSchema.safeParse(body).success).toBe(false)
  })
})

describe('stuck automatic refund contracts', () => {
  it('asks for a reason of 3 to 1000 characters and, to record, for one of the two resolutions', () => {
    expect(releaseRefundHoldRequestSchema.parse({ reason: '  Provider shows nothing refunded  ' })).toEqual({ reason: 'Provider shows nothing refunded' })
    expect(recordReturnedRefundRequestSchema.parse({ reason: 'Money is back', resolution: 'already_recorded' })).toEqual({ reason: 'Money is back', resolution: 'already_recorded' })
    for (const body of [{}, { reason: 'ab' }, { reason: 'x'.repeat(1001) }, { reason: 'okay', amount: 1 }]) expect(releaseRefundHoldRequestSchema.safeParse(body).success).toBe(false)
    for (const body of [{ reason: 'okay' }, { reason: 'okay', resolution: 'force' }, { resolution: 'record' }]) expect(recordReturnedRefundRequestSchema.safeParse(body).success).toBe(false)
  })
  it('names only the three actions', () => {
    const stuck = { since: 'x', attempts: 1, next_attempt_at: 'y', provider_payment_id: null, conflict: null, actions: ['check', 'release'], release_from: 'z' }
    expect(stuckRefundSchema.parse(stuck).actions).toEqual(['check', 'release'])
    expect(stuckRefundSchema.safeParse({ ...stuck, actions: ['refund'] }).success).toBe(false)
  })
})
