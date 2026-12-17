import { describe, expect, it } from 'vitest'
import { ApiError } from '../../useApi'
import { financeSetupKey, financeSetupScopeKey } from '../useFinanceSetup'
import {
  FINANCE_FISCAL_LOCK_FIELDS,
  financeExpectedContextHeaders,
  financeFiscalDelta,
  financeFiscalDraftFromValues,
  financeFiscalErrorKey,
  financeFiscalFieldError,
  financeFiscalIssues,
  financeFiscalSaveMessage,
  financeHardLockIssue,
  financeToday,
  financeSetupScopeToken,
  isFinanceCalendarDate,
  isFinanceContextChanged,
  sameFinanceSetupScope,
  type FinanceFiscalDraft,
  type FinanceSetupScope,
} from '../financeFiscalSetup'

const VALUES = {
  fiscalyear_last_day: 31,
  fiscalyear_last_month: 12,
  fiscalyear_lock_date: '2026-06-30' as string | null,
  tax_lock_date: null as string | null,
  sale_lock_date: null as string | null,
  purchase_lock_date: null as string | null,
  hard_lock_date: '2026-01-01' as string | null,
  transfer_account: null as { id: number; name: string } | null,
  currency_exchange_journal: null as { id: number; name: string } | null,
  income_currency_exchange_account: null as { id: number; name: string } | null,
  expense_currency_exchange_account: null as { id: number; name: string } | null,
}

const baseline = () => financeFiscalDraftFromValues(VALUES)
const draftWith = (changes: Partial<FinanceFiscalDraft>) => ({ ...baseline(), ...changes })
const codes = (draft: FinanceFiscalDraft) => financeFiscalIssues(draft, baseline()).map(issue => `${issue.field}:${issue.code}`)

const t = (key: string) => `t:${key}`
const scope = (overrides: Partial<FinanceSetupScope> = {}): FinanceSetupScope => ({ userId: 7, companyId: 3, epoch: 4, ...overrides })

describe('the fiscal draft and its delta', () => {
  it('starts from the saved values, without the hard lock', () => {
    expect(baseline()).toEqual({
      fiscalyear_last_day: '31', fiscalyear_last_month: '12', transfer_account_id: null,
      fiscalyear_lock_date: '2026-06-30', tax_lock_date: null, sale_lock_date: null, purchase_lock_date: null,
      currency_exchange_journal_id: null, income_currency_exchange_account_id: null, expense_currency_exchange_account_id: null,
    })
    expect(financeFiscalDelta(baseline(), baseline())).toBeNull()
  })

  it('sends the changed fields only', () => {
    expect(financeFiscalDelta(draftWith({ fiscalyear_last_day: '30', fiscalyear_last_month: '6' }), baseline()))
      .toEqual({ fiscalyear_last_day: 30, fiscalyear_last_month: 6 })
    expect(financeFiscalDelta(draftWith({ tax_lock_date: '2026-07-31' }), baseline())).toEqual({ tax_lock_date: '2026-07-31' })
    expect(financeFiscalDelta(draftWith({ fiscalyear_lock_date: '2026-07-31' }), baseline()))
      .toEqual({ fiscalyear_lock_date: '2026-07-31' })
    expect(financeFiscalDelta(draftWith({ fiscalyear_last_day: '30', tax_lock_date: '2026-07-31' }), baseline()))
      .toEqual({ fiscalyear_last_day: 30, tax_lock_date: '2026-07-31' })
  })
})

describe('the transfer account', () => {
  const withAccount = () => financeFiscalDraftFromValues({ ...VALUES, transfer_account: { id: 7, name: '100001 Liquidity Transfer' } })

  it('is read from the saved setting and sent only when it changed', () => {
    expect(withAccount().transfer_account_id).toBe(7)
    expect(financeFiscalDelta(withAccount(), withAccount())).toBeNull()
    expect(financeFiscalDelta({ ...baseline(), transfer_account_id: 9 }, baseline())).toEqual({ transfer_account_id: 9 })
    expect(financeFiscalDelta({ ...withAccount(), transfer_account_id: 9 }, withAccount())).toEqual({ transfer_account_id: 9 })
  })

  it('travels with the other changed fields', () => {
    expect(financeFiscalDelta({ ...baseline(), transfer_account_id: 9, tax_lock_date: '2026-07-31' }, baseline()))
      .toEqual({ tax_lock_date: '2026-07-31', transfer_account_id: 9 })
  })

  it('cannot be cleared once set, because the server takes a replacement and never none', () => {
    const cleared = { ...withAccount(), transfer_account_id: null }
    expect(financeFiscalIssues(cleared, withAccount())).toEqual([{ field: 'transfer_account_id', code: 'transferAccountCannotClear' }])
    expect(financeFiscalDelta(cleared, withAccount())).toBeNull()
    expect(financeFiscalIssues(baseline(), baseline())).toEqual([])
  })
})

