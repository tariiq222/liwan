import { describe, expect, it } from 'vitest'
import { TelephonyReportScheduleWriteSchema, TelephonyReportScheduleSchema } from '../report-schedule'

const write = { name: 'Daily', frequency: 'daily', time: '08:00', timezone: 'Asia/Riyadh', queueId: null, recipientIds: [4], active: false }
describe('internal telephony report schedules', () => {
  it('accepts only full typed schedules and trims names', () => {
    expect(TelephonyReportScheduleWriteSchema.parse({ ...write, name: ' Daily ' }).name).toBe('Daily')
    for (const patch of [{ recipientIds: [] }, { recipientIds: [4, 4] }, { recipientIds: Array.from({ length: 21 }, (_, i) => i + 1) }, { time: '24:00' }, { timezone: 'Unknown/Zone' }, { email: 'external@example.test' }, { queueId: 0 }]) {
      expect(TelephonyReportScheduleWriteSchema.safeParse({ ...write, ...patch }).success).toBe(false)
    }
    expect(TelephonyReportScheduleWriteSchema.safeParse({ name: 'Only name' }).success).toBe(false)
  })
  it('keeps recipient addresses and delivery internals off the wire', () => {
    const row = { id: 1, name: 'Daily', frequency: 'daily', time: '08:00', timezone: 'Asia/Riyadh', queue: null, recipients: [{ id: 4, name: 'Supervisor' }], active: false, nextRunAt: null, lastRunAt: null, lastStatus: 'never' }
    expect(TelephonyReportScheduleSchema.safeParse(row).success).toBe(true)
    expect(TelephonyReportScheduleSchema.safeParse({ ...row, recipients: [{ id: 4, name: 'Supervisor', email: 'hidden@example.test' }] }).success).toBe(false)
  })
})
