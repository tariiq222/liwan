import { appSummary } from '../appSummary'

export const chatCount = (filter: 'unread' | 'channels') => appSummary(
  ['chat', 'conversations', 'list', { filter, limit: 1 }],
  async api => (await import('./summaryLoaders')).loadChatCount(api, filter),
)(response => response.total)
