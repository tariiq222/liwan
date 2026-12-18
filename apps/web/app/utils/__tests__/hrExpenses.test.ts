import { describe, expect, it } from 'vitest'
import type { HrExpenseLine } from '@liwan/contracts'
import { ApiError } from '../../composables/useApi'
import {
  checkExpenseLines,
  draftExpenseTotal,
  expenseLineDrafts,
  formatExpenseAmount,
  hrCustodyBadge,
  hrExpenseClaimBadge,
  hrExpenseErrorMessage,
  newExpenseLineDraft,
  sumExpenseAmounts,
  type ExpenseLineDraft,
} from '../hrExpenses'

const draft = (over: Partial<ExpenseLineDraft> = {}): ExpenseLineDraft => ({
  ...newExpenseLineDraft('2026-12-01'), categoryId: '2', description: 'Taxi to the client', amount: '45.50', ...over,
})

describe('state badges', () => {
  it('give every claim state a tone and its own label key', () => {
    expect(hrExpenseClaimBadge('submitted')).toEqual({ tone: 'warning', labelKey: 'hrExpenses.state.submitted' })
    expect(hrExpenseClaimBadge('refused').tone).toBe('destructive')
    expect(hrExpenseClaimBadge('paid').tone).toBe('success')
    expect(hrExpenseClaimBadge('draft').tone).toBe('neutral')
  })

  it('give every custody state a tone and its own label key', () => {
    expect(hrCustodyBadge('issued')).toEqual({ tone: 'info', labelKey: 'hrExpenses.custody.state.issued' })
    expect(hrCustodyBadge('closed').tone).toBe('success')
  })
})

describe('amounts', () => {
  it('add in hundredths so floats never drift into the total', () => {
    expect(sumExpenseAmounts([0.1, 0.2])).toBe(0.3)
    expect(sumExpenseAmounts([])).toBe(0)
    expect(sumExpenseAmounts([19.99, 5.01])).toBe(25)
  })

  it('sum only the lines whose amount already parses', () => {
    expect(draftExpenseTotal([draft({ amount: '10.25' }), draft({ amount: '' }), draft({ amount: 'abc' }), draft({ amount: '4,75' })])).toBe(15)
  })

  it('format with Latin digits inside a left-to-right isolate', () => {
    expect(formatExpenseAmount(1234.5, 'SAR', 'ar')).toMatch(/1,234\.50/)
    expect(formatExpenseAmount(10, 'XXX-bad', 'en')).toContain('10')
  })
})

describe('checkExpenseLines', () => {
  it('turns drafts into the exact line bodies of a write', () => {
    const result = checkExpenseLines([draft({ id: 9, merchant: '  City Taxi ' }), draft({ amount: '١٢٫٥' })])
    expect(result.problems).toEqual([{}, {}])
    expect(result.lines).toEqual([
      { id: 9, date: '2026-12-01', category_id: 2, description: 'Taxi to the client', merchant: 'City Taxi', amount: 45.5 },
      { date: '2026-12-01', category_id: 2, description: 'Taxi to the client', merchant: null, amount: 12.5 },
    ])
  })

  it('names the fields that cannot be sent and sends nothing', () => {
    const result = checkExpenseLines([draft({ date: null, categoryId: undefined, description: '  ', amount: '0' }), draft({ amount: '-3' }), draft()])
    expect(result.lines).toEqual([])
    expect(result.problems).toEqual([{ date: true, category: true, description: true, amount: true }, { amount: true }, {}])
  })

  it('refuses a description over the 500 character limit', () => {
    expect(checkExpenseLines([draft({ description: 'x'.repeat(501) })]).problems).toEqual([{ description: true }])
  })

  it('accepts no lines at all, which is a draft with nothing yet', () => {
    expect(checkExpenseLines([])).toEqual({ lines: [], problems: [] })
  })
})

describe('expenseLineDrafts', () => {
  it('copies the stored lines with their ids and a distinct key each', () => {
    const lines: HrExpenseLine[] = [
      { id: 1, date: '2026-12-01', category: { id: 2, name: 'Travel' }, description: 'Taxi', merchant: null, amount: 45.5, attachments: [] },
      { id: 2, date: '2026-12-02', category: { id: 3, name: 'Meals' }, description: 'Lunch', merchant: 'Cafe', amount: 20, attachments: [] },
    ]
    const drafts = expenseLineDrafts(lines)
    expect(drafts.map(({ key: _key, ...line }) => line)).toEqual([
      { id: 1, date: '2026-12-01', categoryId: '2', description: 'Taxi', merchant: '', amount: '45.5' },
      { id: 2, date: '2026-12-02', categoryId: '3', description: 'Lunch', merchant: 'Cafe', amount: '20' },
    ])
    expect(new Set(drafts.map(line => line.key)).size).toBe(2)
  })
})

describe('hrExpenseErrorMessage', () => {
  const t = (key: string) => key
  const known = new Set(['hrExpenses.errors.receipt_required'])
  const te = (key: string) => known.has(key)

  it('prefers the locale text of the code, then the server message, then the generic one', () => {
    expect(hrExpenseErrorMessage(new ApiError(422, 'receipt_required', 'Receipt!'), t, te)).toBe('hrExpenses.errors.receipt_required')
    expect(hrExpenseErrorMessage(new ApiError(422, 'invalid', 'Bad amount'), t, te)).toBe('Bad amount')
    expect(hrExpenseErrorMessage(new ApiError(500, 'unavailable', ''), t, te)).toBe('errors.generic')
    expect(hrExpenseErrorMessage(new Error('x'), t, te)).toBe('errors.generic')
  })
})
