import { describe, expect, it, vi } from 'vitest'
import { bookingDateTime, bookingParts, bookingTime, bookingTimestamp } from '../appointmentTime'

// The booking routes validate the start with `\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z` under fullmatch
// (odoo-addons/liwan_appointments/serializers/appointment_booking.py). `Date.prototype.toISOString` appends `.000`, so every
// request built with it was refused with 422 before it reached a booking.
const WIRE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/

describe('bookingTimestamp', () => {
  it('writes the exact wire form the server accepts', () => {
    const value = bookingTimestamp('2026-11-22', '09:30', 'Asia/Riyadh')!
    expect(value).toMatch(WIRE)
    expect(value).not.toContain('.')
    // What the old code produced, and why it was refused.
    expect(new Date('2026-11-22T09:30:00').toISOString()).toMatch(/\.\d{3}Z$/)
    expect(new Date('2026-11-22T09:30:00').toISOString()).not.toMatch(WIRE)
  })

  it('reads the input in the booking zone, not the browser zone, and writes it in UTC', () => {
    expect(bookingTimestamp('2026-12-28', '06:00', 'Asia/Riyadh')).toBe('2026-12-28T03:00:00Z')
    expect(bookingTimestamp('2026-12-28', '06:00', 'America/New_York')).toBe('2026-12-28T11:00:00Z')
  })

  it('refuses a day or a time that is not one', () => {
    expect(bookingTimestamp('', '', 'Asia/Riyadh')).toBeNull()
    expect(bookingTimestamp('22-11-2026', '09:30', 'Asia/Riyadh')).toBeNull()
    expect(bookingTimestamp('2026-11-22', '9:30', 'Asia/Riyadh')).toBeNull()
    expect(bookingTimestamp('2026-13-45', '09:30', 'Asia/Riyadh')).toBeNull()
  })

  it('round-trips through bookingParts in the booking zone', () => {
    const value = '2026-12-28T03:00:00Z'
    const parts = bookingParts(value, 'Asia/Riyadh')
    expect(parts).toEqual({ day: '2026-12-28', time: '06:00' })
    expect(bookingTimestamp(parts.day, parts.time, 'Asia/Riyadh')).toBe(value)
    expect(bookingParts(null, 'Asia/Riyadh')).toEqual({ day: '', time: '' })
    expect(bookingParts('not a date', 'Asia/Riyadh')).toEqual({ day: '', time: '' })
  })
})

describe('a zone the browser does not know', () => {
  it('is read as UTC by every helper', () => {
    const value = '2026-12-28T03:00:00Z'
    expect(bookingParts(value, 'Mars/Olympus')).toEqual({ day: '2026-12-28', time: '03:00' })
    expect(bookingTimestamp('2026-12-28', '03:00', 'Mars/Olympus')).toBe(value)
    expect(bookingDateTime(value, 'Mars/Olympus')).toContain('28/12/2026 03:00')
    expect(bookingTime(value, 'Mars/Olympus')).toContain('03:00')
  })
})

describe('the zone check', () => {
  it.each(['Asia/Tokyo', 'Mars/Phobos'])('constructs no formatter on a second call for %s', (zone) => {
    const first = bookingParts('2026-12-28T03:00:00Z', zone)
    const construct = vi.spyOn(Intl, 'DateTimeFormat')
    try {
      expect(bookingParts('2026-12-28T03:00:00Z', zone)).toEqual(first)
      expect(construct).not.toHaveBeenCalled()
    } finally {
      construct.mockRestore()
    }
  })
})
