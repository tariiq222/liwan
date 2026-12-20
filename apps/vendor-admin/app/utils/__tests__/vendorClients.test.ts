import { describe, expect, it } from 'vitest'
import type { ClientFigures } from '@liwan/commercial-contracts'
import { CLIENT_ENDS_FILTERS, CLIENT_STATE_FILTERS, CLIENT_TURN_FILTERS, CUSTOMER_TABS, TENANT_TABS, clientFigureTiles, clientFilterCount, clientFilters, clientListQuery, clientTab, clientTabItems, clientTo, isClientStateFilter, sortOfTable, tableSortOf } from '../vendorClients'

const ALL = { seller: true, amount: true, turn: true }
describe('client list query', () => {
  it('drops "all", an empty search, the first page and a sort nobody asked for', () => {
    expect(clientListQuery({ q: '', state: 'all', page: 1 })).toEqual({ page: undefined })
    expect(clientListQuery({ q: 'acme', state: 'no_workspace', turn: 'me', seller: '7', app: 'crm', ends: '30', sort: '-amount', page: 3 }))
      .toEqual({ q: 'acme', state: 'no_workspace', turn: 'me', seller: '7', app: 'crm', ends: '30', sort: '-amount', page: 3 })
  })
  it('accepts the customer states, the trial and late ones and the two workspace states only', () => {
    expect(CLIENT_STATE_FILTERS).toEqual(['all', 'awaiting_payment', 'activating', 'active', 'trial', 'past_due', 'failed', 'inactive', 'setup_required', 'no_workspace', 'no_commercial'])
    expect(isClientStateFilter('trial')).toBe(true)
    expect(isClientStateFilter('bogus')).toBe(false)
    expect(isClientStateFilter(undefined)).toBe(false)
    expect(CLIENT_TURN_FILTERS).toEqual(['all', 'me', 'owner', 'seller', 'finance', 'customer', 'owing', 'system'])
    expect(CLIENT_ENDS_FILTERS).toEqual(['all', '7', '14', '30', '60', '90'])
  })
})

describe('the board\'s filters in the URL', () => {
  it('reads each one and ignores what the board does not know', () => {
    expect(clientFilters({ q: 'acme', state: 'trial', turn: 'owing', seller: '7', app: 'crm', ends: '7', sort: 'next', page: '3' }, ALL))
      .toEqual({ q: 'acme', state: 'trial', turn: 'owing', seller: '7', app: 'crm', ends: '7', sort: 'next', page: 3 })
    expect(clientFilters({ state: 'bogus', turn: 'nobody', seller: '0', app: 'X;Y', ends: '8', sort: 'name', page: '-1' }, ALL))
      .toEqual({ q: '', state: 'all', turn: 'all', seller: '', app: '', ends: 'all', sort: null, page: 1 })
    expect(clientFilters({ turn: ['me', 'owner'] }, ALL).turn).toBe('me')
    expect(clientFilterCount(clientFilters({ q: 'a', turn: 'me', ends: '7' }, ALL))).toBe(3)
    expect(clientFilterCount(clientFilters({ sort: 'next', page: '2' }, ALL))).toBe(0)
  })
  it('drops what the reader may not use instead of breaking the page', () => {
    const link = { turn: 'owing', seller: '7', sort: '-amount', state: 'active', ends: '7' }
    expect(clientFilters(link, { seller: false, amount: false, turn: false })).toMatchObject({ turn: 'all', seller: '', sort: null, state: 'active', ends: '7' })
    expect(clientFilters(link, { seller: false, amount: true, turn: true })).toMatchObject({ turn: 'owing', seller: '', sort: '-amount' })
    expect(clientFilters({ sort: 'next' }, { seller: false, amount: false, turn: false }).sort).toBe('next')
  })
  it('maps the table\'s sort to the server\'s and back', () => {
    expect(tableSortOf('-next')).toEqual({ column: 'next', direction: 'desc' })
    expect(tableSortOf('amount')).toEqual({ column: 'amount', direction: 'asc' })
    expect(tableSortOf(null)).toBeNull()
    expect(sortOfTable({ column: 'amount', direction: 'desc' })).toBe('-amount')
    expect(sortOfTable({ column: 'next', direction: 'asc' })).toBe('next')
    expect(sortOfTable(null)).toBeUndefined()
  })
})

