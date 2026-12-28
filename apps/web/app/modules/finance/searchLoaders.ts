import { FinanceInvoiceListSchema, FinancePartnerListSchema } from '@liwan/contracts'
import { invoiceRecordPath } from './routes'
import type { AppSearchProvider } from '../types'

const PAGE = 20

export const searchFinancePartners: AppSearchProvider['search'] = async (api, q, offset) => {
  const page = await api('/api/v1/finance/partners', { query: { q, limit: PAGE, offset }, schema: FinancePartnerListSchema })
  return {
    rows: page.items.map(partner => ({ id: partner.id, label: partner.name, to: `/finance/partners/${partner.id}`, caption: partner.vat || undefined })),
    total: page.total,
  }
}

export const searchFinanceInvoices: AppSearchProvider['search'] = async (api, q, offset) => {
  const page = await api('/api/v1/finance/invoices', { query: { q, limit: PAGE, offset }, schema: FinanceInvoiceListSchema })
  return {
    rows: page.items.map(invoice => ({
      id: invoice.id,
      label: invoice.name ?? invoice.partner?.name ?? String(invoice.id),
      to: invoiceRecordPath(invoice.move_type, invoice.id),
      caption: invoice.name && invoice.partner ? invoice.partner.name : undefined,
    })),
    total: page.total,
  }
}
