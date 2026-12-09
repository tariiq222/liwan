import { describe, expect, it } from 'vitest'
import { FinanceZatcaCertificateBellRowSchema } from '@liwan/contracts'
import manifest from '../manifest'
import { financeBellHref, financeBellTitle } from '../bell'

const row = { id: 3, kind: 'finance.zatca_certificate_expiring', journal_id: 7, title: 'Sales', body: 'The certificate of Sales expires within 7 days.', created_at: '2026-11-01T09:00:00Z', is_read: false }

describe('finance ZATCA certificate bell row', () => {
  it('matches the contract and rejects another kind or a row without its journal', () => {
    expect(FinanceZatcaCertificateBellRowSchema.parse(row).journal_id).toBe(7)
    expect(() => FinanceZatcaCertificateBellRowSchema.parse({ ...row, kind: 'hr.warning_issued' })).toThrow()
    expect(() => FinanceZatcaCertificateBellRowSchema.parse({ ...row, journal_id: undefined })).toThrow()
  })

  it('shows the threshold sentence and opens the ZATCA settings tab', () => {
    expect(financeBellTitle(row)).toBe(row.body)
    expect(financeBellTitle({ title: 'Sales' })).toBe('Sales')
    expect(financeBellHref()).toBe('/settings/apps/finance?tab=zatca#zatca')
  })

  it('is registered on the manifest for the ZATCA readers', () => {
    expect(manifest.bell?.capabilities).toEqual(['finance.zatca.read'])
    expect(manifest.bell?.kinds?.map(kind => kind.kind)).toEqual(['finance.zatca_certificate_expiring'])
  })
})
