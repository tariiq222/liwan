import type { AppSearchProvider } from '../types'

/** Customers and vendors whose name, VAT or commercial registration match `q`, twenty at a time. */
export const partnersSearch: AppSearchProvider = {
  id: 'finance-partners',
  labelKey: 'finance.nav.partners',
  capability: 'finance.partners.read',
  icon: 'i-lucide-contact',
  serverSearch: true,
  queryKey: q => ['search', 'finance-partners', q],
  search: async (...args) => (await import('./searchLoaders')).searchFinancePartners(...args),
}

/** Invoices, bills and credit notes whose number, reference or partner match `q`. A draft has no number yet, so its row shows the partner. */
export const invoicesSearch: AppSearchProvider = {
  id: 'finance-invoices',
  labelKey: 'finance.nav.invoicesAll',
  capability: 'finance.invoices.read',
  icon: 'i-lucide-receipt-text',
  serverSearch: true,
  queryKey: q => ['search', 'finance-invoices', q],
  search: async (...args) => (await import('./searchLoaders')).searchFinanceInvoices(...args),
}
