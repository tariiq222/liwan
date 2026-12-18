import { describe, expect, it } from 'vitest'
import {
  FinanceActionBlockReasonSchema,
  FinanceApprovalApproveSchema,
  FinanceApprovalDefaultProcessSchema,
  FinanceApprovalDetailSchema,
  FinanceApprovalErrorCodeSchema,
  FinanceApprovalProcessArchiveSchema,
  FinanceApprovalProcessBindingSchema,
  FinanceApprovalProcessEditorPatchSchema,
  FinanceApprovalProcessEditorQuerySchema,
  FinanceApprovalProcessEditorSchema,
  FinanceApprovalRejectSchema,
  FinanceApprovalResolverListSchema,
  FinanceApprovalSubmitSchema,
  FinanceApprovalSummarySchema,
  FinanceApprovalWithdrawSchema,
} from '../..'

const USER = { id: 3, user_id: 3, name: 'Reviewer' }
const STAGE = { name: 'Review', resolver: 'finance_reviewers', resolver_label: 'Finance reviewers', reviewers: [] }
const SUMMARY = {
  required: true, status: 'pending', frozen: true, request_id: 5, revision: 0, document_revision: 1,
  allowed_actions: ['reject'], blocked_actions: [{ action: 'approve', reason: 'segregation_violation' }],
}
const EVENT = { id: 1, kind: 'submitted', actor: USER, comment: '', cycle: 1, created_at: '2026-12-16T09:00:00Z' }

describe('finance approval projection', () => {
  it.each(['not_required', 'not_submitted', 'pending', 'approved', 'rejected', 'withdrawn'])('accepts the derived status %s', (status) => {
    expect(FinanceApprovalSummarySchema.parse({ ...SUMMARY, status }).status).toBe(status)
  })

  it('requires the nullable history fields even for readers without access to them', () => {
    const detail = { ...SUMMARY, request_id: null, revision: null, steps: null, events: null, cycle: null, process_revision: null }
    expect(FinanceApprovalDetailSchema.parse(detail)).toEqual(detail)
    expect(() => FinanceApprovalDetailSchema.parse(SUMMARY)).toThrow()
    expect(() => FinanceApprovalSummarySchema.parse(detail)).toThrow()
  })

  it.each(['waiting', 'pending', 'approved', 'rejected', 'cancel', 'skipped'])('accepts the shared stage status %s', (status) => {
    const detail = { ...SUMMARY, steps: [{ ...STAGE, sequence: 1, status }], events: [EVENT], cycle: 1, process_revision: 0 }
    expect(FinanceApprovalDetailSchema.parse(detail)).toEqual(detail)
    expect(() => FinanceApprovalDetailSchema.parse({ ...detail, events: [{ ...EVENT, private_field: true }] })).toThrow()
    expect(() => FinanceApprovalDetailSchema.parse({ ...detail, steps: [{ ...detail.steps[0], status: 'done' }] })).toThrow()
    expect(() => FinanceApprovalDetailSchema.parse({ ...detail, steps: [{ ...detail.steps[0], reviewers: [{ ...USER, user_id: 0 }] }] })).toThrow()
  })

  it('keeps decisions, accounting state and identifiers distinct', () => {
    const actions = ['submit', 'approve', 'reject', 'withdraw']
    expect(FinanceApprovalSummarySchema.parse({ ...SUMMARY, allowed_actions: actions }).allowed_actions).toEqual(actions)
    for (const invalid of [
      { status: 'done' }, { state: 'draft' }, { required: 'yes' }, { request_id: 0 }, { revision: -1 },
      { document_revision: null }, { allowed_actions: ['release'] }, { blocked_actions: [{ action: 'approve', reason: 'internal' }] },
      { blocked_actions: [{ action: 'approve', reason: 'segregation_violation', extra: true }] },
    ]) expect(() => FinanceApprovalSummarySchema.parse({ ...SUMMARY, ...invalid })).toThrow()
  })
})

describe('finance approval actions', () => {
  const decision = { request_id: 1, revision: 0 }

  it('accepts only the document revision for submit', () => {
    expect(FinanceApprovalSubmitSchema.parse({ document_revision: 0 })).toEqual({ document_revision: 0 })
    for (const invalid of [{}, { document_revision: -1 }, { document_revision: '0' }, { document_revision: 0, process_id: 1 }]) {
      expect(() => FinanceApprovalSubmitSchema.parse(invalid)).toThrow()
    }
  })

  it('requires a comment to reject and a reason to withdraw or release a draft', () => {
    expect(FinanceApprovalApproveSchema.parse(decision)).toEqual(decision)
    expect(FinanceApprovalApproveSchema.parse({ ...decision, comment: '' }).comment).toBe('')
    expect(FinanceApprovalRejectSchema.parse({ ...decision, comment: 'Tax classification' }).comment).toBe('Tax classification')
    expect(FinanceApprovalWithdrawSchema.parse({ ...decision, reason: 'Correct allocation' }).reason).toBe('Correct allocation')
    for (const value of [undefined, null, '', '  ', 'a'.repeat(4001)]) {
      expect(() => FinanceApprovalRejectSchema.parse({ ...decision, comment: value })).toThrow()
      expect(() => FinanceApprovalWithdrawSchema.parse({ ...decision, reason: value })).toThrow()
    }
    expect(() => FinanceApprovalApproveSchema.parse({ ...decision, request_id: true })).toThrow()
    expect(() => FinanceApprovalApproveSchema.parse({ ...decision, actor_id: 4 })).toThrow()
    expect(() => FinanceApprovalWithdrawSchema.parse({ ...decision, reason: 'Release', force: true })).toThrow()
  })

  it.each([
    'approval_required', 'approval_frozen', 'approval_stale', 'segregation_violation', 'approved_invoice_too_old', 'payment_intent_stale',
  ])('projects %s as an API refusal and a blocked-action reason', (code) => {
    expect(FinanceApprovalErrorCodeSchema.parse(code)).toBe(code)
    expect(FinanceActionBlockReasonSchema.parse(code)).toBe(code)
  })

  it('recognizes standard route refusals without accepting arbitrary codes', () => {
    for (const code of ['conflict', 'invalid', 'not_found', 'not_draft', 'forbidden', 'module_disabled', 'feature_not_included', 'execution_failed']) {
      expect(FinanceApprovalErrorCodeSchema.parse(code)).toBe(code)
    }
    expect(() => FinanceApprovalErrorCodeSchema.parse('self_post_is_ok')).toThrow()
  })
})

