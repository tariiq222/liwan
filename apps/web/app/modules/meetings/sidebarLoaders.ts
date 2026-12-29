import { MeetingFollowupListSchema, MeetingListSchema, MeetingSeriesListSchema } from '@liwan/contracts'
import type { AppSearchApi } from '../types'

export async function loadMeetingCounts(api: AppSearchApi) {
  const [all, followup, series] = await Promise.all([
    api('/api/v1/meetings', { query: { limit: 1 }, schema: MeetingListSchema }),
    api('/api/v1/meetings/resolutions', { query: { state: 'active', limit: 1 }, schema: MeetingFollowupListSchema }),
    api('/api/v1/meeting-series', { query: { limit: 1 }, schema: MeetingSeriesListSchema }),
  ])
  return {
    meetings: all.total,
    'meeting-followup': followup.total,
    'meeting-series': series.total,
  }
}
