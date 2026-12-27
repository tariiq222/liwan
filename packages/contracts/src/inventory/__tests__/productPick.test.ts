import { expect, it } from 'vitest'
import { InventoryProductPickListSchema } from '../index'

it('accepts only named variant references in the stock choice list, with no catalog or price shape', () => {
  const variant = { id: 97, name: '[BLUE] Bolt (Blue)' }
  const list = { items: [variant], total: 1 }
  expect(InventoryProductPickListSchema.parse(list)).toEqual(list)
  for (const extra of [{ product_tmpl_id: 12 }, { amount_total: 99 }, { cost: 10 }, { currency: { name: 'SAR' } }]) {
    expect(() => InventoryProductPickListSchema.parse({ items: [{ ...variant, ...extra }], total: 1 })).toThrow()
  }
  expect(() => InventoryProductPickListSchema.parse({ items: [{ ...variant, id: 0 }], total: 1 })).toThrow()
})
