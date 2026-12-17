import { describe, expect, it } from 'vitest'
import {
  INVOICE_PAGE_SIZE,
  invoiceActiveFilterCount,
  invoiceFiltersFromQuery,
  invoiceSummaryParams,
  invoiceKpiTiles,
  invoiceListParams,
} from '../invoiceListParams'

describe('invoice list filters from the URL', () => {
  it('reads the supported filters', () => {
    const filters = invoiceFiltersFromQuery({ q: ' INV ', state: 'posted', schedule: 'held', partner_id: '7', date_from: '2026-01-01', date_to: '2026-01-31', page: '3' })
    expect(filters).toEqual({ q: 'INV', state: 'posted', schedule: 'held', partnerId: 7, dateFrom: '2026-01-01', dateTo: '2026-01-31', page: 3 })
    expect(invoiceActiveFilterCount(filters)).toBe(6)
    expect(invoiceActiveFilterCount(filters, 'out_refund')).toBe(5)
  })

  it('drops what the API would refuse', () => {
    const filters = invoiceFiltersFromQuery({ state: 'paid', schedule: 'weekly', partner_id: '-2', date_from: '2026-02-01', date_to: '2026-01-01', page: '0' })
    expect(filters).toEqual({ q: '', state: null, schedule: null, partnerId: null, dateFrom: '2026-02-01', dateTo: null, page: 1 })
    expect(invoiceFiltersFromQuery({ date_from: 'yesterday', partner_id: 'x', state: ['draft', 'posted'] })).toMatchObject({ dateFrom: null, partnerId: null, state: 'draft', schedule: null })
  })
})

describe('invoice list params', () => {
  it('sends the type, the filters and the page window', () => {
    const filters = invoiceFiltersFromQuery({ state: 'draft', schedule: 'scheduled', partner_id: '4', q: 'x', page: '2' })
    expect(invoiceListParams('in_invoice', filters)).toEqual({ move_type: 'in_invoice', state: 'draft', schedule: 'scheduled', partner_id: 4, q: 'x', limit: INVOICE_PAGE_SIZE, offset: INVOICE_PAGE_SIZE })
    expect(invoiceListParams('out_refund', filters)).toEqual({ move_type: 'out_refund', state: 'draft', partner_id: 4, q: 'x', limit: INVOICE_PAGE_SIZE, offset: INVOICE_PAGE_SIZE })
  })

  it('omits filters that are not set', () => {
    expect(invoiceListParams('out_invoice', invoiceFiltersFromQuery({}))).toEqual({ move_type: 'out_invoice', limit: INVOICE_PAGE_SIZE, offset: 0 })
  })
})

describe('KPI params and tiles', () => {
  const filters = invoiceFiltersFromQuery({ state: 'posted', partner_id: '9', date_from: '2026-03-01', page: '4', q: 'abc' })

  it('keeps meaningful filters while excluding selected state and pagination', () => {
    const params = invoiceSummaryParams('out_refund', filters)
    expect(params).not.toHaveProperty('state')
    expect(params).not.toHaveProperty('limit')
    expect(params).not.toHaveProperty('offset')
    expect(params).toEqual({ move_type: 'out_refund', partner_id: 9, date_from: '2026-03-01', q: 'abc' })
  })

  it('builds one tile per state from the server totals, empty while a count is missing', () => {
    const tiles = invoiceKpiTiles('out_refund', filters, { total: 12, draft: 3, posted: 8, cancel: undefined }, key => key)
    expect(tiles.map(tile => [tile.id, tile.value])).toEqual([['total', 12], ['draft', 3], ['posted', 8], ['cancel', null]])
    expect(tiles.find(tile => tile.id === 'draft')?.tone).toBe('warning')
    expect(tiles[0]?.label).toBe('financeDocuments.kpi.total')
  })

  it('links every tile to the list with its filters, without the page or the selected state', () => {
    const tiles = invoiceKpiTiles('out_refund', filters, { total: 1, draft: 1, posted: 0, cancel: 0 }, key => key)
    const base = '/finance/sales/credit-notes?q=abc&partner_id=9&date_from=2026-03-01'
    expect(tiles[0]).toMatchObject({ to: base })
    expect(tiles[0]).not.toHaveProperty('clearTo')
    expect(tiles.find(tile => tile.id === 'draft')).toMatchObject({ to: `${base}&state=draft`, clearTo: base })
    for (const tile of tiles) {
      const query = new URL(tile.to ?? '', 'https://liwan.local').searchParams
      expect(query.has('page')).toBe(false)
      expect(query.getAll('state')).toEqual(tile.id === 'total' ? [] : [tile.id])
    }
  })
})
