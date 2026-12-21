import { describe, expect, it } from 'vitest'
import {
  HR_EXPENSE_ERROR_CODES,
  HrCustodyCreateSchema,
  HrCustodyIssueSchema,
  HrCustodyListSchema,
  HrCustodyPatchSchema,
  HrCustodyReturnCreateSchema,
  HrCustodySchema,
  HrExpenseCategoryCreateSchema,
  HrExpenseCategoryListSchema,
  HrExpenseCategoryPatchSchema,
  HrExpenseClaimCreateSchema,
  HrExpenseClaimDecisionSchema,
  HrExpenseClaimListSchema,
  HrExpenseClaimPatchSchema,
  HrExpenseClaimPaymentSchema,
  HrExpenseClaimRefuseSchema,
  HrExpenseClaimRevisionSchema,
  HrExpenseClaimSchema,
  HrExpenseErrorSchema,
  HrExpenseFinanceSettingsPatchSchema,
  HrExpenseFinanceSettingsSchema,
  HrExpensePostingPreviewSchema,
  HrExpenseSettingsPatchSchema,
  HrExpenseSettingsSchema,
} from '..'

const REF = { id: 7, name: 'Noura' }

const SETTINGS = {
  claim_approval: 'manager',
  claim_threshold: 100,
  process: null,
  receipt_required: 'always',
  receipt_threshold: null,
  custody: 'off',
  custody_limit_per_employee: null,
  currency: 'SAR',
  revision: 1,
}

const LINE = {
  id: 1,
  date: '2026-12-01',
  category: { id: 2, name: 'Travel' },
  description: 'Taxi to the client',
  merchant: null,
  amount: 45.5,
  attachments: [{ id: 9, name: 'receipt.pdf', mimetype: 'application/pdf', url: '/api/v1/hr/expenses/claims/1/lines/1/attachments/9/download' }],
}

const CLAIM = {
  id: 1,
  name: 'EXP/2026/0001',
  employee: REF,
  date: '2026-12-01',
  state: 'submitted',
  funding: 'out_of_pocket',
  custody: null,
  total: 45.5,
  currency: 'SAR',
  line_count: 1,
  approval_mode: 'process',
  submitted_at: '2026-12-01T08:00:00Z',
  revision: 3,
  lines: [LINE],
  approval: {
    mode: 'process',
    request_id: 4,
    state: 'pending',
    can_review: false,
    steps: [{ sequence: 1, name: 'Manager', reviewers: [{ id: 3, name: 'Boss', user_id: 30 }], status: 'pending' }],
  },
  decided_by: null,
  decided_at: null,
  refused_by: null,
  refused_at: null,
  refusal_reason: null,
  allowed_actions: ['withdraw'],
  finance: null,
}

const CUSTODY = {
  id: 5,
  name: 'CUS/2026/0001',
  employee: REF,
  amount: 1000,
  purpose: 'Site visits',
  state: 'issued',
  issued_at: '2026-12-02T08:00:00Z',
  balance: 800,
  currency: 'SAR',
  returns: [
    {
      id: 1, date: '2026-12-05', amount: 200, note: null,
      finance: { entry_id: null, entry_name: null, payment_id: 9, payment_name: 'PAY/0009' },
    },
  ],
  allowed_actions: ['return', 'close'],
  finance: { entry_id: null, entry_name: null, payment_id: 8, payment_name: 'PAY/0008' },
  revision: 2,
}

