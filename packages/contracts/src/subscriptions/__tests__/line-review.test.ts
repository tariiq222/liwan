import { describe, expect, it } from 'vitest'
import { SubscriptionSetLinesSchema } from '../index'

const row = { id: 11, product_id: 21, quantity: 2, unit_price: 12.34567, free_until: null, options: null }
const body = { reason: 'agreed price', lines: [{ product_id: 21, quantity: 3 }], expected_revision: 4, expected_lines: [row] }
describe('atomic whole-line replacement contract', () => {
  it('requires the revision and every originally reviewed editable value, preserving fractional prices', () => {
    expect(SubscriptionSetLinesSchema.parse(body).expected_lines).toEqual([row])
    for (const field of ['id', 'product_id', 'quantity', 'unit_price', 'free_until', 'options']) {
      const incomplete = { ...row } as Record<string, unknown>; delete incomplete[field]
      expect(SubscriptionSetLinesSchema.safeParse({ ...body, expected_lines: [incomplete] }).success, field).toBe(false)
    }
    expect(SubscriptionSetLinesSchema.safeParse({ reason: body.reason, lines: body.lines }).success).toBe(false)
  })
  it('keeps no choice distinct from a base-only module choice and rejects duplicate row identities', () => {
    expect(SubscriptionSetLinesSchema.parse({ ...body, expected_lines: [{ ...row, options: [] }] }).expected_lines[0]!.options).toEqual([])
    expect(SubscriptionSetLinesSchema.safeParse({ ...body, expected_lines: [row, { ...row, product_id: 22 }] }).success).toBe(false)
    expect(SubscriptionSetLinesSchema.safeParse({ ...body, expected_lines: [{ ...row, actor_user_id: 42 }] }).success).toBe(false)
  })
})
