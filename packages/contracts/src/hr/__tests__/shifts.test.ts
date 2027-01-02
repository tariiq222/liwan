import { describe, expect, it } from 'vitest'
import {
  HrShiftAssignmentCreateSchema,
  HrShiftAssignmentListSchema,
  HrShiftAssignmentPatchSchema,
  HrShiftAssignmentSchema,
  HrShiftAttendanceSchema,
  HrShiftRequestApplySchema,
  HrShiftRequestListSchema,
  HrShiftRequestRejectSchema,
  HrShiftRequestSchema,
  HrShiftScheduleCreateSchema,
  HrShiftScheduleListSchema,
  HrShiftSchedulePatchSchema,
  HrShiftScheduleSchema,
  HrShiftSettingsSchema,
  HrShiftSettingsPatchSchema,
} from '..'

const ATTENDANCE = {
  dayofweek: '0',
  day_period: 'morning',
  hour_from: 8,
  hour_to: 12,
  week_type: null,
}

const SCHEDULE = {
  id: 5,
  name: 'وردية صباحية',
  tz: 'Asia/Riyadh',
  two_weeks: false,
  hours_per_week: 40,
  active: true,
  is_default: false,
  color: 'none',
  attendances: [ATTENDANCE, { ...ATTENDANCE, day_period: 'afternoon', hour_from: 13, hour_to: 17 }],
}

const ASSIGNMENT = {
  id: 9,
  employee: { id: 10, name: 'Noura' },
  schedule: { id: 5, name: 'وردية صباحية' },
  date_start: '2026-11-01',
  date_end: null,
}

describe('HrShiftScheduleSchema', () => {
  it('accepts a schedule with its attendance lines inside a list', () => {
    const parsed = HrShiftScheduleListSchema.parse({ items: [SCHEDULE], total: 1 })
    expect(parsed.items[0]?.attendances).toHaveLength(2)
    expect(parsed.items[0]?.hours_per_week).toBe(40)
  })

  it('accepts a two-week schedule line and an open-ended schedule', () => {
    const twoWeeks = {
      ...SCHEDULE,
      two_weeks: true,
      attendances: [{ ...ATTENDANCE, week_type: '1' }],
    }
    expect(HrShiftScheduleSchema.parse(twoWeeks).attendances[0]?.week_type).toBe('1')
    expect(HrShiftScheduleSchema.parse({ ...SCHEDULE, attendances: [] }).attendances).toEqual([])
  })

  it('rejects an unknown day, period, week type and extra keys', () => {
    expect(() => HrShiftAttendanceSchema.parse({ ...ATTENDANCE, dayofweek: '7' })).toThrow()
    expect(() => HrShiftAttendanceSchema.parse({ ...ATTENDANCE, day_period: 'night' })).toThrow()
    expect(() => HrShiftAttendanceSchema.parse({ ...ATTENDANCE, week_type: '2' })).toThrow()
    expect(() => HrShiftScheduleSchema.parse({ ...SCHEDULE, leave_ids: [1] })).toThrow()
    expect(() => HrShiftScheduleListSchema.parse({ items: [SCHEDULE] })).toThrow()
  })
})

describe('shift writes', () => {
  it('requires at least one attendance on create and refuses two-week creation', () => {
    expect(HrShiftScheduleCreateSchema.parse({ name: 'صباحية', tz: 'Asia/Riyadh', attendances: [ATTENDANCE] }).name).toBe('صباحية')
    expect(() => HrShiftScheduleCreateSchema.parse({ name: 'صباحية', tz: 'Asia/Riyadh', attendances: [] })).toThrow()
    expect(() => HrShiftScheduleCreateSchema.parse({ name: 'صباحية', tz: 'Asia/Riyadh', attendances: [ATTENDANCE], two_weeks: true })).toThrow()
  })

  it('accepts patches that replace the attendances and rejects empty ones', () => {
    expect(HrShiftSchedulePatchSchema.parse({ attendances: [ATTENDANCE] }).attendances).toHaveLength(1)
    expect(() => HrShiftSchedulePatchSchema.parse({})).toThrow()
    expect(() => HrShiftSchedulePatchSchema.parse({ attendances: [] })).toThrow()
  })
})

describe('HrShiftAssignmentSchema', () => {
  it('accepts dated assignments inside the list envelope', () => {
    const closed = { ...ASSIGNMENT, id: 10, date_start: null, date_end: '2026-12-31' }
    const parsed = HrShiftAssignmentListSchema.parse({ items: [ASSIGNMENT, closed], total: 2 })
    expect(parsed.items[0]?.date_end).toBeNull()
    expect(HrShiftAssignmentSchema.parse(closed).date_end).toBe('2026-12-31')
  })

  it('validates creates, their date order and non-empty patches', () => {
    expect(HrShiftAssignmentCreateSchema.parse({ employee_id: 10, schedule_id: 5 }).employee_id).toBe(10)
    expect(HrShiftAssignmentCreateSchema.parse({
      employee_id: 10, schedule_id: 5, date_start: '2026-11-01', date_end: '2026-11-30',
    }).date_end).toBe('2026-11-30')
    expect(() => HrShiftAssignmentCreateSchema.parse({
      employee_id: 10, schedule_id: 5, date_start: '2026-11-30', date_end: '2026-11-01',
    })).toThrow()
    expect(HrShiftAssignmentPatchSchema.parse({ schedule_id: 6 }).schedule_id).toBe(6)
    expect(() => HrShiftAssignmentPatchSchema.parse({})).toThrow()
    expect(() => HrShiftAssignmentCreateSchema.parse({ employee_id: 10 })).toThrow()
  })

  it('rejects an assignment payload that names the employee twice', () => {
    expect(() => HrShiftAssignmentSchema.parse({ ...ASSIGNMENT, employee_id: 10 })).toThrow()
  })
})

