import type { AppAttentionProvider } from '../types'

/** Requests waiting for my review: the same list as «بانتظار موافقتي», which the server limits to what I can review. */
export const pendingReviewAttention: AppAttentionProvider = {
  id: 'operations-pending',
  module: 'operations',
  work: 'decide',
  capability: 'operations.requests.read',
  queryKey: ['operations', 'requests', 'list', 'attention', 'pending'],
  load: async (...args) => (await import('./attentionLoaders')).loadOperationsPending(...args),
}
