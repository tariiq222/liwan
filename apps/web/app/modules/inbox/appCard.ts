import type { AppCard } from '../types'
import { appSummary } from '../appSummary'

const CAPABILITY = 'inbox.conversations.read'
const count = (query: Record<string, string | number>) => appSummary(
  ['inbox', 'conversations', { ...query, limit: 1 }],
  api => import('./appCardLoaders').then(module => module.loadConversationCount(api, query)),
)(response => response.total)

/** Open conversations, and the open ones nobody has taken yet. */
export const inboxAppCard: AppCard = {
  category: 'sales',
  plan: 'addon',
  surface: 'mint',
  figures: [
    { labelKey: 'launcher.figures.inbox.open', capability: CAPABILITY, ...count({ state: 'open' }) },
    { labelKey: 'launcher.figures.inbox.unassigned', capability: CAPABILITY, ...count({ state: 'open', assignee: 'unassigned' }) },
  ],
}
