import { MeetingFollowupListSchema, MeetingListSchema } from '@liwan/contracts'
import { localIsoDay } from '@liwan/ui/app/utils/formatDate'
import type { AppSearchApi } from '../types'

export function loadUpcomingMeetings(api: AppSearchApi) {
  return api('/api/v1/meetings', { query: { mine: 1, state: 'confirmed', date_from: localIsoDay(new Date()), limit: 1 }, schema: MeetingListSchema })
}

export function loadMeetingFollowup(api: AppSearchApi) {
  return api('/api/v1/meetings/resolutions', { query: { mine: true, state: 'active', limit: 1 }, schema: MeetingFollowupListSchema })
}
