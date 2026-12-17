import type { FinancePartnerCreditLimit, FinancePartnerCreditLimitPatch } from '@liwan/contracts'
import { ApiError } from '../../composables/useApi'
import { formatCreditLimitInput, parseCreditLimitInput, type CreditLimitAmountIssue } from './creditLimitAmount'

/** The credit-limit editor of one partner as typed: follow the company fallback, or set a custom ceiling. */
export interface PartnerCreditLimitDraft {
  mode: 'default' | 'custom'
  amount: string
}

export type PartnerCreditLimitIssue = CreditLimitAmountIssue | 'sameAsDefault'
const ISSUE_KEYS: Record<PartnerCreditLimitIssue, string> = {
  required: 'finance.partners.creditLimit.errors.required',
  invalid: 'finance.partners.creditLimit.errors.invalid',
  tooLarge: 'finance.partners.creditLimit.errors.tooLarge',
  sameAsDefault: 'finance.partners.creditLimit.errors.sameAsDefault',
}

/** The locale key of a draft issue the editor shows under the amount field. */
export function creditLimitIssueKey(issue: PartnerCreditLimitIssue): string {
  return ISSUE_KEYS[issue]
}

export function creditLimitDraftFromRecord(record: FinancePartnerCreditLimit): PartnerCreditLimitDraft {
  return {
    mode: record.use_partner_credit_limit ? 'custom' : 'default',
    amount: formatCreditLimitInput(record.use_partner_credit_limit ? record.credit_limit : record.account_default_credit_limit),
  }
}

/** What stops the draft from being sent; null when it may be saved. The default option has no amount to validate. */
export function creditLimitDraftIssue(draft: PartnerCreditLimitDraft, record: FinancePartnerCreditLimit): PartnerCreditLimitIssue | null {
  if (draft.mode === 'default') return null
  const amount = parseCreditLimitInput(draft.amount)
  if (typeof amount === 'string') return amount
  return amount === record.account_default_credit_limit ? 'sameAsDefault' : null
}

/** Whether saving would change the configured limit. */
export function creditLimitDraftDirty(draft: PartnerCreditLimitDraft, record: FinancePartnerCreditLimit): boolean {
  if (draft.mode === 'default') return record.use_partner_credit_limit
  if (!record.use_partner_credit_limit) return true
  const amount = parseCreditLimitInput(draft.amount)
  return typeof amount === 'string' || amount !== record.credit_limit
}

/** The strict discriminated PATCH body at the values the screen read, or null while the draft is not a valid change. */
export function buildCreditLimitPatch(draft: PartnerCreditLimitDraft, record: FinancePartnerCreditLimit): FinancePartnerCreditLimitPatch | null {
  if (draft.mode === 'default') {
    return {
      expected_credit_limit: record.credit_limit,
      expected_default_credit_limit: record.account_default_credit_limit,
      use_partner_credit_limit: false,
    }
  }
  const amount = parseCreditLimitInput(draft.amount)
  if (typeof amount === 'string' || amount === record.account_default_credit_limit) return null
  return {
    expected_credit_limit: record.credit_limit,
    expected_default_credit_limit: record.account_default_credit_limit,
    use_partner_credit_limit: true,
    credit_limit: amount,
  }
}

/** A stale credit limit (`409 conflict`) keeps the draft and offers to reload the current values. */
export function isCreditLimitConflict(cause: unknown): boolean {
  return cause instanceof ApiError && cause.status === 409 && cause.code === 'conflict'
}

export interface PartnerCreditLimitFailure {
  /** The editor field the server named, if any. */
  field: 'credit_limit' | null
  /** The i18n key of the message to show: never the server's English text. */
  key: string
}

/** What a failed credit-limit call means for the editor: the field it names and the message key, whatever the cause. */
export function partnerCreditLimitFailure(cause: unknown): PartnerCreditLimitFailure {
  if (!(cause instanceof ApiError)) return { field: null, key: 'errors.generic' }
  if (cause.status === 0) return { field: null, key: 'errors.saveUncertain' }
  if (cause.status === 403) return { field: null, key: 'finance.partners.creditLimit.errors.forbidden' }
  if (cause.status === 404) return { field: null, key: 'finance.partners.creditLimit.errors.notFound' }
  if (cause.status === 409) return { field: null, key: 'finance.partners.creditLimit.errors.conflict' }
  if (cause.status === 422 && cause.field === 'credit_limit') {
    return { field: 'credit_limit', key: 'finance.partners.creditLimit.errors.amountInvalid' }
  }
  return { field: null, key: 'errors.generic' }
}
