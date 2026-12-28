import { z } from 'zod'
import {
  QueueCallOrderSchema,
  QueueCountSchema,
  QueueIdSchema,
  QueuePointWordSchema,
  QueueServiceRefSchema,
  QueueTimestampSchema,
  QueueUserRefSchema,
} from './shared'

const name = z.string().trim().min(1)
const prefix = z.string().regex(/^[A-Z]{1,3}$/)
const servicePointWord = z.enum(['inherit', ...QueuePointWordSchema.options])
const bookedRatio = z.number().int().min(1).max(10)
const windowMinutes = z.number().int().min(0).max(120)
const noShowAction = z.enum(['close', 'back_of_line'])
const longWaitMinutes = z.number().int().min(0).max(240)
const weight = z.number().int().min(1).max(100)
const weekday = z.number().int().min(0).max(6)
const fromMinute = z.number().int().min(0).max(1439)
const toMinute = z.number().int().min(1).max(1440)

export const QueueServiceSchema = z.strictObject({
  ...QueueServiceRefSchema.shape,
  sequence: z.number().int(),
  active: z.boolean(),
  point_word: servicePointWord,
  point_word_custom_ar: z.string().nullable(),
  point_word_custom_en: z.string().nullable(),
  call_order: QueueCallOrderSchema,
  booked_ratio: bookedRatio,
  window_before_minutes: windowMinutes,
  window_after_minutes: windowMinutes,
  no_show_action: noShowAction,
  long_wait_minutes: longWaitMinutes,
})

const serviceWrite = z.strictObject({
  name_ar: name,
  name_en: name,
  public_label: name,
  prefix,
  sequence: z.number().int(),
  active: z.boolean(),
  point_word: servicePointWord,
  point_word_custom_ar: name.nullable(),
  point_word_custom_en: name.nullable(),
  call_order: QueueCallOrderSchema,
  booked_ratio: bookedRatio,
  window_before_minutes: windowMinutes,
  window_after_minutes: windowMinutes,
  no_show_action: noShowAction,
  long_wait_minutes: longWaitMinutes,
})

export const QueueServiceCreateSchema = serviceWrite.partial().required({ name_ar: true, name_en: true, public_label: true, prefix: true })
export const QueueServicePatchSchema = serviceWrite.partial()

export const QueuePointSchema = z.strictObject({
  id: QueueIdSchema,
  label: z.string(),
  queue_ids: z.array(QueueIdSchema),
  active: z.boolean(),
  operator: QueueUserRefSchema.nullable(),
  opened_at: QueueTimestampSchema.nullable(),
})

const pointWrite = z.strictObject({
  label: name,
  queue_ids: z.array(QueueIdSchema),
  active: z.boolean(),
})

export const QueuePointCreateSchema = pointWrite.partial().required({ label: true, queue_ids: true })
export const QueuePointPatchSchema = pointWrite.partial()

export const QueuePrioritySchema = z.strictObject({
  id: QueueIdSchema,
  name_ar: z.string(),
  name_en: z.string(),
  weight,
  kiosk_selectable: z.boolean(),
  active: z.boolean(),
})

const priorityWrite = z.strictObject({
  name_ar: name,
  name_en: name,
  weight,
  kiosk_selectable: z.boolean(),
  active: z.boolean(),
})

export const QueuePriorityCreateSchema = priorityWrite.partial().required({ name_ar: true, name_en: true, weight: true })
export const QueuePriorityPatchSchema = priorityWrite.partial()

/** `weekday` 0 is Monday; `queue_id` null is the branch's hours. */
export const QueueHoursSchema = z.strictObject({
  id: QueueIdSchema,
  queue_id: QueueIdSchema.nullable(),
  weekday,
  from_minute: fromMinute,
  to_minute: toMinute,
})

const hoursWrite = z.strictObject({
  queue_id: QueueIdSchema.nullable(),
  weekday,
  from_minute: fromMinute,
  to_minute: toMinute,
})

export const QueueHoursCreateSchema = hoursWrite.partial().required({ weekday: true, from_minute: true, to_minute: true })
export const QueueHoursPatchSchema = hoursWrite.partial()

export const QueueServiceListSchema = z.strictObject({ items: z.array(QueueServiceSchema), total: QueueCountSchema })
export const QueuePointListSchema = z.strictObject({ items: z.array(QueuePointSchema), total: QueueCountSchema })
export const QueuePriorityListSchema = z.strictObject({ items: z.array(QueuePrioritySchema), total: QueueCountSchema })
export const QueueHoursListSchema = z.strictObject({ items: z.array(QueueHoursSchema), total: QueueCountSchema })

export type QueueService = z.infer<typeof QueueServiceSchema>
export type QueueServiceCreate = z.infer<typeof QueueServiceCreateSchema>
export type QueueServicePatch = z.infer<typeof QueueServicePatchSchema>
export type QueueServiceList = z.infer<typeof QueueServiceListSchema>
export type QueuePoint = z.infer<typeof QueuePointSchema>
export type QueuePointCreate = z.infer<typeof QueuePointCreateSchema>
export type QueuePointPatch = z.infer<typeof QueuePointPatchSchema>
export type QueuePointList = z.infer<typeof QueuePointListSchema>
export type QueuePriority = z.infer<typeof QueuePrioritySchema>
export type QueuePriorityCreate = z.infer<typeof QueuePriorityCreateSchema>
export type QueuePriorityPatch = z.infer<typeof QueuePriorityPatchSchema>
export type QueuePriorityList = z.infer<typeof QueuePriorityListSchema>
export type QueueHours = z.infer<typeof QueueHoursSchema>
export type QueueHoursCreate = z.infer<typeof QueueHoursCreateSchema>
export type QueueHoursPatch = z.infer<typeof QueueHoursPatchSchema>
export type QueueHoursList = z.infer<typeof QueueHoursListSchema>
