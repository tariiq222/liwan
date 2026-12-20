import type { ProcessChangeField, ProcessChanges, ProcessLogItem } from '@liwan/commercial-contracts'
import { formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { keyLabel, sar } from './vendorCommercial'
import { LIMIT_FIELD } from './vendorAgreements'
import { formatAgreedStorage, STORAGE_LIMIT_KEY } from './storage'
import { formatBusinessDate, formatBusinessDateTime } from './vendorTime'
import { formatFileSize } from './vendorTransfers'

type Translate = (key: string, named?: Record<string, unknown>) => string
type Exists = (key: string) => boolean

/** The facts a step may show, in reading order. Record ids other than the replacement invoice are technical and never listed. */
const SHOWN: readonly ProcessChangeField[] = ['amount_minor', 'value_date', 'due_at', 'trial_ends_at', 'size_bytes', 'review_state', 'payment_state', 'invoice_status', 'subscription_state', 'end_cause',
  'agreement_version', 'agreement_status', 'recurring_minor', 'setup_fee_minor', 'users', 'storage_mb', 'extra_branches', 'app_count', 'ai_allowance_units', 'trial_days', 'trial_number', 'starts_on', 'limit_key', 'limit_used', 'limit_agreed']
const STATE_FIELDS: readonly ProcessChangeField[] = ['review_state', 'payment_state', 'invoice_status', 'subscription_state', 'end_cause', 'agreement_status']
const MONEY_FIELDS: readonly ProcessChangeField[] = ['amount_minor', 'recurring_minor', 'setup_fee_minor']
const LIMIT_AMOUNT_FIELDS: readonly ProcessChangeField[] = ['limit_used', 'limit_agreed']
const DAY_FIELDS: readonly ProcessChangeField[] = ['value_date', 'trial_ends_at', 'starts_on']

export type ChangeRow = { field: ProcessChangeField; labelKey: string; text: string }

/** One value as the vendor reads it: money in riyals, days and instants on the Riyadh clock, sizes in KB or MB, states in words. */
function formatValue(field: ProcessChangeField, value: number | string, locale: string, t: Translate, exists: Exists, limitKey: unknown): string {
  if (MONEY_FIELDS.includes(field) && typeof value === 'number') return formatCommercialMoney(sar(value), locale)
  if (field === 'size_bytes' && typeof value === 'number') return formatFileSize(value, locale)
  if (typeof value === 'number' && (field === 'storage_mb' || (LIMIT_AMOUNT_FIELDS.includes(field) && limitKey === STORAGE_LIMIT_KEY))) return formatAgreedStorage(value)
  if (field === 'limit_key') {
    const limit = LIMIT_FIELD[String(value)]
    return limit ? t(`vendor.processLog.fields.${limit}`) : keyLabel(String(value), t, exists)
  }
  if (DAY_FIELDS.includes(field)) return formatBusinessDate(String(value))
  if (field === 'due_at') return formatBusinessDateTime(String(value))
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
  const limitKey = changes.limit_key?.to
  return SHOWN.flatMap((field) => {
    const change = changes[field]
    if (!change || change.to === null) return []
    if (step === 'invoice.voided' && field === 'amount_minor' && change.to === 0 && change.from !== null) {
      return [{ field, labelKey: 'vendor.processLog.fields.amount_written_off', text: formatValue(field, change.from, locale, t, exists, limitKey) }]
    }
    const to = formatValue(field, change.to, locale, t, exists, limitKey)
    const text = change.from === null ? to : t('vendor.processLog.change', { from: formatValue(field, change.from, locale, t, exists, limitKey), to })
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
