import type { AppAttentionProvider } from '../types'

/** My open tasks that are overdue or due today, overdue first (the list is already ordered by deadline). */
export const myTasksAttention: AppAttentionProvider = {
  id: 'tasks-due',
  module: 'tasks',
  work: 'execute',
  capability: 'tasks.tasks.read',
  queryKey: ['my-tasks', 'attention', 'due'],
  load: async (...args) => (await import('./attentionLoaders')).loadTasksDue(...args),
}
