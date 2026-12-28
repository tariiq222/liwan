import { MyTaskSummarySchema } from '@liwan/contracts'
import type { AppSearchApi } from '../types'

export async function loadTaskSummary(api: AppSearchApi) { return api('/api/v1/my-tasks/summary', { query: { assigned: 'me' }, schema: MyTaskSummarySchema }) }
