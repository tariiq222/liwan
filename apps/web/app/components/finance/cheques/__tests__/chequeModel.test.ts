import { describe, expect, it } from 'vitest'
import { buildChequeCreate, chequeFiltersFromQuery, chequeListParams, validateChequeDraft, type ChequeDraft } from '../chequeModel'
import { immatureCheques, validateDepositDraft } from '../chequeDepositModel'

const draft = (overrides: Partial<ChequeDraft> = {}): ChequeDraft => ({
  mode: 'standalone',
  invoiceIds: [],
  paymentType: 'inbound',
  partnerId: 4,
  amount: '100',
  paymentDate: '2026-12-01',
  journalId: 2,
  chequeNumber: '1001',
  chequeBankName: 'الأهلي',
  maturityDate: '2026-12-20',
  memo: '',
  ...overrides,
})

describe('cheque drafts', () => {
  it('requires number and bank on an incoming cheque and a later maturity', () => {
    expect(validateChequeDraft(draft({ chequeNumber: '', chequeBankName: '' }))).toMatchObject({ chequeNumber: 'required', chequeBankName: 'required' })
    expect(validateChequeDraft(draft({ maturityDate: '2026-12-01' })).maturityDate).toBe('order')
    expect(validateChequeDraft(draft())).toEqual({})
  })

  it('accepts a blank issued number and rejects letters', () => {
    expect(validateChequeDraft(draft({ paymentType: 'outbound', chequeNumber: '', chequeBankName: '' }))).toEqual({})
    expect(validateChequeDraft(draft({ paymentType: 'outbound', chequeNumber: 'AB' })).chequeNumber).toBe('format')
  })

  it('builds either a standalone body or an invoice settlement, never both', () => {
    expect(buildChequeCreate(draft())).toMatchObject({ payment_type: 'inbound', partner_id: 4, cheque_number: '1001', maturity_date: '2026-12-20' })
    expect(buildChequeCreate(draft())).not.toHaveProperty('invoice_ids')
    expect(buildChequeCreate(draft({ mode: 'settlement', invoiceIds: [7, 8], chequeNumber: '', chequeBankName: '' }))).toEqual({
      invoice_ids: [7, 8], amount: 100, payment_date: '2026-12-01', journal_id: 2, maturity_date: '2026-12-20',
    })
    expect(validateChequeDraft(draft({ mode: 'settlement' })).invoiceIds).toBe('required')
  })

  it('keeps cheque filters in the list query', () => {
    const filters = chequeFiltersFromQuery({ cheque_status: 'in_hand', postdated: 'true', maturity_from: '2026-12-01', page: '2' })
    expect(chequeListParams(filters)).toMatchObject({ cheque_status: 'in_hand', postdated: 'true', maturity_from: '2026-12-01', offset: 25 })
  })
})

describe('deposit drafts', () => {
  it('refuses the same journal twice and a cheque dated after the deposit', () => {
    expect(validateDepositDraft({ depositDate: '2026-12-16', journalId: 3, bankJournalId: 3, chequeIds: [] }).bankJournalId).toBe('same')
    expect(immatureCheques([{ id: 9, date: '2026-12-20' }], '2026-12-16', [9])).toEqual([9])
    expect(immatureCheques([{ id: 9, date: '2026-12-01' }], '2026-12-16', [9])).toEqual([])
  })
})
