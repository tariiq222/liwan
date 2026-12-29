import { z } from 'zod'
import { HrRefSchema } from './ref'
const hour = z.number().min(0).max(24)

export const HrShiftAttendanceSchema = z.object({
  dayofweek: z.enum(['0', '1', '2', '3', '4', '5', '6']),
  day_period: z.enum(['morning', 'lunch', 'afternoon', 'full_day']),
  hour_from: hour,
  hour_to: hour,
  week_type: z.enum(['0', '1']).nullable(),
}).strict()

export const HrWorkCalendarSchema = z.object({
  id: z.number().int().positive(),
  name: z.string(),
  tz: z.string(),
  two_weeks: z.boolean(),
  hours_per_week: z.number().nonnegative(),
  active: z.boolean(),
  attendances: z.array(HrShiftAttendanceSchema),
}).strict()

/** The company default calendar, owned by base HR rather than the shifts module. */
export const HrWorkScheduleSchema = z.object({
  default_schedule: HrWorkCalendarSchema.nullable(),
  choices: z.array(HrRefSchema),
  other_schedule_employee_count: z.number().int().nonnegative(),
}).strict()

export const HrWorkSchedulePatchSchema = z.object({
  default_schedule_id: z.number().int().positive(),
  name: z.string().trim().min(1).optional(),
  tz: z.string().min(1).optional(),
  attendances: z.array(HrShiftAttendanceSchema).min(1).optional(),
}).strict().refine(value => Object.keys(value).some(key => key !== 'default_schedule_id'), { message: 'At least one field is required' })

export const HrWorkScheduleDefaultSchema = z.object({
  default_schedule_id: z.number().int().positive(),
}).strict()

export type HrWorkSchedule = z.infer<typeof HrWorkScheduleSchema>
export type HrWorkSchedulePatch = z.infer<typeof HrWorkSchedulePatchSchema>
export type HrWorkScheduleDefault = z.infer<typeof HrWorkScheduleDefaultSchema>
