import { describe, expect, it } from 'vitest'
import { CrmIntakeCreateSchema, CrmLeadIntakeRequestSchema } from '../intake'

const identity = { name: 'طارق', company: 'ليوان', email: 'tariq@example.com', phone: '+966501234567' }
const quote = { id: '550e8400-e29b-41d4-a716-446655440000', company: 'شركة', activity: 'تجارة', contact: 'registered' }

describe('server sales requests', () => {
  it('accepts the exact nested quote and explicit alternate contact', () => {
    expect(CrmLeadIntakeRequestSchema.safeParse({ ...identity, sales_request: quote }).success).toBe(true)
    expect(CrmLeadIntakeRequestSchema.safeParse({ ...identity, sales_request: { ...quote, contact: 'alternate', contact_name: 'Jane', contact_mobile: '+447700900123' } }).success).toBe(true)
    expect(CrmLeadIntakeRequestSchema.safeParse({ ...identity, sales_request: { ...quote, contact: 'alternate', contact_name: 'علي', contact_mobile: '+966551234567' } }).success).toBe(true)
  })

  it('refuses missing, forged or stale quote fields', () => {
    for (const sales_request of [
      { ...quote, company: 'x'.repeat(121) }, { ...quote, activity: 'x'.repeat(121) }, {}, { ...quote, id: 'not-uuid' }, { ...quote, activity: '' }, { ...quote, contact: 'alternate' },
      { ...quote, contact_mobile: '+966551234567' }, { ...quote, contact: 'alternate', contact_name: 'علي', contact_mobile: 'bad' },
      { ...quote, message: 'old consent' }, { ...quote, source: 'hot' },
    ]) expect(CrmLeadIntakeRequestSchema.safeParse({ ...identity, sales_request }).success).toBe(false)
  })

  it('refuses a website form name together with a sales request', () => {
    expect(CrmLeadIntakeRequestSchema.safeParse({ ...identity, form: 'pricing', sales_request: quote }).success).toBe(false)
  })

  it('makes sales reception an explicit server-only setting, off by default', () => {
    expect(CrmIntakeCreateSchema.parse({ name: 'طلبات', source_id: 1 }).allow_sales_requests).toBe(false)
    expect(CrmIntakeCreateSchema.safeParse({ name: 'طلبات', source_id: 1, allow_sales_requests: true }).success).toBe(true)
    expect(CrmIntakeCreateSchema.safeParse({ name: 'عام', source_id: 1, mode: 'web_form', allow_sales_requests: true }).success).toBe(false)
  })
})
