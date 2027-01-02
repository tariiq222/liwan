// Finance rows for the isolated mock (MODULE_UI_PREVIEW=1). Reads only: the mock has no finance write routes.
// The partners cover a customer, a vendor, both at once, an individual without tax data and an archived one, so the list filters,
// the kind tags and the archived scope can be tested. The setup is deliberately incomplete (no ZATCA onboarding, no company
// registration) so the overview checklist and the settings page show a blocker; the invoices are drafts for the "needs attention" list.
const SAUDI = { id: 1, name: 'المملكة العربية السعودية' }
const RIYADH = { id: 1, name: 'منطقة الرياض' }
const MAKKAH = { id: 2, name: 'منطقة مكة المكرمة' }

const partners = [
  { id: 1, name: 'شركة النخبة للتجارة', vat: '300123456700003', company_registry: '1010123456', street: 'طريق الملك فهد', city: 'الرياض', state: RIYADH, country: SAUDI, is_company: true, customer: true, vendor: false, active: true },
  { id: 2, name: 'مؤسسة الأفق للتوريدات', vat: '300765432100003', company_registry: '4030765432', street: 'شارع التحلية', city: 'جدة', state: MAKKAH, country: SAUDI, is_company: true, customer: false, vendor: true, active: true },
  { id: 3, name: 'مجموعة الريادة القابضة', vat: '300999888700003', company_registry: '', street: '', city: 'الرياض', state: RIYADH, country: SAUDI, is_company: true, customer: true, vendor: true, active: true },
  { id: 4, name: 'خالد الشمري', vat: '', company_registry: '', street: '', city: '', state: null, country: null, is_company: false, customer: true, vendor: false, active: true },
  { id: 5, name: 'شركة الغروب القديمة', vat: '300111222300003', company_registry: '', street: '', city: 'الدمام', state: null, country: SAUDI, is_company: true, customer: false, vendor: true, active: false },
]
const COMPANY = { id: 1, name: 'ليوان' }
const fiscalPositions = [
  {
    id: 1, name: 'الداخل السعودي', active: true, company: COMPANY, auto_apply: true, protected: true, revision: 1,
    mappings: [], member_taxes: [],
  },
  {
    id: 2, name: 'التصدير والخارج', active: true, company: COMPANY, auto_apply: true, protected: true, revision: 1,
    mappings: [{ source: { id: 1, name: 'ضريبة المبيعات 15%' }, destination: { id: 2, name: 'تصدير سلع 0%' }, protected: true }],
    member_taxes: [],
  },
  {
    id: 3, name: 'منطقة خاصة يدوية', active: true, company: COMPANY, auto_apply: false, protected: false, revision: 1,
    mappings: [], member_taxes: [],
  },
]
const fiscalPositionSummary = ({ mappings: _m, member_taxes: _t, ...rest }) => rest
const partnerDetail = partner => ({
  ...partner,
  non_resident: false,
  fiscal_position_override: null,
  effective_fiscal_position: partner.country?.id === 1 ? { id: 1, name: fiscalPositions[0].name } : null,
})

const countries = [
  { id: 1, name: SAUDI.name, code: 'SA' },
  { id: 2, name: 'الإمارات العربية المتحدة', code: 'AE' },
  { id: 3, name: 'مصر', code: 'EG' },
]
const states = [{ id: 1, name: RIYADH.name, code: 'RD' }, { id: 2, name: MAKKAH.name, code: 'MK' }]

const SALES_JOURNAL = { id: 1, name: 'مبيعات العملاء' }
const APPROVAL_SUMMARY = { required: false, status: 'not_required', frozen: false, request_id: null, revision: null, document_revision: 0, allowed_actions: [], blocked_actions: [] }
const NO_SCHEDULE = { auto_post: 'no', until: null, origin_id: null, author: null, held: null }
const draft = (id, move_type, partner, total) => ({
  id, name: null, move_type, state: 'draft', payment_state: 'not_paid', partner, journal: SALES_JOURNAL, date: '2026-10-01', invoice_date: null, invoice_date_due: null, payment_term: null,
  currency: 'SAR', amount_untaxed: total / 1.15, amount_tax: total - total / 1.15, amount_total: total, amount_residual: total, zatca_environment: null,
  schedule: NO_SCHEDULE,
  approval: APPROVAL_SUMMARY,
})
const invoices = [
  draft(1, 'out_invoice', { id: 1, name: partners[0].name }, 11500),
  draft(2, 'in_invoice', { id: 2, name: partners[1].name }, 3450),
  draft(3, 'out_refund', { id: 3, name: partners[2].name }, 575),
  { ...draft(4, 'out_invoice', { id: 1, name: partners[0].name }, 23000), name: 'INV/2026/0001', state: 'posted', payment_state: 'partial', invoice_date: '2026-10-01', invoice_date_due: '2026-10-31', amount_residual: 9000 },
]

