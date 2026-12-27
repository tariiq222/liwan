import { HelpdeskSummarySchema } from '@liwan/contracts'
import { appSummary } from '../appSummary'

export const helpdeskSummary = appSummary(['helpdesk', 'summary'], api => api('/api/v1/helpdesk/summary', { schema: HelpdeskSummarySchema }))
