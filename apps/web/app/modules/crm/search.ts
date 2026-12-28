import type { AppSearchProvider } from '../types'

/** Opportunities of any status whose contact name, phone or email match `q`, twenty at a time. */
export const opportunitiesSearch: AppSearchProvider = {
  id: 'crm-opportunities',
  labelKey: 'crm.searchGroup',
  capability: 'crm.leads.read',
  icon: 'i-lucide-handshake',
  serverSearch: true,
  queryKey: q => ['search', 'crm-opportunities', q],
  search: async (...args) => (await import('./searchLoaders')).searchCrmOpportunities(...args),
}
