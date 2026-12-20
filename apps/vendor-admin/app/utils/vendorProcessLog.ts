import type { ProcessChangeField, ProcessChanges, ProcessLogItem } from '@liwan/commercial-contracts'
import { formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { sar } from './vendorCommercial'
import { formatBusinessDate, formatBusinessDateTime } from './vendorTime'
import { formatFileSize } from './vendorTransfers'

type Translate = (key: string, named?: Record<string, unknown>) => string
type Exists = (key: string) => boolean

/** The facts a step may show, in reading order. Record ids other than the replacement invoice are technical and never listed. */
const SHOWN: readonly ProcessChangeField[] = ['amount_minor', 'value_date', 'due_at', 'trial_ends_at', 'size_bytes', 'review_state', 'payment_state', 'invoice_status', 'subscription_state', 'end_cause']
const STATE_FIELDS: readonly ProcessChangeField[] = ['review_state', 'payment_state', 'invoice_status', 'subscription_state', 'end_cause']

export type ChangeRow = { field: ProcessChangeField; labelKey: string; text: string }

/** One value as the vendor reads it: money in riyals, days and instants on the Riyadh clock, sizes in KB or MB, states in words. */
function formatValue(field: ProcessChangeField, value: number | string, locale: string, t: Translate, exists: Exists): string {
  if (field === 'amount_minor' && typeof value === 'number') return formatCommercialMoney(sar(value), locale)
  if (field === 'size_bytes' && typeof value === 'number') return formatFileSize(value, locale)
  if (field === 'value_date') return formatBusinessDate(String(value))
  if (field === 'due_at') return formatBusinessDateTime(String(value))
  if (field === 'trial_ends_at') return formatBusinessDate(String(value))
  if (STATE_FIELDS.includes(field)) {
    const key = `vendor.processLog.values.${field}.${value}`
    return exists(key) ? t(key) : String(value)
  }
  return String(value)
}

/**
 * The changed facts of one step as label and text, "from to" when the step had a previous value. A voided invoice writes its amount off (`amount_minor`
 * goes to 0): that reads as the amount written off, not as a change from an amount to nothing.
 */
export function changeRows(changes: ProcessChanges, locale: string, t: Translate, exists: Exists, step?: ProcessLogItem['step']): ChangeRow[] {
  return SHOWN.flatMap((field) => {
    const change = changes[field]
    if (!change || change.to === null) return []
    if (step === 'invoice.voided' && field === 'amount_minor' && change.to === 0 && change.from !== null) {
      return [{ field, labelKey: 'vendor.processLog.fields.amount_written_off', text: formatValue(field, change.from, locale, t, exists) }]
    }
    const to = formatValue(field, change.to, locale, t, exists)
    const text = change.from === null ? to : t('vendor.processLog.change', { from: formatValue(field, change.from, locale, t, exists), to })
    return [{ field, labelKey: `vendor.processLog.fields.${field}`, text }]
  })
}

/** The replacement invoice a step names, the one record id the log links to besides its own invoice and receipt. */
export const replacementInvoiceOf = (item: Pick<ProcessLogItem, 'changes'>): string | null => {
  const id = item.changes.replacement_invoice_id?.to
  return typeof id === 'string' ? id : null
}

export const processStepKey = (step: ProcessLogItem['step']) => `vendor.processLog.steps.${step}`
export const processReasonKey = (reason: ProcessLogItem['reason_code']) => `vendor.processLog.reasons.${reason}`
/** `recorded` and `confirmed` only restate the step ("recorded with a receipt" under "a transfer was recorded"); every other reason says why. */
const RESTATING_REASONS: readonly ProcessLogItem['reason_code'][] = ['recorded', 'confirmed']
export const processReasonShown = (item: Pick<ProcessLogItem, 'reason_code'>): boolean => !RESTATING_REASONS.includes(item.reason_code)
