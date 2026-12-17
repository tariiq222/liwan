import { describe, expect, it } from 'vitest'
import { FinanceInvoiceCreateSchema, FinanceInvoicePatchSchema, type FinanceInvoiceDetail } from '@liwan/contracts'
import {
  applyLineProduct,
  buildInvoiceCreate,
  buildInvoicePatch,
  buildLinePayload,
  emptyInvoiceDraft,
  estimateInvoiceTotals,
  hasInvoiceErrors,
  invoiceDraftDirty,
  invoiceDraftFromRecord,
  newLine,
  offersAssetProfile,
  offersProduct,
  validateInvoiceDraft,
  type InvoiceTaxEstimateInput,
} from '../invoiceLines'
import { lineAmount } from '../../../shared/form/lineEditor'

function filled() {
  const draft = emptyInvoiceDraft()
  draft.partnerId = 5
  Object.assign(draft.lines[0]!, { name: '  Consulting ', quantity: '2', priceUnit: '150.5', discount: '10' })
  return draft
}

describe('line payload', () => {
  it('trims the description and sends numbers, leaving taxes to the account default', () => {
    const payload = buildLinePayload(filled().lines[0]!)
    expect(payload).toEqual({ name: 'Consulting', quantity: 2, price_unit: 150.5, discount: 10 })
    expect(payload).not.toHaveProperty('tax_ids')
  })

  it('"no tax" sends an explicit empty tax list', () => {
    expect(buildLinePayload({ ...filled().lines[0]!, noTax: true }).tax_ids).toEqual([])
  })

  it('keeps the taxes and account a loaded line already had', () => {
    const line = { ...newLine(), name: 'x', priceUnit: '1', taxIds: [3, 4], accountId: 12 }
    expect(buildLinePayload(line)).toMatchObject({ tax_ids: [3, 4], account_id: 12 })
  })

  it('the create and patch bodies satisfy the contract', () => {
    const draft = Object.assign(filled(), { invoiceDate: '2026-04-01', invoiceDateDue: '2026-05-01', ref: ' PO-1 ' })
    expect(FinanceInvoiceCreateSchema.parse(buildInvoiceCreate('in_invoice', draft))).toMatchObject({ move_type: 'in_invoice', partner_id: 5, ref: 'PO-1' })
    expect(FinanceInvoicePatchSchema.parse(buildInvoicePatch(draft)).lines).toHaveLength(1)
  })
})

describe('draft validation', () => {
  it('flags the missing partner and every bad line field', () => {
    const draft = emptyInvoiceDraft()
    Object.assign(draft.lines[0]!, { quantity: '-1', discount: '120' })
    const errors = validateInvoiceDraft(draft)
    expect(errors.partner).toBe(true)
    expect(errors.lines[0]).toEqual({ name: true, quantity: true, priceUnit: true, discount: true })
    expect(hasInvoiceErrors(errors)).toBe(true)
  })

  it('accepts a complete draft and a negative unit price', () => {
    const draft = filled()
    draft.lines[0]!.priceUnit = '-20'
    expect(hasInvoiceErrors(validateInvoiceDraft(draft))).toBe(false)
  })

  it('refuses a due date before the date', () => {
    const draft = Object.assign(filled(), { invoiceDate: '2026-04-10', invoiceDateDue: '2026-04-01' })
    expect(validateInvoiceDraft(draft).dueBeforeDate).toBe(true)
  })
})

const NO_APPROVAL = { required: false, status: 'not_required' as const, frozen: false, request_id: null, revision: null, document_revision: 0, allowed_actions: [], blocked_actions: [], steps: null, events: null, cycle: null, process_revision: null }
const NO_SCHEDULE = { auto_post: 'no' as const, until: null, origin_id: null, author: null, held: null }

