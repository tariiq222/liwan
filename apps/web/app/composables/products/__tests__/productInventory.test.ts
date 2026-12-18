import { describe, expect, it } from 'vitest'
import { inventoryTrackingOffered } from '../productInventory'
import { productInventoryRefusalKey } from '../productErrors'

describe('inventoryTrackingOffered', () => {
  it('offers the switch for a new product while inventory is writable', () => {
    expect(inventoryTrackingOffered(null, true)).toBe(true)
    expect(inventoryTrackingOffered(null, false)).toBe(false)
  })

  it('offers it for a saved product only when the server sent the key and inventory is writable', () => {
    expect(inventoryTrackingOffered({ track_inventory: false }, true)).toBe(true)
    expect(inventoryTrackingOffered({}, true)).toBe(false)
    expect(inventoryTrackingOffered({ track_inventory: true }, false)).toBe(false)
  })
})

describe('productInventoryRefusalKey', () => {
  it('names the refusal of the switch and of a type change', () => {
    expect(productInventoryRefusalKey({ status: 422, code: 'product_in_use' })).toBe('products.form.errors.productInUse')
  })

  it('leaves every other refusal to the generic message', () => {
    expect(productInventoryRefusalKey({ status: 422, code: 'invalid' })).toBeNull()
    expect(productInventoryRefusalKey({ status: 403, code: 'product_in_use' })).toBeNull()
    expect(productInventoryRefusalKey(null)).toBeNull()
  })
})
