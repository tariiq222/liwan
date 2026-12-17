import { FINANCE_CREDIT_LIMIT_MAX } from '@liwan/contracts'

/** Why a typed credit-limit amount cannot be read. */
export type CreditLimitAmountIssue = 'required' | 'invalid' | 'tooLarge'

/** The typed credit-limit amount as a number, or the reason it cannot be read. Zero is valid and means no ceiling. */
export function parseCreditLimitInput(text: string): number | CreditLimitAmountIssue {
  const trimmed = text.trim()
  if (!trimmed) return 'required'
  if (!/^\d+(?:\.\d+)?$/.test(trimmed)) return 'invalid'
  const amount = Number(trimmed)
  if (!Number.isFinite(amount) || amount < 0) return 'invalid'
  if (amount > FINANCE_CREDIT_LIMIT_MAX) return 'tooLarge'
  return amount
}

/** The editor's plain decimal text for a saved amount (no grouping or trailing zeros; the server already rounded it). */
export function formatCreditLimitInput(value: number): string {
  return Number.isFinite(value) ? String(value) : '0'
}