describe('editor state', () => {
  const record: FinanceInvoiceDetail = {
    id: 1, name: null, move_type: 'in_invoice', state: 'draft', payment_state: 'not_paid',
    journal: { id: 1, name: 'Purchases' }, partner: { id: 5, name: 'Acme' },
    date: '2026-04-02', invoice_date: '2026-04-01', invoice_date_due: null, payment_term: null, ref: 'R1',
    currency: 'SAR', amount_untaxed: 30, amount_tax: 4.5, amount_total: 34.5, amount_residual: 34.5,
    zatca: null, zatca_environment: null, debit_origin: null, credit_origin: null, schedule: NO_SCHEDULE, approval: NO_APPROVAL, allowed_actions: [], blocked_actions: [],
    lines: [{ id: 1, name: 'Item', product: null, account: { id: 40, name: 'Purchases' }, quantity: 3, price_unit: 10, discount: 0, taxes: [{ id: 2, name: 'VAT' }], price_subtotal: 30, price_total: 34.5, analytic_distribution: [], asset_profile: null, asset: null }],
  }

  it('loads a record with its taxes and account so a patch keeps them', () => {
    const draft = invoiceDraftFromRecord(record)
    expect(draft).toMatchObject({ partnerId: 5, invoiceDate: '2026-04-01', invoiceDateDue: null, ref: 'R1' })
    expect(buildLinePayload(draft.lines[0]!)).toEqual({ name: 'Item', quantity: 3, price_unit: 10, discount: 0, tax_ids: [2], account_id: 40 })
  })

  it('keeps the asset profile of a bill line through the load and save round trip', () => {
    const withProfile = {
      ...record,
      lines: record.lines.map(line => ({ ...line, asset_profile: { id: 9, name: 'Furniture' } })),
    }
    const draft = invoiceDraftFromRecord(withProfile)
    expect(draft.lines[0]!.assetProfileId).toBe(9)
    expect(buildInvoicePatch(draft).lines![0]).toMatchObject({ asset_profile_id: 9 })
    expect(buildLinePayload({ ...newLine(), name: 'x', priceUnit: '1' })).not.toHaveProperty('asset_profile_id')
  })

  it('knows when nothing changed, ignoring line keys', () => {
    const initial = invoiceDraftFromRecord(record)
    const copy = invoiceDraftFromRecord(record)
    expect(invoiceDraftDirty(copy, initial)).toBe(false)
    copy.lines[0]!.quantity = '4'
    expect(invoiceDraftDirty(copy, initial)).toBe(true)
  })

  it('shows the amount before tax while typing', () => {
    expect(lineAmount({ quantity: '2', priceUnit: '150', discount: '10' })).toBeCloseTo(270)
    expect(lineAmount({ quantity: '', priceUnit: '150', discount: '0' })).toBe(0)
  })
})

describe('payment term in the editor', () => {
  it('does not fail a stale due date while a term is chosen, and still does without one', () => {
    const draft = Object.assign(filled(), { invoiceDate: '2026-04-10', invoiceDateDue: '2026-04-01', paymentTermId: 7 })
    expect(validateInvoiceDraft(draft).dueBeforeDate).toBe(false)
    expect(hasInvoiceErrors(validateInvoiceDraft(draft))).toBe(false)
    expect(validateInvoiceDraft({ ...draft, paymentTermId: null }).dueBeforeDate).toBe(true)
  })

  it('sends the term and leaves the due date to the server', () => {
    const draft = Object.assign(filled(), { invoiceDate: '2026-04-01', invoiceDateDue: '2026-05-01', paymentTermId: 7 })
    const body = buildInvoicePatch(draft)
    expect(body.payment_term_id).toBe(7)
    expect(body).not.toHaveProperty('invoice_date_due')
  })

  it('sends a typed due date and no term otherwise', () => {
    const body = buildInvoicePatch(Object.assign(filled(), { invoiceDateDue: '2026-05-01' }))
    expect(body).toMatchObject({ invoice_date_due: '2026-05-01', payment_term_id: null })
  })
})

