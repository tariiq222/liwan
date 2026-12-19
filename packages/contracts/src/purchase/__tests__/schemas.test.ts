import { PurchaseRecordListSchema, PurchaseRecordSchema } from '../index'

const RECORD = { id: 1, name: 'First record' }

describe('PurchaseRecordSchema', () => {
  it('is strict: it accepts exactly id and name', () => {
    expect(PurchaseRecordSchema.parse(RECORD)).toEqual(RECORD)
    expect(Object.keys(PurchaseRecordSchema.shape).sort()).toEqual(['id', 'name'])
    expect(() => PurchaseRecordSchema.parse({ ...RECORD, secret: 'x' })).toThrow()
  })

  it('rejects a missing name and a non-positive id', () => {
    expect(() => PurchaseRecordSchema.parse({ id: 1 })).toThrow()
    expect(() => PurchaseRecordSchema.parse({ ...RECORD, id: 0 })).toThrow()
  })
})

describe('PurchaseRecordListSchema', () => {
  it('wraps records with a total and rejects extra keys', () => {
    expect(PurchaseRecordListSchema.parse({ items: [RECORD], total: 1 })).toEqual({ items: [RECORD], total: 1 })
    expect(() => PurchaseRecordListSchema.parse({ items: [RECORD], total: 1, next: 2 })).toThrow()
    expect(() => PurchaseRecordListSchema.parse({ items: [RECORD], total: -1 })).toThrow()
  })
})
