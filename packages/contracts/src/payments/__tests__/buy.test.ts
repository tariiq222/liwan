import { describe, expect, it } from 'vitest'
import { BuyLinkCreateSchema, BuyLinkIssuedSchema, BuyLinkPreviewSchema, BuyLinkQuoteRequestSchema, BuyLinkOrderSchema, BuyLinkChallengeSchema, BuyLinkQuoteSchema } from '../index'

const create = { product_id: 4, customer_id: null, min_quantity: 1, max_quantity: 8, expires_at: '2027-01-02T12:00:00Z' }
describe('buy links', () => {
  it('accepts public and customer-bound links but refuses untrusted pricing and inverted quantity bounds', () => {
    expect(BuyLinkCreateSchema.safeParse(create).success).toBe(true)
    expect(BuyLinkCreateSchema.safeParse({ ...create, customer_id: 7 }).success).toBe(true)
    for (const extra of [{ total: 1 }, { product_kind: 'ordinary' }]) expect(BuyLinkCreateSchema.safeParse({ ...create, ...extra }).success).toBe(false)
    for (const changes of [{ min_quantity: 0 }, { max_quantity: 0 }, { max_quantity: 1000001 }, { min_quantity: 2.5 }, { min_quantity: 9 }, { customer_id: -1 }, { expires_at: 'tomorrow' }]) expect(BuyLinkCreateSchema.safeParse({ ...create, ...changes }).success).toBe(false)
  })
  it('never accepts a customer identity in a public quote or preview', () => {
    const quote = { access_token: 'link_token_123456789012345', buyer_token: 'buyer_token_123456789012345', quantity: 2 }
    expect(BuyLinkQuoteRequestSchema.safeParse(quote).success).toBe(true)
    expect(BuyLinkQuoteRequestSchema.safeParse({ ...quote, customer_id: 7 }).success).toBe(false)
    expect(BuyLinkQuoteRequestSchema.safeParse({ ...quote, access_token: 'short' }).success).toBe(false)
    expect(BuyLinkQuoteRequestSchema.safeParse({ ...quote, buyer_token: 'bad.token.12345678901234567890' }).success).toBe(false)
    expect(BuyLinkQuoteSchema.safeParse({ quote_token: 'quote_token_123456789012345', quantity: 2, total: 0, currency: 'SAR', product_name: 'Product' }).success).toBe(false)
    expect(BuyLinkPreviewSchema.safeParse({ product_name: 'Product', min_quantity: 1, max_quantity: 8, expires_at: create.expires_at, customer_bound: true, customer_name: 'Private' }).success).toBe(false)
    expect(BuyLinkChallengeSchema.safeParse({ challenge_id: 'd015bc78-a4dc-4b06-b73e-771133ac16cc', resend_after: 60 }).success).toBe(true)
  })
  it('accepts only an existing order pay target and an opaque buy landing path', () => {
    expect(BuyLinkOrderSchema.safeParse({ path: '/pay/order/9?access_token=a-b_c' }).success).toBe(true)
    for (const path of ['https://evil.test/pay/order/9?access_token=x', '//evil.test', '/pay/invoice/9?access_token=x', '/pay/order/0?access_token=x', '/pay/order/1234567890123?access_token=x', '/pay/order/9?access_token=x&next=bad']) expect(BuyLinkOrderSchema.safeParse({ path }).success).toBe(false)
    const link = { id: 1, product: { id: 4, name: 'Product' }, customer: null, min_quantity: 1, max_quantity: 8, expires_at: create.expires_at, state: 'active' }
    expect(BuyLinkIssuedSchema.safeParse({ link, path: '/pay/buy/opaque_token_123456789012345' }).success).toBe(true)
    expect(BuyLinkIssuedSchema.safeParse({ link, path: '/pay/buy/token?customer_id=7' }).success).toBe(false)
  })
})