describe('expense settings', () => {
  it('accepts the policy of a company and rejects unknown keys and policies', () => {
    expect(HrExpenseSettingsSchema.parse(SETTINGS).claim_approval).toBe('manager')
    expect(() => HrExpenseSettingsSchema.parse({ ...SETTINGS, claim_approval: 'auto' })).toThrow()
    expect(() => HrExpenseSettingsSchema.parse({ ...SETTINGS, journal: null })).toThrow()
    expect(() => HrExpenseSettingsSchema.parse({ ...SETTINGS, claim_threshold: 0 })).toThrow()
  })

  it('patches the fields it changes at the revision it read', () => {
    expect(HrExpenseSettingsPatchSchema.parse({ revision: 0, custody: 'on', process_id: null }).custody).toBe('on')
    expect(() => HrExpenseSettingsPatchSchema.parse({ revision: 1 })).toThrow()
    expect(() => HrExpenseSettingsPatchSchema.parse({ custody: 'on' })).toThrow()
    expect(() => HrExpenseSettingsPatchSchema.parse({ revision: 1, process: null })).toThrow()
  })

  it('carries the bridge accounts as references and patches them by id', () => {
    const finance = { journal: null, employee_payable_account: REF, custody_account: null, revision: 3 }
    expect(HrExpenseFinanceSettingsSchema.parse(finance).employee_payable_account?.id).toBe(7)
    expect(() => HrExpenseFinanceSettingsSchema.parse({ ...finance, revision: undefined })).toThrow()
    expect(HrExpenseFinanceSettingsPatchSchema.parse({ custody_account_id: null, revision: 3 }).custody_account_id).toBeNull()
    expect(() => HrExpenseFinanceSettingsPatchSchema.parse({ custody_account_id: null })).toThrow()
    expect(() => HrExpenseFinanceSettingsPatchSchema.parse({ revision: 3 })).toThrow()
  })
})

describe('expense categories', () => {
  const category = { id: 2, name: 'Travel', active: true, sequence: 10, requires_receipt: null, finance: null, revision: 1 }

  it('lists categories with or without the bridge block', () => {
    const withFinance = { ...category, finance: { account: REF, analytic_account: null } }
    expect(HrExpenseCategoryListSchema.parse({ items: [category, withFinance], total: 2 }).total).toBe(2)
    expect(() => HrExpenseCategoryListSchema.parse({ items: [{ ...category, finance: {} }], total: 1 })).toThrow()
  })

  it('creates with a name and patches with the revision and one field', () => {
    expect(HrExpenseCategoryCreateSchema.parse({ name: ' Fuel ' }).name).toBe('Fuel')
    expect(() => HrExpenseCategoryCreateSchema.parse({ name: ' ' })).toThrow()
    expect(HrExpenseCategoryPatchSchema.parse({ revision: 1, active: false }).active).toBe(false)
    expect(() => HrExpenseCategoryPatchSchema.parse({ revision: 1 })).toThrow()
  })
})

