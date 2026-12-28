import { CrmImportBatchListSchema, CrmOpportunityListSchema } from '@liwan/contracts'
import type { AppSearchApi } from '../types'

export async function loadOpportunityCounts(api: AppSearchApi) {
  const result = await api('/api/v1/crm/opportunities', { query: { limit: 1 }, schema: CrmOpportunityListSchema })
  return { 'crm-opportunities': result.total }
}

export async function loadImportCounts(api: AppSearchApi) {
  const result = await api('/api/v1/crm/imports', { query: { limit: 1 }, schema: CrmImportBatchListSchema })
  return { 'crm-imports': result.total }
}
