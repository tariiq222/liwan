import { describe, expect, it, vi } from 'vitest'
import type { AppointmentPublicBooking } from '@liwan/contracts'
import { addDays, bookingLinkOf, buildBookingIcs, canChange, collectSlots, formatBookingTimeZone, formatDay, formatMoment, formatMomentRange, formatSlot, formatSlotTime, isBusyRefusal, isInvalidBookingLink, localDay, refusalStatus, safeExternalUrl, slotsByDay, windowDays } from '../appointmentBook'

describe('bookingLinkOf', () => {
  it('reads the booking and token of a well-formed address', () => {
    expect(bookingLinkOf('42', 'tok-42')).toEqual({ id: 42, token: 'tok-42' })
    expect(bookingLinkOf('7', 'aB_9-z')).toEqual({ id: 7, token: 'aB_9-z' })
  })

  it('refuses an id that is not a positive whole number', () => {
    for (const id of ['0', '-1', '01', 'abc', '4 2', '1.5', '', '1234567890123', undefined, 42, ['1']]) expect(bookingLinkOf(id, 'tok')).toBeNull()
  })

  it('refuses a missing, empty, repeated or oddly shaped token', () => {
    for (const token of [undefined, '', ['a', 'b'], 'a b', 'a/b', 'a?b', 'é', 'x'.repeat(129)]) expect(bookingLinkOf('1', token)).toBeNull()
  })
})

describe('refusals', () => {
  it('reads the status a failed call carries', () => {
    expect(refusalStatus({ status: 409 })).toBe(409)
    expect(refusalStatus(new Error('x'))).toBeNull()
    expect(refusalStatus(null)).toBeNull()
    expect(refusalStatus({ status: '404' })).toBeNull()
  })

  it('calls only a 404 an invalid link', () => {
    expect(isInvalidBookingLink({ status: 404 })).toBe(true)
    for (const status of [403, 409, 422, 429, 500]) expect(isInvalidBookingLink({ status })).toBe(false)
    expect(isInvalidBookingLink(undefined)).toBe(false)
  })
})

describe('busy refusals', () => {
  it('reads the rate limit and the edge buffer giving up as busy, and nothing else', () => {
    expect(isBusyRefusal({ status: 429 })).toBe(true)
    expect(isBusyRefusal({ status: 502 })).toBe(true)
    expect(isBusyRefusal({ status: 503 })).toBe(false)
    expect(isBusyRefusal({ status: 404 })).toBe(false)
    expect(isBusyRefusal(new Error('x'))).toBe(false)
  })
})

describe('canChange', () => {
  const booking = (extra: Partial<AppointmentPublicBooking>) => ({ state: 'pending', is_modifiable: true, ...extra }) as AppointmentPublicBooking

  it('lets the requester act on a live booking inside its change deadline', () => {
    for (const state of ['pending', 'scheduled', 'confirmed'] as const) expect(canChange(booking({ state }))).toBe(true)
  })

  it('offers nothing on a canceled booking or past the deadline', () => {
    expect(canChange(booking({ state: 'canceled' }))).toBe(false)
    expect(canChange(booking({ state: 'confirmed', is_modifiable: false }))).toBe(false)
  })
})

describe('days', () => {
  it('moves a calendar day across month and year ends', () => {
    expect(addDays('2026-10-29', 3)).toBe('2026-11-01')
    expect(addDays('2026-12-31', 1)).toBe('2027-01-01')
    expect(addDays('2026-03-01', -1)).toBe('2026-02-28')
  })

  it('writes the local calendar day of a moment', () => {
    expect(localDay(new Date(2026, 0, 5, 23, 59))).toBe('2026-01-05')
  })

  it('lists a week of days and stops at the last bookable one', () => {
    expect(windowDays('2026-10-29', '2026-12-31')).toEqual(['2026-10-29', '2026-10-30', '2026-10-31', '2026-11-01', '2026-11-02', '2026-11-03', '2026-11-04'])
    expect(windowDays('2026-10-29', '2026-10-31')).toEqual(['2026-10-29', '2026-10-30', '2026-10-31'])
    expect(windowDays('2026-10-31', '2026-10-31')).toEqual(['2026-10-31'])
  })

  it('groups slots by the requester\'s own day, keeping their order', () => {
    const first = new Date(2026, 9, 29, 10, 0)
    const second = new Date(2026, 9, 29, 12, 0)
    const next = new Date(2026, 9, 30, 9, 0)
    const slots = [first, second, next].map(moment => ({ start: moment.toISOString() }))
    const grouped = slotsByDay(slots)
    expect([...grouped.keys()]).toEqual(['2026-10-29', '2026-10-30'])
    expect(grouped.get('2026-10-29')).toEqual([slots[0], slots[1]])
  })
})

