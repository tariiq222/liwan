import { z } from 'zod'
import { HrRefSchema } from './ref'
import { HrShiftAttendanceSchema, HrWorkCalendarSchema } from './workSchedule'
export { HrShiftAttendanceSchema } from './workSchedule'

/** The shifts area (`/api/v1/hr/shifts`), over the OCA hr_employee_calendar_planning engine. */
const isoDate = z.iso.date()
const nonEmptyTrimmedName = z.string().trim().min(1)
const requirePatchField = (value: object) => Object.keys(value).length > 0
const hour = z.number().min(0).max(24)
/** The stripe colour of a schedule in the weekly grid; `none` draws no stripe. */
export const HrShiftColorSchema = z.enum(['none', 'ink', 'teal', 'amber', 'olive', 'blue'])

export const HrShiftScheduleSchema = HrWorkCalendarSchema.extend({ is_default: z.boolean(), color: HrShiftColorSchema }).strict()

export const HrShiftScheduleListSchema = z.object({
  items: z.array(HrShiftScheduleSchema),
  total: z.number().int().nonnegative(),
}).strict()

export const HrShiftScheduleCreateSchema = z.object({
  name: nonEmptyTrimmedName,
  tz: z.string(),
  two_weeks: z.literal(false).optional(),
  attendances: z.array(HrShiftAttendanceSchema).min(1),
  color: HrShiftColorSchema.optional(),
}).strict()

export const HrShiftSchedulePatchSchema = z.object({
  name: nonEmptyTrimmedName.optional(),
  tz: z.string().optional(),
  // The set replaces the schedule's lines; an empty set is refused.
  attendances: z.array(HrShiftAttendanceSchema).min(1).optional(),
  color: HrShiftColorSchema.optional(),
}).strict().refine(requirePatchField, { message: 'At least one field is required' })

export const HrShiftAssignmentSchema = z.object({
  id: z.number().int().positive(),
  employee: HrRefSchema,
  schedule: HrRefSchema,
  date_start: isoDate.nullable(),
  date_end: isoDate.nullable(),
}).strict()

export const HrShiftAssignmentListSchema = z.object({
  items: z.array(HrShiftAssignmentSchema),
  total: z.number().int().nonnegative(),
}).strict()

export const HrShiftAssignmentCreateSchema = z.object({
  employee_id: z.number().int().positive(),
  schedule_id: z.number().int().positive(),
  date_start: isoDate.optional(),
  date_end: isoDate.optional(),
}).strict().refine(
  value => !value.date_start || !value.date_end || value.date_start <= value.date_end,
  { message: 'date_end is before date_start', path: ['date_end'] },
)

export const HrShiftAssignmentPatchSchema = z.object({
  schedule_id: z.number().int().positive().optional(),
  date_start: isoDate.nullable().optional(),
  date_end: isoDate.nullable().optional(),
}).strict().refine(requirePatchField, { message: 'At least one field is required' })

export type HrShiftColor = z.infer<typeof HrShiftColorSchema>
export type HrShiftAttendance = z.infer<typeof HrShiftAttendanceSchema>
export type HrShiftSchedule = z.infer<typeof HrShiftScheduleSchema>
export type HrShiftScheduleList = z.infer<typeof HrShiftScheduleListSchema>
export type HrShiftScheduleCreate = z.infer<typeof HrShiftScheduleCreateSchema>
export type HrShiftSchedulePatch = z.infer<typeof HrShiftSchedulePatchSchema>
export type HrShiftAssignment = z.infer<typeof HrShiftAssignmentSchema>
export type HrShiftAssignmentList = z.infer<typeof HrShiftAssignmentListSchema>
export type HrShiftAssignmentCreate = z.infer<typeof HrShiftAssignmentCreateSchema>
export type HrShiftAssignmentPatch = z.infer<typeof HrShiftAssignmentPatchSchema>

