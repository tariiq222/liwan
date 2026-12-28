import type { AppCard } from '../types'
import { appSummary } from '../appSummary'

const CAPABILITY = 'meetings.read'

/** My confirmed meetings from today on, and my recommendations that are still open. */
export const meetingsAppCard: AppCard = {
  category: 'team',
  plan: 'included',
  surface: 'sand',
  figures: [
    {
      labelKey: 'launcher.figures.meetings.upcoming', capability: CAPABILITY,
      ...appSummary(['meetings', 'app-card', 'upcoming'], api => import('./appCardLoaders').then(module => module.loadUpcomingMeetings(api)))(response => response.total),
    },
    {
      labelKey: 'launcher.figures.meetings.followup', capability: CAPABILITY,
      ...appSummary(['meetings', 'app-card', 'followup'], api => import('./appCardLoaders').then(module => module.loadMeetingFollowup(api)))(response => response.total),
    },
  ],
}