const setup = {
  chart: { loaded: true, template: 'sa', accounts_count: 182 },
  company: { name: 'ليوان', vat: '300000000000003', vat_registered: true, company_registry: '', street: 'طريق الملك عبدالله', city: 'الرياض', state: RIYADH, country: SAUDI, currency: 'SAR', missing_fields: ['company_registry'] },
  fiscal: { fiscalyear_last_day: 31, fiscalyear_last_month: 12, fiscalyear_lock_date: '2025-12-31', tax_lock_date: null, sale_lock_date: null, purchase_lock_date: null, hard_lock_date: null, transfer_account: null, currency_exchange_journal: null, income_currency_exchange_account: null, expense_currency_exchange_account: null },
  journals: { sale: 1, purchase: 1, bank: 1, cash: 1 },
  taxes: { sale_count: 4, purchase_count: 4, vat_15_present: true },
  zatca: { api_mode: 'sandbox', private_key_present: false, journals: [{ journal: SALES_JOURNAL, onboarded: false, state: 'not_started', expires_at: null, expiry_warning_days: null, renewable: false }], onboarded: false },
  ready: false,
  blockers: ['company_registry_missing', 'zatca_not_onboarded'],
  warnings: [],
}

// One account with two partners; the buckets add up to `total` (the figure the overview reads), receivables aged and payables current.
const agedBuckets = (total, kind) => {
  const aging = kind === 'payable' ? [1, 0, 0] : [0.4, 0.35, 0.25]
  const [current, days1To30, days31To60] = aging.map(share => total * share)
  return { current, days_1_30: days1To30, days_31_60: days31To60, days_61_90: 0, days_91_120: 0, days_over_120: 0, total }
}
const scaleBuckets = (buckets, share) => Object.fromEntries(Object.entries(buckets).map(([bucket, value]) => [bucket, value * share]))
const aged = (kind, total, url) => {
  const buckets = agedBuckets(total, kind)
  return {
    date_to: url.searchParams.get('date_to') ?? new Date().toISOString().slice(0, 10), kind, target_move: url.searchParams.get('target_move') ?? 'posted', currency: 'SAR',
    accounts: [{
      account: kind === 'payable' ? { id: 301, code: '210101', name: 'الموردون' } : { id: 201, code: '120101', name: 'العملاء' },
      ...buckets,
      partners: [
        { partner: { id: 1, name: 'شركة الأفق للتجارة' }, ...scaleBuckets(buckets, 0.6) },
        { partner: null, ...scaleBuckets(buckets, 0.4) },
      ],
    }],
    totals: buckets,
  }
}

const page = (items, url) => {
  const offset = Math.max(0, Number(url.searchParams.get('offset') ?? 0) || 0)
  const limit = Number(url.searchParams.get('limit') ?? 50)
  return { items: items.slice(offset, offset + (Number.isFinite(limit) && limit > 0 ? limit : 50)), total: items.length }
}
const matches = (text, q) => !q || text.toLocaleLowerCase().includes(q.trim().toLocaleLowerCase())
const byId = (rows, route, base) => {
  const raw = route.slice(base.length + 1)
  return rows.find(row => /^\d+$/.test(raw) && row.id === Number(raw))
}

