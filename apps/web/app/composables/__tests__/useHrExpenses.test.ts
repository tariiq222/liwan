import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import { QueryClient } from '@tanstack/vue-query'
import {
  HrCustodySchema,
  HrExpenseCategoryListSchema,
  HrExpenseClaimListSchema,
  HrExpenseClaimSchema,
  HrExpenseSettingsSchema,
  type HrCustody,
  type HrExpenseClaim,
} from '@liwan/contracts'
import { ApiError } from '../useApi'
import {
  createHrExpenseCategory,
  createHrExpenseClaim,
  deleteHrExpenseReceipt,
  hrCustodyKeys,
  hrExpenseClaimQuery,
  hrExpenseKeys,
  isHrExpenseConflict,
  patchHrExpenseCategory,
  patchHrExpenseClaim,
  patchHrExpenseFinanceSettings,
  patchHrExpenseSettings,
  payHrExpenseClaim,
  postHrExpenseClaim,
  refuseHrExpenseClaim,
  stepHrExpenseClaim,
  uploadHrExpenseReceipt,
} from '../useHrExpenses'

const fixture = (name: string) => JSON.parse(readFileSync(resolve(import.meta.dirname, '../../../../../packages/contracts/fixtures/hr', `${name}.json`), 'utf8'))
const claim = (over: Partial<HrExpenseClaim> = {}): HrExpenseClaim => ({ ...HrExpenseClaimSchema.parse(fixture('expense-claim-detail')), ...over })

describe('the contract fixtures the pages are written against', () => {
  it('parse with the schemas the composables use', () => {
    expect(HrExpenseSettingsSchema.parse(fixture('expense-settings')).claim_approval).toBe('manager')
    expect(HrExpenseCategoryListSchema.parse(fixture('expense-category-list')).items.length).toBeGreaterThan(0)
    expect(HrExpenseClaimListSchema.parse(fixture('expense-claim-list')).total).toBeGreaterThan(0)
  })
})

describe('the custody detail contract', () => {
  it('parses the recorded draft with a return note and no payment links', () => {
    const draft = HrCustodySchema.parse(fixture('custody-detail'))
    expect(draft.state).toBe('draft')
    expect(draft.issued_at).toBeNull()
    expect(draft.finance).toBeNull()
    expect(draft.returns.map(({ note, finance }) => ({ note, finance }))).toStrictEqual([
      { note: 'Unused cash', finance: null },
    ])
  })

  it('preserves the issue timestamp and separate payment links on an issued custody', () => {
    const issued: HrCustody = {
      id: 5,
      name: 'CUS/00005',
      employee: { id: 7, name: 'Expense Claimant' },
      amount: 300,
      purpose: 'Site visits',
      state: 'issued',
      issued_at: '2026-12-01T08:00:00Z',
      balance: 100,
      currency: 'SAR',
      finance: { entry_id: null, entry_name: null, payment_id: 8, payment_name: 'PAY/0008' },
      returns: [{
        id: 1, date: '2026-12-02', amount: 200, note: null,
        finance: { entry_id: null, entry_name: null, payment_id: 9, payment_name: 'PAY/0009' },
      }],
      allowed_actions: ['return'],
      revision: 3,
    }
    expect(HrCustodySchema.parse(issued)).toStrictEqual(issued)
  })
})

describe('hrExpenseKeys', () => {
  it('keeps one stable root per resource under hr/expenses', () => {
    expect(hrExpenseKeys.claims).toEqual(['hr', 'expenses', 'claims'])
    expect(hrExpenseKeys.detail(5)).toEqual(['hr', 'expenses', 'claims', 'detail', 5])
    expect(hrExpenseKeys.preview(5)).toEqual(['hr', 'expenses', 'claims', 'preview', 5])
    expect(hrExpenseKeys.list({ limit: 25, offset: 0 })).toEqual(['hr', 'expenses', 'claims', 'list', { limit: 25, offset: 0 }])
    expect(hrCustodyKeys.all).toEqual(['hr', 'custody'])
  })
})