describe('collectSlots', () => {
  const slot = (start: string) => ({ start, stop: start })

  it('asks once when the answer covers the whole window', async () => {
    const read = vi.fn().mockResolvedValue({ items: [slot('2026-10-30T07:00:00Z')], total: 1, next_date: null })
    const answer = await collectSlots(read, '2026-10-30', '2026-11-05')
    expect(read).toHaveBeenCalledTimes(1)
    expect(read).toHaveBeenCalledWith('2026-10-30', '2026-11-05')
    expect(answer).toEqual({ items: [slot('2026-10-30T07:00:00Z')], total: 1, next_date: null })
  })

  it('continues from the day each answer stopped at, keeping every slot in order', async () => {
    const read = vi.fn()
      .mockResolvedValueOnce({ items: [slot('2026-10-30T07:00:00Z')], total: 1, next_date: '2026-11-01' })
      .mockResolvedValueOnce({ items: [slot('2026-11-01T07:00:00Z')], total: 1, next_date: '2026-11-05' })
      .mockResolvedValueOnce({ items: [slot('2026-11-05T07:00:00Z')], total: 1, next_date: null })
    const answer = await collectSlots(read, '2026-10-30', '2026-11-05')
    expect(read.mock.calls).toEqual([['2026-10-30', '2026-11-05'], ['2026-11-01', '2026-11-05'], ['2026-11-05', '2026-11-05']])
    expect(answer.items.map(item => item.start)).toEqual(['2026-10-30T07:00:00Z', '2026-11-01T07:00:00Z', '2026-11-05T07:00:00Z'])
    expect(answer.total).toBe(3)
    expect(answer.next_date).toBeNull()
  })

  it('stops when the server names the day it already asked for, instead of repeating the request', async () => {
    const read = vi.fn().mockResolvedValue({ items: [], total: 0, next_date: '2026-10-30' })
    await collectSlots(read, '2026-10-30', '2026-11-05')
    expect(read).toHaveBeenCalledTimes(1)
  })

  it('keeps the pages already read when a later one is refused as busy, and names the day it stopped at', async () => {
    const read = vi.fn()
      .mockResolvedValueOnce({ items: [slot('2026-10-30T07:00:00Z')], total: 1, next_date: '2026-11-01' })
      .mockResolvedValueOnce({ items: [slot('2026-11-01T07:00:00Z')], total: 1, next_date: '2026-11-03' })
      .mockRejectedValueOnce({ status: 429 })
    const answer = await collectSlots(read, '2026-10-30', '2026-11-05')
    expect(read).toHaveBeenCalledTimes(3)
    expect(answer.items.map(item => item.start)).toEqual(['2026-10-30T07:00:00Z', '2026-11-01T07:00:00Z'])
    expect(answer.total).toBe(2)
    expect(answer.next_date).toBe('2026-11-03')
  })

  it('still fails when the first page is refused, because there is nothing to keep', async () => {
    const read = vi.fn().mockRejectedValue({ status: 429 })
    await expect(collectSlots(read, '2026-10-30', '2026-11-05')).rejects.toEqual({ status: 429 })
  })

  it('fails on any other refusal, even after some pages were read', async () => {
    const read = vi.fn()
      .mockResolvedValueOnce({ items: [slot('2026-10-30T07:00:00Z')], total: 1, next_date: '2026-11-01' })
      .mockRejectedValueOnce({ status: 404 })
    await expect(collectSlots(read, '2026-10-30', '2026-11-05')).rejects.toEqual({ status: 404 })
  })
})

