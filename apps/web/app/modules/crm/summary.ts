import { CrmDashboardSchema } from '@liwan/contracts'
import { appSummary } from '../appSummary'

export const crmSummary = appSummary(['crm', 'dashboard'], api => api('/api/v1/crm/dashboard', { schema: CrmDashboardSchema }))
