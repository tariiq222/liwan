import { describe, expect, it } from 'vitest'
import { buildReconcileBody, canBookRuleLineTo, canWriteOffTo, inOtherCurrency, lineCurrency, remainingDifference, selectedTotal, toggleSelected } from '../reconcileModel'

const proposals = [{ id: 1, amount_residual_line_currency: 100.1 }, { id: 2, amount_residual_line_currency: 50.2 }, { id: 3, amount_residual_line_currency: 10 }]

describe('the selection of open items', () => {
  it('ticks and clears one item without duplicates', () => {
    expect(toggleSelected([3], 5, true)).toEqual([3, 5])
    expect(toggleSelected([3, 5], 5, true)).toEqual([3, 5])
    expect(toggleSelected([3, 5], 3, false)).toEqual([5])
  })

  it('totals the ticked items to the cent', () => {
    expect(selectedTotal(proposals, [])).toBe(0)
    expect(selectedTotal(proposals, [1, 2])).toBe(150.3)
    expect(selectedTotal(proposals, [3, 99])).toBe(10)
  })

  it('leaves the line residual less the selection', () => {
    expect(remainingDifference(150.3, selectedTotal(proposals, [1, 2]))).toBe(0)
    expect(remainingDifference(-200, -150)).toBe(-50)
    expect(remainingDifference(100, 110)).toBe(-10)
  })
})

// What each page figure is in: the sums use only the figures the server gives in the currency the line was paid in.
describe('the currency of a reconciliation', () => {
  // The server's items: `amount_residual` is in the company currency (SAR here), `amount_residual_line_currency` in the line's.
  const item = (id: number, currency: string, company: number, own: number, inLine: number) => ({ id, currency, amount_residual: company, amount_residual_currency: own, amount_residual_line_currency: inLine })

  it('is the currency the line was paid in, else the journal\'s', () => {
    expect(lineCurrency({ foreign_currency: 'USD' }, { currency: 'SAR' })).toBe('USD')
    expect(lineCurrency({ foreign_currency: null }, { currency: 'USD' })).toBe('USD')
  })

  it('clears a 100 USD invoice with a 420 SAR line paid as 100 USD without a difference', () => {
    // SAR journal, line of 420 SAR paid as 100 USD (its residual is 100 USD); the invoice is 100 USD, 375 SAR.
    const items = [item(1, 'USD', 375, 100, 100)]
    expect(remainingDifference(100, selectedTotal(items, [1]))).toBe(0)
    expect(inOtherCurrency(items[0]!, lineCurrency({ foreign_currency: 'USD' }, { currency: 'SAR' }))).toBe(false)
  })

  it('sums the figures in the line currency of a USD journal, not the company-currency residuals', () => {
    // USD journal, line of 100 USD: a SAR bill of 375 SAR counts 100 USD, a USD invoice of 40 USD (150 SAR) counts 40.
    const items = [item(1, 'SAR', 375, 375, 100), item(2, 'USD', 150, 40, 40)]
    expect(selectedTotal(items, [1])).toBe(100)
    expect(selectedTotal(items, [2])).toBe(40)
    expect(remainingDifference(100, selectedTotal(items, [1, 2]))).toBe(-40)
    expect(inOtherCurrency(items[0]!, 'USD')).toBe(true)
    expect(inOtherCurrency(items[1]!, 'USD')).toBe(false)
  })

  it('counts an item in a third currency by the server figure in the line currency', () => {
    // SAR journal, line of 100 USD; an invoice of 90 EUR (360 SAR) is worth 96 USD on the line's date, as the server says.
    const items = [item(3, 'EUR', 360, 90, 96)]
    expect(selectedTotal(items, [3])).toBe(96)
    expect(remainingDifference(100, selectedTotal(items, [3]))).toBe(4)
    expect(inOtherCurrency(items[0]!, 'USD')).toBe(true)
  })
})

describe('the write-off account', () => {
  it('refuses the types the server refuses', () => {
    for (const account_type of ['asset_receivable', 'liability_payable', 'asset_cash', 'liability_credit_card'] as const) expect(canWriteOffTo({ account_type })).toBe(false)
    for (const account_type of ['expense', 'income', 'asset_current'] as const) expect(canWriteOffTo({ account_type })).toBe(true)
  })

  it('keeps a rule line off the same accounts and off the off-balance ones', () => {
    for (const account_type of ['asset_receivable', 'liability_payable', 'asset_cash', 'liability_credit_card', 'off_balance'] as const) expect(canBookRuleLineTo({ account_type })).toBe(false)
    expect(canBookRuleLineTo({ account_type: 'expense' })).toBe(true)
    expect(canWriteOffTo({ account_type: 'off_balance' })).toBe(true)
  })
})

describe('the reconcile body', () => {
  const account = (accountId: number | null, label = '') => ({ mode: 'account' as const, accountId, label, ruleId: null })
  const rule = (ruleId: number | null, accountId: number | null = null) => ({ mode: 'rule' as const, accountId, label: 'x', ruleId })
  const none = account(null)

  it('sends only the items when nothing remains, even if an account was picked', () => {
    expect(buildReconcileBody([1, 2], 0, account(9, 'x'))).toEqual({ move_line_ids: [1, 2] })
  })

  it('adds the account and its label while a difference remains', () => {
    expect(buildReconcileBody([1], 5, account(9, ' فرق عملة '))).toEqual({ move_line_ids: [1], account_id: 9, label: 'فرق عملة' })
    expect(buildReconcileBody([1], 5, account(9, ' '))).toEqual({ move_line_ids: [1], account_id: 9 })
    expect(buildReconcileBody([], 40, account(9))).toEqual({ account_id: 9 })
  })

  it('books the difference with a rule alone, never with the account or label next to it', () => {
    expect(buildReconcileBody([1], 5, rule(4, 9))).toEqual({ move_line_ids: [1], reconcile_model_id: 4 })
    expect(buildReconcileBody([], 40, rule(4))).toEqual({ reconcile_model_id: 4 })
    expect(buildReconcileBody([1], 0, rule(4))).toEqual({ move_line_ids: [1] })
  })

  it('refuses a difference without a rule when the rule mode is chosen', () => {
    expect(buildReconcileBody([1], 5, rule(null, 9))).toBeNull()
  })

  it('refuses a difference without an account and an empty choice', () => {
    expect(buildReconcileBody([1], 5, none)).toBeNull()
    expect(buildReconcileBody([], 0, none)).toBeNull()
  })

  it('treats a sub-cent difference as cleared', () => {
    expect(buildReconcileBody([1], 0.004, none)).toEqual({ move_line_ids: [1] })
  })
})
