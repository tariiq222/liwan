import { ChatConversationListSchema } from '@liwan/contracts'
import { appSummary } from '../appSummary'

export const chatCount = (filter: 'unread' | 'channels') => appSummary(
  ['chat', 'conversations', 'list', { filter, limit: 1 }],
  api => api('/api/v1/chat/conversations', { query: { filter, limit: 1 }, schema: ChatConversationListSchema }),
)(response => response.total)
