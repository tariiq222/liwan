import type { FinanceSetup, FinanceSetupFiscalInput } from '@liwan/contracts'
import { ApiError, EXPECTED_COMPANY_HEADER } from '../useApi'
import { saveErrorMessage } from '../../utils/formFeedback'

/**
 * The fiscal-year editor of the finance setup card: the draft it holds, the delta it may send and the
 * messages its refusals become. Kept free of Nuxt imports so the rules below are unit tested directly.
 */

export type FinanceFiscalValues = FinanceSetup['fiscal']

/** The locks this editor moves in either direction. The hard lock is irreversible and has its own confirmed action. */
export const FINANCE_FISCAL_LOCK_FIELDS = [
  'fiscalyear_lock_date', 'tax_lock_date', 'sale_lock_date', 'purchase_lock_date',
] as const
export type FinanceFiscalLockField = typeof FINANCE_FISCAL_LOCK_FIELDS[number]
/** The exchange journal and the gain and loss accounts a currency revaluation and CE's exchange differences post to. Each may be cleared. */
export const FINANCE_EXCHANGE_FIELDS = [
  'currency_exchange_journal_id', 'income_currency_exchange_account_id', 'expense_currency_exchange_account_id',
] as const
export type FinanceExchangeField = typeof FINANCE_EXCHANGE_FIELDS[number]
export type FinanceFiscalField = 'fiscalyear_last_day' | 'fiscalyear_last_month' | FinanceFiscalLockField | 'transfer_account_id' | FinanceExchangeField

/**
 * The draft holds the year end as the text the user typed, so an empty or half-typed value is visible
 * instead of being silently coerced, the locks as calendar dates or null when the field was cleared, and the transfer
 * account and the exchange records as the chosen id or null while none is set.
 */
export type FinanceFiscalDraft = {
  fiscalyear_last_day: string
  fiscalyear_last_month: string
  transfer_account_id: number | null
} & Record<FinanceFiscalLockField, string | null> & Record<FinanceExchangeField, number | null>

export type FinanceFiscalIssueCode =
  | 'invalidDay' | 'invalidMonth' | 'invalidYearEnd' | 'invalidLockDate' | 'transferAccountCannotClear'
export type FinanceFiscalIssue = { field: FinanceFiscalField; code: FinanceFiscalIssueCode }

/** The identity a setup screen was read for: the signed-in user, their current company and the observed identity generation. */
export type FinanceSetupScope = { userId: number; companyId: number; epoch: number }

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/
const POSITIVE_INTEGER = /^[1-9][0-9]?$/
// A leap year so 29 February is a usable fiscal year end instead of being clamped away.
const REFERENCE_YEAR = 2000

const FISCAL_ERROR_KEYS: Record<string, string> = {
  fiscal_year_has_posted_entries: 'finance.setup.fiscal.errors.fiscal_year_has_posted_entries',
  lock_date_loosening: 'finance.setup.fiscal.errors.lock_date_loosening',
  draft_entries_in_period: 'finance.setup.fiscal.errors.draft_entries_in_period',
  unreconciled_bank_lines: 'finance.setup.fiscal.errors.unreconciled_bank_lines',
  unposted_depreciation: 'finance.setup.fiscal.errors.unposted_depreciation',
  draft_assets_in_period: 'finance.setup.fiscal.errors.draft_assets_in_period',
  fx_reversal_pending: 'finance.setup.fiscal.errors.fx_reversal_pending',
  fx_revaluation_stale: 'finance.setup.fiscal.errors.fx_revaluation_stale',
  invalid_request_context: 'finance.setup.fiscal.errors.invalid_request_context',
  request_context_changed: 'finance.setup.fiscal.errors.request_context_changed',
}

type Translate = (key: string, params?: Record<string, unknown>) => string

function daysInMonth(month: number): number {
  return new Date(Date.UTC(REFERENCE_YEAR, month, 0)).getUTCDate()
}

/** A real calendar date in ISO form; `2026-02-31` and `2026-1-1` are not. */
export function isFinanceCalendarDate(value: string): boolean {
  if (!ISO_DATE.test(value)) return false
  const year = Number(value.slice(0, 4))
  const month = Number(value.slice(5, 7))
  const day = Number(value.slice(8, 10))
  if (month < 1 || month > 12 || day < 1) return false
  return day <= new Date(Date.UTC(year, month, 0)).getUTCDate()
}

export type FinanceHardLockIssueCode = 'invalidLockDate' | 'hardLockEarlier' | 'hardLockFuture'

/** Why a hard lock date cannot be sent, or null: it must be a real day, no later than today (the lock cannot be
 * taken back, so a typo in the future would close the books for good) and no earlier than the saved hard lock. */
export function financeHardLockIssue(value: string, current: string | null, today: string): FinanceHardLockIssueCode | null {
  if (!isFinanceCalendarDate(value)) return 'invalidLockDate'
  if (value > today) return 'hardLockFuture'
  if (current && value < current) return 'hardLockEarlier'
  return null
}

/** Today in the browser's calendar, as the `YYYY-MM-DD` the API speaks. */
export function financeToday(now: Date = new Date()): string {
  const month = String(now.getMonth() + 1).padStart(2, '0')
  const day = String(now.getDate()).padStart(2, '0')
  return `${now.getFullYear()}-${month}-${day}`
}

