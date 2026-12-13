import { z } from 'zod'
import { TelephonyRefSchema } from './shared'

const Frequency = z.enum(['daily', 'weekly', 'monthly'])
const Time = z.string().regex(/^(?:[01]\d|2[0-3]):[0-5]\d$/)
const Timezone = z.string().min(1).max(80).refine(value => {
  try { new Intl.DateTimeFormat('en', { timeZone: value }); return true } catch { return false }
}, 'Use an IANA timezone')
const RecipientIds = z.array(z.number().int().positive()).min(1).max(20)
  .refine(value => new Set(value).size === value.length, 'Recipients must be distinct')

/** Full body for both create and edit. Recipients are authorized internal user ids, never addresses. */
export const TelephonyReportScheduleWriteSchema = z.strictObject({
  name: z.string().trim().min(1).max(80),
  frequency: Frequency,
  time: Time,
  timezone: Timezone,
  queueId: z.number().int().positive().nullable(),
  recipientIds: RecipientIds,
  active: z.boolean(),
})
export const TelephonyReportScheduleSchema = z.strictObject({
  id: z.number().int().positive(),
  name: z.string().min(1).max(80),
  frequency: Frequency,
  time: Time,
  timezone: Timezone,
  queue: TelephonyRefSchema.nullable(),
  recipients: z.array(TelephonyRefSchema).max(20),
  active: z.boolean(),
  nextRunAt: z.iso.datetime().nullable(),
  lastRunAt: z.iso.datetime().nullable(),
  lastStatus: z.enum(['never', 'queued', 'partial', 'skipped', 'failed']),
})
export const TelephonyReportScheduleListSchema = z.strictObject({ items: z.array(TelephonyReportScheduleSchema), total: z.number().int().nonnegative() })
export const TelephonyReportRecipientListSchema = z.strictObject({ items: z.array(TelephonyRefSchema), total: z.number().int().nonnegative() })
export const TelephonyReportScheduleDeleteSchema = z.strictObject({ id: z.number().int().positive(), deleted: z.literal(true) })
export type TelephonyReportSchedule = z.infer<typeof TelephonyReportScheduleSchema>
export type TelephonyReportScheduleWrite = z.infer<typeof TelephonyReportScheduleWriteSchema>
export type TelephonyReportScheduleList = z.infer<typeof TelephonyReportScheduleListSchema>
export type TelephonyReportRecipientList = z.infer<typeof TelephonyReportRecipientListSchema>
