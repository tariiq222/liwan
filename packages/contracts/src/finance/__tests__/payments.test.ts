import { describe, expect, it } from 'vitest'
import { FinancePaymentDetailSchema, FinancePaymentPostSchema, FinancePaymentTransferResultSchema } from '..'

describe('finance draft payment detail', () => {
  const intended = { invoice: { id: 3, name: 'INV/1' }, amount: 580.25, currency: 'SAR' }
  const detail = {
    id: 5, name: null, payment_type: 'inbound', partner_type: 'customer', state: 'draft',
    partner: { id: 7, name: 'Al Noor' }, journal: { id: 6, name: 'Bank' }, date: '2026-10-18', memo: '', currency: 'SAR',
    amount: 580.25, net_amount: 580.25, withholding_lines: [], is_cheque: false, unallocated: 0, exchange_difference: 0, invoices: [], allowed_actions: ['post'], blocked_actions: [],
    approval: { required: false, status: 'not_required', frozen: false, request_id: null, revision: null,
      document_revision: 0, allowed_actions: [], blocked_actions: [], steps: null, events: null, cycle: null, process_revision: null },
    intended_allocations: [intended], paired_payment: null,
  }

  it('supports each payment state without confusing it with the approval state', () => {
    for (const state of ['draft', 'in_process', 'paid', 'canceled', 'rejected']) {
      const payment = { ...detail, state, intended_allocations: state === 'draft' ? [intended] : [] }
      expect(FinancePaymentDetailSchema.parse(payment)).toEqual(payment)
    }
    for (const invalid of [
      { state: 'pending' }, { is_cheque: undefined }, { intended_allocations: undefined }, { paired_payment: undefined },
      { intended_allocations: [{ ...intended, amount: -1 }] }, { intended_allocations: [{ ...intended, amount: '580' }] },
      { intended_allocations: [{ ...intended, private_move_line_id: 1 }] },
      { intended_allocations: [{ ...intended, invoice: { id: 0, name: '' } }] },
      { approval: { ...detail.approval, events: undefined } }, { paired_payment: { id: 2, name: '', journal_id: 8 } },
    ]) expect(() => FinancePaymentDetailSchema.parse({ ...detail, ...invalid })).toThrow()
  })

  it('returns the detail for both transfer legs and accepts an empty post body only', () => {
    const outbound = { ...detail, intended_allocations: [], payment_type: 'outbound', paired_payment: { id: 6, name: null } }
    const inbound = { ...outbound, id: 6, payment_type: 'inbound', paired_payment: { id: 5, name: null } }
    expect(FinancePaymentTransferResultSchema.parse({ outbound, inbound })).toEqual({ outbound, inbound })
    expect(() => FinancePaymentTransferResultSchema.parse({ outbound: { ...outbound, paired_payment: undefined }, inbound })).toThrow()
    expect(FinancePaymentPostSchema.parse({})).toEqual({})
    expect(() => FinancePaymentPostSchema.parse({ invoice_ids: [3] })).toThrow()
  })
})