describe('the exchange setup fields', () => {
  const withExchange = () => financeFiscalDraftFromValues({
    ...VALUES,
    currency_exchange_journal: { id: 5, name: 'MISC' },
    income_currency_exchange_account: { id: 11, name: 'Gain' },
    expense_currency_exchange_account: { id: 12, name: 'Loss' },
  })

  it('are read from the saved setup and sent only when they changed', () => {
    expect(withExchange().currency_exchange_journal_id).toBe(5)
    expect(withExchange().income_currency_exchange_account_id).toBe(11)
    expect(withExchange().expense_currency_exchange_account_id).toBe(12)
    expect(financeFiscalDelta(withExchange(), withExchange())).toBeNull()
    expect(financeFiscalDelta({ ...baseline(), currency_exchange_journal_id: 5 }, baseline())).toEqual({ currency_exchange_journal_id: 5 })
    expect(financeFiscalDelta({ ...withExchange(), income_currency_exchange_account_id: 13 }, withExchange()))
      .toEqual({ income_currency_exchange_account_id: 13 })
  })

  it('can be cleared and travel with the other changed fields', () => {
    expect(financeFiscalIssues({ ...withExchange(), expense_currency_exchange_account_id: null }, withExchange())).toEqual([])
    expect(financeFiscalDelta({ ...withExchange(), expense_currency_exchange_account_id: null }, withExchange()))
      .toEqual({ expense_currency_exchange_account_id: null })
    expect(financeFiscalDelta({ ...withExchange(), currency_exchange_journal_id: null, tax_lock_date: '2026-07-31' }, withExchange()))
      .toEqual({ tax_lock_date: '2026-07-31', currency_exchange_journal_id: null })
    expect(financeFiscalDelta(baseline(), withExchange()))
      .toEqual({ currency_exchange_journal_id: null, income_currency_exchange_account_id: null, expense_currency_exchange_account_id: null })
  })
})