describe('the asset profile of a line', () => {
  it('is offered on vendor bills to fixed-asset managers while the assets section is on', () => {
    expect(offersAssetProfile('in_invoice', true, true)).toBe(true)
    expect(offersAssetProfile('in_invoice', false, true)).toBe(false)
    expect(offersAssetProfile('in_invoice', true, false)).toBe(false)
    for (const moveType of ['out_invoice', 'out_refund', 'in_refund'] as const) expect(offersAssetProfile(moveType, true, true)).toBe(false)
  })

  it('is sent only when chosen, and a line loaded without one sends none', () => {
    const line = { ...newLine(), name: 'Laptop', priceUnit: '4000' }
    expect(buildLinePayload(line)).not.toHaveProperty('asset_profile_id')
    expect(buildLinePayload({ ...line, assetProfileId: 9 })).toMatchObject({ asset_profile_id: 9 })
  })
})

const SAR = { name: 'SAR' }

describe('a product on a line', () => {
  it('only customer invoices and credit notes offer one', () => {
    expect(['out_invoice', 'out_refund', 'in_invoice', 'in_refund'].map(type => offersProduct(type as never))).toEqual([true, true, false, false])
  })

  it('picking fills the label and the unit price, hands the taxes back to the server and sends the product', () => {
    const line = { ...newLine(), name: 'old', priceUnit: '5', taxIds: [3], noTax: true }
    applyLineProduct(line, { id: 9, name: 'Audit', unit_price: 120.5, currency: SAR }, null)
    expect(line).toMatchObject({ productId: 9, productName: 'Audit', name: 'Audit', priceUnit: '120.5', taxIds: null, noTax: false })
    const payload = buildLinePayload(line)
    expect(payload).toMatchObject({ product_id: 9, name: 'Audit', price_unit: 120.5 })
    expect(payload).not.toHaveProperty('tax_ids')
  })

  it('a document in the pick currency copies the price, one in another currency leaves it for the server', () => {
    const same = newLine()
    applyLineProduct(same, { id: 9, name: 'Audit', unit_price: 200, currency: SAR }, 'SAR')
    expect(same.priceUnit).toBe('200')
    const foreign = newLine()
    applyLineProduct(foreign, { id: 9, name: 'Audit', unit_price: 200, currency: SAR }, 'USD')
    expect(foreign).toMatchObject({ productId: 9, name: 'Audit', priceUnit: '' })
    const payload = buildLinePayload(foreign)
    expect(payload).toMatchObject({ product_id: 9, name: 'Audit' })
    expect(payload).not.toHaveProperty('price_unit')
    expect(validateInvoiceDraft({ ...emptyInvoiceDraft(), partnerId: 1, currency: 'USD', lines: [foreign] }).lines[0]).toEqual({})
  })

  it('a blank price is an error on a line with no product', () => {
    const line = { ...newLine(), name: 'x', priceUnit: '' }
    expect(validateInvoiceDraft({ ...emptyInvoiceDraft(), partnerId: 1, lines: [line] }).lines[0]).toEqual({ priceUnit: true })
  })

  it('dropping the product keeps the label and price and returns the taxes to the plain-line default', () => {
    const line = { ...newLine(), name: 'Audit', priceUnit: '120', taxIds: [3], noTax: true }
    applyLineProduct(line, { id: 9, name: 'Audit', unit_price: 120, currency: SAR }, null)
    line.noTax = true
    applyLineProduct(line, null, null)
    expect(line).toMatchObject({ productId: null, productName: '', name: 'Audit', priceUnit: '120', taxIds: null, noTax: false })
    const payload = buildLinePayload(line)
    expect(payload).not.toHaveProperty('product_id')
    expect(payload).not.toHaveProperty('tax_ids')
  })

  it('a loaded line keeps its product and its taxes, and the body satisfies the contract', () => {
    const invoice: FinanceInvoiceDetail = {
      id: 1, name: '', move_type: 'out_invoice', state: 'draft', payment_state: 'not_paid', partner: { id: 5, name: 'P' }, journal: { id: 1, name: 'J' },
      date: '2026-04-01', invoice_date: null, invoice_date_due: null, payment_term: null, currency: 'SAR', amount_untaxed: 0, amount_tax: 0, amount_total: 0, amount_residual: 0, zatca_environment: null,
      ref: '', debit_origin: null, credit_origin: null, zatca: null, schedule: NO_SCHEDULE, approval: NO_APPROVAL, allowed_actions: [], blocked_actions: [],
      lines: [{
        id: 3, name: 'Audit', product: { id: 9, name: 'Audit' }, account: null, quantity: 1, price_unit: 100, discount: 0, taxes: [{ id: 2, name: 'VAT' }],
        price_subtotal: 100, price_total: 115, analytic_distribution: [], asset_profile: null, asset: null,
      }],
    }
    const draft = invoiceDraftFromRecord(invoice)
    expect(draft.lines[0]).toMatchObject({ productId: 9, productName: 'Audit', taxIds: [2] })
    expect(FinanceInvoicePatchSchema.parse(buildInvoicePatch(draft)).lines?.[0]).toMatchObject({ product_id: 9, tax_ids: [2] })
  })
})

