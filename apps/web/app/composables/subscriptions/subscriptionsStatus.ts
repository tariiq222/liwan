import type { SubscriptionCharge, SubscriptionDeliveryState, SubscriptionStatus } from '@liwan/contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'

/** The badge tone of where a subscription stands: founding is informational, ended is final. */
export const SUBSCRIPTION_STATUS_TONE: Record<SubscriptionStatus, StatusTone> = {
  founding: 'info',
  active: 'success',
  suspended: 'warning',
  ended: 'destructive',
}

/** The badge tone of how the customer's workspace was handed over. */
export const SUBSCRIPTION_DELIVERY_TONE: Record<SubscriptionDeliveryState, StatusTone> = {
  pending: 'info',
  delivered: 'success',
  failed: 'destructive',
}

/** The delivery reasons the screens word for the seller; any other is shown inside the general sentence. */
export const SUBSCRIPTION_DELIVERY_REASONS = [
  'awaiting_workspace', 'workspace_slug_unavailable', 'workspace_slug_invalid', 'customer_has_workspace', 'company_name_invalid',
  'admin_login_invalid', 'admin_login_is_team', 'country_unsupported', 'catalog_missing', 'founding_failed',
  'unmapped_product_code', 'configuration_refused', 'delivery_failed', 'founding_execution_aborted',
] as const

/** A delivery reason code in words; a code the screens do not word is shown inside the general sentence. */
export function deliveryReasonLabel(t: (key: string, params?: Record<string, string>) => string, code: string): string {
  const known = SUBSCRIPTION_DELIVERY_REASONS.find(value => value === code)
  return known ? t(`subscriptions.delivery.reasons.${known}`) : t('subscriptions.delivery.reasons.unknown', { code })
}

/** Where a charge stands, in the order the sentence reads: refunded, settled, invoiced, then only planned. */
export type ChargeStanding = 'refunded' | 'paid' | 'manual' | 'free' | 'invoiced' | 'planned'

export function chargeStanding(charge: Pick<SubscriptionCharge, 'refunded_on' | 'settlement' | 'invoice_id'>): ChargeStanding {
  if (charge.refunded_on) return 'refunded'
  if (charge.settlement) return charge.settlement
  return charge.invoice_id ? 'invoiced' : 'planned'
}

export const CHARGE_STANDING_TONE: Record<ChargeStanding, StatusTone> = {
  refunded: 'warning',
  paid: 'success',
  manual: 'primary',
  free: 'neutral',
  invoiced: 'info',
  planned: 'neutral',
}
