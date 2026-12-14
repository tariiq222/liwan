import { FinanceClosingBlockerCodeSchema, type FinanceClosingBlocker, type FinanceFiscalYear } from '@liwan/contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import { financeErrorMessage } from '../financeErrors'
import { queryPositiveInt } from '../../../utils/routeQuery'

export const CLOSING_PATH = '/settings/apps/finance'
export const CLOSING_HASH = '#closing'

export const FISCAL_YEAR_STATE_TONE: Record<FinanceFiscalYear['state'], StatusTone> = {
  open: 'warning',
  locked: 'info',
  closed: 'success',
}

const BLOCKER_CODES: readonly string[] = FinanceClosingBlockerCodeSchema.options
const ERROR_CODES = ['already_closed', 'period_locked'] as const

/** The year named by `?year=` when it is one of the open years; only an open year has a closing preview. */
export function selectedOpenYear(query: unknown, years: readonly FinanceFiscalYear[]): number | null {
  const year = queryPositiveInt(query)
  return year !== null && years.some(item => item.year === year && item.state === 'open') ? year : null
}

export function blockerKey(code: string): string {
  return `financeGovernance.closing.blockers.${code}`
}

/** The counts a blocker reports in `details`: the draft entries and the unposted depreciation lines; 0 when absent. */
function blockerParams(details: Record<string, unknown> | undefined): { drafts: number, count: number } {
  const read = (key: string): number => {
    const value = details?.[key]
    return typeof value === 'number' ? value : 0
  }
  return { drafts: read('drafts'), count: read('count') }
}

/** The Arabic sentence of a blocker; the counts the server reports in `details` fill the drafts and depreciation sentences. */
export function blockerText(blocker: FinanceClosingBlocker, t: (key: string, params?: Record<string, unknown>) => string): string {
  return t(blockerKey(blocker.code), blockerParams(blocker.details))
}

/** The message to show for a failed close: the user's language for a known code, else the server's own text. */
export function closingErrorMessage(cause: unknown, t: (key: string, params?: Record<string, unknown>) => string): string {
  return financeErrorMessage(cause, closingErrorKey, t, error => BLOCKER_CODES.includes(error.code)
    ? blockerParams(error.details)
    : undefined)
}

function closingErrorKey(code: string): string | null {
  if (BLOCKER_CODES.includes(code)) return blockerKey(code)
  return (ERROR_CODES as readonly string[]).includes(code) ? `financeGovernance.closing.errors.${code}` : null
}
