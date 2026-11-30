import { afterEach, describe, expect, it } from 'vitest'
import { deadlineCellView, scheduledDeadlineFromDay, taskDaysRemaining } from '../taskDeadline'

describe('taskDaysRemaining', () => {
  const now = new Date(2026, 9, 15, 10, 0, 0)

  it('counts local calendar days from the deadline instant, ignoring the stale server value', () => {
    expect(taskDaysRemaining({ date_deadline: new Date(2026, 9, 18, 23, 30).toISOString(), days_remaining: 120 }, now)).toBe(3)
  })

  it('is zero on the deadline day at any hour and negative once it has passed', () => {
    expect(taskDaysRemaining({ date_deadline: new Date(2026, 9, 15, 0, 5).toISOString(), days_remaining: null }, now)).toBe(0)
    expect(taskDaysRemaining({ date_deadline: new Date(2026, 9, 12, 9).toISOString(), days_remaining: null }, now)).toBe(-3)
  })

  it('falls back to the server value when there is no usable deadline', () => {
    expect(taskDaysRemaining({ date_deadline: null, days_remaining: null }, now)).toBeNull()
    expect(taskDaysRemaining({ date_deadline: 'not a date', days_remaining: 4 }, now)).toBe(4)
  })
})

describe('deadlineCellView', () => {
  const now = new Date(2026, 9, 15, 10, 0, 0)
  const task = (day: number, is_closed = false) => ({ date_deadline: new Date(2026, 9, day, 12).toISOString(), days_remaining: null, is_closed })

  it('shows the plain date, in Latin digits', () => {
    expect(deadlineCellView(task(25), now)?.text).toContain('25/10/2026')
  })

  it('colours only an unfinished task that is overdue or due within three days', () => {
    expect(deadlineCellView(task(12), now)?.tone).toBe('overdue')
    expect(deadlineCellView(task(15), now)?.tone).toBe('soon')
    expect(deadlineCellView(task(18), now)?.tone).toBe('soon')
    expect(deadlineCellView(task(19), now)?.tone).toBeNull()
    expect(deadlineCellView(task(12, true), now)?.tone).toBeNull()
  })

  it('has no cell without a deadline', () => {
    expect(deadlineCellView({ date_deadline: null, days_remaining: null, is_closed: false }, now)).toBeNull()
  })
})

describe('scheduledDeadlineFromDay', () => {
  const original = process.env.TZ
  afterEach(() => {
    if (original === undefined) delete process.env.TZ
    else process.env.TZ = original
  })

  // Every whole-hour zone from UTC-12 to UTC+14 plus the half-hour ones: the instant keeps the picked day in its
  // UTC date (the server's bounds) and in its own local date. That local date is what the viewer reads only when
  // the server stores the instant as sent (no `planned_start`); with one it stores the UTC date alone (midnight).
  it.each([
    'Etc/GMT+12', 'Pacific/Honolulu', 'America/New_York', 'America/Sao_Paulo', 'UTC', 'Europe/Paris', 'Asia/Riyadh',
    'Asia/Kolkata', 'Asia/Kathmandu', 'Asia/Tokyo', 'Pacific/Auckland', 'Pacific/Kiritimati',
  ])('stays on the picked day in UTC and locally in %s', (zone) => {
    process.env.TZ = zone
    const sent = scheduledDeadlineFromDay('2030-02-01')
    expect(sent.slice(0, 10)).toBe('2030-02-01')
    const local = new Date(sent)
    expect([local.getFullYear(), local.getMonth() + 1, local.getDate()]).toEqual([2030, 2, 1])
  })
})