describe('finance approval process binding and editor', () => {
  const process = { id: 4, name: 'AP review', revision: 0, steps: [STAGE] }
  const read = { process, processes: [process], href: '/settings/apps/finance/approvals/vendor_bill/edit', can_manage: true }
  const step = { name: 'Review', resolver: 'finance_reviewers', reviewer_ids: [] }
  const edit = { process_id: 4, revision: 0, name: 'AP review', description: '', stage_approval_mode: 'per_stage', steps: [step] }

  it('lists the local published choices and represents an empty or read-only binding with null', () => {
    expect(FinanceApprovalProcessBindingSchema.parse(read)).toEqual(read)
    const unbound = { process: null, processes: [], href: null, can_manage: false }
    expect(FinanceApprovalProcessBindingSchema.parse(unbound)).toEqual(unbound)
    expect(() => FinanceApprovalProcessBindingSchema.parse({ ...read, process: { ...process, company_id: 12 } })).toThrow()
    expect(() => FinanceApprovalProcessBindingSchema.parse({ ...read, processes: undefined })).toThrow()
    expect(() => FinanceApprovalProcessBindingSchema.parse({ ...read, steps: [] })).toThrow()
  })

  it('uses strict default, archive, query and resolver list bodies', () => {
    for (const schema of [FinanceApprovalDefaultProcessSchema, FinanceApprovalProcessArchiveSchema]) {
      expect(schema.parse({ revision: 0 })).toEqual({ revision: 0 })
      for (const bad of [{ revision: -1 }, { revision: 1.5 }, { revision: 0, process_id: 4 }]) expect(() => schema.parse(bad)).toThrow()
    }
    expect(FinanceApprovalProcessEditorQuerySchema.parse({ process_id: 4 })).toEqual({ process_id: 4 })
    expect(() => FinanceApprovalProcessEditorQuerySchema.parse({ process_id: 0 })).toThrow()
    const resolvers = { items: [{ key: 'finance_reviewers', label: 'Finance reviewers' }], total: 1 }
    expect(FinanceApprovalResolverListSchema.parse(resolvers)).toEqual(resolvers)
    expect(() => FinanceApprovalResolverListSchema.parse({ ...resolvers, items: [{ key: 'operations_reviewers', label: '' }] })).toThrow()
    expect(() => FinanceApprovalResolverListSchema.parse({ ...resolvers, total: -1 })).toThrow()
  })

  it('edits named or resolver stages, allows both stage modes, and rejects an invalid or mixed stage', () => {
    expect(FinanceApprovalProcessEditorPatchSchema.parse(edit)).toEqual(edit)
    expect(FinanceApprovalProcessEditorPatchSchema.parse({ ...edit, stage_approval_mode: 'single', steps: [{ name: 'Review', reviewer_ids: [3], resolver: null }] }).steps[0]?.reviewer_ids).toEqual([3])
    for (const invalid of [
      { execution_kind: 'approval' }, { stage_approval_mode: 'first' }, { name: '  ' }, { steps: [] },
      { steps: Array.from({ length: 21 }, () => step) }, { steps: [{ ...step, reviewer_ids: [3] }] },
      { steps: [{ ...step, resolver: null }] }, { steps: [{ ...step, resolver: 'manager' }] },
      { steps: [{ ...step, resolver: null, reviewer_ids: [0] }] }, { steps: [{ ...step, ineligible_reviewer_ids: [] }] },
    ]) expect(() => FinanceApprovalProcessEditorPatchSchema.parse({ ...edit, ...invalid })).toThrow()
  })

  it('reads only a published work process for a declared finance kind and keeps editor-only step fields strict', () => {
    const result = {
      ...process, description: '', purpose: 'work', state: 'published', stage_approval_mode: 'single',
      execution_kind: 'finance_vendor_bill', steps: [{ ...STAGE, reviewer_ids: [], ineligible_reviewer_ids: [] }],
    }
    for (const kind of ['customer_invoice', 'vendor_bill', 'payment', 'entry', 'payroll_entry', 'salary_payment', 'expense_entry', 'expense_payment']) {
      expect(FinanceApprovalProcessEditorSchema.parse({ ...result, execution_kind: `finance_${kind}` }).execution_kind).toBe(`finance_${kind}`)
    }
    for (const invalid of [
      { execution_kind: 'finance_asset' }, { state: 'draft' }, { purpose: 'employee' },
      { steps: [{ ...result.steps[0], extra: true }] }, { steps: [{ ...result.steps[0], reviewer_ids: [0] }] },
    ]) expect(() => FinanceApprovalProcessEditorSchema.parse({ ...result, ...invalid })).toThrow()
  })
})
