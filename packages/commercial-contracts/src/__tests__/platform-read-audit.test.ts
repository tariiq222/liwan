const subject = 'a9e00877-ec70-45ec-a031-e667fbd97394'
import { describe, expect, it } from 'vitest'
import { AUDIT_PAGE_SIZE } from '../audit.js'
import { PLATFORM_READ_PAGE_SIZE } from '../platform/read/common.js'
import { PLATFORM_AUDIT_NAMED_SUBJECT_KINDS, PLATFORM_AUDIT_REASON_ACTIONS, platformAuditListInputSchema, platformAuditListSchema, platformCallListInputSchema, platformCallListSchema } from '../platform/read/audit.js'

const id = '11111111-1111-4111-8111-111111111111'
const at = '2026-12-22T10:00:00.000Z'
const event = {
  id, actor: 'account:7', actor_name: 'Staff', action: 'tenant.registered', subject: id, reason: 'Registered',
  subject_ref: { kind: 'tenant', name: 'Acme', customer_id: null, tenant_id: id, invoice_id: null }, created_at: at,
}
const call = { issuer: 'liwan-instance', actor_subject: subject, grant_id: null, id, actor_user_id: 7, capability: 'audit.read', method: 'POST', route: 'audit.list', target: null, result: 'authorized', status: null, code: null, created_at: at }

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
  it('lets the subject and the reason be withheld', () => {
    const withheld = { ...event, subject: null, reason: null }
    expect(platformAuditListSchema.safeParse({ items: [withheld], total: 1, page: 1, page_size: PLATFORM_READ_PAGE_SIZE }).success).toBe(true)
  })
  it('accepts an actor that is a label and refuses an e-mail or a typed name', () => {
    const list = (actor: string | null) => platformAuditListSchema.safeParse({ items: [{ ...event, actor }], total: 1, page: 1, page_size: PLATFORM_READ_PAGE_SIZE }).success
    for (const label of ['system', 'account:7', 'platform:12', '12', 'a.b_c:d-e', null]) expect(list(label), String(label)).toBe(true)
    for (const typed of ['staff@example.test', 'Typed Name', 'two words', '1@2', 'A'.repeat(3), 'x'.repeat(65)]) expect(list(typed), typed).toBe(false)
  })
  it('shows the reason of staff-typed actions only', () => {
    expect(PLATFORM_AUDIT_REASON_ACTIONS).toContain('tenant.registered')
    expect(PLATFORM_AUDIT_REASON_ACTIONS).toContain('operation.tenant.create.queued')
    expect(PLATFORM_AUDIT_REASON_ACTIONS).toContain('operation.health.failed')
    for (const action of [
      'auth.failed', 'auth.locked', 'shared_job.recovery_completed', 'shared_job.abandoned', 'catalog.sync_failed', 'invoice.voided', 'payment.intervention', 'order.accepted', 'customer.admin_login_changed', 'lead.updated', 'transfer.rejected', 'subscription.suspended',
      'billing_source.founding_confirmation_reconciled', 'registry.closure_recovery_requested', 'platform_actor.all_revoked',
      'subscription.billing_source_founding_retry_requested', 'subscription.billing_source_founding_retry_stopped',
      'subscription.billing_source_founding_retry_approved', 'subscription.billing_source_founding_retry_refused',
    ]) {
      expect(PLATFORM_AUDIT_REASON_ACTIONS, action).not.toContain(action)
    }
    // A plan or bundle revision can be offered to one customer, so its reason and name are never shown.
    expect(PLATFORM_AUDIT_REASON_ACTIONS.filter(action => /^(?:plan|bundle)\./.test(action))).toEqual([])
    expect(PLATFORM_AUDIT_NAMED_SUBJECT_KINDS).not.toContain('plan')
    expect(PLATFORM_AUDIT_NAMED_SUBJECT_KINDS).not.toContain('bundle')
    expect(new Set(PLATFORM_AUDIT_REASON_ACTIONS).size).toBe(PLATFORM_AUDIT_REASON_ACTIONS.length)
  })
  it('checks the audit filters with the console rules and a numeric page, and has no free-text search', () => {
    expect(platformAuditListInputSchema.parse({ action: 'order', from: '2026-01-01', to: '2026-01-31' })).toEqual({ page: 1, action: 'order', from: '2026-01-01', to: '2026-01-31' })
    expect(platformAuditListInputSchema.safeParse({ q: 'acme' }).success).toBe(false)
    expect(platformAuditListInputSchema.safeParse({ page: '2' }).success).toBe(false)
    for (const input of [{ page: 0 }, { page: 10_001 }, { extra: 1 }, { action: 'Bad Action' }, { customer_id: 'nope' }, { from: '2026-02-30' }, { from: '2026-02-01', to: '2026-01-01' }]) {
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