describe('shift change requests', () => {
  const PENDING = {
    id: 12,
    employee: { id: 10, name: 'Noura' },
    requested_by: { id: 3, name: 'Fahd' },
    date_start: '2026-11-02',
    date_end: null,
    note: 'صباحي فقط',
    state: 'pending',
    rejection_reason: null,
    decided_by: null,
    decided_at: null,
    assignment_id: null,
    schedule: null,
    can_withdraw: true,
    created_at: '2026-10-29T09:00:00Z',
  }

  it('accepts a pending request with every nullable field null inside the list envelope', () => {
    expect(HrShiftRequestSchema.parse(PENDING)).toEqual(PENDING)
    expect(HrShiftRequestListSchema.parse({ items: [PENDING], total: 1 }).total).toBe(1)
    expect(() => HrShiftRequestListSchema.parse({ items: [PENDING] })).toThrow()
  })

  it('accepts the two decided states', () => {
    const decision = { decided_by: { id: 4, name: 'Reem' }, decided_at: '2026-10-30T09:00:00Z' }
    expect(HrShiftRequestSchema.parse({ ...PENDING, ...decision, state: 'applied', assignment_id: 9 }).assignment_id).toBe(9)
    expect(HrShiftRequestSchema.parse({ ...PENDING, ...decision, state: 'rejected', rejection_reason: 'لا يوجد بديل' }).state).toBe('rejected')
  })

  it('an applied request carries its schedule and a pending one null', () => {
    const schedule = { id: 5, name: 'وردية صباحية' }
    expect(HrShiftRequestSchema.parse({ ...PENDING, state: 'applied', schedule }).schedule).toEqual(schedule)
    expect(HrShiftRequestSchema.parse(PENDING).schedule).toBeNull()
    expect(() => HrShiftRequestSchema.parse({ ...PENDING, schedule: undefined })).toThrow()
  })

  it('accepts a withdrawn request, which nobody decided', () => {
    expect(HrShiftRequestSchema.parse({ ...PENDING, state: 'withdrawn', can_withdraw: false }).state).toBe('withdrawn')
  })

  it('requires the withdraw flag', () => {
    expect(() => HrShiftRequestSchema.parse({ ...PENDING, can_withdraw: undefined })).toThrow()
  })

  it('rejects an unknown state and an extra key', () => {
    expect(() => HrShiftRequestSchema.parse({ ...PENDING, state: 'cancelled' })).toThrow()
    expect(() => HrShiftRequestSchema.parse({ ...PENDING, employee_id: 10 })).toThrow()
  })

  it('validates the two decisions', () => {
    expect(HrShiftRequestApplySchema.parse({ schedule_id: 5 })).toEqual({ schedule_id: 5 })
    expect(() => HrShiftRequestApplySchema.parse({ schedule_id: 5, date_start: '2026-11-02' })).toThrow()
    expect(HrShiftRequestRejectSchema.parse({ reason: ' لا يوجد بديل ' }).reason).toBe('لا يوجد بديل')
    for (const reason of ['', '   ', 'x'.repeat(1001)]) expect(() => HrShiftRequestRejectSchema.parse({ reason })).toThrow()
    expect(() => HrShiftRequestRejectSchema.parse({ reason: 'x', state: 'rejected' })).toThrow()
  })
})

describe('shift day policy contracts', () => {
  it('requires a server day and typed reference/revision', () => {
    const settings = { day_reference: 'company', company_timezone: 'Asia/Riyadh', effective_timezone: 'Asia/Riyadh', today: '2026-10-23', revision: 0 }
    expect(HrShiftSettingsSchema.parse(settings)).toEqual(settings)
    expect(HrShiftSettingsSchema.safeParse({ ...settings, default_schedule: null }).success).toBe(false)
    for (const invalid of [{ ...settings, today: '2026-02-30' }, { ...settings, day_reference: 'browser' }, { ...settings, revision: -1 }, { ...settings, default_schedule: { id: 0, name: 'x' } }, { ...settings, default_schedule: { id: 7 } }]) expect(HrShiftSettingsSchema.safeParse(invalid).success).toBe(false)
    expect(HrShiftSettingsPatchSchema.parse({ day_reference: 'user', revision: 0 })).toEqual({ day_reference: 'user', revision: 0 })
    expect(HrShiftSettingsPatchSchema.safeParse({ day_reference: 'user', default_schedule_id: 7, revision: 0 }).success).toBe(false)
    for (const invalid of [{ day_reference: 'user', default_schedule_id: 0, revision: 0 }, { day_reference: 'user' }, { day_reference: 'company', revision: true }, { day_reference: 'user', revision: 1, company_id: 2 }]) expect(HrShiftSettingsPatchSchema.safeParse(invalid).success).toBe(false)
  })
})