describe('expense claims', () => {
  it('parses a submitted claim with approval pending and no decision yet', () => {
    const submitted = HrExpenseClaimSchema.parse(CLAIM)
    expect(submitted.lines[0]?.attachments).toHaveLength(1)
    expect(submitted).toMatchObject({
      state: 'submitted',
      approval: { state: 'pending' },
      decided_by: null,
      decided_at: null,
    })
    const { decided_by: _by, decided_at: _at, ...withoutDecision } = CLAIM
    expect(() => HrExpenseClaimSchema.parse({ ...withoutDecision, decided_by: null })).toThrow()
    expect(() => HrExpenseClaimSchema.parse({ ...withoutDecision, decided_at: null })).toThrow()
    const draft = { ...CLAIM, state: 'draft', approval_mode: null, submitted_at: null, approval: null, lines: [], line_count: 0, total: 0 }
    expect(HrExpenseClaimSchema.parse(draft).approval).toBeNull()
  })

  it('parses a posted claim with the finance links', () => {
    const posted = { ...CLAIM, state: 'posted', finance: { entry_id: 3, entry_name: 'EXP/0003', payment_id: null, payment_name: null } }
    expect(HrExpenseClaimSchema.parse(posted).finance?.entry_id).toBe(3)
  })

  it('rejects an unknown state, action, mode or key', () => {
    expect(() => HrExpenseClaimSchema.parse({ ...CLAIM, state: 'reimbursed' })).toThrow()
    expect(() => HrExpenseClaimSchema.parse({ ...CLAIM, allowed_actions: ['delete'] })).toThrow()
    expect(() => HrExpenseClaimSchema.parse({ ...CLAIM, approval_mode: 'off' })).toThrow()
    expect(() => HrExpenseClaimSchema.parse({ ...CLAIM, extra: 1 })).toThrow()
  })

  it('lists summaries without lines', () => {
    const { lines: _lines, approval: _approval, decided_by: _by, decided_at: _at, refused_by: _refusedBy, refused_at: _refusedAt, refusal_reason: _reason, allowed_actions: _actions, finance: _finance, ...summary } = CLAIM
    expect(HrExpenseClaimListSchema.parse({ items: [summary], total: 1 }).items[0]?.line_count).toBe(1)
    expect(() => HrExpenseClaimListSchema.parse({ items: [CLAIM], total: 1 })).toThrow()
  })

  it('creates an out-of-pocket claim or a custody claim that names its custody', () => {
    const line = { date: '2026-12-01', category_id: 2, description: 'Taxi', amount: 10 }
    expect(HrExpenseClaimCreateSchema.parse({ date: '2026-12-01', funding: 'out_of_pocket', lines: [line] }).lines).toHaveLength(1)
    expect(HrExpenseClaimCreateSchema.parse({ date: '2026-12-01', funding: 'custody', custody_id: 5 }).custody_id).toBe(5)
    expect(() => HrExpenseClaimCreateSchema.parse({ date: '2026-12-01', funding: 'custody' })).toThrow()
    expect(() => HrExpenseClaimCreateSchema.parse({ date: '2026-12-01', funding: 'out_of_pocket', custody_id: 5 })).toThrow()
    expect(() => HrExpenseClaimCreateSchema.parse({ date: '2026-12-01', funding: 'out_of_pocket', lines: [{ ...line, amount: 0 }] })).toThrow()
    expect(() => HrExpenseClaimCreateSchema.parse({ date: '2026-12-01', funding: 'out_of_pocket', employee_id: 3 })).toThrow()
  })

  it('patches a draft at its revision and keeps funding and custody consistent', () => {
    expect(HrExpenseClaimPatchSchema.parse({ revision: 2, lines: [{ id: 1, date: '2026-12-01', category_id: 2, description: 'x', amount: 5 }] }).lines).toHaveLength(1)
    expect(HrExpenseClaimPatchSchema.parse({ revision: 2, funding: 'custody', custody_id: 5 }).funding).toBe('custody')
    expect(() => HrExpenseClaimPatchSchema.parse({ revision: 2 })).toThrow()
    expect(() => HrExpenseClaimPatchSchema.parse({ funding: 'custody', custody_id: 5 })).toThrow()
    expect(() => HrExpenseClaimPatchSchema.parse({ revision: 2, funding: 'out_of_pocket', custody_id: 5 })).toThrow()
  })

  it('decides through the approval request with an action, the claim revision and a reason on refusal', () => {
    expect(HrExpenseClaimDecisionSchema.parse({ action: 'approve', revision: 3 }).action).toBe('approve')
    expect(HrExpenseClaimDecisionSchema.parse({ action: 'refuse', revision: 3, reason: ' Over budget ' }).reason).toBe('Over budget')
    expect(() => HrExpenseClaimDecisionSchema.parse({ action: 'refuse', revision: 3 })).toThrow()
    expect(() => HrExpenseClaimDecisionSchema.parse({ action: 'reject', revision: 3 })).toThrow()
    expect(() => HrExpenseClaimDecisionSchema.parse({ action: 'approve' })).toThrow()
  })

  it('carries the revision on every step, a reason on refuse, and a journal and day on payment', () => {
    expect(HrExpenseClaimRevisionSchema.parse({ revision: 3 }).revision).toBe(3)
    expect(() => HrExpenseClaimRevisionSchema.parse({})).toThrow()
    expect(() => HrExpenseClaimRefuseSchema.parse({ revision: 3, reason: ' ' })).toThrow()
    expect(HrExpenseClaimRefuseSchema.parse({ revision: 3, reason: ' Not allowed ' }).reason).toBe('Not allowed')
    expect(HrExpenseClaimPaymentSchema.parse({ revision: 3, journal_id: 2, date: '2026-12-10' }).journal_id).toBe(2)
    expect(() => HrExpenseClaimPaymentSchema.parse({ revision: 3, date: '2026-12-10' })).toThrow()
  })
})

