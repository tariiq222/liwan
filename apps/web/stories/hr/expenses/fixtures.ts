import type { HrCustody, HrExpenseApproval, HrExpenseCategory, HrExpenseClaim, HrExpenseClaimSummary, HrExpensePostingPreview, HrExpenseSettings } from '@liwan/contracts'

// Static fixtures for the expense stories: no requests are made.
export const claimFixture = (over: Partial<HrExpenseClaim> = {}): HrExpenseClaim => ({
  id: 5,
  name: 'EXP/0005',
  employee: { id: 7, name: 'ليلى الحربي' },
  date: '2026-12-01',
  state: 'submitted',
  funding: 'out_of_pocket',
  custody: null,
  total: 245.5,
  currency: 'SAR',
  line_count: 2,
  approval_mode: 'manager',
  submitted_at: '2026-12-01T08:30:00Z',
  revision: 3,
  lines: [
    { id: 1, date: '2026-12-01', category: { id: 2, name: 'مواصلات' }, description: 'سيارة أجرة إلى مقر العميل', merchant: 'تاكسي المدينة', amount: 45.5, attachments: [{ id: 3, name: 'receipt.pdf', mimetype: 'application/pdf', url: '/api/v1/hr/expenses/claims/5/lines/1/attachments/3/download' }] },
    { id: 2, date: '2026-12-01', category: { id: 3, name: 'ضيافة' }, description: 'غداء مع العميل', merchant: null, amount: 200, attachments: [] },
  ],
  approval: null,
  decided_by: null,
  decided_at: null,
  refused_by: null,
  refused_at: null,
  refusal_reason: null,
  allowed_actions: ['withdraw'],
  finance: null,
  ...over,
})

export const claimSummaryFixture = (over: Partial<HrExpenseClaimSummary> = {}): HrExpenseClaimSummary => {
  const { lines: _lines, approval: _approval, decided_by: _by, decided_at: _at, refused_by: _refusedBy, refused_at: _refusedAt, refusal_reason: _reason, allowed_actions: _actions, finance: _finance, ...summary } = claimFixture()
  return { ...summary, ...over }
}

export const approvalFixture = (over: Partial<HrExpenseApproval> = {}): HrExpenseApproval => ({
  mode: 'process',
  request_id: 12,
  state: 'pending',
  can_review: false,
  steps: [
    { sequence: 1, name: 'المدير المباشر', reviewers: [{ id: 4, name: 'هالة السبيعي' }], status: 'approved' },
    { sequence: 2, name: 'الموارد البشرية', reviewers: [{ id: 5, name: 'سارة القحطاني' }, { id: 6, name: 'نورة العتيبي' }], status: 'pending' },
  ],
  ...over,
})

export const categoriesFixture: HrExpenseCategory[] = [
  { id: 2, name: 'مواصلات', active: true, sequence: 1, requires_receipt: null, finance: null, revision: 1 },
  { id: 3, name: 'ضيافة', active: true, sequence: 2, requires_receipt: true, finance: null, revision: 2 },
  { id: 4, name: 'قرطاسية', active: false, sequence: 3, requires_receipt: false, finance: null, revision: 1 },
]

export const settingsFixture: HrExpenseSettings = {
  claim_approval: 'manager',
  claim_threshold: 100,
  process: null,
  receipt_required: 'above_amount',
  receipt_threshold: 50,
  custody: 'on',
  custody_limit_per_employee: 5000,
  currency: 'SAR',
  revision: 2,
}

export const custodyFixture = (over: Partial<HrCustody> = {}): HrCustody => ({
  id: 4,
  name: 'CUS/0004',
  employee: { id: 7, name: 'ليلى الحربي' },
  amount: 1000,
  purpose: 'مصروفات زيارات المواقع',
  state: 'issued',
  issued_at: '2026-12-02T09:00:00Z',
  balance: 640.5,
  currency: 'SAR',
  returns: [],
  allowed_actions: ['return'],
  finance: null,
  revision: 3,
  ...over,
})

export const previewFixture: HrExpensePostingPreview = {
  date: '2026-12-10',
  journal: { id: 1, name: 'قيود عامة' },
  funding: 'out_of_pocket',
  lines: [
    { account: { id: 11, code: '5101', name: 'مصروفات المواصلات' }, analytic_account: null, employee: null, debit: 45.5, credit: 0 },
    { account: { id: 12, code: '5102', name: 'مصروفات الضيافة' }, analytic_account: { id: 3, name: 'المبيعات' }, employee: null, debit: 200, credit: 0 },
    { account: { id: 21, code: '2105', name: 'مستحقات الموظفين' }, analytic_account: null, employee: { id: 7, name: 'ليلى الحربي' }, debit: 0, credit: 245.5 },
  ],
  debit: 245.5,
  credit: 245.5,
  warnings: [],
}

export const journalsFixture = [{ id: 8, name: 'بنك الراجحي' }, { id: 9, name: 'الصندوق' }]
