import { ProjectDashboardSummarySchema } from '@liwan/contracts'
import type { AppSearchApi } from '../types'

export async function loadProjectSummary(api: AppSearchApi) { return api('/api/v1/reports/projects/summary', { schema: ProjectDashboardSummarySchema }) }
