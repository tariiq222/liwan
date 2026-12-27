import { TaskListSchema } from '@liwan/contracts'
import type { AppSearchProvider } from '../types'
import { fetchProjectOptions } from './projectOptions'

const TASKS_PAGE = 20

/** Project suggestions share the bounded, server-filtered minimal query with record pickers. */
export const projectsSearch: AppSearchProvider = {
  id: 'pmo-projects',
  labelKey: 'nav.projects',
  capability: 'pmo.projects.read',
  icon: 'i-lucide-folder',
  serverSearch: true,
  queryKey: q => ['search', 'projects', q],
  async search(api, q, offset) {
    const { items: projects, hasMore } = await fetchProjectOptions(api, q, offset)
    return {
      rows: projects.map(project => ({ id: project.id, label: project.name, to: `/projects/${project.id}` })),
      nextOffset: hasMore ? offset + projects.length : undefined,
    }
  },
}

/** Tasks assigned to me that match `q`, twenty at a time. */
export const tasksSearch: AppSearchProvider = {
  id: 'pmo-tasks',
  labelKey: 'nav.tasks',
  capability: 'pmo.tasks.read',
  icon: 'i-lucide-check-square',
  serverSearch: true,
  queryKey: q => ['search', 'tasks', q],
  async search(api, q, offset) {
    const page = await api('/api/v1/tasks', { query: { filter: 'mine', q, limit: TASKS_PAGE, offset }, schema: TaskListSchema })
    return {
      rows: page.items.map(task => ({ id: task.id, label: task.name, to: `/tasks/${task.id}` })),
      total: page.total,
    }
  },
}
