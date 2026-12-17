import { describe, expect, it } from 'vitest'
import {
  ENTRY_PAGE_SIZE,
  entryActiveFilterCount,
  entryFiltersFromQuery,
  entrySummaryParams,
  entryKpiTiles,
  entryListParams,
} from '../entryListParams'

describe('entry list filters from the URL', () => {
  it('reads the supported filters', () => {
    const filters = entryFiltersFromQuery({ q: ' ADJ ', state: 'posted', schedule: 'held', journal_id: '5', date_from: '2026-01-01', date_to: '2026-01-31', page: '3' })
    expect(filters).toEqual({ q: 'ADJ', state: 'posted', schedule: 'held', journalId: 5, dateFrom: '2026-01-01', dateTo: '2026-01-31', page: 3 })
    expect(entryActiveFilterCount(filters)).toBe(6)
  })

  it('drops what the API would refuse', () => {
    const filters = entryFiltersFromQuery({ state: 'paid', schedule: 'daily', journal_id: '-2', date_from: '2026-02-01', date_to: '2026-01-01', page: '0' })
    expect(filters).toEqual({ q: '', state: null, schedule: null, journalId: null, dateFrom: '2026-02-01', dateTo: null, page: 1 })
    expect(entryFiltersFromQuery({ date_from: 'yesterday', journal_id: 'x', state: ['draft', 'posted'] })).toMatchObject({ dateFrom: null, journalId: null, state: 'draft', schedule: null })
  })
})

describe('entry list params', () => {
  it('sends the filters and the page window', () => {
    const filters = entryFiltersFromQuery({ state: 'draft', schedule: 'scheduled', journal_id: '4', q: 'x', page: '2' })
    expect(entryListParams(filters)).toEqual({ state: 'draft', schedule: 'scheduled', journal_id: 4, q: 'x', limit: ENTRY_PAGE_SIZE, offset: ENTRY_PAGE_SIZE })
  })

  it('omits filters that are not set', () => {
    expect(entryListParams(entryFiltersFromQuery({}))).toEqual({ limit: ENTRY_PAGE_SIZE, offset: 0 })
  })
})

describe('KPI params and tiles', () => {
  const filters = entryFiltersFromQuery({ state: 'posted', journal_id: '9', date_from: '2026-03-01', page: '4', q: 'abc' })

  it('keeps meaningful filters while excluding selected state and pagination', () => {
    const params = entrySummaryParams(filters)
    expect(params).not.toHaveProperty('state')
    expect(params).not.toHaveProperty('limit')
    expect(params).not.toHaveProperty('offset')
    expect(params).toEqual({ journal_id: 9, date_from: '2026-03-01', q: 'abc' })
  })

  it('draws one tile per count, empty until the server answers', () => {
    const tiles = entryKpiTiles(filters, { total: 9, draft: 2, posted: 6, cancel: undefined }, key => key)
    expect(tiles.map(tile => [tile.id, tile.value])).toEqual([['total', 9], ['draft', 2], ['posted', 6], ['cancel', null]])
  })

  it('links every tile to the list with its filters, without the page or the selected state', () => {
    const tiles = entryKpiTiles(filters, { total: 9, draft: 2, posted: 6, cancel: 1 }, key => key)
    const base = '/finance/accounting/entries?q=abc&journal_id=9&date_from=2026-03-01'
    expect(tiles[0]).toMatchObject({ to: base })
    expect(tiles.find(tile => tile.id === 'cancel')).toMatchObject({ to: `${base}&state=cancel`, clearTo: base })
    for (const tile of tiles) {
      const query = new URL(tile.to ?? '', 'https://liwan.local').searchParams
      expect(query.has('page')).toBe(false)
      expect(query.getAll('state')).toEqual(tile.id === 'total' ? [] : [tile.id])
    }
  })
})
