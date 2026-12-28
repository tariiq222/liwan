import { describe, expect, it } from 'vitest'
import { HrWorkScheduleSchema, HrWorkSchedulePatchSchema, HrWorkScheduleDefaultSchema, HrShiftSettingsPatchSchema } from '..'

const attendance = { dayofweek: '6', day_period: 'morning', hour_from: 8, hour_to: 16, week_type: null }
const schedule = { id: 1, name: 'Company week', tz: 'Asia/Riyadh', two_weeks: false, hours_per_week: 40, active: true, attendances: [attendance] }
describe('base company work week', () => {
  it('returns the current calendar, active choices and employees on other calendars', () => {
    expect(HrWorkScheduleSchema.parse({ default_schedule: schedule, choices: [{id:1,name:'Company week'}], other_schedule_employee_count: 2 }).other_schedule_employee_count).toBe(2)
  })
  it('requires the edited default id and at least one actual change', () => {
    expect(HrWorkSchedulePatchSchema.safeParse({ attendances: [attendance] }).success).toBe(false)
    expect(HrWorkSchedulePatchSchema.safeParse({ default_schedule_id: 1 }).success).toBe(false)
    expect(HrWorkSchedulePatchSchema.parse({ default_schedule_id: 1, attendances: [attendance] }).default_schedule_id).toBe(1)
    expect(HrWorkSchedulePatchSchema.safeParse({ default_schedule_id: 1, attendances: [] }).success).toBe(false)
  })
  it('switches the default only through its owning body', () => {
    expect(HrWorkScheduleDefaultSchema.parse({ default_schedule_id: 2 }).default_schedule_id).toBe(2)
    expect(HrShiftSettingsPatchSchema.safeParse({ day_reference: 'company', revision: 1, default_schedule_id: 2 }).success).toBe(false)
  })
})
