import { describe, expect, it } from 'vitest'
import { FinanceAuditActionSchema, FinanceAuditEventListSchema, FinanceAuditEventSchema } from '..'

const EVENT = {
  id: 4,
  action: 'company_written',
  actor: { id: 2, name: 'Finance Manager' },
  created_at: '2026-10-19T08:00:00Z',
  res_model: 'res.company',
  res_id: 1,
  fields_written: ['city', 'vat'],
  outcome: null,
}

describe('finance audit contracts', () => {
  it('accepts an event and the list envelope', () => {
    expect(FinanceAuditEventSchema.parse(EVENT)).toEqual(EVENT)
    const page = { items: [EVENT], total: 1 }
    expect(FinanceAuditEventListSchema.parse(page)).toEqual(page)
  })

  it('names the acknowledgement of the test documents and asset correction actions', () => {
    expect(FinanceAuditActionSchema.parse('zatca_test_documents_acknowledged')).toBe('zatca_test_documents_acknowledged')
    expect(FinanceAuditActionSchema.parse('asset_corrected')).toBe('asset_corrected')
    expect(FinanceAuditActionSchema.parse('asset_reset_to_draft')).toBe('asset_reset_to_draft')
    expect(FinanceAuditActionSchema.parse('asset_line_reversed')).toBe('asset_line_reversed')
  })

  it('names the bank proposal, reconciliation rule, cheque, settings and approval actions', () => {
    for (const action of [
      'bank_proposal_confirmed', 'bank_proposal_rejected', 'bank_proposals_batch_confirmed',
      'reconcile_model_created', 'reconcile_model_changed', 'reconcile_model_archived', 'reconcile_model_unarchived',
      'cheque_bounced', 'cheque_printed', 'cheque_deposit_validated', 'cheque_deposit_reset',
      'finance_settings_changed', 'invoice_sent',
      'approval_submitted', 'approval_approved', 'approval_rejected', 'approval_released', 'approval_consumed',
    ]) {
      expect(FinanceAuditActionSchema.parse(action)).toBe(action)
    }
  })

  it('refuses an unknown action, a stray key such as a value, and a missing actor', () => {
    expect(() => FinanceAuditActionSchema.parse('company_deleted')).toThrow()
    expect(() => FinanceAuditEventSchema.parse({ ...EVENT, values: { vat: '1' } })).toThrow()
    expect(() => FinanceAuditEventSchema.parse({ ...EVENT, created_at: '2026-10-19 08:00:00' })).toThrow()
    const { actor: _actor, ...withoutActor } = EVENT
    expect(() => FinanceAuditEventSchema.parse(withoutActor)).toThrow()
  })
})
