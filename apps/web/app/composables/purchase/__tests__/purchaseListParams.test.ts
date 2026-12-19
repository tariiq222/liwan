import { describe, expect, it } from 'vitest'
import { PURCHASE_PAGE_SIZE, parsePurchaseListQuery, purchaseApiQuery } from '../purchaseListParams'

describe('the purchase list URL', () => {
  it('reads the filters from the query and ignores anything unknown', () => {
    expect(parsePurchaseListQuery({ q: ' نخيل ', state: 'confirmed', receipt: 'partial', billing: 'to_bill', page: '3' }))
      .toEqual({ q: 'نخيل', state: 'confirmed', receipt: 'partial', billing: 'to_bill', page: 3 })
    expect(parsePurchaseListQuery({ state: 'sale', receipt: 'x', billing: ['billed', 'none'], page: '-2' }))
      .toEqual({ q: '', state: null, receipt: null, billing: 'billed', page: 1 })
  })

  it('sends only the chosen filters, with the page as limit and offset', () => {
    expect(purchaseApiQuery(parsePurchaseListQuery({}))).toEqual({ limit: PURCHASE_PAGE_SIZE, offset: 0 })
    expect(purchaseApiQuery(parsePurchaseListQuery({ q: 'x', state: 'draft', receipt: 'full', billing: 'billed', page: '2' })))
      .toEqual({ q: 'x', state: 'draft', receipt_status: 'full', billing_status: 'billed', limit: PURCHASE_PAGE_SIZE, offset: PURCHASE_PAGE_SIZE })
  })
})