describe('the rules a draft must satisfy before anything is sent', () => {
  it.each([
    ['', 'fiscalyear_last_day:invalidDay'],
    ['0', 'fiscalyear_last_day:invalidDay'],
    ['32', 'fiscalyear_last_day:invalidDay'],
    ['01', 'fiscalyear_last_day:invalidDay'],
    ['+1', 'fiscalyear_last_day:invalidDay'],
    ['3a', 'fiscalyear_last_day:invalidDay'],
    ['1.0', 'fiscalyear_last_day:invalidDay'],
    [' ', 'fiscalyear_last_day:invalidDay'],
  ])('refuses the day %o', (day, expected) => {
    expect(codes(draftWith({ fiscalyear_last_day: day }))).toContain(expected)
    expect(financeFiscalDelta(draftWith({ fiscalyear_last_day: day }), baseline())).toBeNull()
  })

  it.each([['', 'invalidMonth'], ['0', 'invalidMonth'], ['13', 'invalidMonth'], ['012', 'invalidMonth']])(
    'refuses the month %o',
    (month, code) => {
      expect(codes(draftWith({ fiscalyear_last_month: month }))).toContain(`fiscalyear_last_month:${code}`)
    },
  )

  it('refuses a year end that the calendar does not have instead of clamping it', () => {
    expect(codes(draftWith({ fiscalyear_last_day: '31', fiscalyear_last_month: '2' }))).toContain('fiscalyear_last_day:invalidYearEnd')
    expect(codes(draftWith({ fiscalyear_last_day: '30', fiscalyear_last_month: '2' }))).toContain('fiscalyear_last_day:invalidYearEnd')
    expect(codes(draftWith({ fiscalyear_last_day: '29', fiscalyear_last_month: '2' }))).toEqual([])
    expect(codes(draftWith({ fiscalyear_last_day: '31', fiscalyear_last_month: '4' }))).toContain('fiscalyear_last_day:invalidYearEnd')
    expect(financeFiscalDelta(draftWith({ fiscalyear_last_day: '31', fiscalyear_last_month: '2' }), baseline())).toBeNull()
  })

  it('keeps the hard lock out of everything the editor can build', () => {
    expect(FINANCE_FISCAL_LOCK_FIELDS).not.toContain('hard_lock_date')
    expect(Object.keys(financeFiscalDelta(draftWith({ fiscalyear_lock_date: '2026-07-31' }), baseline())!))
      .toEqual(['fiscalyear_lock_date'])
  })

  it('lets a saved soft lock be cleared or moved earlier, and sends the change', () => {
    expect(codes(draftWith({ fiscalyear_lock_date: null }))).toEqual([])
    expect(codes(draftWith({ fiscalyear_lock_date: '2026-06-29' }))).toEqual([])
    expect(financeFiscalDelta(draftWith({ fiscalyear_lock_date: null }), baseline())).toEqual({ fiscalyear_lock_date: null })
    expect(financeFiscalDelta(draftWith({ fiscalyear_lock_date: '2026-05-31' }), baseline())).toEqual({ fiscalyear_lock_date: '2026-05-31' })
  })

  it('accepts setting a lock that was empty', () => {
    expect(codes(draftWith({ sale_lock_date: '2026-03-01' }))).toEqual([])
    expect(financeFiscalDelta(draftWith({ sale_lock_date: '2026-03-01' }), baseline())).toEqual({ sale_lock_date: '2026-03-01' })
  })

  it('refuses a lock date the calendar does not have', () => {
    expect(codes(draftWith({ tax_lock_date: '2026-02-31' }))).toContain('tax_lock_date:invalidLockDate')
    expect(codes(draftWith({ tax_lock_date: '2026-2-1' }))).toContain('tax_lock_date:invalidLockDate')
    expect(financeFiscalDelta(draftWith({ tax_lock_date: '2026-02-31' }), baseline())).toBeNull()
  })

  it('reads a real calendar date and a leap day', () => {
    expect(isFinanceCalendarDate('2024-02-29')).toBe(true)
    expect(isFinanceCalendarDate('2023-02-29')).toBe(false)
    expect(isFinanceCalendarDate('2026-02-31')).toBe(false)
    expect(isFinanceCalendarDate('2026-04-31')).toBe(false)
    expect(isFinanceCalendarDate('2026-12-31')).toBe(true)
    expect(isFinanceCalendarDate('2026-1-1')).toBe(false)
  })
})

describe('the hard lock date', () => {
  const TODAY = '2026-11-10'

  it('is a real day, no later than today and no earlier than the saved hard lock', () => {
    expect(financeHardLockIssue('2026-02-31', null, TODAY)).toBe('invalidLockDate')
    expect(financeHardLockIssue('2026-11-11', null, TODAY)).toBe('hardLockFuture')
    expect(financeHardLockIssue('2026-03-30', '2026-03-31', TODAY)).toBe('hardLockEarlier')
    expect(financeHardLockIssue('2026-03-31', '2026-03-31', TODAY)).toBeNull()
    expect(financeHardLockIssue('2026-04-30', '2026-03-31', TODAY)).toBeNull()
    expect(financeHardLockIssue(TODAY, null, TODAY)).toBeNull()
  })

  it('reads today in the local calendar', () => {
    expect(financeToday(new Date(2026, 0, 5, 23, 59))).toBe('2026-01-05')
    expect(financeToday(new Date(2026, 10, 10, 0, 1))).toBe('2026-11-10')
  })

  it('maps the draft refusal and the hard lock refusal to messages of their own', () => {
    expect(financeFiscalErrorKey('draft_entries_in_period')).toBe('finance.setup.fiscal.errors.draft_entries_in_period')
    expect(financeFiscalSaveMessage(new ApiError(422, 'lock_date_loosening', 'server text', 'hard_lock_date'), t))
      .toBe('t:finance.setup.fiscal.errors.lock_date_loosening')
  })
})

