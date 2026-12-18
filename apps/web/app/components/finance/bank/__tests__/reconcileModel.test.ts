import { describe, expect, it } from 'vitest'
import { ApiError } from '../../../../composables/useApi'
import { buildReconcileBody, canBookRuleLineTo, canWriteOffTo, inOtherCurrency, itemsLeftOpen, keepTickOrder, leavesCompanyMoneyOnly, leavesSomething, lineCurrency, matchBody, previewBody, refusedForWithholding, refusedItemId, settledTotal, toggleSelected } from '../reconcileModel'

// The server's preview of a reconciliation: what each ticked item settles and what stays open of it, and what is left.
const item = (id: number, settled: number, open: number, currency = 'SAR') => ({ id, currency, settled, settled_company: settled, open_residual: open, exchange_difference: 0 })
const preview = (items: ReturnType<typeof item>[], left: number, leftCompany = left) => ({ currency: 'SAR', company_currency: 'SAR', items, left, left_company: leftCompany, balanced: false })

describe('the selection of open items', () => {
  it('ticks and clears one item without duplicates, in the order ticked', () => {
    expect(toggleSelected([3], 5, true)).toEqual([3, 5])
    expect(toggleSelected([3, 5], 5, true)).toEqual([3, 5])
    expect(toggleSelected([3, 5], 3, false)).toEqual([5])
    expect(toggleSelected([5], 3, true)).toEqual([5, 3])
  })

  it('keeps the order of ticking when the table reports its selection in row order', () => {
    expect(keepTickOrder([913], [911, 913])).toEqual([913, 911])
    expect(keepTickOrder([913, 911], [911])).toEqual([911])
    expect(keepTickOrder([], [912, 913])).toEqual([912, 913])
  })

  it('asks the server about the ticked items in that order, and about nothing when none is ticked', () => {
    expect(matchBody([])).toBeNull()
    expect(matchBody([5, 3])).toEqual({ move_line_ids: [5, 3] })
  })
})

// The page adds nothing up itself: it reads what the server says the booking will settle.
describe('the preview of a reconciliation', () => {
  it('settles a line with an item larger than it and keeps the rest of the item open', () => {
    // a 100 line against a 150 invoice: the line clears and 50 stay open on the invoice
    const answer = preview([item(1, 100, 50)], 0)
    expect(settledTotal(answer)).toBe(100)
    expect(leavesSomething(answer)).toBe(false)
    expect(itemsLeftOpen(answer).map(open => [open.id, open.open_residual])).toEqual([[1, 50]])
  })

  it('takes 96 and then 4 of 96 and 40 against 100, the 40 staying open for 36', () => {
    const answer = preview([item(1, 96, 0), item(2, 4, 36)], 0)
    expect(settledTotal(answer)).toBe(100)
    expect(leavesSomething(answer)).toBe(false)
    expect(itemsLeftOpen(answer).map(open => open.id)).toEqual([2])
  })

  it('asks for an account when only the company currency is left, as with a bank rate other than the table\'s', () => {
    // 420 SAR paid as 100 USD against a 410 SAR item: nothing is left in USD, 10 SAR are
    expect(leavesSomething({ left: 0, left_company: 10 })).toBe(true)
    expect(leavesSomething({ left: 4, left_company: 16.4 })).toBe(true)
    expect(leavesSomething({ left: 0.004, left_company: -0.001 })).toBe(false)
  })

  it('offers only an account when the company currency alone is left, since no rule can clear it', () => {
    expect(leavesCompanyMoneyOnly({ left: 0, left_company: 10 })).toBe(true)
    expect(leavesCompanyMoneyOnly({ left: 4, left_company: 16.4 })).toBe(false)
    expect(leavesCompanyMoneyOnly({ left: 0, left_company: 0 })).toBe(false)
  })

  it('asks the preview without the write-off label, which changes nothing it computes', () => {
    expect(previewBody({ move_line_ids: [1], account_id: 9, label: 'فرق' })).toEqual({ move_line_ids: [1], account_id: 9 })
    expect(previewBody({ reconcile_model_id: 4 })).toEqual({ reconcile_model_id: 4 })
    expect(previewBody(null)).toBeNull()
  })

  it('names the item refused for coming after the line is settled, and no other refusal', () => {
    expect(refusedItemId(new ApiError(422, 'invalid', 'x', 'move_line_ids', { move_line_id: 7 }))).toBe(7)
    expect(refusedItemId(new ApiError(422, 'invalid', 'x', 'move_line_ids'))).toBeNull()
    expect(refusedItemId(new ApiError(422, 'not_balanced', 'x', 'reconcile_model_id', { move_line_id: 7 }))).toBeNull()
    expect(refusedItemId(null)).toBeNull()
  })

  it('tells a vendor withholding refusal of an item from an item ticked after the line is settled', () => {
    const withholding = new ApiError(422, 'withholding_required', 'x', 'move_line_ids', { move_line_id: 9, invoice_ids: [4] })
    expect(refusedItemId(withholding)).toBe(9)
    expect(refusedForWithholding(withholding)).toBe(true)
    expect(refusedForWithholding(new ApiError(422, 'invalid', 'x', 'move_line_ids', { move_line_id: 7 }))).toBe(false)
    expect(refusedForWithholding(new ApiError(422, 'withholding_bill_first', 'x', 'reconcile_model_id', { partner_ids: [3] }))).toBe(false)
  })
})

describe('the currency of a reconciliation', () => {
  it('is the currency the line was paid in, else the journal\'s', () => {
    expect(lineCurrency({ foreign_currency: 'USD' }, { currency: 'SAR' })).toBe('USD')
    expect(lineCurrency({ foreign_currency: null }, { currency: 'USD' })).toBe('USD')
  })

  it('marks an item in another currency than the line\'s', () => {
    expect(inOtherCurrency({ currency: 'EUR' }, 'USD')).toBe(true)
    expect(inOtherCurrency({ currency: 'USD' }, 'USD')).toBe(false)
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

  it('sends only the items when nothing is left, even if an account was picked', () => {
    expect(buildReconcileBody([1, 2], false, account(9, 'x'))).toEqual({ move_line_ids: [1, 2] })
  })

  it('adds the account and its label while something is left', () => {
    expect(buildReconcileBody([1], true, account(9, ' فرق عملة '))).toEqual({ move_line_ids: [1], account_id: 9, label: 'فرق عملة' })
    expect(buildReconcileBody([1], true, account(9, ' '))).toEqual({ move_line_ids: [1], account_id: 9 })
    expect(buildReconcileBody([], true, account(9))).toEqual({ account_id: 9 })
  })

  it('books the leftover with a rule alone, never with the account or label next to it', () => {
    expect(buildReconcileBody([1], true, rule(4, 9))).toEqual({ move_line_ids: [1], reconcile_model_id: 4 })
    expect(buildReconcileBody([], true, rule(4))).toEqual({ reconcile_model_id: 4 })
    expect(buildReconcileBody([1], false, rule(4))).toEqual({ move_line_ids: [1] })
  })

  it('refuses a leftover without a rule when the rule mode is chosen', () => {
    expect(buildReconcileBody([1], true, rule(null, 9))).toBeNull()
  })

  it('refuses a leftover without an account and an empty choice', () => {
    expect(buildReconcileBody([1], true, none)).toBeNull()
    expect(buildReconcileBody([], false, none)).toBeNull()
  })
})