describe('hrExpenseClaimQuery', () => {
  it('drops unset filters, sends mine as 1 and clamps paging', () => {
    expect(hrExpenseClaimQuery({ state: 'all', employeeId: null })).toEqual({
      state: undefined, employee_id: undefined, mine: undefined, limit: 25, offset: 0,
    })
    expect(hrExpenseClaimQuery({ state: 'submitted', employeeId: 7, mine: true, limit: 500, offset: -3 })).toEqual({
      state: 'submitted', employee_id: 7, mine: '1', limit: 100, offset: 0,
    })
    expect(hrExpenseClaimQuery({ limit: 0, offset: 10 })).toMatchObject({ limit: 25, offset: 10 })
  })
})

describe('the claim writes', () => {
  it('creates a draft, replaces the detail and refreshes every claim list', async () => {
    const qc = new QueryClient()
    const spy = vi.spyOn(qc, 'invalidateQueries')
    const created = claim({ id: 11, state: 'draft' })
    const api = vi.fn().mockResolvedValue(created)
    const body = { date: '2026-12-01', funding: 'out_of_pocket' as const, custody_id: null, lines: [] }
    await createHrExpenseClaim(api, qc, body)
    expect(api).toHaveBeenCalledWith('/api/v1/hr/expenses/claims', { method: 'POST', body, schema: expect.anything() })
    expect(qc.getQueryData(hrExpenseKeys.detail(11))).toEqual(created)
    expect(spy).toHaveBeenCalledWith({ queryKey: hrExpenseKeys.claims })
  })

  it('patches a draft with its revision and posts each step with the revision it read', async () => {
    const qc = new QueryClient()
    const api = vi.fn().mockResolvedValue(claim())
    await patchHrExpenseClaim(api, qc, 5, { date: '2026-12-02', revision: 3 })
    expect(api).toHaveBeenLastCalledWith('/api/v1/hr/expenses/claims/5', { method: 'PATCH', body: { date: '2026-12-02', revision: 3 }, schema: expect.anything() })
    for (const step of ['submit', 'withdraw', 'cancel', 'approve'] as const) {
      await stepHrExpenseClaim(api, qc, 5, step, 4)
      expect(api).toHaveBeenLastCalledWith(`/api/v1/hr/expenses/claims/5/${step}`, { method: 'POST', body: { revision: 4 }, schema: expect.anything() })
    }
    await refuseHrExpenseClaim(api, qc, 5, 4, 'Not a work expense')
    expect(api).toHaveBeenLastCalledWith('/api/v1/hr/expenses/claims/5/refuse', { method: 'POST', body: { revision: 4, reason: 'Not a work expense' }, schema: expect.anything() })
  })

  it('refreshes the claims on a 409 and lets the caller read the error', async () => {
    const qc = new QueryClient()
    const spy = vi.spyOn(qc, 'invalidateQueries')
    const conflict = new ApiError(409, 'conflict', 'stale')
    const api = vi.fn().mockRejectedValue(conflict)
    await expect(stepHrExpenseClaim(api, qc, 5, 'submit', 1)).rejects.toBe(conflict)
    expect(spy).toHaveBeenCalledWith({ queryKey: hrExpenseKeys.claims })
    expect(isHrExpenseConflict(conflict)).toBe(true)
    expect(isHrExpenseConflict(new ApiError(422, 'invalid', 'x'))).toBe(false)
  })

  it('posts a claim and refreshes the custody balances it moves; a payment carries the journal and the day', async () => {
    const qc = new QueryClient()
    const spy = vi.spyOn(qc, 'invalidateQueries')
    const api = vi.fn().mockResolvedValue(claim({ state: 'posted' }))
    await postHrExpenseClaim(api, qc, 5, 6)
    expect(api).toHaveBeenLastCalledWith('/api/v1/hr/expenses/claims/5/post', { method: 'POST', body: { revision: 6 }, schema: expect.anything() })
    expect(spy).toHaveBeenCalledWith({ queryKey: hrCustodyKeys.all })
    await payHrExpenseClaim(api, qc, 5, { revision: 7, journal_id: 3, date: '2026-12-10' })
    expect(api).toHaveBeenLastCalledWith('/api/v1/hr/expenses/claims/5/payment', { method: 'POST', body: { revision: 7, journal_id: 3, date: '2026-12-10' }, schema: expect.anything() })
  })
})