describe('the messages a refusal becomes', () => {
  it('translates the refusal codes the card knows', () => {
    expect(financeFiscalErrorKey('fiscal_year_has_posted_entries')).toBe('finance.setup.fiscal.errors.fiscal_year_has_posted_entries')
    expect(financeFiscalErrorKey('lock_date_loosening')).toBe('finance.setup.fiscal.errors.lock_date_loosening')
    expect(financeFiscalErrorKey('request_context_changed')).toBe('finance.setup.fiscal.errors.request_context_changed')
    expect(financeFiscalErrorKey('unknown_refusal')).toBeNull()
    expect(financeFiscalSaveMessage(new ApiError(422, 'fiscal_year_has_posted_entries', 'server text'), t))
      .toBe('t:finance.setup.fiscal.errors.fiscal_year_has_posted_entries')
  })

  it.each(['unposted_depreciation', 'draft_assets_in_period'])('words %s with the count, in the card and under its field', (code) => {
    const counted = (key: string, params?: Record<string, unknown>) => `${key}:${JSON.stringify(params)}`
    const refusal = new ApiError(422, code, 'server text', 'fiscalyear_lock_date', { count: 2 })
    const expected = `finance.setup.fiscal.errors.${code}:{"count":2}`
    expect(financeFiscalErrorKey(code)).toBe(`finance.setup.fiscal.errors.${code}`)
    expect(financeFiscalSaveMessage(refusal, counted)).toBe(expected)
    expect(financeFiscalFieldError(refusal, 'fiscalyear_lock_date', counted)).toBe(expected)
  })

  it('keeps the server text for a code it does not know and never claims success', () => {
    expect(financeFiscalSaveMessage(new ApiError(422, 'unknown_refusal', 'server text'), t)).toBe('server text')
    expect(financeFiscalSaveMessage({ status: 0, message: 'socket hang up' }, t)).toBe('t:errors.saveUncertain')
    expect(financeFiscalSaveMessage(new Error('boom'), t)).toBe('t:errors.generic')
  })

  it('shows a server refusal under the field it named', () => {
    const refusal = new ApiError(422, 'lock_date_loosening', 'server text', 'sale_lock_date')
    expect(financeFiscalFieldError(refusal, 'sale_lock_date', t)).toBe('t:finance.setup.fiscal.errors.lock_date_loosening')
    expect(financeFiscalFieldError(refusal, 'tax_lock_date', t)).toBeUndefined()
    expect(financeFiscalFieldError(new Error('boom'), 'sale_lock_date', t)).toBeUndefined()
  })

  it('separates a changed context from a malformed one', () => {
    expect(isFinanceContextChanged(new ApiError(409, 'request_context_changed', 'x'))).toBe(true)
    expect(isFinanceContextChanged(new ApiError(422, 'invalid_request_context', 'x'))).toBe(false)
    expect(isFinanceContextChanged(new Error('boom'))).toBe(false)
  })
})

describe('the identity a setup screen answers for', () => {
  it('is the user, the company and the observed epoch together', () => {
    expect(financeSetupScopeToken(scope())).toBe('7:3:4')
    expect(sameFinanceSetupScope(scope(), scope())).toBe(true)
    expect(sameFinanceSetupScope(scope(), scope({ epoch: 5 }))).toBe(false)
    expect(sameFinanceSetupScope(scope(), scope({ companyId: 9 }))).toBe(false)
    expect(sameFinanceSetupScope(scope(), scope({ userId: 8 }))).toBe(false)
    expect(sameFinanceSetupScope(scope(), null)).toBe(false)
    expect(sameFinanceSetupScope(null, null)).toBe(false)
  })

  it('states the expected context as canonical decimals, never as a target', () => {
    expect(financeExpectedContextHeaders(scope())).toEqual({
      'X-Liwan-Expected-User-Id': '7',
      'X-Liwan-Expected-Company-Id': '3',
    })
    expect(financeExpectedContextHeaders({ userId: 9007199254740991, companyId: 1, epoch: 0 }))
      .toEqual({ 'X-Liwan-Expected-User-Id': '9007199254740991', 'X-Liwan-Expected-Company-Id': '1' })
  })

  it('keeps the setup cache under the shared prefix with one leaf per identity', () => {
    expect(financeSetupScopeKey(scope()).slice(0, 2)).toEqual(financeSetupKey)
    expect(financeSetupScopeKey(scope())).toEqual([...financeSetupKey, 'scope', '7:3:4'])
    expect(financeSetupScopeKey(scope({ epoch: 5 }))).not.toEqual(financeSetupScopeKey(scope()))
    expect(financeSetupScopeKey(null)).toEqual([...financeSetupKey, 'scope', 'none'])
  })
})
