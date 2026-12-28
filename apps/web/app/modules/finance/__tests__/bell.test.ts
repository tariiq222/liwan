import { describe, expect, it } from 'vitest'
import { FinanceRecurringHeldBellRowSchema, FinanceZatcaCertificateBellRowSchema } from '@liwan/contracts'
import manifest from '../manifest'
import { financeBellHref, financeBellTitle, financeRecurringBellHref, financeRecurringBellTitle } from '../bell'

const row = { id: 3, kind: 'finance.zatca_certificate_expiring', journal_id: 7, title: 'Sales', body: 'The certificate of Sales expires within 7 days.', created_at: '2026-11-01T09:00:00Z', is_read: false }
const heldRow = { id: 4, kind: 'finance.recurring_held', move_id: 42, document: 'entry' as const, title: 'Scheduled entry held', body: 'Entry 42 was held because the period is locked.', created_at: '2026-12-16T09:00:00Z', is_read: false }

describe('finance bell rows', () => {
  it('matches the ZATCA contract and rejects another kind or a row without its journal', () => {
    expect(FinanceZatcaCertificateBellRowSchema.parse(row).journal_id).toBe(7)
    expect(() => FinanceZatcaCertificateBellRowSchema.parse({ ...row, kind: 'hr.warning_issued' })).toThrow()
    expect(() => FinanceZatcaCertificateBellRowSchema.parse({ ...row, journal_id: undefined })).toThrow()
  })

  it('shows the ZATCA threshold sentence and opens the ZATCA settings tab', () => {
    expect(financeBellTitle(row)).toBe(row.body)
    expect(financeBellTitle({ title: 'Sales' })).toBe('Sales')
    expect(financeBellHref()).toBe('/settings/apps/finance?tab=compliance#zatca')
  })

  it('matches the recurring_held contract and routes each document kind to its record page', () => {
    expect(FinanceRecurringHeldBellRowSchema.parse(heldRow).move_id).toBe(42)
    expect(() => FinanceRecurringHeldBellRowSchema.parse({ ...heldRow, move_id: undefined })).toThrow()
    expect(financeRecurringBellTitle(heldRow)).toBe(heldRow.body)
    expect(financeRecurringBellTitle({ title: 'Held' })).toBe('Held')
    expect(financeRecurringBellHref(heldRow)).toBe('/finance/accounting/entries/42')
    expect(financeRecurringBellHref({ ...heldRow, document: 'customer_invoice', move_id: 19 })).toBe('/finance/sales/invoices/19')
    expect(financeRecurringBellHref({ ...heldRow, document: 'vendor_bill', move_id: 23 })).toBe('/finance/purchases/bills/23')
    expect(financeRecurringBellHref({ ...heldRow, document: 'entry', move_id: 0 })).toBeNull()
  })

  it('registers both finance bell kinds on the manifest for their readers', () => {
    expect(manifest.bell?.capabilities).toEqual(['finance.zatca.read', 'finance.entries.read', 'finance.invoices.read'])
    expect(manifest.bell?.kinds?.map(kind => kind.kind)).toEqual(['finance.zatca_certificate_expiring', 'finance.recurring_held'])
  })
})
