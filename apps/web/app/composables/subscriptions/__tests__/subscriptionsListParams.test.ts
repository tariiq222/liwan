import { describe, expect, it } from 'vitest'
import { SUBSCRIPTIONS_PAGE_SIZE, parseSubscriptionsListQuery, subscriptionsApiQuery } from '../subscriptionsListParams'

describe('subscriptions list query', () => {
  it('reads the search, the status and the page from the URL', () => {
    expect(parseSubscriptionsListQuery({ q: ' نخيل ', status: 'active', page: '3' })).toEqual({ q: 'نخيل', status: 'active', page: 3 })
  })

  it('falls back to the default for anything unknown', () => {
    expect(parseSubscriptionsListQuery({ status: 'archived', page: '-2' })).toEqual({ q: '', status: null, page: 1 })
    expect(parseSubscriptionsListQuery({})).toEqual({ q: '', status: null, page: 1 })
  })

  it('sends only the filters that are set, then the page window', () => {
    expect(subscriptionsApiQuery({ q: '', status: null, page: 1 })).toEqual({ limit: SUBSCRIPTIONS_PAGE_SIZE, offset: 0 })
    expect(subscriptionsApiQuery({ q: 'SUB', status: 'suspended', page: 3 })).toEqual({ q: 'SUB', status: 'suspended', limit: SUBSCRIPTIONS_PAGE_SIZE, offset: 2 * SUBSCRIPTIONS_PAGE_SIZE })
  })
})
