import { BUSINESS_TIME_ZONE, lastServiceDay } from '@liwan/commercial-contracts'
import { formatDate, formatDateTime } from '@liwan/ui/app/utils/formatDate'

export { BUSINESS_TIME_ZONE }

/** dd/MM/yyyy for an instant on the Riyadh clock; a plain YYYY-MM-DD calendar day is shown as it is. */
export const formatBusinessDate = (value: string | number | Date | null | undefined): string => formatDate(value, BUSINESS_TIME_ZONE)

/** The last day of service before this end, as the agreement's flow names it: the day before a renewal that is cancelled or a deletion at midnight. */
export const formatLastServiceDay = (end: string | null | undefined): string => (end ? formatBusinessDate(lastServiceDay(end)) : '')

/** dd/MM/yyyy HH:mm for an instant, on the Riyadh clock. */
export const formatBusinessDateTime = (value: string | number | Date | null | undefined): string => formatDateTime(value, BUSINESS_TIME_ZONE)