// Every optional section on, so the finance screens a spec opens stay reachable; a manager in the preview user's place may change them.
const DEFAULT_POLICY_ROW = { segregation: 'off', approval: 'off', threshold: 0, process_id: null }
const financeSettings = {
  modules: { assets: true, budgets: true, analytic: true, multi_currency: true, recurring: true, cheques: true, approvals: true },
  cheques_postdated: 'on',
  payment_reminders_enabled: false,
  payment_reminder_offsets: [-3, 0, 7],
  statement_locked_lines: 'refuse_file',
  auto_match_scope: 'certain_only',
  locked_depreciation: 'carry_forward',
  locked_bill_date: 'first_open_period',
  recurring_on_lock: 'refuse_notify',
  scheduled_document_count: 0,
  fx_revaluation_method: 'open_items',
  fx_reversal: 'next_day',
  payment_posting_mode: 'immediate',
  approved_invoice_max_age_days: null,
  policy: {
    customer_invoice: { ...DEFAULT_POLICY_ROW, invoice_date_on_post: 'keep' },
    vendor_bill: { ...DEFAULT_POLICY_ROW },
    payment: { ...DEFAULT_POLICY_ROW },
    entry: { ...DEFAULT_POLICY_ROW },
  },
  branch_policy: 'own',
  policy_source: { id: 1, name: 'ليوان' },
  policy_inherited: false,
  policy_read_only: false,
  effective_source_revision: 1,
  own_policy: null,
  pending_approval_count: 0,
  credit_limit_mode: 'warn',
  credit_open_cheques: 'count',
  vendor_withholding: 'suggest',
  account_default_credit_limit: 10000,
  can_manage: false,
  revision: 1,
}

export function financePreviewData(path, url) {
  const route = String(path || '/').replace(/\/+$/, '') || '/'
  const q = url.searchParams.get('q') ?? ''
  if (route === '/api/v1/finance/partners') {
    const archived = url.searchParams.get('archived') === 'true'
    const kind = url.searchParams.get('kind')
    return page(partners.filter(row => row.active !== archived
      && (!kind || (kind === 'customer' ? row.customer : row.vendor))
      && (matches(`${row.name} ${row.vat} ${row.company_registry}`, q))), url)
  }
  if (/^\/api\/v1\/finance\/partners\/\d+\/credit-limit$/.test(route)) {
    const partnerId = Number(route.split('/')[5])
    const partner = partners.find(row => row.id === partnerId)
    if (!partner) return null
    return { partner_id: partner.id, currency: 'SAR', credit_limit: 10000, use_partner_credit_limit: false, account_default_credit_limit: 10000, open_cheque_amount: 0, can_manage: false }
  }
  if (route.startsWith('/api/v1/finance/partners/')) {
    const found = byId(partners, route, '/api/v1/finance/partners')
    return found && partnerDetail(found)
  }
  if (route === '/api/v1/finance/fiscal-positions') {
    const archived = url.searchParams.get('archived') === 'true'
    return page(fiscalPositions.filter(row => row.active !== archived && matches(row.name, q)).map(fiscalPositionSummary), url)
  }
  if (route.startsWith('/api/v1/finance/fiscal-positions/')) {
    return byId(fiscalPositions, route, '/api/v1/finance/fiscal-positions')
  }
  if (route === '/api/v1/finance/countries') return page(countries.filter(row => matches(`${row.name} ${row.code}`, q)), url)
  if (/^\/api\/v1\/finance\/countries\/\d+\/states$/.test(route)) return page(states, url)
  if (route === '/api/v1/finance/setup') return setup
  if (route === '/api/v1/finance/sections') return { modules: financeSettings.modules }
  if (route === '/api/v1/finance/settings') return financeSettings
  if (route === '/api/v1/finance/settings/presets') return { items: [], total: 0 }
  if (route === '/api/v1/finance/branch-strictness') return { scope: 'finance', enabled: false }
  if (route === '/api/v1/finance/invoices') {
    const state = url.searchParams.get('state')
    return page(invoices.filter(row => (!state || row.state === state) && matches(`${row.name ?? ''} ${row.partner?.name ?? ''}`, q)), url)
  }
  if (route === '/api/v1/finance/reports/aged-partner-balance') return aged(url.searchParams.get('kind') ?? 'receivable', url.searchParams.get('kind') === 'payable' ? 3450 : 14000, url)
  return undefined
}
