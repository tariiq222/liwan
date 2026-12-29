import { describe, expect, it } from 'vitest'
import { CrmLeadIntakeResponseSchema } from '../intake'
import { CrmBellRowSchema } from '../notification'

const term = { ar: { singular: 'فرصة', plural: 'فرص' }, en: { singular: 'Opportunity', plural: 'Opportunities' }, gender: 'f' }

describe('sales reception and alerts', () => {
  it('distinguishes a saved manual-review receipt from normal received', () => {
    expect(CrmLeadIntakeResponseSchema.safeParse({ status: 'review' }).success).toBe(true)
    expect(CrmLeadIntakeResponseSchema.safeParse({ status: 'review', lead_id: 1 }).success).toBe(false)
  })
  it('opens a linked quote alert or the manager queue for a conflict', () => {
    const row = { id: 1, title: 'Visitor', count: 1, term, created_at: '2026-12-29T12:00:00Z', is_read: false }
    expect(CrmBellRowSchema.safeParse({ ...row, kind: 'crm.sales_request', opportunity_id: 1 }).success).toBe(true)
    expect(CrmBellRowSchema.safeParse({ ...row, kind: 'crm.sales_review', opportunity_id: null }).success).toBe(true)
  })
})
