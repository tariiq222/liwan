import { ProjectDashboardSummarySchema } from '@liwan/contracts'
import { appSummary } from '../appSummary'

export const projectSummary = appSummary(['projects', 'summary'], api => api('/api/v1/reports/projects/summary', { schema: ProjectDashboardSummarySchema }))
