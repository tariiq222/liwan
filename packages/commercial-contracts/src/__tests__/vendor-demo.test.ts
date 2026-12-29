import { expect, it } from 'vitest'
import * as contracts from '../index.js'

it('accepts a reason and typed target only, never a cooldown override or caller identity', () => {
  expect(contracts).toHaveProperty('vendorDemoDropInputSchema')
  const input = { confirm_slug: 'demo-012345abcdef', reason: 'Repeated abusive uploads' }
  expect(contracts.vendorDemoDropInputSchema.safeParse(input).success).toBe(true)
  for (const extra of [{ clear_cooldown: true }, { operator: 'account:1' }, { reason: ' ' }, { confirm_slug: 'other' }]) {
    expect(contracts.vendorDemoDropInputSchema.safeParse({ ...input, ...extra }).success).toBe(false)
  }
})

it('the staff listing accepts operational fields and refuses visitor identity or entry handles', () => {
  expect(contracts).toHaveProperty('vendorDemoListSchema')
  const item = { slug: 'demo-012345abcdef', state: 'active', created_at: '2026-12-29T12:00:00.000Z', expires_at: '2026-12-30T12:00:00.000Z', extended_count: 0, cleanup: 'not_requested' }
  const list = { items: [item], total: 1, page: 1, page_size: 25, capacity: { used: 1, limit: 5 } }
  expect(contracts.vendorDemoListSchema.safeParse(list).success).toBe(true)
  for (const extra of [{ lead_id: 3 }, { email: 'visitor@example.test' }, { host: 'demo.example.test' }, { status_handle: 'secret' }]) {
    expect(contracts.vendorDemoListSchema.safeParse({ ...list, items: [{ ...item, ...extra }] }).success).toBe(false)
  }
})
