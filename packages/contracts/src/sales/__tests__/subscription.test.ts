import { describe, expect, it } from 'vitest'
import { SalesOrderSubscriptionPutSchema, SalesOrderSubscriptionSchema, SubscriptionContractSchema } from '../index'

const TERMS = {
  cycle: 'monthly', founding_ends_on: '2027-01-24', admin_name: 'سارة', admin_login: 'sara@rowad.example.sa', workspace_slug: null, currency: 'SAR',
  lines: [{ product_id: 7, name: 'مقاعد', quantity: 3, unit_price: 43.47 }],
}
const PUT = { cycle: 'yearly', founding_ends_on: '2027-01-24', admin_name: 'Sara', admin_login: 'sara@rowad.example.sa' }
const CONTRACT = {
  order: { id: 4, number: 'S00004', state: 'confirmed' }, cycle: 'quarterly', founding_ends_on: '2027-01-24', currency: 'SAR',
  amount_total: 345, prepaid: 172.5, answer: 'accepted', answered_at: '2027-01-10T08:00:00Z', signed_by: 'Mona',
  signed_at: '2027-01-10T08:00:00Z', signature_method: 'drawn',
}

describe('the subscription of an order', () => {
  it('is empty for an ordinary quotation and carries the terms, the problem or the subscription', () => {
    for (const shape of [
      { terms: null, problem: null, subscription: null },
      { terms: TERMS, problem: { reason: 'founding_ends_on_missing', message: 'Save the subscription terms again' }, subscription: null },
      { terms: TERMS, problem: { reason: 'customer_has_live_subscription', message: 'x' }, subscription: null },
      { terms: { ...TERMS, admin_name: null, admin_login: null }, problem: { reason: 'administrator_missing', message: 'x' }, subscription: null },
      { terms: { ...TERMS, admin_name: null, admin_login: null }, problem: null, subscription: { id: 9, reference: 'SUB-00009', status: 'founding' } },
    ]) expect(SalesOrderSubscriptionSchema.parse(shape)).toEqual(shape)
  })

  it('is strict at every level', () => {
    const shape = { terms: TERMS, problem: null, subscription: null }
    for (const bad of [
      { ...shape, extra: 1 },
      { terms: TERMS, problem: null },
      { ...shape, terms: { ...TERMS, cycle: 'weekly' } },
      { ...shape, terms: { ...TERMS, lines: [{ ...TERMS.lines[0], discount: 1 }] } },
      { ...shape, problem: { reason: 'other', message: 'x' } },
      { ...shape, subscription: { id: 9, reference: 'SUB-00009', status: 'grace' } },
    ]) expect(() => SalesOrderSubscriptionSchema.parse(bad)).toThrow()
  })
})

describe('the terms a seller writes', () => {
  it('are all required and nothing else is accepted', () => {
    expect(SalesOrderSubscriptionPutSchema.parse(PUT)).toEqual(PUT)
    for (const key of Object.keys(PUT)) {
      expect(() => SalesOrderSubscriptionPutSchema.parse({ ...PUT, [key]: undefined })).toThrow()
      expect(() => SalesOrderSubscriptionPutSchema.parse({ ...PUT, [key]: '' })).toThrow()
    }
    expect(() => SalesOrderSubscriptionPutSchema.parse({ ...PUT, customer_id: 3 })).toThrow()
  })

  it('may choose the workspace address, and the administrator login is an email of at most 100 characters', () => {
    for (const workspace_slug of [null, 'rowad']) expect(SalesOrderSubscriptionPutSchema.parse({ ...PUT, workspace_slug })).toEqual({ ...PUT, workspace_slug })
    for (const bad of [{ workspace_slug: 'a_b' }, { admin_login: 'sara' }, { admin_login: `${'a'.repeat(60)}@${'b'.repeat(37)}.sa` }]) {
      expect(() => SalesOrderSubscriptionPutSchema.parse({ ...PUT, ...bad })).toThrow()
    }
  })
})

describe('the contract of a subscription', () => {
  it('is the signed quotation, unsigned when the customer only accepted', () => {
    expect(SubscriptionContractSchema.parse(CONTRACT)).toEqual(CONTRACT)
    const unsigned = { ...CONTRACT, answer: null, answered_at: null, signed_by: null, signed_at: null, signature_method: null }
    expect(SubscriptionContractSchema.parse(unsigned)).toEqual(unsigned)
    for (const bad of [{ signature: 'x' }, { prepaid: null }, { order: { id: 4, number: 'S00004', state: 'sale' } }]) {
      expect(() => SubscriptionContractSchema.parse({ ...CONTRACT, ...bad })).toThrow()
    }
  })
})
