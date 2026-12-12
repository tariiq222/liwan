import { describe, expect, it } from 'vitest'
import { businessHoursDraft, businessHoursWrite } from '../businessHoursDraft'

describe('business hours form payload', () => {
  it('keeps a closed-date override closed and permits a later custom window ending at midnight', () => {
    const draft = businessHoursDraft({ timezone: 'Asia/Riyadh', weekly: [{ day: 0, startMinute: 540, endMinute: 1020 }], exceptions: [{ date: '2026-12-25', windows: [] }], closedDestination: null })
    expect(draft.weekly[0]).toEqual({ day: 0, start: '09:00', end: '17:00' })
    expect(businessHoursWrite(draft)).toMatchObject({ exceptions: [{ date: '2026-12-25', windows: [] }] })
    draft.exceptions[0]!.windows.push({ start: '20:00', end: '24:00' })
    expect(businessHoursWrite(draft)).toEqual({
      timezone: 'Asia/Riyadh', weekly: [{ day: 0, startMinute: 540, endMinute: 1020 }],
      exceptions: [{ date: '2026-12-25', windows: [{ startMinute: 1200, endMinute: 1440 }] }], closedDestination: null,
    })
  })

  it('sends the selected destination id without response-only reference objects', () => {
    const draft = businessHoursDraft({ timezone: 'UTC', weekly: [], exceptions: [], closedDestination: { type: 'extension', extension: { id: 4, number: '1004', userName: null }, queue: null, announcement: null, number: null } })
    expect(businessHoursWrite(draft).closedDestination).toEqual({ type: 'extension', extensionId: 4 })
  })

  it('leaves invalid or incomplete times for contract validation rather than coercing them to midnight', () => {
    const draft = businessHoursDraft({ timezone: 'UTC', weekly: [], exceptions: [], closedDestination: null })
    draft.weekly.push({ day: 0, start: 'bogus', end: '17:00' })
    expect(businessHoursWrite(draft).weekly[0]!.startMinute).toBeNaN()
  })
})
