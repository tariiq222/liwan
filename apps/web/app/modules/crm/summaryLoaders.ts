import { CrmDashboardSchema } from '@liwan/contracts'
import type { AppSearchApi } from '../types'

export async function loadCrmSummary(api: AppSearchApi) { return api('/api/v1/crm/dashboard', { schema: CrmDashboardSchema }) }
