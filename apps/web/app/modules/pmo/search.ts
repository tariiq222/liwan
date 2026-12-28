import type { AppSearchProvider } from '../types'

/** Project suggestions share the bounded, server-filtered minimal query with record pickers. */
export const projectsSearch: AppSearchProvider = {
  id: 'pmo-projects',
  labelKey: 'nav.projects',
  capability: 'pmo.projects.read',
  icon: 'i-lucide-folder',
  serverSearch: true,
  queryKey: q => ['search', 'projects', q],
  search: async (...args) => (await import('./searchLoaders')).searchPmoProjects(...args),
}

/** Tasks assigned to me that match `q`, twenty at a time. */
export const tasksSearch: AppSearchProvider = {
  id: 'pmo-tasks',
  labelKey: 'nav.tasks',
  capability: 'pmo.tasks.read',
  icon: 'i-lucide-check-square',
  serverSearch: true,
  queryKey: q => ['search', 'tasks', q],
  search: async (...args) => (await import('./searchLoaders')).searchPmoTasks(...args),
}
