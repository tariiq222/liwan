import type { FinanceCurrency, FinanceCurrencyRate, FxRevaluationPreview } from '@liwan/contracts'
import { describe, expect, it } from 'vitest'
import { ApiError } from '../../../../composables/useApi'
import {
  activeFilterOf,
  blockerMessage,
  CURRENCIES_PATH,
  currencyErrorKey,
  currencyErrorMessage,
  currencyPath,
  entryPath,
  filterCurrencies,
  formatRate,
  FX_PAGE_SIZE,
  FX_REVALUATIONS_PATH,
  FX_STATE_TONE,
  fxRevaluationPath,
  pageOf,
  parseRate,
  previousMonthEnd,
  rateCreateBody,
  rateEditable,
  rateFiltersFromQuery,
  rateIsDirty,
  rateIssues,
  rateListParams,
  RATE_PAGE_SIZE,
  routeCurrencyCode,
} from '../currencyModel'

const currency = (overrides: Partial<FinanceCurrency> = {}): FinanceCurrency => ({
  code: 'USD', name: 'US Dollar', symbol: '$', active: true, is_company_currency: false, latest_rate: null, ...overrides,
})
const rate = (overrides: Partial<FinanceCurrencyRate> = {}): FinanceCurrencyRate => ({
  id: 1, date: '2026-11-30', rate: 3.75, company_id: 1, ...overrides,
})

/** Records every translation it is asked for; the list separator is the one value the assertions read back. */
function translator() {
  const calls: Array<{ key: string; params?: Record<string, unknown> }> = []
  const t = (key: string, params?: Record<string, unknown>) => {
    calls.push({ key, params })
    return key === 'app.listSeparator' ? ', ' : key
  }
  return { t, calls }
}

describe('currency routes', () => {
  it('builds the settings and accounting paths of currencies and revaluations', () => {
    expect(CURRENCIES_PATH).toBe('/settings/apps/finance/currencies')
    expect(FX_REVALUATIONS_PATH).toBe('/finance/accounting/fx-revaluations')
    expect(currencyPath('USD')).toBe('/settings/apps/finance/currencies/USD')
    expect(fxRevaluationPath(7)).toBe('/finance/accounting/fx-revaluations/7')
    expect(entryPath(193)).toBe('/finance/accounting/entries/193')
  })

  it('reads a route currency code only from three upper-case letters', () => {
    expect(routeCurrencyCode('USD')).toBe('USD')
    expect(routeCurrencyCode('SAR')).toBe('SAR')
    expect(routeCurrencyCode('usd')).toBeNull()
    expect(routeCurrencyCode('US')).toBeNull()
    expect(routeCurrencyCode('USDT')).toBeNull()
    expect(routeCurrencyCode(['USD'])).toBeNull()
    expect(routeCurrencyCode(undefined)).toBeNull()
  })
})

describe('exchange-rate text', () => {
  it('formats a rate with Latin digits and two to six decimals', () => {
    expect(formatRate(3.75)).toBe('3.75')
    expect(formatRate(3.8)).toBe('3.80')
    expect(formatRate(16000)).toBe('16,000.00')
    expect(formatRate(0.000123)).toBe('0.000123')
    expect(formatRate(0.1234567)).toBe('0.123457')
  })

  it.each([
    ['3.75', 3.75],
    [' 4 ', 4],
    ['0.5', 0.5],
    ['0.000001', 0.000001],
    ['01', 1],
  ])('parses the positive rate %o', (text, expected) => {
    expect(parseRate(text)).toBe(expected)
  })

  it.each(['', '   ', '0', '-1', 'abc', '1,5', '1e3', '.5', '5.', 'Infinity', 'NaN', '+3.5', '1 000'])('refuses the invalid rate %o', (text) => {
    expect(parseRate(text)).toBeNull()
  })
})

