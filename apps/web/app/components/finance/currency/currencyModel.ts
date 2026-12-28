import type { CurrencyRateCreate, FinanceCurrency, FinanceCurrencyRate, FxRevaluationPreview, FxRevaluationState } from '@liwan/contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import { ApiError } from '../../../composables/useApi'
import { saveErrorMessage } from '../../../utils/formFeedback'
import { joinList } from '../../../utils/listFormat'
import { queryDay, queryPositiveInt } from '../../../utils/routeQuery'
import type { CurrencyRateListParams } from '../../../composables/finance/useFinanceCurrency'

type Translate = (key: string, params?: Record<string, unknown>) => string

export const CURRENCIES_PATH = '/settings/apps/finance/currencies'
export const FX_REVALUATIONS_PATH = '/finance/accounting/fx-revaluations'
export const FISCAL_SETUP_TO = '/settings/apps/finance?tab=accounts#setup-fiscal'
export const RATE_PAGE_SIZE = 25
export const FX_PAGE_SIZE = 25

export const currencyPath = (code: string) => `${CURRENCIES_PATH}/${code}`
export const fxRevaluationPath = (id: number) => `${FX_REVALUATIONS_PATH}/${id}`
export const entryPath = (id: number) => `/finance/accounting/entries/${id}`

/** A route parameter that names a currency: three upper-case letters, else null (the page answers 404). */
export function routeCurrencyCode(value: unknown): string | null {
  return typeof value === 'string' && /^[A-Z]{3}$/.test(value) ? value : null
}

const RATE = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 6 })

/** A rate with Latin digits and up to six decimals: company units for one foreign unit. */
export function formatRate(value: number): string {
  return RATE.format(value)
}

/** The rate a user typed, or null when it is not a positive decimal number. */
export function parseRate(value: string): number | null {
  const text = value.trim()
  if (!/^\d+(?:\.\d+)?$/.test(text)) return null
  const rate = Number(text)
  return Number.isFinite(rate) && rate > 0 ? rate : null
}

export type RateDraft = { date: string | null; rate: string }
export type RateIssue = 'dateRequired' | 'rateInvalid'

/** Every reason a rate draft cannot be sent; the date is fixed once a rate exists, so an edit checks the rate only. */
export function rateIssues(draft: RateDraft, editing: boolean): Partial<Record<keyof RateDraft, RateIssue>> {
  return {
    ...(!editing && !draft.date ? { date: 'dateRequired' as const } : {}),
    ...(parseRate(draft.rate) === null ? { rate: 'rateInvalid' as const } : {}),
  }
}

export function rateCreateBody(draft: RateDraft): CurrencyRateCreate | null {
  const rate = parseRate(draft.rate)
  return draft.date && rate !== null ? { date: draft.date, rate } : null
}

/** Whether a rate draft differs from what the screen first showed and has not been saved yet. */
export function rateIsDirty(draft: RateDraft, initial: RateDraft, saved: boolean): boolean {
  return !saved && (draft.date !== initial.date || draft.rate !== initial.rate)
}

/** A rate the company may change: global rates (no company) are read-only. */
export const rateEditable = (rate: FinanceCurrencyRate) => rate.company_id !== null

/** The list filter `?active=` read as the server's choice: true, false or null for every currency. */
export function activeFilterOf(value: unknown): boolean | null {
  return value === 'true' ? true : value === 'false' ? false : null
}

/** The currencies a search keeps: the code, name or symbol contains the text, case-insensitively. */
export function filterCurrencies(items: readonly FinanceCurrency[], q: string): FinanceCurrency[] {
  const text = q.trim().toLowerCase()
  if (!text) return [...items]
  return items.filter(item => [item.code, item.name, item.symbol].some(value => value.toLowerCase().includes(text)))
}

export interface RateFilters { dateFrom: string | null; dateTo: string | null; page: number }

export function rateFiltersFromQuery(query: Record<string, unknown>): RateFilters {
  const dateFrom = queryDay(query.date_from)
  const dateTo = queryDay(query.date_to)
  return { dateFrom, dateTo: !dateFrom || !dateTo || dateFrom <= dateTo ? dateTo : null, page: queryPositiveInt(query.page) ?? 1 }
}

export function rateListParams(filters: RateFilters): CurrencyRateListParams {
  return {
    ...(filters.dateFrom ? { date_from: filters.dateFrom } : {}),
    ...(filters.dateTo ? { date_to: filters.dateTo } : {}),
    limit: RATE_PAGE_SIZE,
    offset: (filters.page - 1) * RATE_PAGE_SIZE,
  }
}

export const pageOf = (value: unknown, size: number) => ({ limit: size, offset: ((queryPositiveInt(value) ?? 1) - 1) * size })

/** The last day of the month before `today`, the usual period-end a revaluation is run for. */
export function previousMonthEnd(today: Date = new Date()): string {
  const end = new Date(today.getFullYear(), today.getMonth(), 0)
  return `${end.getFullYear()}-${String(end.getMonth() + 1).padStart(2, '0')}-${String(end.getDate()).padStart(2, '0')}`
}

export const FX_STATE_TONE: Record<FxRevaluationState, StatusTone> = { posted: 'success', cancelled: 'neutral' }

/** The refusals the currency and revaluation screens explain in the user's language. */
const ERROR_CODES = [
  'rate_exists', 'period_locked', 'currency_in_use', 'conflict', 'missing_exchange_rate', 'exchange_config_missing',
  'fx_revaluation_exists', 'fx_revaluation_later_exists', 'fx_revaluation_changed', 'fx_revaluation_managed',
  'module_disabled', 'forbidden',
] as const

/** The setup fields `exchange_config_missing` names in `details.field`; any other field is named by the general sentence. */
const CONFIG_FIELDS = ['currency_exchange_journal_id', 'income_currency_exchange_account_id', 'expense_currency_exchange_account_id'] as const

function detailParams(details: Record<string, unknown> | undefined, field: string | undefined, t: Translate) {
  const currencies = Array.isArray(details?.currencies) ? details.currencies.filter(code => typeof code === 'string') : []
  const named = typeof details?.field === 'string' ? details.field : field
  return {
    currencies: joinList(currencies, t),
    field: named && (CONFIG_FIELDS as readonly string[]).includes(named) ? t(`finance.setup.fiscal.${named}`) : t('financeCurrency.errors.exchangeConfig'),
  }
}

export function currencyErrorKey(code: string): string | null {
  return (ERROR_CODES as readonly string[]).includes(code) ? `financeCurrency.errors.${code}` : null
}

/** The message for a failed currency or revaluation call: the user's language for a known code, else the server's text. */
export function currencyErrorMessage(cause: unknown, t: Translate): string {
  if (cause instanceof ApiError) {
    const key = currencyErrorKey(cause.code)
    return key ? t(key, detailParams(cause.details, cause.field ?? undefined, t)) : cause.message
  }
  return saveErrorMessage(cause, t('errors.generic'), t('errors.saveUncertain'))
}

/** One preview blocker as a sentence: the currencies without a rate, or the missing setup field. */
export function blockerMessage(blocker: FxRevaluationPreview['blockers'][number], t: Translate): string {
  return t(`financeCurrency.errors.${blocker.code}`, detailParams(blocker.details, undefined, t))
}
