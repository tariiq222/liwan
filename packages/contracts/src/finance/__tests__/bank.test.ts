import {
  FinanceBankAutoReconcileSchema,
  FinanceBankImportResultSchema,
  FinanceBankProposalsBatchConfirmResultSchema,
  FinanceBankReconcilePreviewSchema,
  FinanceBankReconcileSchema,
  FinanceBankStatementCreateSchema,
  FinanceBankStatementDetailSchema,
  FinanceBankStatementListSchema,
  FinanceReconcileProposalListSchema,
} from '..'

const REF = { id: 6, name: 'Bank' }
const LINE = {
  id: 11, date: '2026-10-25', payment_ref: 'INV/2026/00001', partner: { id: 5, name: 'Al Noor Trading' },
  amount: 750, foreign_currency: null, amount_currency: null, is_reconciled: false, amount_residual: 750, proposal: null,
}
const ACCOUNT = { id: 9, name: '600100 Bank charges' }
const BOOKING = {
  rule: { id: 3, name: 'Bank fees' },
  lines: [{
    account: ACCOUNT, partner: null, label: 'Bank fee', amount: 50, company_amount: 50, taxes: [], analytic_distribution: [],
  }],
  total: 50, company_total: 50, balanced: true,
}
const STATEMENT = {
  id: 2, name: 'October', date: '2026-10-31', journal: REF, currency: 'SAR',
  balance_start: 0, balance_end: 750, balance_end_real: 750, lines_count: 1,
}

