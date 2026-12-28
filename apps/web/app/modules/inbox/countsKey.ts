/** Shared by the inbox sidebar and page tiles; callers append their session owner. */
export const inboxConversationCountsKey = (query: Record<string, string | number>) =>
  ['inbox', 'conversations', 'counts', query] as const
