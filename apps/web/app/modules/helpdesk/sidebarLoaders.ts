import { HelpdeskSummarySchema } from '@liwan/contracts'
import type { AppSearchApi } from '../types'

export async function loadHelpdeskCounts(api: AppSearchApi) {
  const summary = await api('/api/v1/helpdesk/summary', { schema: HelpdeskSummarySchema })
  return {
    'helpdesk-tickets': summary.open,
    'helpdesk-unassigned': summary.unassigned,
    'helpdesk-mine': summary.mine,
  }
}