describe('posting preview', () => {
  const preview = {
    date: '2026-12-10',
    journal: { id: 1, name: 'Misc' },
    funding: 'out_of_pocket',
    lines: [
      { account: { id: 4, code: '5100', name: 'Travel' }, analytic_account: null, employee: null, debit: 45.5, credit: 0 },
      { account: { id: 5, code: '2100', name: 'Payable' }, analytic_account: null, employee: REF, debit: 0, credit: 45.5 },
    ],
    debit: 45.5,
    credit: 45.5,
    warnings: [],
  }

  it('balances debit and credit lines of the entry', () => {
    expect(HrExpensePostingPreviewSchema.parse(preview).lines).toHaveLength(2)
    expect(() => HrExpensePostingPreviewSchema.parse({ ...preview, funding: 'cash' })).toThrow()
    expect(() => HrExpensePostingPreviewSchema.parse({ ...preview, lines: [{ ...preview.lines[0], debit: -1 }] })).toThrow()
  })
})

describe('custody', () => {
  it('parses an issued custody with its returns and finance link', () => {
    const issued = HrCustodyListSchema.parse({ items: [CUSTODY], total: 1 }).items[0]
    expect(issued?.balance).toBe(800)
    expect(issued?.finance).toMatchObject({ payment_id: 8, payment_name: 'PAY/0008' })
    expect(issued?.returns[0]?.finance).toMatchObject({ payment_id: 9, payment_name: 'PAY/0009' })
    const [returned] = CUSTODY.returns
    expect(() => HrCustodySchema.parse({
      ...CUSTODY, returns: [{ ...returned, finance: { ...returned.finance, payment_id: '9' } }],
    })).toThrow()
    expect(HrCustodySchema.parse({ ...CUSTODY, state: 'draft', issued_at: null, returns: [], finance: null, allowed_actions: ['edit', 'cancel'] }).issued_at).toBeNull()
    expect(() => HrCustodySchema.parse({ ...CUSTODY, state: 'open' })).toThrow()
  })

  it('creates and patches only its own fields', () => {
    expect(HrCustodyCreateSchema.parse({ employee_id: 7, amount: 500, purpose: ' Trip ' }).purpose).toBe('Trip')
    expect(() => HrCustodyCreateSchema.parse({ employee_id: 7, amount: 0, purpose: 'x' })).toThrow()
    expect(HrCustodyPatchSchema.parse({ revision: 2, amount: 600 }).amount).toBe(600)
    expect(() => HrCustodyPatchSchema.parse({ revision: 2 })).toThrow()
  })

  it('issues and returns through a journal and a day', () => {
    expect(HrCustodyIssueSchema.parse({ revision: 2, journal_id: 3, date: '2026-12-02' }).journal_id).toBe(3)
    expect(HrCustodyReturnCreateSchema.parse({ revision: 2, journal_id: 3, date: '2026-12-05', amount: 200 }).amount).toBe(200)
    expect(() => HrCustodyReturnCreateSchema.parse({ revision: 2, journal_id: 3, date: '2026-12-05', amount: 0 })).toThrow()
    expect(() => HrCustodyIssueSchema.parse({ revision: 2, date: '2026-12-02' })).toThrow()
  })
})

describe('expense errors', () => {
  it('accepts every documented code and rejects an unknown one', () => {
    for (const code of HR_EXPENSE_ERROR_CODES) {
      expect(HrExpenseErrorSchema.parse({ code, message: 'm' }).code).toBe(code)
    }
    expect(() => HrExpenseErrorSchema.parse({ code: 'nope', message: 'm' })).toThrow()
  })
})