describe('receipts', () => {
  it('upload to the line and read the claim again', async () => {
    const qc = new QueryClient()
    const spy = vi.spyOn(qc, 'invalidateQueries')
    const attachment = { id: 3, name: 'receipt.pdf', mimetype: 'application/pdf', url: '/api/v1/hr/expenses/claims/5/lines/8/attachments/3/download' }
    const api = vi.fn().mockResolvedValue(attachment)
    const body = { name: 'receipt.pdf', mimetype: 'application/pdf', data: 'AAAA' }
    await expect(uploadHrExpenseReceipt(api, qc, 5, 8, body)).resolves.toEqual(attachment)
    expect(api).toHaveBeenCalledWith('/api/v1/hr/expenses/claims/5/lines/8/attachments', { method: 'POST', body, schema: expect.anything() })
    expect(spy).toHaveBeenCalledWith({ queryKey: hrExpenseKeys.detail(5) })
  })

  it('delete one file of the line and read the claim again', async () => {
    const qc = new QueryClient()
    const spy = vi.spyOn(qc, 'invalidateQueries')
    const api = vi.fn().mockResolvedValue(undefined)
    await deleteHrExpenseReceipt(api, qc, 5, 8, 3)
    expect(api).toHaveBeenCalledWith('/api/v1/hr/expenses/claims/5/lines/8/attachments/3', { method: 'DELETE' })
    expect(spy).toHaveBeenCalledWith({ queryKey: hrExpenseKeys.detail(5) })
  })
})

describe('settings and categories', () => {
  it('put the answer of a settings write into the cache', async () => {
    const qc = new QueryClient()
    const settings = HrExpenseSettingsSchema.parse({ ...fixture('expense-settings'), revision: 2 })
    const api = vi.fn().mockResolvedValue(settings)
    await patchHrExpenseSettings(api, qc, { receipt_required: 'off', revision: 1 })
    expect(api).toHaveBeenCalledWith('/api/v1/hr/expenses/settings', { method: 'PATCH', body: { receipt_required: 'off', revision: 1 }, schema: expect.anything() })
    expect(qc.getQueryData(hrExpenseKeys.settings)).toEqual(settings)
  })

  it('put the answer of an accounting mapping write into the cache', async () => {
    const qc = new QueryClient()
    const mapping = { journal: { id: 1, name: 'General' }, employee_payable_account: null, custody_account: null, revision: 3 }
    const policy = HrExpenseSettingsSchema.parse({ ...fixture('expense-settings'), revision: 2 })
    qc.setQueryData(hrExpenseKeys.settings, policy)
    const api = vi.fn().mockResolvedValue(mapping)
    await patchHrExpenseFinanceSettings(api, qc, { journal_id: 1, revision: 2 })
    expect(api).toHaveBeenCalledWith('/api/v1/hr/expenses/finance-settings', { method: 'PATCH', body: { journal_id: 1, revision: 2 }, schema: expect.anything() })
    expect(qc.getQueryData(hrExpenseKeys.financeSettings)).toEqual(mapping)
    // The policy card shares the row: its next save carries the revision this one produced.
    expect(qc.getQueryData(hrExpenseKeys.settings)).toEqual({ ...policy, revision: 3 })
  })

  it('create and patch categories, then refresh the category lists', async () => {
    const qc = new QueryClient()
    const spy = vi.spyOn(qc, 'invalidateQueries')
    const category = { id: 2, name: 'Travel', active: true, sequence: 1, requires_receipt: null, finance: null, revision: 1 }
    const api = vi.fn().mockResolvedValue(category)
    await createHrExpenseCategory(api, qc, { name: 'Travel' })
    expect(api).toHaveBeenLastCalledWith('/api/v1/hr/expenses/categories', { method: 'POST', body: { name: 'Travel' }, schema: expect.anything() })
    await patchHrExpenseCategory(api, qc, 2, { requires_receipt: true, revision: 1 })
    expect(api).toHaveBeenLastCalledWith('/api/v1/hr/expenses/categories/2', { method: 'PATCH', body: { requires_receipt: true, revision: 1 }, schema: expect.anything() })
    expect(spy).toHaveBeenCalledWith({ queryKey: hrExpenseKeys.categories })
  })
})
