import type { HrCustodyState, HrExpenseClaimState, HrExpenseLine, HrExpenseLineWrite } from '@liwan/contracts'
import { isolateLtr } from '@liwan/ui/app/utils/formatDate'
import type { StatusBadgeEntry } from '@liwan/ui/app/utils/statusBadge'
import { ApiError } from '../composables/useApi'
import { formatCurrency } from './formatCurrency'
import { parseMoneyInput } from './moneyInput'

const CLAIM_STATE_TONE: Record<HrExpenseClaimState, StatusBadgeEntry['tone']> = {
  draft: 'neutral',
  submitted: 'warning',
  approved: 'info',
  refused: 'destructive',
  cancelled: 'neutral',
  posted: 'success',
  paid: 'success',
}

/** A claim's state: waiting for a decision warning, approved info, posted and paid success, refused destructive. */
export function hrExpenseClaimBadge(state: HrExpenseClaimState): StatusBadgeEntry {
  return { tone: CLAIM_STATE_TONE[state], labelKey: `hrExpenses.state.${state}` }
}

const CUSTODY_STATE_TONE: Record<HrCustodyState, StatusBadgeEntry['tone']> = {
  draft: 'neutral',
  issued: 'info',
  closed: 'success',
  cancelled: 'neutral',
}

export function hrCustodyBadge(state: HrCustodyState): StatusBadgeEntry {
  return { tone: CUSTODY_STATE_TONE[state], labelKey: `hrExpenses.custody.state.${state}` }
}

/** An amount in the company currency with Latin digits, kept in order inside right-to-left text. */
export function formatExpenseAmount(amount: number, currency: string, locale: string): string {
  return isolateLtr(formatCurrency(amount, currency, locale))
}

/** The sum of amounts, added in whole hundredths so that no float drift reaches the total. */
export function sumExpenseAmounts(amounts: readonly number[]): number {
  return amounts.reduce((minor, amount) => minor + Math.round(amount * 100), 0) / 100
}

/** One line of the claim form as the user typed it: the amount stays text until it is checked. */
export interface ExpenseLineDraft {
  /** A stable key for the row, so removing a line keeps the others' typing. */
  key: string
  /** Present for a line the server already holds; a PATCH updates it, and a line left out is deleted. */
  id?: number
  date: string | null
  categoryId: string | undefined
  description: string
  merchant: string
  amount: string
}

export type ExpenseLineField = 'date' | 'category' | 'description' | 'amount'

let lineKeys = 0
const nextLineKey = () => `line-${++lineKeys}`

export function newExpenseLineDraft(date: string | null): ExpenseLineDraft {
  return { key: nextLineKey(), date, categoryId: undefined, description: '', merchant: '', amount: '' }
}

export function expenseLineDrafts(lines: readonly HrExpenseLine[]): ExpenseLineDraft[] {
  return lines.map(line => ({
    key: nextLineKey(),
    id: line.id,
    date: line.date,
    categoryId: String(line.category.id),
    description: line.description,
    merchant: line.merchant ?? '',
    amount: String(line.amount),
  }))
}

const DESCRIPTION_MAX = 500
const MERCHANT_MAX = 200

/** The lines a write sends, and for every draft the fields that cannot be sent as typed. */
export function checkExpenseLines(drafts: readonly ExpenseLineDraft[]): { lines: HrExpenseLineWrite[]; problems: Partial<Record<ExpenseLineField, true>>[] } {
  const problems = drafts.map((draft) => {
    const found: Partial<Record<ExpenseLineField, true>> = {}
    const amount = parseMoneyInput(draft.amount, 2)
    if (!draft.date) found.date = true
    if (!draft.categoryId) found.category = true
    if (!draft.description.trim() || draft.description.trim().length > DESCRIPTION_MAX) found.description = true
    if (!amount.ok || amount.value <= 0) found.amount = true
    return found
  })
  const lines = problems.some(found => Object.keys(found).length > 0) ? [] : drafts.map((draft): HrExpenseLineWrite => ({
    ...(draft.id ? { id: draft.id } : {}),
    date: draft.date!,
    category_id: Number(draft.categoryId),
    description: draft.description.trim(),
    merchant: draft.merchant.trim().slice(0, MERCHANT_MAX) || null,
    amount: (parseMoneyInput(draft.amount, 2) as { value: number }).value,
  }))
  return { lines, problems }
}

/** The total of the lines that already hold a valid amount, for the running total under the line table. */
export function draftExpenseTotal(drafts: readonly ExpenseLineDraft[]): number {
  return sumExpenseAmounts(drafts.flatMap((draft) => {
    const amount = parseMoneyInput(draft.amount, 2)
    return amount.ok ? [amount.value] : []
  }))
}

type Translate = (key: string) => string
type Exists = (key: string) => boolean

/** The text of a refusal: the locale entry of its code when there is one, else the server's own message, else the generic one. */
export function hrExpenseErrorMessage(error: unknown, t: Translate, te: Exists): string {
  if (!(error instanceof ApiError)) return t('errors.generic')
  const key = `hrExpenses.errors.${error.code}`
  return te(key) ? t(key) : error.message || t('errors.generic')
}
