import {
  FinanceBankProposalConfirmSchema,
  FinanceBankProposalRejectSchema,
  FinanceBankProposalsBatchConfirmSchema,
  FinanceReconcileModelCreateSchema,
  FinanceReconcileModelListSchema,
  FinanceReconcileModelPatchSchema,
  FinanceReconcileModelSchema,
} from '..'

const ACCOUNT = { id: 9, name: '600100 Bank charges' }
const LINE = {
  id: 1, sequence: 10, account: ACCOUNT, partner: null, label: 'Bank fee', amount_type: 'percentage', amount_string: '100',
  taxes: [{ id: 4, name: 'VAT 15%' }], analytic_distribution: [{ account: { id: 2, name: 'HQ', code: 'HQ' }, percent: 100 }],
}
const RULE = {
  id: 3, name: 'Bank fees', active: true, sequence: 10, configured: true, match_journals: [{ id: 6, name: 'Bank' }], match_partners: [],
  match_amount: 'lower', match_amount_min: 0, match_amount_max: 100, match_label: 'contains', match_label_param: 'fee', lines: [LINE],
}
const INPUT_LINE = { account_id: 9, amount_type: 'percentage', amount_string: '100' }

describe('finance reconcile model schemas', () => {
  it('parse a rule and the list of rules and are strict', () => {
    expect(FinanceReconcileModelSchema.parse(RULE)).toEqual(RULE)
    expect(FinanceReconcileModelListSchema.parse({ items: [RULE], total: 1 })).toEqual({ items: [RULE], total: 1 })
    expect(() => FinanceReconcileModelSchema.parse({ ...RULE, trigger: 'manual' })).toThrow()
    expect(() => FinanceReconcileModelSchema.parse({ ...RULE, match_amount: 'equal' })).toThrow()
    expect(() => FinanceReconcileModelSchema.parse({ ...RULE, lines: [{ ...LINE, amount_type: 'rest' }] })).toThrow()
  })

  it('read a rule stock seeded without accounts as not configured', () => {
    const seeded = { ...RULE, configured: false, match_label: null, match_label_param: '', lines: [{ ...LINE, account: null }] }
    expect(FinanceReconcileModelSchema.parse(seeded)).toEqual(seeded)
  })

  it('accept a create body with a condition and lines, and refuse one without either', () => {
    const body = { name: 'Bank fees', match_label: 'contains', match_label_param: 'fee', lines: [INPUT_LINE] }
    expect(FinanceReconcileModelCreateSchema.parse(body)).toEqual(body)
    expect(FinanceReconcileModelCreateSchema.parse({ ...body, match_label: undefined, match_label_param: undefined, match_partner_ids: [5] }).match_partner_ids).toEqual([5])
    expect(FinanceReconcileModelCreateSchema.parse({ ...body, lines: [{ ...INPUT_LINE, amount_string: 12.5, tax_ids: [4], analytic_distribution: { 2: 100 } }] }).lines).toHaveLength(1)
    expect(() => FinanceReconcileModelCreateSchema.parse({ name: 'x', lines: [INPUT_LINE] })).toThrow()
    expect(() => FinanceReconcileModelCreateSchema.parse({ ...body, lines: [] })).toThrow()
    expect(() => FinanceReconcileModelCreateSchema.parse({ ...body, lines: Array.from({ length: 21 }, () => INPUT_LINE) })).toThrow()
    expect(() => FinanceReconcileModelCreateSchema.parse({ ...body, trigger: 'auto_reconcile' })).toThrow()
    expect(() => FinanceReconcileModelCreateSchema.parse({ ...body, match_partner_ids: [5, 5] })).toThrow()
    expect(() => FinanceReconcileModelCreateSchema.parse({ ...body, lines: [{ ...INPUT_LINE, amount_type: 'rest' }] })).toThrow()
    expect(() => FinanceReconcileModelCreateSchema.parse({ ...body, lines: [{ ...INPUT_LINE, account_id: undefined }] })).toThrow()
  })

  it('need the parameter of a label condition and a range that is not reversed', () => {
    const body = { name: 'Fees', lines: [INPUT_LINE] }
    expect(() => FinanceReconcileModelCreateSchema.parse({ ...body, match_label: 'contains' })).toThrow()
    expect(() => FinanceReconcileModelCreateSchema.parse({ ...body, match_label: 'contains', match_label_param: ' ' })).toThrow()
    expect(FinanceReconcileModelCreateSchema.parse({ ...body, match_amount: 'between', match_amount_min: 1, match_amount_max: 5 }).match_amount).toBe('between')
    expect(() => FinanceReconcileModelCreateSchema.parse({ ...body, match_amount: 'between', match_amount_min: 6, match_amount_max: 5 })).toThrow()
  })

  it('accept a partial patch, clearing a condition with null, and refuse an empty one', () => {
    expect(FinanceReconcileModelPatchSchema.parse({ name: 'Fees' })).toEqual({ name: 'Fees' })
    expect(FinanceReconcileModelPatchSchema.parse({ match_label: null, lines: [INPUT_LINE] }).match_label).toBeNull()
    expect(() => FinanceReconcileModelPatchSchema.parse({})).toThrow()
    expect(() => FinanceReconcileModelPatchSchema.parse({ lines: [] })).toThrow()
    expect(() => FinanceReconcileModelPatchSchema.parse({ match_label: 'match_regex' })).toThrow()
  })

  it('accept the proposal bodies: one id, a reason, and a batch of 1 to 200 distinct ids', () => {
    expect(FinanceBankProposalConfirmSchema.parse({ proposal_id: 3 })).toEqual({ proposal_id: 3 })
    expect(FinanceBankProposalRejectSchema.parse({ proposal_id: 3, reason: 'not a fee' })).toEqual({ proposal_id: 3, reason: 'not a fee' })
    expect(FinanceBankProposalsBatchConfirmSchema.parse({ proposal_ids: [1, 2] })).toEqual({ proposal_ids: [1, 2] })
    expect(() => FinanceBankProposalConfirmSchema.parse({})).toThrow()
    expect(() => FinanceBankProposalRejectSchema.parse({ proposal_id: 3, extra: 1 })).toThrow()
    expect(() => FinanceBankProposalsBatchConfirmSchema.parse({ proposal_ids: [] })).toThrow()
    expect(() => FinanceBankProposalsBatchConfirmSchema.parse({ proposal_ids: [1, 1] })).toThrow()
    expect(() => FinanceBankProposalsBatchConfirmSchema.parse({ proposal_ids: Array.from({ length: 201 }, (_, index) => index + 1) })).toThrow()
  })
})
