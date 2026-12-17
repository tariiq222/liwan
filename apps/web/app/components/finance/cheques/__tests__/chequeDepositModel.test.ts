import { describe, expect, it } from 'vitest'
import {
  buildDepositCreate,
  depositActiveFilterCount,
  depositFiltersFromQuery,
  depositListParams,
  depositPatchFromDraft,
  immatureCheques,
  validateDepositDraft,
  type DepositDraft,
} from '../chequeDepositModel'

const draft = (overrides: Partial<DepositDraft> = {}): DepositDraft => ({
  depositDate: '2026-12-16',
  journalId: 3,
  bankJournalId: 4,
  chequeIds: [9, 10],
  ...overrides,
})

describe('deposit drafts', () => {
  it('needs a date, distinct check and bank journals', () => {
    expect(validateDepositDraft(draft({ depositDate: null })).depositDate).toBe('required')
    expect(validateDepositDraft(draft({ journalId: null })).journalId).toBe('required')
    expect(validateDepositDraft(draft({ bankJournalId: null })).bankJournalId).toBe('required')
    expect(validateDepositDraft(draft({ journalId: 3, bankJournalId: 3 })).bankJournalId).toBe('same')
    expect(validateDepositDraft(draft())).toEqual({})
  })

  it('builds the create body with the selected cheques only when some are chosen', () => {
    expect(buildDepositCreate(draft())).toEqual({ deposit_date: '2026-12-16', journal_id: 3, bank_journal_id: 4, cheque_ids: [9, 10] })
    expect(buildDepositCreate(draft({ chequeIds: [] }))).toEqual({ deposit_date: '2026-12-16', journal_id: 3, bank_journal_id: 4 })
  })

  it('sends only what changed when a draft is edited', () => {
    const deposit = { deposit_date: '2026-12-16', bank_journal: { id: 4, name: 'البنك' }, cheques: [{ id: 9 }, { id: 10 }] }
    expect(depositPatchFromDraft(deposit, draft())).toBeNull()
    expect(depositPatchFromDraft(deposit, draft({ depositDate: '2026-12-18' }))).toEqual({ deposit_date: '2026-12-18' })
    expect(depositPatchFromDraft(deposit, draft({ bankJournalId: 5 }))).toEqual({ bank_journal_id: 5 })
    expect(depositPatchFromDraft(deposit, draft({ chequeIds: [9] }))).toEqual({ cheque_ids: [9] })
  })

  it('refuses a cheque whose post-dated maturity is after the deposit date, never a current-dated one', () => {
    expect(immatureCheques([{ id: 9, maturity_date: '2026-12-20' }], '2026-12-16', [9])).toEqual([9])
    expect(immatureCheques([{ id: 9, maturity_date: '2026-12-16' }], '2026-12-16', [9])).toEqual([])
    expect(immatureCheques([{ id: 9, maturity_date: null }], '2026-12-16', [9])).toEqual([])
    expect(immatureCheques([{ id: 9, maturity_date: '2026-12-20' }], '2026-12-16', [])).toEqual([])
    expect(immatureCheques([{ id: 9, maturity_date: '2026-12-20' }], null, [9])).toEqual([])
  })
})

describe('deposit list filters', () => {
  it('keeps the state and the date range in the URL', () => {
    const filters = depositFiltersFromQuery({ state: 'draft', date_from: '2026-12-01', date_to: '2026-12-31', page: '2' })
    expect(depositListParams(filters)).toEqual({ state: 'draft', date_from: '2026-12-01', date_to: '2026-12-31', limit: 25, offset: 25 })
    expect(depositActiveFilterCount(filters)).toBe(3)
    expect(depositFiltersFromQuery({ state: 'weird', date_from: '2026-12-31', date_to: '2026-12-01' })).toMatchObject({ state: null, dateFrom: '2026-12-31', dateTo: null })
  })
})