describe('formatting', () => {
  it('writes a calendar day with Latin digits whatever the time zone', () => {
    expect(formatDay('2026-10-31', 'ar')).toContain('31')
    expect(formatDay('2026-10-31', 'ar')).toContain('أكتوبر')
    expect(formatDay('2026-10-31', 'en', 'short')).toBe('Sat, Oct 31')
  })

  it('writes times of day and a slot range in the requester\'s zone with Latin digits', () => {
    const start = new Date(2026, 9, 29, 10, 30)
    const stop = new Date(2026, 9, 29, 11, 0)
    expect(formatSlotTime(start.toISOString(), 'en')).toBe('10:30 AM')
    expect(formatSlot({ start: start.toISOString(), stop: stop.toISOString() }, 'en')).toBe('10:30 AM – 11:00 AM')
    expect(formatSlotTime(start.toISOString(), 'ar')).toMatch(/^10:30\s/)
  })

  it('writes a moment as a long date with its time, and a range with both start and end times', () => {
    const start = new Date(2026, 9, 29, 14, 5).toISOString()
    const stop = new Date(2026, 9, 29, 14, 35).toISOString()
    const text = formatMoment(start, 'en')
    expect(text).toContain('October 29, 2026')
    expect(text).toContain('2:05 PM')
    const range = formatMomentRange(start, stop, 'en')
    expect(range).toContain('October 29, 2026')
    expect(range).toContain('2:05 PM')
    expect(range).toContain('2:35 PM')
  })

  it('formats a readable timezone label with its offset and accepts only safe https URLs', () => {
    expect(formatBookingTimeZone('Asia/Riyadh', 'en')).toContain('Asia/Riyadh')
    expect(safeExternalUrl('https://meet.example/abc')).toBe('https://meet.example/abc')
    expect(safeExternalUrl('http://meet.example/abc')).toBeNull()
    expect(safeExternalUrl('javascript:alert(1)')).toBeNull()
    expect(safeExternalUrl('not a url')).toBeNull()
    expect(safeExternalUrl(null)).toBeNull()
  })

  it('builds a valid RFC 5545 .ics calendar payload when a booking has a scheduled window', () => {
    const base: AppointmentPublicBooking = {
      id: 3,
      reference: 'APT/2026/0003',
      state: 'confirmed',
      type_name: 'استشارة',
      duration_minutes: 30,
      location: 'الرياض، العليا',
      videocall_location: 'https://meet.example/room-3',
      timezone: 'Asia/Riyadh',
      start: '2026-11-01T07:00:00Z',
      stop: '2026-11-01T07:30:00Z',
      is_modifiable: true,
      first_bookable_date: '2026-11-01',
      last_bookable_date: '2026-11-30',
      awaits_confirmation: false,
      company_name: 'ليوان',
      company_contact: { phone: '+966500000000', email: 'care@liwan.sa' },
      cancel_reason_required: false,
      cancel_reasons: [],
      requester: { name: 'سارة العتيبي', phone: null, email: null },
    }
    const ics = buildBookingIcs(base)
    expect(ics).toContain('BEGIN:VCALENDAR')
    expect(ics).toContain('UID:liwan-booking-3@liwan')
    expect(ics).toContain('DTSTART:20261101T070000Z')
    expect(ics).toContain('DTEND:20261101T073000Z')
    expect(ics).toContain('SUMMARY:استشارة — ليوان')
    expect(ics).toContain('LOCATION:https://meet.example/room-3')
    expect(ics).toContain('DESCRIPTION:Ref: APT/2026/0003\\nhttps://meet.example/room-3\\nالرياض، العليا\\n+966500000000\\ncare@liwan.sa')
    expect(ics).toContain('END:VCALENDAR')
    expect(buildBookingIcs({ ...base, id: 1, reference: null, start: null, stop: null, location: null, videocall_location: null })).toBeNull()
  })
})