export const HrShiftScheduleRefSchema = HrRefSchema.extend({ color: HrShiftColorSchema }).strict()

/** The weekly shift table: seven days from `week_start`, per employee. */
export const HrShiftRosterDaySchema = z.object({
  date: isoDate,
  schedule: HrShiftScheduleRefSchema.nullable(),
  shifts: z.array(z.object({
    hour_from: hour,
    hour_to: hour,
    day_period: z.enum(['morning', 'lunch', 'afternoon', 'full_day']),
  }).strict()),
}).strict()

export const HrShiftWeekSchema = z.object({
  employee: HrRefSchema,
  job_title: z.string(),
  week_hours: z.number().nonnegative(),
  days: z.array(HrShiftRosterDaySchema).length(7),
}).strict()

export const HrShiftRosterSchema = z.object({
  week_start: isoDate,
  items: z.array(HrShiftWeekSchema),
  total: z.number().int().nonnegative(),
}).strict()

export const HrShiftMyWeekSchema = HrShiftWeekSchema.extend({ week_start: isoDate }).strict()

export const HrShiftWeekSetSchema = z.object({
  employee_id: z.number().int().positive(),
  schedule_id: z.number().int().positive(),
  week_start: isoDate,
}).strict()

export type HrShiftRosterDay = z.infer<typeof HrShiftRosterDaySchema>
export type HrShiftWeek = z.infer<typeof HrShiftWeekSchema>
export type HrShiftRoster = z.infer<typeof HrShiftRosterSchema>
export type HrShiftMyWeek = z.infer<typeof HrShiftMyWeekSchema>
export type HrShiftWeekSet = z.infer<typeof HrShiftWeekSetSchema>

/** A change someone asks the shift managers for: they apply it with a schedule of their choice, or reject it with a reason. Until then the requester, and nobody else, may withdraw it (`can_withdraw`). */
export const HrShiftRequestSchema = z.object({
  id: z.number().int().positive(),
  employee: HrRefSchema,
  requested_by: HrRefSchema,
  date_start: isoDate,
  date_end: isoDate.nullable(),
  note: z.string(),
  state: z.enum(['pending', 'applied', 'rejected', 'withdrawn']),
  rejection_reason: z.string().nullable(),
  decided_by: HrRefSchema.nullable(),
  decided_at: z.string().nullable(),
  assignment_id: z.number().int().positive().nullable(),
  schedule: HrRefSchema.nullable(),
  can_withdraw: z.boolean(),
  created_at: z.string(),
}).strict()

export const HrShiftRequestListSchema = z.object({
  items: z.array(HrShiftRequestSchema),
  total: z.number().int().nonnegative(),
}).strict()

export const HrShiftRequestApplySchema = z.object({ schedule_id: z.number().int().positive() }).strict()

export const HrShiftRequestRejectSchema = z.object({ reason: z.string().trim().min(1).max(1000) }).strict()

export type HrShiftRequest = z.infer<typeof HrShiftRequestSchema>
export type HrShiftRequestList = z.infer<typeof HrShiftRequestListSchema>
export type HrShiftRequestApply = z.infer<typeof HrShiftRequestApplySchema>
export type HrShiftRequestReject = z.infer<typeof HrShiftRequestRejectSchema>

/** Calendar-day reference of the current company. `today` is resolved by the server. */
export const HrShiftSettingsSchema = z.object({
  day_reference: z.enum(['company', 'user']),
  company_timezone: z.string().min(1),
  effective_timezone: z.string().min(1),
  today: isoDate,
  revision: z.number().int().nonnegative(),
}).strict()

export const HrShiftSettingsPatchSchema = z.object({
  day_reference: z.enum(['company', 'user']),
  revision: z.number().int().nonnegative(),
}).strict()
export type HrShiftSettings = z.infer<typeof HrShiftSettingsSchema>
export type HrShiftSettingsPatch = z.infer<typeof HrShiftSettingsPatchSchema>
