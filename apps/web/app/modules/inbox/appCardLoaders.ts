import { InboxConversationListSchema } from '@liwan/contracts'
import type { AppSearchApi } from '../types'

export function loadConversationCount(api: AppSearchApi, query: Record<string, string | number>) {
  return api('/api/v1/inbox/conversations', { query: { ...query, limit: 1 }, schema: InboxConversationListSchema })
}
