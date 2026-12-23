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
