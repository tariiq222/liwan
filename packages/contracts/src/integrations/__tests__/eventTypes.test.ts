import { describe, expect, it } from 'vitest'
import { IntegrationEventTypeListSchema } from '../eventTypes'

describe('integration event types route', () => {
  it('accepts an empty list and a registered type with its owner', () => {
    expect(IntegrationEventTypeListSchema.parse({ items: [], total: 0 }).total).toBe(0)
    const list = IntegrationEventTypeListSchema.parse({ items: [{ type: 'finance.invoice.paid', owner: 'liwan_finance' }], total: 1 })
    expect(list.items[0]?.owner).toBe('liwan_finance')
  })

  it('refuses a malformed type name, a missing or empty owner, an extra field and a missing total', () => {
    const item = { type: 'finance.invoice.paid', owner: 'liwan_finance' }
    expect(IntegrationEventTypeListSchema.safeParse({ items: [{ ...item, type: 'Bad Type' }], total: 1 }).success).toBe(false)
    expect(IntegrationEventTypeListSchema.safeParse({ items: [{ type: item.type }], total: 1 }).success).toBe(false)
    expect(IntegrationEventTypeListSchema.safeParse({ items: [{ ...item, owner: '' }], total: 1 }).success).toBe(false)
    expect(IntegrationEventTypeListSchema.safeParse({ items: [{ ...item, feature: 'crm.enabled' }], total: 1 }).success).toBe(false)
    expect(IntegrationEventTypeListSchema.safeParse({ items: [item] }).success).toBe(false)
  })
})
