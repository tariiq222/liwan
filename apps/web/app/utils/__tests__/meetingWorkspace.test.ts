import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import {
  calendarCoverage,
  filterMeetingResolutions,
  groupMeetingsByMonth,
  meetingCalendarDays,
  meetingTimelinePhase,
  prioritizeTimelinePage,
  resolutionActions,
  selectNextMeeting,
  selectPreviousMeeting,
} from '../meetingWorkspace'

describe('meeting workspace projections', () => {
  const originalTimezone = process.env.TZ
  beforeAll(() => { process.env.TZ = 'Asia/Riyadh' })
  afterAll(() => {
    if (originalTimezone === undefined) delete process.env.TZ
    else process.env.TZ = originalTimezone
  })

  it('keeps a date-only meeting upcoming and next while its local day has not ended', () => {
    const now = new Date('2026-09-09T01:00:00.000Z') // 04:00 in Riyadh
    const meeting = { id: 1, meeting_date: '2026-09-09', start_datetime: null, state: 'confirmed' }

    expect(meetingTimelinePhase(meeting, now)).toBe('upcoming')
    expect(selectNextMeeting([meeting], now)?.id).toBe(1)
    expect(meetingTimelinePhase(meeting, new Date('2026-09-09T21:00:00.000Z'))).toBe('overdue') // next local day
  })

  it('groups a date-only meeting by its local month', () => {
    const now = new Date('2026-09-09T10:00:00.000Z')
    const meetings = [{ id: 1, meeting_date: '2026-10-01', start_datetime: null, state: 'confirmed' }]

    expect(groupMeetingsByMonth(meetings, 'en', now).map(group => group.key)).toEqual(['2026-10'])
  })

  it('buckets a timed meeting by its local month at a month boundary', () => {
    const now = new Date('2026-09-09T10:00:00.000Z')
    const meetings = [{ id: 1, meeting_date: '2026-10-01', start_datetime: '2026-09-30T21:30:00.000Z', state: 'confirmed' }] // 00:30 on Oct 1 in Riyadh

    expect(groupMeetingsByMonth(meetings, 'en', now).map(group => group.key)).toEqual(['2026-10'])
  })

  it('chooses the next live meeting by its actual start time', () => {
    const now = new Date('2026-09-09T10:00:00.000Z')
    const meetings = [
      { id: 1, name: 'Later', meeting_date: '2026-09-09', start_datetime: '2026-09-09T12:00:00.000Z', state: 'confirmed' },
      { id: 2, name: 'Cancelled soon', meeting_date: '2026-09-09', start_datetime: '2026-09-09T10:30:00.000Z', state: 'cancelled' },
      { id: 3, name: 'Earlier', meeting_date: '2026-09-09', start_datetime: '2026-09-09T10:15:00.000Z', state: 'confirmed' },
      { id: 4, name: 'Done tomorrow', meeting_date: '2026-09-10', start_datetime: '2026-09-10T09:00:00.000Z', state: 'done' },
    ]

    expect(selectNextMeeting(meetings, now)?.id).toBe(3)
  })

  it('chooses the most recent completed meeting and ignores past drafts', () => {
    const now = new Date('2026-09-09T10:00:00.000Z')
    const meetings = [
      { id: 1, meeting_date: '2026-09-08', start_datetime: '2026-09-08T12:00:00.000Z', state: 'draft' },
      { id: 2, meeting_date: '2026-09-08', start_datetime: '2026-09-08T13:00:00.000Z', state: 'done' },
      { id: 3, meeting_date: '2026-09-07', start_datetime: '2026-09-07T13:00:00.000Z', state: 'done' },
    ]

    expect(selectPreviousMeeting(meetings, now)?.id).toBe(2)
  })

  it('keeps a done meeting without a start time out of "previous" until its local day ends', () => {
    const meeting = { id: 1, meeting_date: '2026-09-09', start_datetime: null, state: 'done' }

    expect(selectPreviousMeeting([meeting], new Date('2026-09-09T01:00:00.000Z'))).toBeUndefined() // 04:00 on the day
    expect(selectPreviousMeeting([meeting], new Date('2026-09-09T21:00:00.000Z'))?.id).toBe(1) // next local day
  })

  it('ignores missing or invalid dates instead of inventing an ordering', () => {
    const now = new Date('2026-09-09T10:00:00.000Z')
    const meetings = [
      { id: 1, meeting_date: null, start_datetime: null, state: 'confirmed' },
      { id: 2, meeting_date: 'not-a-date', start_datetime: null, state: 'done' },
    ]

    expect(selectNextMeeting(meetings, now)).toBeUndefined()
    expect(selectPreviousMeeting(meetings, now)).toBeUndefined()
    expect(groupMeetingsByMonth(meetings, 'en', now, 'Unknown date')[0]?.key).toBe('unknown')
  })

  it('keeps the latest completed and next meetings in the first progressive timeline page', () => {
    const now = new Date('2026-09-09T10:00:00.000Z')
    const meetings = [
      { id: 1, meeting_date: '2026-08-01', start_datetime: '2026-08-01T10:00:00.000Z', state: 'done' },
      { id: 2, meeting_date: '2026-09-08', start_datetime: '2026-09-08T10:00:00.000Z', state: 'done' },
      { id: 3, meeting_date: '2026-09-10', start_datetime: '2026-09-10T10:00:00.000Z', state: 'confirmed' },
      { id: 4, meeting_date: '2026-12-01', start_datetime: '2026-12-01T10:00:00.000Z', state: 'confirmed' },
    ]

    expect(prioritizeTimelinePage(meetings, now, 2).map(meeting => meeting.id)).toEqual([2, 3])
  })

  it('preserves a caller-selected ordering while grouping timeline rows', () => {
    const now = new Date('2026-09-09T10:00:00.000Z')
    const meetings = [
      { id: 1, name: 'Alpha', meeting_date: '2026-09-10', start_datetime: '2026-09-10T10:00:00.000Z', state: 'confirmed' },
      { id: 2, name: 'Beta', meeting_date: '2026-10-08', start_datetime: '2026-10-08T10:00:00.000Z', state: 'confirmed' },
      { id: 3, name: 'Charlie', meeting_date: '2026-09-08', start_datetime: '2026-09-08T10:00:00.000Z', state: 'done' },
    ]

    expect(groupMeetingsByMonth(meetings, 'en', now, 'Unknown date', true).flatMap(group => group.meetings).map(meeting => meeting.id)).toEqual([1, 2, 3])
    expect(groupMeetingsByMonth(meetings, 'en', now, 'Unknown date', true).map(group => group.key)).toEqual(['2026-09-0', '2026-10-1', '2026-09-2'])
  })

  it('orders timeline month groups from the latest past into upcoming months', () => {
    const now = new Date('2026-09-09T10:00:00.000Z')
    const meetings = [
      { id: 1, meeting_date: '2026-12-01', start_datetime: '2026-12-01T10:00:00.000Z', state: 'confirmed' },
      { id: 2, meeting_date: '2026-08-01', start_datetime: '2026-08-01T10:00:00.000Z', state: 'done' },
      { id: 3, meeting_date: '2026-10-01', start_datetime: '2026-10-01T10:00:00.000Z', state: 'confirmed' },
      { id: 4, meeting_date: '2026-09-01', start_datetime: '2026-09-01T10:00:00.000Z', state: 'done' },
    ]

    expect(groupMeetingsByMonth(meetings, 'en', now).map(group => group.key)).toEqual(['2026-09', '2026-08', '2026-10', '2026-12'])
  })

  it('filters recommendations by status and searchable text', () => {
    const resolutions = [
      { id: 1, name: 'Confirm budget', state: 'open', responsible: { name: 'Amina' } },
      { id: 2, name: 'Publish minutes', state: 'open', execution_state: 'done', responsible: { name: 'Omar' } },
      { id: 3, name: 'Budget follow-up', state: 'in_progress', responsible: { name: 'Omar' } },
    ]

    expect(filterMeetingResolutions(resolutions, { q: 'budget', state: 'in_progress' }).map(item => item.id)).toEqual([3])
    expect(filterMeetingResolutions(resolutions, { q: 'omar' }).map(item => item.id)).toEqual([2, 3])
    expect(filterMeetingResolutions(resolutions, { state: 'done' }).map(item => item.id)).toEqual([2])
  })

  it('uses server action permissions and keeps a conservative fallback for old payloads', () => {
    expect(resolutionActions({ id: 1, allowed_actions: ['start', 'cancel'], can_update_execution: false })).toEqual(['start', 'cancel'])
    expect(resolutionActions({ id: 2, state: 'open', can_update_execution: true, can_edit_decision: false, task_id: null })).toEqual(['start', 'complete', 'edit_result'])
    expect(resolutionActions({ id: 3, state: 'done', can_update_execution: true, can_edit_decision: true, task_id: null })).toEqual([])
  })

  it('classifies calendar completeness without treating unknown totals as zero', () => {
    expect(calendarCoverage(18, 2000)).toEqual({ status: 'complete', total: 18 })
    expect(calendarCoverage(2001, 2000)).toEqual({ status: 'truncated', total: 2001 })
    expect(calendarCoverage(null, 2000)).toEqual({ status: 'unknown', total: null })
  })
})

