import { ChatConversationListSchema } from '@liwan/contracts'
import type { AppSearchApi } from '../types'

export function loadChatCount(api: AppSearchApi, filter: 'unread' | 'channels') {
  return api('/api/v1/chat/conversations', { query: { filter, limit: 1 }, schema: ChatConversationListSchema })
}
