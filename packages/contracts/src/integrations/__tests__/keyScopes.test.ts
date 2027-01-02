import { describe, expect, it } from 'vitest'
import { IntegrationKeyBindingOptionListSchema, IntegrationKeyScopeListSchema } from '../keyScopes'

describe('integration key scope routes', () => {
  it('accepts an empty scope list and a registered scope', () => {
    expect(IntegrationKeyScopeListSchema.parse({ items: [], total: 0 }).total).toBe(0)
    const list = IntegrationKeyScopeListSchema.parse({ items: [{ key: 'crm.leads.create', binding_model: 'crm.lead.intake', needs_customer: false }], total: 1 })
    expect(list.items[0]?.binding_model).toBe('crm.lead.intake')
  })

  it('accepts the registered secret-only founding execution scope in settings', () => {
    const item = { key: 'subscriptions.founding.execute', binding_model: null, needs_customer: false }
    expect(IntegrationKeyScopeListSchema.parse({ items: [item], total: 1 }).items).toEqual([item])
    expect(IntegrationKeyScopeListSchema.safeParse({ items: [{ ...item, extra: true }], total: 1 }).success).toBe(false)
  })

  it('refuses an unknown scope, a missing field and an extra field', () => {
    const item = { key: 'subscriptions.read', binding_model: null, needs_customer: false }
    expect(IntegrationKeyScopeListSchema.safeParse({ items: [{ ...item, key: 'made.up' }], total: 1 }).success).toBe(false)
    expect(IntegrationKeyScopeListSchema.safeParse({ items: [{ key: item.key }], total: 1 }).success).toBe(false)
    expect(IntegrationKeyScopeListSchema.safeParse({ items: [{ ...item, extra: 1 }], total: 1 }).success).toBe(false)
    expect(IntegrationKeyScopeListSchema.safeParse({ items: [item] }).success).toBe(false)
  })

  it('a scope option has no browser_safe', () => {
    const item = { key: 'crm.leads.create', browser_safe: true, binding_model: 'crm.lead.intake', needs_customer: false }
    expect(IntegrationKeyScopeListSchema.safeParse({ items: [item], total: 1 }).success).toBe(false)
  })

  it('parses binding options as {items,total} and refuses a bad id or an extra field', () => {
    expect(IntegrationKeyBindingOptionListSchema.parse({ items: [{ id: 3, name: 'نموذج الموقع' }], total: 1 }).items).toHaveLength(1)
    expect(IntegrationKeyBindingOptionListSchema.safeParse({ items: [{ id: 0, name: 'x' }], total: 1 }).success).toBe(false)
    expect(IntegrationKeyBindingOptionListSchema.safeParse({ items: [{ id: 1, name: 'x', model: 'm' }], total: 1 }).success).toBe(false)
  })
})