describe('the figures above the board', () => {
  const text = { label: (key: string) => key, hint: (key: string, days: number) => `${key}:${days}`, money: (amount: { currency: string; minor: number }) => `${amount.minor} ${amount.currency}` }
  const figures: ClientFigures = { waiting_for_me: 2, owing: { count: 3, amounts: [{ currency: 'SAR', exponent: 2, minor: 5000 }, { currency: 'USD', exponent: 2, minor: 700 }] }, trials_ending: 1, renewals: 4 }
  it('links each figure to the list it counts, and a second click clears the filter', () => {
    const tiles = clientFigureTiles(figures, text)
    expect(tiles.map(tile => [tile.id, tile.value, tile.to])).toEqual([
      ['waiting', 2, '/customers?turn=me'], ['owing', 3, '/customers?turn=owing'], ['trials', 1, '/customers?state=trial&ends=7'],
      ['renewals', 4, '/customers?state=active&ends=30'],
    ])
    expect(tiles.every(tile => tile.clearTo === '/customers')).toBe(true)
  })
  it('leaves out the tiles of figures the server did not send', () => {
    expect(clientFigureTiles({ trials_ending: 1, renewals: 4 }, text).map(tile => tile.id)).toEqual(['trials', 'renewals'])
    expect(clientFigureTiles({ ...figures, owing: undefined }, text).map(tile => tile.id)).toEqual(['waiting', 'trials', 'renewals'])
  })
  it('shows what is owed one sum per currency, and nothing when the server sent no amounts', () => {
    expect(clientFigureTiles(figures, text).find(tile => tile.id === 'owing')?.hint).toBe('5000 SAR · 700 USD')
    expect(clientFigureTiles({ ...figures, owing: { count: 3 } }, text).find(tile => tile.id === 'owing')).not.toHaveProperty('hint')
    expect(clientFigureTiles({ ...figures, waiting_for_me: 0, owing: { count: 0, amounts: [] } }, text).filter(tile => tile.tone === 'neutral').map(tile => tile.id)).toEqual(expect.arrayContaining(['waiting', 'owing']))
  })
})

describe('client row link', () => {
  it('opens the customer page when there is a customer, else the workspace page', () => {
    expect(clientTo({ customer_id: 'c/1', tenant_id: 't-1' }, '/customers?q=a')).toEqual({ path: '/customers/c%2F1', query: { returnTo: '/customers?q=a' } })
    expect(clientTo({ customer_id: null, tenant_id: 't-1' }, '/customers')).toEqual({ path: '/tenants/t-1', query: { returnTo: '/customers' } })
  })
})

describe('record tabs', () => {
  it('names the six customer tabs and the three workspace tabs', () => {
    expect(CUSTOMER_TABS).toEqual(['summary', 'subscription', 'invoices', 'workspace', 'operations', 'history'])
    expect(TENANT_TABS).toEqual(['summary', 'workspace', 'operations'])
  })
  it('reads the tab from the URL, only when the page offers it', () => {
    expect(clientTab('history', CUSTOMER_TABS)).toBe('history')
    expect(clientTab(['workspace', 'history'], CUSTOMER_TABS)).toBe('workspace')
    expect(clientTab('history', TENANT_TABS)).toBe('summary')
    expect(clientTab('invoices', CUSTOMER_TABS.filter(tab => tab !== 'invoices'))).toBe('summary')
    expect(clientTab(undefined, CUSTOMER_TABS)).toBe('summary')
  })
  it('builds links that keep the other query keys and leave the summary without a tab', () => {
    const items = clientTabItems(TENANT_TABS, 'workspace', { path: '/tenants/t-1', query: { returnTo: '/customers' } }, tab => tab.toUpperCase(), 'tenant-tab')
    expect(items.map(item => [item.key, item.label, item.active])).toEqual([['tenant-tab-summary', 'SUMMARY', false], ['tenant-tab-workspace', 'WORKSPACE', true], ['tenant-tab-operations', 'OPERATIONS', false]])
    expect(items[0]!.to).toEqual({ path: '/tenants/t-1', query: { returnTo: '/customers', tab: undefined } })
    expect(items[2]!.to).toEqual({ path: '/tenants/t-1', query: { returnTo: '/customers', tab: 'operations' } })
  })
})
