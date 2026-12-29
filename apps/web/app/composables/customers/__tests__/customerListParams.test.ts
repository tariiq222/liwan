import { describe, expect, it } from 'vitest'
import { listLocation } from '../../useRouteListFilters'
import { CUSTOMER_LIST_KEYS, CUSTOMERS_LIST_PATH, customerApiQuery, parseCustomerListQuery } from '../customerListParams'

describe('parseCustomerListQuery', () => {
  it('reads the search, the archived switch and the page from the address', () => {
    expect(parseCustomerListQuery({ q: '  منى ', archived: '1', page: '3' })).toEqual({ q: 'منى', archived: true, owner: null, page: 3 })
  })

  it('falls back to the default list for unknown or repeated values', () => {
    expect(parseCustomerListQuery({})).toEqual({ q: '', archived: false, owner: null, page: 1 })
    expect(parseCustomerListQuery({ archived: 'yes', page: '-4' })).toEqual({ q: '', archived: false, owner: null, page: 1 })
    expect(parseCustomerListQuery({ q: ['a', 'b'], page: ['2'] })).toEqual({ q: 'a', archived: false, owner: null, page: 2 })
  })
})

describe('the responsible employee filter', () => {
  it('reads a user id or `none` and ignores anything else', () => {
    expect(parseCustomerListQuery({ owner_id: '5' }).owner).toBe(5)
    expect(parseCustomerListQuery({ owner_id: 'none' }).owner).toBe('none')
    for (const value of ['0', '-2', 'all', '1.5']) expect(parseCustomerListQuery({ owner_id: value }).owner).toBeNull()
  })

  it('travels to the API and stays in the way back', () => {
    expect(customerApiQuery({ q: '', archived: false, owner: 5 })).toEqual({ owner_id: '5' })
    expect(customerApiQuery({ q: '', archived: false, owner: 'none' })).toEqual({ owner_id: 'none' })
    expect(listLocation(CUSTOMERS_LIST_PATH, CUSTOMER_LIST_KEYS, { owner_id: 'none' })).toBe('/customers?owner_id=none')
  })
})

describe('the way back to the customers list', () => {
  it('keeps the search, the archived switch and the page, so a record or the create panel returns to the same list', () => {
    expect(listLocation(CUSTOMERS_LIST_PATH, CUSTOMER_LIST_KEYS, { q: 'منى', archived: '1', page: '2', returnTo: '/x', view: 'board' })).toBe('/customers?q=%D9%85%D9%86%D9%89&archived=1&page=2')
  })
})

describe('customerApiQuery', () => {
  it('sends the same filters to the list and the export, leaving defaults out', () => {
    expect(customerApiQuery({ q: '', archived: false, owner: null })).toEqual({})
    expect(customerApiQuery({ q: 'منى', archived: true, owner: null })).toEqual({ q: 'منى', archived: 'true' })
  })
})
