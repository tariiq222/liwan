import { MyTaskSummarySchema } from '@liwan/contracts'
import { appSummary } from '../appSummary'

export const taskSummary = appSummary(['my-tasks', 'summary', { assigned: 'me' }], api => api('/api/v1/my-tasks/summary', { query: { assigned: 'me' }, schema: MyTaskSummarySchema }))
