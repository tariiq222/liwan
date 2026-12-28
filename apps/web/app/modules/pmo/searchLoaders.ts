import { TaskListSchema } from '@liwan/contracts'
import { fetchProjectOptions } from './projectOptions'
import type { AppSearchProvider } from '../types'

const TASKS_PAGE = 20

export const searchPmoProjects: AppSearchProvider['search'] = async (api, q, offset) => {
  const { items: projects, hasMore } = await fetchProjectOptions(api, q, offset)
  return {
    rows: projects.map(project => ({ id: project.id, label: project.name, to: `/projects/${project.id}` })),
    nextOffset: hasMore ? offset + projects.length : undefined,
  }
}

export const searchPmoTasks: AppSearchProvider['search'] = async (api, q, offset) => {
  const page = await api('/api/v1/tasks', { query: { filter: 'mine', q, limit: TASKS_PAGE, offset }, schema: TaskListSchema })
  return {
    rows: page.items.map(task => ({ id: task.id, label: task.name, to: `/tasks/${task.id}` })),
    total: page.total,
  }
}
