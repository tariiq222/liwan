import { describe, expect, it } from 'vitest'
import { inventoryErrorKey, inventoryErrorMessage, negativeStockHidden, negativeStockItems, stockAccountsMissing, valuationInUse } from '../inventoryErrors'

const ref = (id: number, name: string) => ({ id, name })

describe('negativeStockItems', () => {
  it('reads the products a refused move would leave below zero', () => {
    const error = { status: 422, code: 'negative_stock', details: { items: [{ product: ref(1, 'زيت'), location: ref(2, 'المخزن/رف'), quantity_after: -3 }] } }
    expect(negativeStockItems(error)).toEqual([{ product: 'زيت', location: 'المخزن/رف', quantity: -3 }])
  })

  it('reads the negative balances that keep the block setting from being turned on', () => {
    const error = { status: 422, code: 'negative_stock_exists', details: { items: [{ product: ref(1, 'سكر'), location: ref(2, 'مخزن'), quantity: -1.5 }], hidden: 0 } }
    expect(negativeStockItems(error)).toEqual([{ product: 'سكر', location: 'مخزن', quantity: -1.5 }])
  })

  it('counts the negative balances the caller reads nothing about', () => {
    expect(negativeStockHidden({ status: 422, code: 'negative_stock_exists', details: { items: [], hidden: 3 } })).toBe(3)
    expect(negativeStockHidden({ status: 422, code: 'negative_stock_exists', details: { items: [] } })).toBe(0)
    expect(negativeStockHidden({ status: 422, code: 'negative_stock', details: { items: [], hidden: 3 } })).toBe(0)
    expect(negativeStockHidden(null)).toBe(0)
  })

  it('is empty for any other refusal or a malformed list', () => {
    expect(negativeStockItems({ status: 422, code: 'invalid', details: { items: [] } })).toEqual([])
    expect(negativeStockItems({ status: 422, code: 'negative_stock', details: { items: [{ product: 'x' }] } })).toEqual([])
    expect(negativeStockItems({ status: 403, code: 'negative_stock', details: {} })).toEqual([])
    expect(negativeStockItems(null)).toEqual([])
  })
})

describe('inventoryErrorKey', () => {
  it.each([
    [{ status: 422, code: 'negative_stock' }, 'inventory.errors.negativeStock'],
    [{ status: 422, code: 'negative_stock_exists' }, 'inventory.errors.negativeStockExists'],
    [{ status: 422, code: 'invalid_state' }, 'inventory.errors.invalidState'],
    [{ status: 422, code: 'product_in_use' }, 'inventory.errors.productInUse'],
    [{ status: 422, code: 'location_in_use' }, 'inventory.errors.locationInUse'],
    [{ status: 422, code: 'not_storable' }, 'inventory.errors.notStorable'],
    [{ status: 422, code: 'valuation_in_use' }, 'inventory.errors.valuationInUse'],
    [{ status: 422, code: 'stock_accounts_missing' }, 'inventory.errors.stockAccountsMissing'],
    [{ status: 422, code: 'nothing_to_close' }, 'inventory.errors.nothingToClose'],
    [{ status: 422, code: 'period_locked', field: 'date' }, 'inventory.errors.periodLocked'],
    [{ status: 409, code: 'closing_changed' }, 'inventory.errors.closingChanged'],
    [{ status: 403, code: 'feature_not_included' }, 'inventory.errors.featureNotIncluded'],
    [{ status: 403, code: 'forbidden' }, 'inventory.errors.forbidden'],
    [{ status: 404, code: 'not_found' }, 'inventory.errors.notFound'],
    [{ status: 409, code: 'conflict' }, 'inventory.errors.conflict'],
  ])('names %j in its own words', (error, key) => {
    expect(inventoryErrorKey(error)).toBe(key)
  })

  it('leaves a field error or a server failure to the generic message', () => {
    expect(inventoryErrorKey({ status: 422, code: 'invalid', field: 'quantity' })).toBeNull()
    expect(inventoryErrorKey({ status: 500 })).toBeNull()
  })

  it('falls back to the caller for a refusal without its own sentence', () => {
    const t = (key: string) => `t:${key}`
    expect(inventoryErrorMessage({ status: 409 }, t, () => 'generic')).toBe('t:inventory.errors.conflict')
    expect(inventoryErrorMessage({ status: 500 }, t, () => 'generic')).toBe('generic')
  })
})

describe('valuation refusals', () => {
  const details = { stock_on_hand: 3, open_period_moves: 4, unclosed_companies: 1, next_step: 'stock_closing' }

  it('reads the counts that keep a valuation switch from being made', () => {
    expect(valuationInUse({ status: 422, code: 'valuation_in_use', details })).toEqual(details)
  })

  it('is empty for any other refusal or malformed details', () => {
    expect(valuationInUse({ status: 422, code: 'valuation_in_use', details: { stock_on_hand: 3 } })).toBeNull()
    expect(valuationInUse({ status: 422, code: 'invalid', details })).toBeNull()
    expect(valuationInUse({ status: 409, code: 'valuation_in_use', details })).toBeNull()
    expect(valuationInUse(null)).toBeNull()
  })

  it('lists the stock accounts the chart lacks', () => {
    expect(stockAccountsMissing({ status: 422, code: 'stock_accounts_missing', details: { missing: ['stock_journal'] } })).toEqual(['stock_journal'])
    expect(stockAccountsMissing({ status: 422, code: 'stock_accounts_missing', details: { missing: ['bank'] } })).toEqual([])
    expect(stockAccountsMissing({ status: 422, code: 'invalid' })).toEqual([])
  })
})