export function financeFiscalDraftFromValues(values: FinanceFiscalValues): FinanceFiscalDraft {
  const draft = {
    fiscalyear_last_day: String(values.fiscalyear_last_day),
    fiscalyear_last_month: String(values.fiscalyear_last_month),
    transfer_account_id: values.transfer_account?.id ?? null,
    currency_exchange_journal_id: values.currency_exchange_journal?.id ?? null,
    income_currency_exchange_account_id: values.income_currency_exchange_account?.id ?? null,
    expense_currency_exchange_account_id: values.expense_currency_exchange_account?.id ?? null,
  } as FinanceFiscalDraft
  for (const field of FINANCE_FISCAL_LOCK_FIELDS) draft[field] = values[field]
  return draft
}

function readNumber(value: string): number | null {
  if (!POSITIVE_INTEGER.test(value)) return null
  return Number(value)
}

/** Every reason the draft cannot be sent: a malformed day or month, an impossible year end, a malformed lock
 * date, or a saved transfer account that was cleared (the server takes a replacement, never none). The soft
 * locks may move either way or be cleared. */
export function financeFiscalIssues(draft: FinanceFiscalDraft, baseline: FinanceFiscalDraft): FinanceFiscalIssue[] {
  const issues: FinanceFiscalIssue[] = []
  const day = readNumber(draft.fiscalyear_last_day)
  const month = readNumber(draft.fiscalyear_last_month)
  if (day === null || day > 31) issues.push({ field: 'fiscalyear_last_day', code: 'invalidDay' })
  if (month === null || month > 12) issues.push({ field: 'fiscalyear_last_month', code: 'invalidMonth' })
  if (day !== null && month !== null && day <= 31 && month <= 12 && day > daysInMonth(month)) {
    issues.push({ field: 'fiscalyear_last_day', code: 'invalidYearEnd' })
  }
  for (const field of FINANCE_FISCAL_LOCK_FIELDS) {
    const value = draft[field]
    if (value !== null && !isFinanceCalendarDate(value)) issues.push({ field, code: 'invalidLockDate' })
  }
  if (baseline.transfer_account_id !== null && draft.transfer_account_id === null) {
    issues.push({ field: 'transfer_account_id', code: 'transferAccountCannotClear' })
  }
  return issues
}

/** The changed fields only, or null when there is nothing to send: either no change or a draft the
 * editor refuses. Call `financeFiscalIssues` for the reason to show before calling this. */
export function financeFiscalDelta(draft: FinanceFiscalDraft, baseline: FinanceFiscalDraft): FinanceSetupFiscalInput | null {
  if (financeFiscalIssues(draft, baseline).length) return null
  const delta: FinanceSetupFiscalInput = {}
  // The draft holds these as text, so compare the text the baseline holds too: only a real change is sent.
  if (draft.fiscalyear_last_day !== baseline.fiscalyear_last_day) delta.fiscalyear_last_day = Number(draft.fiscalyear_last_day)
  if (draft.fiscalyear_last_month !== baseline.fiscalyear_last_month) delta.fiscalyear_last_month = Number(draft.fiscalyear_last_month)
  for (const field of FINANCE_FISCAL_LOCK_FIELDS) {
    if (draft[field] !== baseline[field]) delta[field] = draft[field]
  }
  // `financeFiscalIssues` refused a cleared account above, so a changed one is always an id.
  if (draft.transfer_account_id !== baseline.transfer_account_id) delta.transfer_account_id = draft.transfer_account_id!
  for (const field of FINANCE_EXCHANGE_FIELDS) {
    if (draft[field] !== baseline[field]) delta[field] = draft[field]
  }
  return Object.keys(delta).length ? delta : null
}

export function financeFiscalErrorKey(code: string): string | null {
  return FISCAL_ERROR_KEYS[code] ?? null
}

/** The user-language text of a known refusal; the line count the server reports in `details` fills the sentences that name it. */
function fiscalErrorText(cause: ApiError, key: string, t: Translate): string {
  return t(key, { count: typeof cause.details?.count === 'number' ? cause.details.count : 0 })
}

/** The precondition refused because this screen's identity is no longer the signed-in one. */
export function isFinanceContextChanged(cause: unknown): boolean {
  return cause instanceof ApiError && cause.code === 'request_context_changed'
}

/** The message for a failed save: the user's language for a code we know, otherwise the server's own
 * refusal, and the uncertain-outcome line for a call that never answered. */
export function financeFiscalSaveMessage(cause: unknown, t: Translate): string {
  if (cause instanceof ApiError) {
    const key = financeFiscalErrorKey(cause.code)
    if (key) return fiscalErrorText(cause, key, t)
  }
  return saveErrorMessage(cause, t('errors.generic'), t('errors.saveUncertain'))
}

/** The message under one field for a server refusal that named it. */
export function financeFiscalFieldError(cause: unknown, field: FinanceFiscalField, t: Translate): string | undefined {
  if (!(cause instanceof ApiError) || cause.field !== field) return undefined
  const key = financeFiscalErrorKey(cause.code)
  return key ? fiscalErrorText(cause, key, t) : cause.message
}

export function financeSetupScopeToken(scope: FinanceSetupScope): string {
  return `${scope.userId}:${scope.companyId}:${scope.epoch}`
}

/** The same user, on the same company, at the same observed generation. Anything else is another screen's state. */
export function sameFinanceSetupScope(left: FinanceSetupScope | null, right: FinanceSetupScope | null): boolean {
  if (!left || !right) return false
  return financeSetupScopeToken(left) === financeSetupScopeToken(right)
}

/** The precondition a fiscal write states: the identity its screen was read for, never a target selector. */
export function financeExpectedContextHeaders(scope: FinanceSetupScope): Record<string, string> {
  return {
    'X-Liwan-Expected-User-Id': String(scope.userId),
    [EXPECTED_COMPANY_HEADER]: String(scope.companyId),
  }
}
