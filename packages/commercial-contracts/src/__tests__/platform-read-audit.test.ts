import { describe, expect, it } from 'vitest'
import { AUDIT_PAGE_SIZE } from '../audit.js'
import { PLATFORM_READ_PAGE_SIZE } from '../platform/read/common.js'
import { platformAuditListInputSchema, platformAuditListSchema, platformCallListInputSchema, platformCallListSchema } from '../platform/read/audit.js'

const id = '11111111-1111-4111-8111-111111111111'
const at = '2026-12-22T10:00:00.000Z'
const event = {
  id, actor: 'account:7', actor_name: 'Staff', action: 'tenant.registered', subject: id, reason: 'Registered',
  subject_ref: { kind: 'tenant', name: 'Acme', customer_id: null, tenant_id: id, invoice_id: null }, created_at: at,
}
const call = { id, actor_user_id: 7, capability: 'audit.read', method: 'POST', route: 'audit.list', target: null, result: 'authorized', status: null, code: null, created_at: at }

describe('platform read contracts: audit', () => {
  it('lists with the same page size as the console feed it reuses', () => {
    expect(PLATFORM_READ_PAGE_SIZE).toBe(AUDIT_PAGE_SIZE)
  })
  it('accepts the audit list and refuses an extra key in it, in an item or in a subject', () => {
    const valid = { items: [event], total: 1, page: 1, page_size: PLATFORM_READ_PAGE_SIZE }
    expect(platformAuditListSchema.safeParse(valid).success).toBe(true)
    expect(platformAuditListSchema.safeParse({ ...valid, extra: 1 }).success).toBe(false)
    expect(platformAuditListSchema.safeParse({ ...valid, items: [{ ...event, metadata: {} }] }).success).toBe(false)
    expect(platformAuditListSchema.safeParse({ ...valid, items: [{ ...event, subject_ref: { ...event.subject_ref, email: 'x' } }] }).success).toBe(false)
  })
  it('accepts the platform call list and refuses an extra key', () => {
    const valid = { items: [call], total: 1, page: 1, page_size: PLATFORM_READ_PAGE_SIZE }
    expect(platformCallListSchema.safeParse(valid).success).toBe(true)
    expect(platformCallListSchema.safeParse({ ...valid, items: [{ ...call, ip: '1.2.3.4' }] }).success).toBe(false)
  })
  it('checks the audit filters with the console rules and a numeric page', () => {
    expect(platformAuditListInputSchema.parse({ q: ' acme ', action: 'order', from: '2026-01-01', to: '2026-01-31' })).toEqual({ page: 1, q: 'acme', action: 'order', from: '2026-01-01', to: '2026-01-31' })
    expect(platformAuditListInputSchema.safeParse({ page: '2' }).success).toBe(false)
    for (const input of [{ page: 0 }, { page: 10_001 }, { extra: 1 }, { action: 'Bad Action' }, { customer_id: 'nope' }, { from: '2026-02-30' }, { q: '' }, { from: '2026-02-01', to: '2026-01-01' }]) {
      expect(platformAuditListInputSchema.safeParse(input).success).toBe(false)
    }
  })
  it('checks the platform call filters', () => {
    expect(platformCallListInputSchema.parse({ actor_user_id: 7, capability: 'audit.read', result: 'refused', route: 'audit.list' })).toMatchObject({ page: 1, result: 'refused' })
    for (const input of [{ actor_user_id: 0 }, { capability: 'nope' }, { result: 'nope' }, { route: '' }, { extra: 1 }, { page: 0 }]) {
      expect(platformCallListInputSchema.safeParse(input).success).toBe(false)
    }
  })
})