describe('a rate draft', () => {
  it('needs a day when creating and a positive rate always', () => {
    expect(rateIssues({ date: null, rate: '3.75' }, false)).toEqual({ date: 'dateRequired' })
    expect(rateIssues({ date: '2026-11-30', rate: '' }, false)).toEqual({ rate: 'rateInvalid' })
    expect(rateIssues({ date: '2026-11-30', rate: 'abc' }, false)).toEqual({ rate: 'rateInvalid' })
    expect(rateIssues({ date: null, rate: '' }, false)).toEqual({ date: 'dateRequired', rate: 'rateInvalid' })
    expect(rateIssues({ date: '2026-11-30', rate: '3.75' }, false)).toEqual({})
  })

  it('keeps the saved day fixed when editing, so only the rate is checked', () => {
    expect(rateIssues({ date: null, rate: '3.8' }, true)).toEqual({})
    expect(rateIssues({ date: '2026-11-30', rate: '0' }, true)).toEqual({ rate: 'rateInvalid' })
  })

  it('builds the create body only from a valid day and rate', () => {
    expect(rateCreateBody({ date: '2026-11-30', rate: ' 3.75 ' })).toEqual({ date: '2026-11-30', rate: 3.75 })
    expect(rateCreateBody({ date: null, rate: '3.75' })).toBeNull()
    expect(rateCreateBody({ date: '2026-11-30', rate: '1,5' })).toBeNull()
  })

  it('lets the company change its own rates and keeps global rates read-only', () => {
    expect(rateEditable(rate({ company_id: 1 }))).toBe(true)
    expect(rateEditable(rate({ company_id: null }))).toBe(false)
  })

  it('is dirty only while the draft differs from the first values and was not saved', () => {
    const initial = { date: '2026-11-30', rate: '3.75' }
    expect(rateIsDirty({ ...initial }, initial, false)).toBe(false)
    expect(rateIsDirty({ ...initial, rate: '3.80' }, initial, false)).toBe(true)
    expect(rateIsDirty({ ...initial, date: '2026-12-01' }, initial, false)).toBe(true)
    expect(rateIsDirty({ ...initial, rate: '3.80' }, initial, true)).toBe(false)
  })
})

describe('currency list filters', () => {
  it('reads the active filter from the route: true, false or all', () => {
    expect(activeFilterOf('true')).toBe(true)
    expect(activeFilterOf('false')).toBe(false)
    expect(activeFilterOf(undefined)).toBeNull()
    expect(activeFilterOf('yes')).toBeNull()
  })

  it('searches the code, name and symbol case-insensitively', () => {
    const rows = [
      currency({ code: 'USD', name: 'US Dollar', symbol: '$' }),
      currency({ code: 'EUR', name: 'Euro', symbol: '€' }),
      currency({ code: 'SAR', name: 'Saudi Riyal', symbol: 'ر.س', is_company_currency: true }),
    ]
    expect(filterCurrencies(rows, '').map(row => row.code)).toEqual(['USD', 'EUR', 'SAR'])
    expect(filterCurrencies(rows, '  usd ').map(row => row.code)).toEqual(['USD'])
    expect(filterCurrencies(rows, 'riyal').map(row => row.code)).toEqual(['SAR'])
    expect(filterCurrencies(rows, '€').map(row => row.code)).toEqual(['EUR'])
    expect(filterCurrencies(rows, 'zzz')).toEqual([])
    expect(filterCurrencies(rows, '')).not.toBe(rows)
  })
})

describe('rate list filters', () => {
  it('reads a day range and page from the route, dropping a reversed range', () => {
    expect(rateFiltersFromQuery({ date_from: '2026-01-01', date_to: '2026-03-31', page: '2' }))
      .toEqual({ dateFrom: '2026-01-01', dateTo: '2026-03-31', page: 2 })
    expect(rateFiltersFromQuery({ date_from: '2026-03-01', date_to: '2026-01-01' }))
      .toEqual({ dateFrom: '2026-03-01', dateTo: null, page: 1 })
    expect(rateFiltersFromQuery({ date_from: '2026-2-1', date_to: 'bad', page: '0' }))
      .toEqual({ dateFrom: null, dateTo: null, page: 1 })
    expect(rateFiltersFromQuery({})).toEqual({ dateFrom: null, dateTo: null, page: 1 })
  })

  it('sends the range and one page to the rates route', () => {
    expect(rateListParams({ dateFrom: '2026-01-01', dateTo: '2026-03-31', page: 3 }))
      .toEqual({ date_from: '2026-01-01', date_to: '2026-03-31', limit: RATE_PAGE_SIZE, offset: 2 * RATE_PAGE_SIZE })
    expect(rateListParams({ dateFrom: null, dateTo: null, page: 1 }))
      .toEqual({ limit: RATE_PAGE_SIZE, offset: 0 })
  })

  it('pages the revaluation lists from the route', () => {
    expect(FX_PAGE_SIZE).toBe(RATE_PAGE_SIZE)
    expect(pageOf(undefined, FX_PAGE_SIZE)).toEqual({ limit: FX_PAGE_SIZE, offset: 0 })
    expect(pageOf('3', FX_PAGE_SIZE)).toEqual({ limit: FX_PAGE_SIZE, offset: 2 * FX_PAGE_SIZE })
    expect(pageOf('2', FX_PAGE_SIZE)).toEqual({ limit: FX_PAGE_SIZE, offset: FX_PAGE_SIZE })
    expect(pageOf('-2', FX_PAGE_SIZE)).toEqual({ limit: FX_PAGE_SIZE, offset: 0 })
  })

  it('suggests the last day of the previous month as the period end', () => {
    expect(previousMonthEnd(new Date(2026, 11, 17))).toBe('2026-11-30')
    expect(previousMonthEnd(new Date(2026, 0, 5))).toBe('2025-12-31')
    expect(previousMonthEnd(new Date(2024, 2, 15))).toBe('2024-02-29')
    expect(previousMonthEnd(new Date(2026, 1, 1))).toBe('2026-01-31')
  })
})

