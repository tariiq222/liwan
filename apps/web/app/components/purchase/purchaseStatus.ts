import type { PurchaseApprovalState, PurchaseBillingStatus, PurchaseOrderState, PurchaseReceiptState, PurchaseReceiptStatus } from '@liwan/contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'

export const PURCHASE_STATE_TONE: Record<PurchaseOrderState, StatusTone> = {
  draft: 'neutral',
  pending_approval: 'warning',
  approved: 'info',
  confirmed: 'success',
  cancelled: 'destructive',
}

export const PURCHASE_RECEIPT_TONE: Record<PurchaseReceiptStatus, StatusTone> = {
  none: 'neutral',
  pending: 'info',
  partial: 'warning',
  full: 'success',
}

export const PURCHASE_BILLING_TONE: Record<PurchaseBillingStatus, StatusTone> = {
  none: 'neutral',
  to_bill: 'info',
  billed: 'success',
}

export const PURCHASE_RECEIPT_STATE_TONE: Record<PurchaseReceiptState, StatusTone> = {
  expected: 'info',
  received: 'success',
  cancelled: 'destructive',
}

export const PURCHASE_APPROVAL_TONE: Record<PurchaseApprovalState, StatusTone> = {
  draft: 'neutral',
  pending: 'warning',
  returned: 'warning',
  rejected: 'destructive',
  withdrawn: 'neutral',
  done: 'success',
}
