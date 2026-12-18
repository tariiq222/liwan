import { InventoryRecordListSchema, InventoryRecordSchema } from '../index'

const RECORD = { id: 1, name: 'First record' }

describe('InventoryRecordSchema', () => {
  it('is strict: it accepts exactly id and name', () => {
    expect(InventoryRecordSchema.parse(RECORD)).toEqual(RECORD)
    expect(Object.keys(InventoryRecordSchema.shape).sort()).toEqual(['id', 'name'])
    expect(() => InventoryRecordSchema.parse({ ...RECORD, secret: 'x' })).toThrow()
  })

  it('rejects a missing name and a non-positive id', () => {
    expect(() => InventoryRecordSchema.parse({ id: 1 })).toThrow()
    expect(() => InventoryRecordSchema.parse({ ...RECORD, id: 0 })).toThrow()
  })
})

describe('InventoryRecordListSchema', () => {
  it('wraps records with a total and rejects extra keys', () => {
    expect(InventoryRecordListSchema.parse({ items: [RECORD], total: 1 })).toEqual({ items: [RECORD], total: 1 })
    expect(() => InventoryRecordListSchema.parse({ items: [RECORD], total: 1, next: 2 })).toThrow()
    expect(() => InventoryRecordListSchema.parse({ items: [RECORD], total: -1 })).toThrow()
  })
})
