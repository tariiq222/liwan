import type { AppAttentionProvider } from '../types'

/** My project tasks whose deadline has passed, oldest deadline first. */
export const overdueTasksAttention: AppAttentionProvider = {
  id: 'pmo-tasks-overdue',
  module: 'projects',
  work: 'execute',
  capability: 'pmo.tasks.read',
  queryKey: ['tasks', 'attention', 'overdue'],
  load: async (...args) => (await import('./attentionLoaders')).loadPmoTasksOverdue(...args),
}

/** My other open project tasks, nearest deadline first; the overdue ones already come from the provider above (same recordKey). */
export const openTasksAttention: AppAttentionProvider = {
  id: 'pmo-tasks-open',
  module: 'projects',
  work: 'execute',
  capability: 'pmo.tasks.read',
  queryKey: ['tasks', 'attention', 'open'],
  load: async (...args) => (await import('./attentionLoaders')).loadPmoTasksOpen(...args),
}

/** Projects off track, then at risk, among those I can read. */
export const projectsAtRiskAttention: AppAttentionProvider = {
  id: 'pmo-projects-at-risk',
  module: 'projects',
  work: 'follow',
  capability: 'pmo.projects.read',
  queryKey: ['projects', 'attention', 'at-risk'],
  load: async (...args) => (await import('./attentionLoaders')).loadPmoProjectsAtRisk(...args),
}
