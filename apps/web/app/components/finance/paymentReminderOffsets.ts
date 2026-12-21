import {
  FINANCE_PAYMENT_REMINDER_MAX_COUNT,
  FINANCE_PAYMENT_REMINDER_OFFSET_MAX,
  FINANCE_PAYMENT_REMINDER_OFFSET_MIN,
  FinancePaymentReminderOffsetsSchema,
  type FinanceSettings,
  type FinanceSettingsPatch,
} from '@liwan/contracts'

/** Why the typed reminder schedule cannot be saved. */
export type ReminderOffsetIssue = 'required' | 'invalid' | 'range' | 'count'

/** The typed day offsets (null while a row is empty) as the saved list: unique, ascending, validated by the contract. */
export function readReminderOffsets(draft: ReadonlyArray<number | null>): number[] | ReminderOffsetIssue {
  if (draft.some(value => value === null || value === undefined)) return 'required'
  const values = draft as number[]
  if (values.some(value => !Number.isInteger(value))) return 'invalid'
  if (values.some(value => value < FINANCE_PAYMENT_REMINDER_OFFSET_MIN || value > FINANCE_PAYMENT_REMINDER_OFFSET_MAX)) return 'range'
  const offsets = [...new Set(values)].sort((a, b) => a - b)
  if (offsets.length < 1 || offsets.length > FINANCE_PAYMENT_REMINDER_MAX_COUNT) return 'count'
  return FinancePaymentReminderOffsetsSchema.safeParse(offsets).success ? offsets : 'invalid'
}

/** Whether an offset falls before, on or after the invoice due date. */
export function reminderOffsetKind(offset: number): 'before' | 'onDue' | 'after' {
  return offset < 0 ? 'before' : offset === 0 ? 'onDue' : 'after'
}

export function sameOffsets(a: ReadonlyArray<number>, b: ReadonlyArray<number>): boolean {
  return a.length === b.length && a.every((value, index) => value === b[index])
}

/** One patch carrying both reminder keys, or null when neither differs from the saved settings. */
export function paymentRemindersPatch(settings: FinanceSettings, enabled: boolean, offsets: number[]): FinanceSettingsPatch | null {
  if (enabled === settings.payment_reminders_enabled && sameOffsets(offsets, settings.payment_reminder_offsets)) return null
  return {
    payment_reminders_enabled: enabled,
    payment_reminder_offsets: offsets,
    revision: settings.revision,
    effective_source_revision: settings.effective_source_revision,
  }
}