describe('finance bank schemas', () => {
  it('parse the list, the detail with its lines and the reconcile proposals, and are strict', () => {
    expect(FinanceBankStatementListSchema.parse({ items: [STATEMENT], total: 1 })).toEqual({ items: [STATEMENT], total: 1 })
    expect(() => FinanceBankStatementListSchema.parse({ items: [{ ...STATEMENT, lines: [] }], total: 1 })).toThrow()
    const detail = { ...STATEMENT, lines: [LINE] }
    expect(FinanceBankStatementDetailSchema.parse(detail)).toEqual(detail)
    expect(() => FinanceBankStatementDetailSchema.parse({ ...detail, lines: [{ ...LINE, is_reconciled: 'yes' }] })).toThrow()
    const proposal = {
      id: 40, date: '2026-10-18', entry: 'INV/2026/00001', label: 'INV/2026/00001', partner: LINE.partner,
      account: { id: 3, name: '102011 Accounts Receivable' }, currency: 'SAR', amount_residual: 750,
      amount_residual_currency: 750, amount_residual_line_currency: 750, estimated_exchange_difference: 0, exact: true,
    }
    expect(FinanceReconcileProposalListSchema.parse({ items: [proposal], total: 1 })).toEqual({ items: [proposal], total: 1 })
    expect(() => FinanceReconcileProposalListSchema.parse({ items: [{ ...proposal, exact: 1 }], total: 1 })).toThrow()
  })

  it('carry the pending rule proposal and the foreign amount of a line, and refuse a proposal in another state', () => {
    const proposal = { id: 12, state: 'pending', ...BOOKING }
    const line = { ...LINE, amount: -50, amount_residual: -50, foreign_currency: 'USD', amount_currency: -13.33, proposal }
    expect(FinanceBankStatementDetailSchema.parse({ ...STATEMENT, lines: [line] }).lines[0].proposal).toEqual(proposal)
    expect(() => FinanceBankStatementDetailSchema.parse({ ...STATEMENT, lines: [{ ...line, proposal: { ...proposal, state: 'rejected' } }] })).toThrow()
    expect(() => FinanceBankStatementDetailSchema.parse({ ...STATEMENT, lines: [{ ...LINE, proposal: undefined }] })).toThrow()
    expect(() => FinanceBankStatementDetailSchema.parse({ ...STATEMENT, lines: [{ ...line, proposal: { ...proposal, extra: 1 } }] })).toThrow()
    const blocked = { ...proposal, lines: [], total: 0, company_total: 0, balanced: false, refusal: 'withholding_bill_first' }
    expect(FinanceBankStatementDetailSchema.parse({ ...STATEMENT, lines: [{ ...line, proposal: blocked }] }).lines[0].proposal).toEqual(blocked)
    expect(() => FinanceBankStatementDetailSchema.parse({ ...STATEMENT, lines: [{ ...line, proposal: { ...blocked, refusal: 'time_spent' } }] })).toThrow()
  })

  it('parse the matching answer with its scope, proposals and the unbalanced rule reason', () => {
    const answer = {
      applied: false, scope: 'rules_with_review', matched: [{ line_id: 1, move_line_id: 5, entry: 'INV/1' }],
      proposed: [{ line_id: 2, proposal_id: null, ...BOOKING }],
      review: [
        { line_id: 3, reason: 'rule_unbalanced', candidates: [] }, { line_id: 4, reason: 'failed', candidates: [], message: 'locked' },
        { line_id: 6, reason: 'failed', candidates: [7], message: 'register the bill', code: 'withholding_registration_required' },
      ],
    }
    expect(FinanceBankAutoReconcileSchema.parse(answer)).toEqual(answer)
    expect(() => FinanceBankAutoReconcileSchema.parse({ ...answer, scope: 'always' })).toThrow()
    expect(() => FinanceBankAutoReconcileSchema.parse({ ...answer, proposed: [{ ...answer.proposed[0], extra: 1 }] })).toThrow()
    expect(() => FinanceBankAutoReconcileSchema.parse({ ...answer, review: [{ line_id: 3, reason: 'rule', candidates: [] }] })).toThrow()
    expect(() => FinanceBankAutoReconcileSchema.parse({ ...answer, review: [{ line_id: 6, reason: 'failed', candidates: [], code: 5 }] })).toThrow()
    const { scope: _scope, ...withoutScope } = answer
    expect(() => FinanceBankAutoReconcileSchema.parse(withoutScope)).toThrow()
  })

  it('parse a batch confirmation with the lines booked and the proposals refused', () => {
    const result = { confirmed: [LINE], failed: [{ proposal_id: 7, line_id: 12, code: 'period_locked', message: 'locked' }] }
    expect(FinanceBankProposalsBatchConfirmResultSchema.parse(result)).toEqual(result)
    expect(() => FinanceBankProposalsBatchConfirmResultSchema.parse({ confirmed: [LINE] })).toThrow()
  })

  it('parse the import result with the locked lines it skipped, and refuse one without that count', () => {
    const result = { ...STATEMENT, lines: [LINE], skipped_locked: { rows: [2, 3], total: -120.5 } }
    expect(FinanceBankImportResultSchema.parse(result)).toEqual(result)
    expect(FinanceBankImportResultSchema.parse({ ...result, skipped_locked: { rows: [], total: 0 } }).skipped_locked.rows).toEqual([])
    expect(() => FinanceBankImportResultSchema.parse({ ...STATEMENT, lines: [LINE] })).toThrow()
    expect(() => FinanceBankImportResultSchema.parse({ ...result, skipped_locked: { rows: [0], total: 0 } })).toThrow()
  })

  it('accept a statement body and reject an empty or zero line, an unknown key and a string amount', () => {
    const line = { date: '2026-10-25', payment_ref: 'Deposit', amount: 50, partner_id: 5 }
    const body = { journal_id: 6, date: '2026-10-31', name: 'October', balance_start: 0, balance_end_real: 50, lines: [line] }
    expect(FinanceBankStatementCreateSchema.parse(body)).toEqual(body)
    expect(() => FinanceBankStatementCreateSchema.parse({ ...body, lines: [] })).toThrow()
    expect(() => FinanceBankStatementCreateSchema.parse({ ...body, lines: [{ ...line, amount: 0 }] })).toThrow()
    expect(() => FinanceBankStatementCreateSchema.parse({ ...body, lines: [{ ...line, amount: '50' }] })).toThrow()
    expect(() => FinanceBankStatementCreateSchema.parse({ ...body, lines: [{ ...line, extra: 1 }] })).toThrow()
    expect(() => FinanceBankStatementCreateSchema.parse({ ...body, state: 'done' })).toThrow()
    expect(() => FinanceBankStatementCreateSchema.parse({ journal_id: 6, lines: [line] })).toThrow()
  })

  it('a statement line paid in a foreign currency names both the currency and an amount of the same sign', () => {
    const line = { date: '2026-10-25', payment_ref: 'Wire', amount: -375, foreign_currency: 'USD', amount_currency: -100 }
    const body = { journal_id: 6, date: '2026-10-31', lines: [line] }
    expect(FinanceBankStatementCreateSchema.parse(body)).toEqual(body)
    expect(() => FinanceBankStatementCreateSchema.parse({ ...body, lines: [{ ...line, amount_currency: undefined }] })).toThrow()
    expect(() => FinanceBankStatementCreateSchema.parse({ ...body, lines: [{ ...line, foreign_currency: undefined }] })).toThrow()
    expect(() => FinanceBankStatementCreateSchema.parse({ ...body, lines: [{ ...line, amount_currency: 100 }] })).toThrow()
    expect(() => FinanceBankStatementCreateSchema.parse({ ...body, lines: [{ ...line, amount_currency: 0 }] })).toThrow()
  })

  it('a reconcile body needs items or an account, with distinct ids', () => {
    expect(FinanceBankReconcileSchema.parse({ move_line_ids: [40] })).toEqual({ move_line_ids: [40] })
    expect(FinanceBankReconcileSchema.parse({ account_id: 9, label: 'Interest' })).toEqual({ account_id: 9, label: 'Interest' })
    expect(() => FinanceBankReconcileSchema.parse({})).toThrow()
    expect(() => FinanceBankReconcileSchema.parse({ move_line_ids: [] })).toThrow()
    expect(() => FinanceBankReconcileSchema.parse({ move_line_ids: [40, 40] })).toThrow()
    expect(() => FinanceBankReconcileSchema.parse({ move_line_ids: [40], extra: 1 })).toThrow()
    expect(() => FinanceBankReconcileSchema.parse({ move_line_ids: [40], label: 'x' })).toThrow()
  })

  it('a reconcile body may name a rule for the leftover, alone or with items, but not with an account', () => {
    expect(FinanceBankReconcileSchema.parse({ reconcile_model_id: 3 })).toEqual({ reconcile_model_id: 3 })
    expect(FinanceBankReconcileSchema.parse({ move_line_ids: [40], reconcile_model_id: 3 })).toEqual({ move_line_ids: [40], reconcile_model_id: 3 })
    expect(() => FinanceBankReconcileSchema.parse({ reconcile_model_id: 3, account_id: 9 })).toThrow()
    expect(() => FinanceBankReconcileSchema.parse({ reconcile_model_id: 3, label: 'x' })).toThrow()
    expect(() => FinanceBankReconcileSchema.parse({ reconcile_model_id: null })).toThrow()
  })

  it('a reconcile preview gives each item its share in both currencies and what is left of the line', () => {
    const preview = {
      currency: 'USD', company_currency: 'SAR',
      items: [{ id: 40, currency: 'SAR', settled: 100, settled_company: 410, open_residual: 0, exchange_difference: 0 }],
      left: 0, left_company: 10, balanced: false,
    }
    expect(FinanceBankReconcilePreviewSchema.parse(preview)).toEqual(preview)
    expect(() => FinanceBankReconcilePreviewSchema.parse({ ...preview, items: [{ ...preview.items[0], extra: 1 }] })).toThrow()
    expect(() => FinanceBankReconcilePreviewSchema.parse({ ...preview, balanced: undefined })).toThrow()
  })
})
