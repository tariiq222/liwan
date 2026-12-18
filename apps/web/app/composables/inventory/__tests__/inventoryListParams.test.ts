import { describe, expect, it } from 'vitest'
import {
  INVENTORY_PAGE_SIZE, locationActiveFilterCount, locationFiltersFromQuery, locationParams, moveFiltersFromQuery, moveParams,
  locationOnlyFiltersFromQuery, locationOnlyParams, pickingFiltersFromQuery, pickingParams, stockActiveFilterCount, stockFiltersFromQuery, stockParams,
} from '../inventoryListParams'

describe('stock filters', () => {
  it('reads the search, the location, the negative flag and the page from the route query', () => {
    const filters = stockFiltersFromQuery({ q: ' زيت ', location_id: '7', negative: 'true', page: '3' })
    expect(filters).toEqual({ q: 'زيت', locationId: 7, negative: true, page: 3 })
    expect(stockActiveFilterCount(filters)).toBe(3)
    expect(stockParams(filters)).toEqual({ q: 'زيت', location_id: 7, negative: true, limit: INVENTORY_PAGE_SIZE, offset: 2 * INVENTORY_PAGE_SIZE })
  })

  it('drops what the API would refuse and sends nothing for an empty filter', () => {
    const filters = stockFiltersFromQuery({ location_id: 'x', negative: 'yes', page: '-4' })
    expect(filters).toEqual({ q: '', locationId: null, negative: false, page: 1 })
    expect(stockParams(filters)).toEqual({ limit: INVENTORY_PAGE_SIZE, offset: 0 })
  })
})

describe('enum filters', () => {
  it('keeps a kind and a state the contract knows and drops the rest', () => {
    expect(moveFiltersFromQuery({ kind: 'scrap', state: 'done' })).toMatchObject({ kind: 'scrap', state: 'done' })
    expect(moveFiltersFromQuery({ kind: 'sale', state: 'open', q: 'x' })).toEqual({ kind: null, state: null, page: 1 })
    expect(moveParams(moveFiltersFromQuery({ kind: 'receipt' }))).toEqual({ kind: 'receipt', limit: INVENTORY_PAGE_SIZE, offset: 0 })
    expect(pickingParams(pickingFiltersFromQuery({ state: 'assigned', page: '2' }))).toEqual({ state: 'assigned', limit: INVENTORY_PAGE_SIZE, offset: INVENTORY_PAGE_SIZE })
    expect(pickingFiltersFromQuery({ state: 'partially_available' }).state).toBeNull()
  })

  it('filters counts and scraps by location and page only', () => {
    expect(locationOnlyParams(locationOnlyFiltersFromQuery({ q: 'a', location_id: '4', page: '2', kind: 'x' }))).toEqual({ location_id: 4, limit: INVENTORY_PAGE_SIZE, offset: INVENTORY_PAGE_SIZE })
  })
})

describe('location filters', () => {
  it('lists live locations unless the archive is asked for', () => {
    expect(locationParams(locationFiltersFromQuery({}))).toEqual({ limit: INVENTORY_PAGE_SIZE, offset: 0 })
    const archived = locationFiltersFromQuery({ archived: 'true', usage: 'internal' })
    expect(locationParams(archived)).toEqual({ usage: 'internal', archived: true, limit: INVENTORY_PAGE_SIZE, offset: 0 })
    expect(locationActiveFilterCount(archived)).toBe(2)
    expect(locationFiltersFromQuery({ usage: 'mystery' }).usage).toBeNull()
  })
})
