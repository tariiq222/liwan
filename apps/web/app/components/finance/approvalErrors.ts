import type { FinanceApprovalStatus } from '@liwan/contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'

/** Approval/segregation API error codes shared across Finance invoices, entries and payments. */
const APPROVAL_ERROR_CODES = new Set([
  'approval_required',
  'approval_frozen',
  'approval_stale',
  'segregation_violation',
  'approved_invoice_too_old',
  'payment_intent_stale',
  'execution_failed',
  'conflict',
])

export function financeApprovalErrorKey(code: string): string | null {
  return APPROVAL_ERROR_CODES.has(code) ? `finance.approval.errors.${code}` : null
}

export const FINANCE_APPROVAL_STATUS_TONE: Record<FinanceApprovalStatus, StatusTone> = {
  not_required: 'neutral',
  not_submitted: 'neutral',
  pending: 'info',
  approved: 'success',
  rejected: 'destructive',
  withdrawn: 'warning',
}

export const FINANCE_APPROVAL_STEP_TONE: Record<'waiting' | 'pending' | 'approved' | 'rejected' | 'cancel' | 'skipped', StatusTone> = {
  waiting: 'neutral',
  pending: 'info',
  approved: 'success',
  rejected: 'destructive',
  cancel: 'neutral',
  skipped: 'neutral',
}