describe('meetingCalendarDays', () => {
  const originalTimezone = process.env.TZ
  beforeEach(() => { process.env.TZ = 'UTC' })
  afterAll(() => {
    if (originalTimezone === undefined) delete process.env.TZ
    else process.env.TZ = originalTimezone
  })

  it('places a meeting on its meeting_date when the browser day of its start is the one before', () => {
    const meeting = { meeting_date: '2026-12-24', start_datetime: '2026-12-23T23:00:00Z', end_datetime: '2026-12-23T23:30:00Z' }
    expect(meetingCalendarDays(meeting, 2026, 11)).toEqual(['2026-12-24'])
  })

  it('covers the following days of a longer meeting, not the one it ends on at company midnight, within the month', () => {
    // 2026-11-30 12:00 to 2026-12-02 00:00 in Asia/Riyadh.
    const meeting = { meeting_date: '2026-11-30', start_datetime: '2026-11-30T09:00:00Z', end_datetime: '2026-12-01T21:00:00Z' }
    expect(meetingCalendarDays(meeting, 2026, 10)).toEqual(['2026-11-30'])
    expect(meetingCalendarDays(meeting, 2026, 11)).toEqual(['2026-12-01'])
  })

  it('covers the next day when a meeting ends after company midnight', () => {
    // 2026-11-30 12:00 to 2026-12-02 00:01 in Asia/Riyadh.
    const meeting = { meeting_date: '2026-11-30', start_datetime: '2026-11-30T09:00:00Z', end_datetime: '2026-12-01T21:01:00Z' }
    expect(meetingCalendarDays(meeting, 2026, 11)).toEqual(['2026-12-01', '2026-12-02'])
  })

  it('keeps a late-evening Riyadh meeting on a single day even when the browser timezone is east of Riyadh', () => {
    process.env.TZ = 'Asia/Dubai'
    // 22:30–23:30 in Asia/Riyadh (23:30–00:30 in Asia/Dubai).
    const meeting = { meeting_date: '2026-12-24', start_datetime: '2026-12-24T19:30:00Z', end_datetime: '2026-12-24T20:30:00Z' }
    expect(meetingCalendarDays(meeting, 2026, 11)).toEqual(['2026-12-24'])
  })

  it('spans a midnight-crossing Riyadh meeting across both days even when the browser timezone is UTC', () => {
    // 23:30–00:30 in Asia/Riyadh (20:30–21:30 on 2026-12-24 in UTC).
    const meeting = { meeting_date: '2026-12-24', start_datetime: '2026-12-24T20:30:00Z', end_datetime: '2026-12-24T21:30:00Z' }
    expect(meetingCalendarDays(meeting, 2026, 11)).toEqual(['2026-12-24', '2026-12-25'])
  })

  it('keeps zero-duration meetings on a single day and derives a missing meeting_date in the company timezone', () => {
    const zeroDuration = { meeting_date: '2026-12-24', start_datetime: '2026-12-23T21:00:00Z', end_datetime: '2026-12-23T21:00:00Z' }
    expect(meetingCalendarDays(zeroDuration, 2026, 11)).toEqual(['2026-12-24'])

    // 2026-12-24 00:30–01:30 in Asia/Riyadh (still 2026-12-23 in UTC).
    const missingDate = { meeting_date: null, start_datetime: '2026-12-23T21:30:00Z', end_datetime: '2026-12-23T22:30:00Z' }
    expect(meetingCalendarDays(missingDate, 2026, 11)).toEqual(['2026-12-24'])
  })

  it('returns only the shown month of a meeting that spans years', () => {
    const meeting = { meeting_date: '2020-01-01', start_datetime: '2020-01-01T09:00:00Z', end_datetime: '9999-01-01T10:00:00Z' }
    const days = meetingCalendarDays(meeting, 2026, 11)
    expect(days).toHaveLength(31)
    expect([days[0], days.at(-1)]).toEqual(['2026-12-01', '2026-12-31'])
    expect(meetingCalendarDays(meeting, 2019, 11)).toEqual([])
  })
})
