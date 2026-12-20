import { describe, expect, it } from 'vitest'
import { invoiceSchema, TAX_LABELS } from '../commercial/billing.js'

const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
const sar = (minor: number) => ({ currency: 'SAR', exponent: 2, minor })
/** Liwan is not VAT-registered (owner decision 2026-11-06): its invoices charge no tax and name none. */
const line = (key: string, kind: 'base' | 'tax', minor: number) => ({ key, kind, timing: 'now' as const, description: kind === 'tax' ? 'VAT' : 'LiwanOS', quantity: 1, unit_amount: sar(minor), amount: sar(minor),
  period_start: '2026-11-06', period_end: '2026-12-06', source_revision_id: id(4) })

describe('Liwan\'s own invoices carry no tax', () => {
  it('prints no tax wording on an invoice without tax', () => {
    const document = { id: 'inv', number: 'INV-1', customer_id: id(31), subscription_id: id(32), order_id: 'o', kind: 'initial' as const,
      status: 'issued' as const, currency: 'SAR', lines: [line('base', 'base', 9900)], subtotal: sar(9900), tax: sar(0), total: sar(9900),
      period_start: '2026-11-06', period_end: '2026-12-06', issued_at: 'x', due_at: null, paid_at: null,
      tax_label: null, official_tax_invoice: false }
    const parsed = invoiceSchema.parse(document)
    expect(parsed.tax_label).toBeNull()
    const rendered = JSON.stringify(parsed)
    for (const wording of ['VAT', 'ضريبة', '15%', '15٪', 'ZATCA', 'زاتكا']) expect(rendered).not.toContain(wording)
    // A tax label is only there when a tax is, and the schema takes none here.
    expect(invoiceSchema.safeParse({ ...document, tax_label: 'VAT 15% exclusive' }).success).toBe(false)
  })
})

describe('the VAT mechanism stays ready for the day Liwan registers', () => {
  it('takes one labelled tax line and a total that includes it', () => {
    const document = { id: 'inv', number: 'INV-2', customer_id: id(31), subscription_id: id(32), order_id: 'o', kind: 'initial' as const,
      status: 'issued' as const, currency: 'SAR',
      lines: [line('base', 'base', 19800), line('tax', 'tax', 2970)],
      subtotal: sar(19800), tax: sar(2970),
      total: sar(22770), period_start: '2026-11-06', period_end: '2026-12-06', issued_at: 'x', due_at: null, paid_at: null,
      tax_label: TAX_LABELS.vat_exclusive, official_tax_invoice: false }
    const parsed = invoiceSchema.parse(document)
    expect(parsed.tax_label).toBe('VAT 15% exclusive')
    expect(parsed.tax.minor).toBe(2970)
  })
})
