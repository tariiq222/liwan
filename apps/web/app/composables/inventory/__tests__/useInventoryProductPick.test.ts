import { describe, expect, it } from 'vitest'
import { INVENTORY_PRODUCT_PICK_ENDPOINT, inventoryProductPickSearch } from '../useInventoryProductPick'
import { productPickSearch } from '../../useProductPick'

describe('inventory variant picker searches', () => {
  it('uses the stock variant endpoint and bounds empty and trimmed searches', () => {
    expect(INVENTORY_PRODUCT_PICK_ENDPOINT).toBe('/api/v1/inventory/products/pick')
    expect(inventoryProductPickSearch('  ')).toEqual({ key: ['inventory', 'products', 'pick', ''], query: { q: undefined, limit: 50 } })
    expect(inventoryProductPickSearch(' BLUE ').query).toEqual({ q: 'BLUE', limit: 50 })
  })
  it('isolates stock variant ids from catalog template ids and other searches', () => {
    expect(inventoryProductPickSearch('a').key).not.toEqual(productPickSearch('a').key)
    expect(inventoryProductPickSearch('a').key).not.toEqual(inventoryProductPickSearch('b').key)
  })
})
