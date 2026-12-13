import { TelephonyBusinessHoursSchema, TelephonyBusinessHoursWriteSchema, TelephonyLineNumberSchema, TelephonyLineNumberWriteSchema } from '../index'

const empty = { timezone: 'Asia/Riyadh', weekly: [], exceptions: [], closedDestination: null }
const configured = { ...empty, weekly: [{ day: 0, startMinute: 480, endMinute: 1020 }], exceptions: [{ date: '2026-12-25', windows: [] }], closedDestination: { type: 'hangup' } }

describe('company business hours', () => {
  it('accepts empty defaults and typed schedules', () => {
    expect(TelephonyBusinessHoursSchema.parse(empty)).toEqual(empty)
    expect(TelephonyBusinessHoursWriteSchema.parse(configured)).toEqual(configured)
  })
  it('refuses invalid timezone, dates, overlapping or reversed windows and external destinations', () => {
    for (const change of [
      { timezone: '../../etc/passwd' },
      { timezone: ' Asia/Riyadh' },
      { timezone: 'Asia//Riyadh' },
      { timezone: 'UTC\n' },
      { exceptions: [{ date: '2026-12-25', windows: Array.from({ length: 49 }, (_, i) => ({ startMinute: i * 2, endMinute: i * 2 + 1 })) }] },
      { weekly: Array.from({ length: 337 }, (_, i) => ({ day: i % 7, startMinute: Math.floor(i / 7) * 2, endMinute: Math.floor(i / 7) * 2 + 1 })) },
      { weekly: [{ day: 7, startMinute: 0, endMinute: 60 }] },
      { weekly: [{ day: true, startMinute: 0, endMinute: 60 }] },
      { weekly: [{ day: 0, startMinute: 60, endMinute: 60 }] },
      { weekly: [{ day: 0, startMinute: 0, endMinute: 1441 }] },
      { weekly: [{ day: 0, startMinute: 0, endMinute: 60 }, { day: 0, startMinute: 59, endMinute: 90 }] },
      { exceptions: [{ date: '2026-02-30', windows: [] }] },
      { exceptions: [{ date: '2026-12-25', windows: [] }, { date: '2026-12-25', windows: [] }] },
      { exceptions: [{ date: '2026-12-25', windows: [{ startMinute: 100, endMinute: 90 }] }] },
      { closedDestination: { type: 'external', number: '+966500000000' } },
      { extra: true },
    ]) expect(() => TelephonyBusinessHoursWriteSchema.parse({ ...configured, ...change })).toThrow()
  })
  it('accepts server timezone identifiers without depending on browser ICU', () => {
    const lookup = vi.spyOn(Intl, 'DateTimeFormat').mockImplementation(function () { throw new RangeError('older ICU') })
    try {
      for (const timezone of ['UTC', 'GMT', 'CET', 'US/Eastern', 'Asia/Riyadh', 'Nowhere/LooksValid']) {
        expect(TelephonyBusinessHoursSchema.parse({ ...empty, timezone }).timezone).toBe(timezone)
        expect(TelephonyBusinessHoursWriteSchema.parse({ ...configured, timezone }).timezone).toBe(timezone)
      }
    } finally { lookup.mockRestore() }
  })
  it('rejects a response number without followBusinessHours', () => {
    expect(() => TelephonyLineNumberSchema.parse({ number: '+966500000001', destination: null })).toThrow()
    expect(TelephonyLineNumberSchema.parse({ number: '+966500000001', destination: null, followBusinessHours: false }).followBusinessHours).toBe(false)
  })
  it('keeps existing DID opt-out and requires an explicit boolean', () => {
    expect(TelephonyLineNumberWriteSchema.parse({ number: '+966500000001', destination: null }).followBusinessHours).toBe(false)
    expect(() => TelephonyLineNumberWriteSchema.parse({ number: '+966500000001', destination: null, followBusinessHours: 1 })).toThrow()
  })
})
