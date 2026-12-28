import type { AppAttentionProvider } from '../types'

/** Meetings of mine today that are still to be held, earliest first. */
export const todayMeetingsAttention: AppAttentionProvider = {
  id: 'meetings-today',
  module: 'meetings',
  work: 'follow',
  capability: 'meetings.read',
  queryKey: ['meetings', 'attention', 'today'],
  load: async (...args) => (await import('./attentionLoaders')).loadMeetingsToday(...args),
}

/** Follow-up resolutions of mine whose deadline has passed. */
export const overdueFollowupAttention: AppAttentionProvider = {
  id: 'meetings-followup-overdue',
  module: 'meetings',
  work: 'execute',
  capability: 'meetings.read',
  queryKey: ['meetings', 'attention', 'followup-overdue'],
  load: async (...args) => (await import('./attentionLoaders')).loadMeetingsFollowupOverdue(...args),
}