describe('revaluation state tones', () => {
  it('marks a posted run as success and a cancelled run as neutral', () => {
    expect(FX_STATE_TONE).toEqual({ posted: 'success', cancelled: 'neutral' })
  })
})

describe('refusal messages', () => {
  it('names the refusals the currency screens know and leaves the rest to the server', () => {
    expect(currencyErrorKey('rate_exists')).toBe('financeCurrency.errors.rate_exists')
    expect(currencyErrorKey('fx_revaluation_changed')).toBe('financeCurrency.errors.fx_revaluation_changed')
    expect(currencyErrorKey('some_new_code')).toBeNull()
  })

  it('words a known refusal in the user language with its detail parameters', () => {
    const { t, calls } = translator()
    expect(currencyErrorMessage(new ApiError(422, 'missing_exchange_rate', 'server text', undefined, { currencies: ['USD', 'EUR'] }), t))
      .toBe('financeCurrency.errors.missing_exchange_rate')
    expect(calls.at(-1)).toEqual({
      key: 'financeCurrency.errors.missing_exchange_rate',
      params: { currencies: 'USD, EUR', field: 'financeCurrency.errors.exchangeConfig' },
    })
    expect(calls).toContainEqual({ key: 'app.listSeparator', params: undefined })
  })

  it('names the missing exchange setup field, falling back to the general sentence', () => {
    const { t, calls } = translator()
    currencyErrorMessage(new ApiError(422, 'exchange_config_missing', 'server text', undefined, { field: 'currency_exchange_journal_id' }), t)
    expect(calls).toContainEqual({ key: 'finance.setup.fiscal.currency_exchange_journal_id', params: undefined })
    expect(calls.at(-1)).toEqual({
      key: 'financeCurrency.errors.exchange_config_missing',
      params: { currencies: '', field: 'finance.setup.fiscal.currency_exchange_journal_id' },
    })
    calls.length = 0
    currencyErrorMessage(new ApiError(422, 'exchange_config_missing', 'server text', undefined, { field: 'unknown_field' }), t)
    expect(calls.at(-1)?.params?.field).toBe('financeCurrency.errors.exchangeConfig')
    calls.length = 0
    currencyErrorMessage(new ApiError(422, 'exchange_config_missing', 'server text', undefined, {}), t)
    expect(calls.at(-1)?.params?.field).toBe('financeCurrency.errors.exchangeConfig')
  })

  it('keeps the server text for an unknown code and never claims success', () => {
    const { t } = translator()
    expect(currencyErrorMessage(new ApiError(500, 'boom', 'server text'), t)).toBe('server text')
    expect(currencyErrorMessage(new Error('boom'), t)).toBe('errors.generic')
    expect(currencyErrorMessage({ status: 0, message: 'socket hang up' }, t)).toBe('errors.saveUncertain')
  })

  it.each([
    ['missing_exchange_rate', { currencies: ['EUR'] }, 'financeCurrency.errors.missing_exchange_rate', { currencies: 'EUR', field: 'financeCurrency.errors.exchangeConfig' }],
    ['period_locked', {}, 'financeCurrency.errors.period_locked', { currencies: '', field: 'financeCurrency.errors.exchangeConfig' }],
    ['exchange_config_missing', { field: 'expense_currency_exchange_account_id' }, 'financeCurrency.errors.exchange_config_missing', { currencies: '', field: 'finance.setup.fiscal.expense_currency_exchange_account_id' }],
  ] as const)('words the preview blocker %s', (code, details, expectedKey, expectedParams) => {
    const { t, calls } = translator()
    const blocker: FxRevaluationPreview['blockers'][number] = {
      code,
      details: 'currencies' in details ? { currencies: [...details.currencies] } : { ...details },
    }
    expect(blockerMessage(blocker, t)).toBe(expectedKey)
    expect(calls.at(-1)).toEqual({ key: expectedKey, params: expectedParams })
  })
})
