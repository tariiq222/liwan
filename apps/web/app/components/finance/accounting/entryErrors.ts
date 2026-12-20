import { financeApprovalErrorKey } from '../approvalErrors'

/** API error codes the accounting pages explain in the user's language; any other code shows the server's own message. */
const CODE_KEYS = {
  unbalanced: 'unbalanced',
  has_reconciliations: 'hasReconciliations',
  asset_linked_entry: 'assetLinkedEntry',
  invalid_state: 'invalidState',
  period_locked: 'periodLocked',
  schedule_stop_required: 'scheduleStopRequired',
} as const

export function entryErrorKey(code: string): string | null {
  const key = (CODE_KEYS as Record<string, string>)[code]
  if (key) return `financeAccounting.errors.${key}`
  return financeApprovalErrorKey(code)
}
