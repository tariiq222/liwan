import { CrmOpportunityListSchema } from '@liwan/contracts'
import type { AppSearchProvider } from '../types'

const PAGE = 20

export const searchCrmOpportunities: AppSearchProvider['search'] = async (api, q, offset) => {
  const page = await api('/api/v1/crm/opportunities', { query: { q, status: 'all', limit: PAGE, offset }, schema: CrmOpportunityListSchema })
  return {
    rows: page.items.map(opportunity => ({
      id: opportunity.id,
      label: opportunity.contact_name,
      to: `/crm/opportunities/${opportunity.id}`,
      caption: [opportunity.phone, opportunity.stage?.name].filter(Boolean).join(' · ') || undefined,
    })),
    total: page.total,
  }
}
