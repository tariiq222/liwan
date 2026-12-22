import { SubscriptionsRecordListSchema, SubscriptionsRecordSchema } from '../index'

const RECORD = { id: 1, name: 'First record' }

describe('SubscriptionsRecordSchema', () => {
  it('is strict: it accepts exactly id and name', () => {
    expect(SubscriptionsRecordSchema.parse(RECORD)).toEqual(RECORD)
    expect(Object.keys(SubscriptionsRecordSchema.shape).sort()).toEqual(['id', 'name'])
    expect(() => SubscriptionsRecordSchema.parse({ ...RECORD, secret: 'x' })).toThrow()
  })

  it('rejects a missing name and a non-positive id', () => {
    expect(() => SubscriptionsRecordSchema.parse({ id: 1 })).toThrow()
    expect(() => SubscriptionsRecordSchema.parse({ ...RECORD, id: 0 })).toThrow()
  })
})

describe('SubscriptionsRecordListSchema', () => {
  it('wraps records with a total and rejects extra keys', () => {
    expect(SubscriptionsRecordListSchema.parse({ items: [RECORD], total: 1 })).toEqual({ items: [RECORD], total: 1 })
    expect(() => SubscriptionsRecordListSchema.parse({ items: [RECORD], total: 1, next: 2 })).toThrow()
    expect(() => SubscriptionsRecordListSchema.parse({ items: [RECORD], total: -1 })).toThrow()
  })
})
