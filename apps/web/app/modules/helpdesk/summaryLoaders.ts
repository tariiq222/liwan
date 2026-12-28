import { HelpdeskSummarySchema } from '@liwan/contracts'
import type { AppSearchApi } from '../types'

export async function loadHelpdeskSummary(api: AppSearchApi) { return api('/api/v1/helpdesk/summary', { schema: HelpdeskSummarySchema }) }
