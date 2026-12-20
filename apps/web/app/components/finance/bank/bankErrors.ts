/** API error codes the bank pages explain in the user's language; any other code shows the server's own message. */
const CODE_KEYS = {
  not_balanced: 'notBalanced',
  invalid_state: 'invalidState',
  period_locked: 'periodLocked',
  invalid_rows: 'invalidRows',
  duplicate_lines: 'duplicateLines',
  balance_mismatch: 'balanceMismatch',
  account_mismatch: 'accountMismatch',
  has_reconciliations: 'hasReconciliations',
  withholding_required: 'withholdingRequired',
  withholding_bill_first: 'withholdingBillFirst',
  withholding_registration_required: 'withholdingRegistrationRequired',
  withholding_payment_reallocation: 'withholdingPaymentReallocation',
  rules_disabled: 'rulesDisabled',
  rule_inactive: 'ruleInactive',
  conflict: 'conflict',
  exchange_config_missing: 'exchangeConfigMissing',
  module_disabled: 'moduleDisabled',
  time_spent: 'timeSpent',
} as const

export function bankErrorKey(code: string): string | null {
  const key = (CODE_KEYS as Record<string, string>)[code]
  return key ? `financeBank.errors.${key}` : null
}

/**
 * The same for a decision on a rule's proposal: a refusal that names a proposal that is gone (422 `invalid`, the rule was edited
 * or archived since the page was read) is explained too; the page has already been refreshed.
 */
export function proposalErrorKey(code: string): string | null {
  return bankErrorKey(code) ?? (code === 'invalid' ? 'financeBank.errors.proposalStale' : null)
}
