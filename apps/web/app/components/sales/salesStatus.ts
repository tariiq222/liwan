import type { SalesDeliveryStatus, SalesOrderListItem } from '@liwan/contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'

export const SALES_STATE_TONE: Record<SalesOrderListItem['state'], StatusTone> = {
  draft: 'neutral',
  sent: 'info',
  confirmed: 'success',
  cancelled: 'destructive',
}

/** The badge tone of where the goods of an order stand with their deliveries. */
export const DELIVERY_STATUS_TONE: Record<SalesDeliveryStatus, StatusTone> = { none: 'neutral', to_create: 'info', waiting: 'warning', partial: 'warning', delivered: 'success' }