describe('estimateInvoiceTotals', () => {
  const exclusiveVat: InvoiceTaxEstimateInput = { id: 1, amount: 15, amount_type: 'percent', price_include: false, active: true, type_tax_use: 'sale' }
  const inclusiveVat: InvoiceTaxEstimateInput = { id: 2, amount: 15, amount_type: 'percent', price_include: true, active: true, type_tax_use: 'sale' }
  const zeroTax: InvoiceTaxEstimateInput = { id: 3, amount: 0, amount_type: 'percent', price_include: false, active: true, type_tax_use: 'sale' }
  const fixedTax: InvoiceTaxEstimateInput = { id: 4, amount: 5, amount_type: 'fixed', price_include: false, active: true, type_tax_use: 'sale' }

  it('adds exclusive 15% VAT on top of line subtotal for new lines', () => {
    const line = { ...newLine(), priceUnit: '100', quantity: '1', discount: '0' }
    const estimate = estimateInvoiceTotals([line], [exclusiveVat], 'sale')
    expect(estimate).toEqual({ untaxed: 100, tax: 15, total: 115, rate: 15 })
  })

  it('extracts VAT instead of double-taxing when the applicable tax is price_include: true', () => {
    const line = { ...newLine(), priceUnit: '115', quantity: '1', discount: '0' }
    const estimate = estimateInvoiceTotals([line], [inclusiveVat], 'sale')
    expect(estimate).not.toBeNull()
    expect(estimate!.untaxed).toBeCloseTo(100, 6)
    expect(estimate!.tax).toBeCloseTo(15, 6)
    expect(estimate!.total).toBeCloseTo(115, 6)
    expect(estimate!.rate).toBe(15)
  })

  it('respects explicit per-line 0% taxIds on edited drafts instead of substituting the 15% default', () => {
    const line = { ...newLine(), priceUnit: '100', quantity: '1', discount: '0', taxIds: [zeroTax.id], noTax: false }
    const estimate = estimateInvoiceTotals([line], [exclusiveVat, zeroTax], 'sale')
    expect(estimate).toEqual({ untaxed: 100, tax: 0, total: 100, rate: null })
  })

  it('leaves noTax lines untaxed while taxing remaining lines accurately', () => {
    const taxed = { ...newLine(), priceUnit: '100', quantity: '1', discount: '0', noTax: false }
    const untaxed = { ...newLine(), priceUnit: '50', quantity: '1', discount: '0', noTax: true }
    const estimate = estimateInvoiceTotals([taxed, untaxed], [exclusiveVat], 'sale')
    expect(estimate).toEqual({ untaxed: 150, tax: 15, total: 165, rate: 15 })
  })

  it('returns null when an explicit tax id is missing, fixed, or mixes inclusive and exclusive modes', () => {
    const unknown = { ...newLine(), priceUnit: '100', taxIds: [999] }
    const fixed = { ...newLine(), priceUnit: '100', taxIds: [fixedTax.id] }
    const mixed = { ...newLine(), priceUnit: '100', taxIds: [exclusiveVat.id, inclusiveVat.id] }
    expect(estimateInvoiceTotals([unknown], [exclusiveVat], 'sale')).toBeNull()
    expect(estimateInvoiceTotals([fixed], [exclusiveVat, fixedTax], 'sale')).toBeNull()
    expect(estimateInvoiceTotals([mixed], [exclusiveVat, inclusiveVat], 'sale')).toBeNull()
  })
})
