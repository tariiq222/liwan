import { describe, expect, it } from 'vitest'
import { clearMeetingListFilters, meetingDateRange, meetingViewOptions, meetingViewQuery, parseMeetingListFilters, patchMeetingListQuery } from '../meetingListFilters'

describe('meeting list route filters', () => {
  it('parses only positive ids and exposes malformed or reversed dates', () => {
    expect(parseMeetingListFilters({ project_id: '0', organizer_id: '17', date_from: '2026-02-31', date_to: '2026-02-01' })).toMatchObject({ organizerId: 17, dateFrom: '2026-02-31', dateTo: '2026-02-01' })
    expect(meetingDateRange('2026-02-31', '2026-03-01').invalid).toBe(true)
    expect(meetingDateRange('2026-03-02', '2026-03-01').reversed).toBe(true)
  })

  it('preserves unrelated query values and resets offset when filters change', () => {
    expect(patchMeetingListQuery({ returnTo: '/meetings', q: 'old', offset: '50' }, { q: 'new' })).toEqual({ returnTo: '/meetings', q: 'new', offset: undefined })
  })

  it('clears known filters without removing unrelated query values', () => {
    expect(clearMeetingListFilters({ returnTo: '/meetings', q: 'old', mine: '1', project_id: '4', offset: '25' })).toMatchObject({ returnTo: '/meetings', q: undefined, mine: undefined, project_id: undefined, offset: undefined })
  })

  it('carries all meeting filters into a clean view switch query', () => {
    const query = meetingViewQuery({
      q: 'board',
      state: 'confirmed',
      mine: true,
      projectId: 4,
      organizerId: 7,
      dateFrom: '2026-04-01',
      dateTo: '2026-04-30',
      seriesId: 9,
    })

    expect(query).toStrictEqual({
      q: 'board',
      state: 'confirmed',
      mine: '1',
      project_id: '4',
      organizer_id: '7',
      date_from: '2026-04-01',
      date_to: '2026-04-30',
      series_id: '9',
    })
  })

  it('drops list-only and calendar-only keys when building a view switch query', () => {
    const parsed = parseMeetingListFilters({
      q: 'sync',
      state: 'draft',
      mine: '1',
      project_id: '4',
      organizer_id: '7',
      date_from: '2026-04-01',
      date_to: '2026-04-30',
      series_id: '9',
      offset: '25',
      page: '2',
      year: '2026',
      month: '4',
      day: '2026-04-12',
    })

    expect(meetingViewQuery(parsed)).toStrictEqual({
      q: 'sync',
      state: 'draft',
      mine: '1',
      project_id: '4',
      organizer_id: '7',
      date_from: '2026-04-01',
      date_to: '2026-04-30',
      series_id: '9',
    })
  })

  it('returns an empty query when no filters are active', () => {
    expect(meetingViewQuery(parseMeetingListFilters({
      offset: '25',
      page: '2',
      year: '2026',
      month: '4',
      day: '2026-04-12',
    }))).toStrictEqual({})
  })

  it('trims search text and omits whitespace-only search in view switch queries', () => {
    const base = parseMeetingListFilters({ state: 'done', organizer_id: '7' })

    expect(meetingViewQuery({ ...base, q: '  review  ' })).toStrictEqual({
      q: 'review',
      state: 'done',
      organizer_id: '7',
    })
    expect(meetingViewQuery({ ...base, q: '   ' })).toStrictEqual({
      state: 'done',
      organizer_id: '7',
    })
  })

  it('builds the list and calendar view switch options', () => {
    expect(meetingViewOptions(key => key)).toEqual([
      { value: 'list', label: 'meetingsUi.listView', icon: 'i-lucide-list', testId: 'meeting-view-list' },
      { value: 'calendar', label: 'nav.meetingCalendar', icon: 'i-lucide-calendar-days', testId: 'meeting-view-calendar' },
    ])
  })
})
