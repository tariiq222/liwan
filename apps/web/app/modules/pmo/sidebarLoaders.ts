import { ProjectDashboardSummarySchema, TaskSummarySchema } from '@liwan/contracts'
import { PROJECT_ATTENTION_STATUSES } from '../../composables/projectStatus'
import type { AppSearchApi } from '../types'

export async function loadProjectCounts(api: AppSearchApi) {
  const summary = await api('/api/v1/reports/projects/summary', { schema: ProjectDashboardSummarySchema })
  const attention = summary.status_counts.filter(item => item.status && (PROJECT_ATTENTION_STATUSES as readonly string[]).includes(item.status))
  return { projects: summary.project_count, 'projects-attention': attention.reduce((sum, item) => sum + item.count, 0) }
}

export async function loadTaskCounts(api: AppSearchApi) {
  const summary = await api('/api/v1/tasks/summary', { query: { assignee: 'me' }, schema: TaskSummarySchema })
  return { tasks: summary.open }
}
