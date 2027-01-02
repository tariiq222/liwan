import { createServer } from 'node:http'
import { createServer as createNetServer } from 'node:net'
import { spawn, type ChildProcess } from 'node:child_process'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'
import {
  FinanceBankAutoReconcileSchema,
  FinanceBankProposalConfirmSchema,
  FinanceBankProposalRejectSchema,
  FinanceBankProposalsBatchConfirmSchema,
  FinanceBankReconcilePreviewSchema,
  FinanceBankReconcileSchema,
  FinanceReconcileModelCreateSchema,
  FinanceReconcileModelPatchSchema,
  FinanceSettingsPatchSchema,
  type FinanceBankAutoReconcile,
  type FinanceBankLine,
  type FinanceBankReconcile,
  type FinanceBankReconcilePreview,
  type FinanceBankRuleProposal,
  type FinanceBankStatementDetail,
  type FinanceReconcileModel,
  type FinanceSettings,
  type FinanceSettingsPatch,
} from '@liwan/contracts'

// Mocked Playwright spec for Finance B1 (bank reconciliation rules and review proposals):
// 1. Settings card: the matching scope saves with its revision; going back to certain matches asks inline first.
// 2. Rules: list, route-backed create panel, edit page, archive and unarchive with the archived filter in the URL.
// 3. Statement: dry run then apply of the automatic matching, confirm, reject and confirm all with a per-line failure.
// 4. Line page: the proposal card (reject with a reason), a foreign-currency line with its exchange difference, and a rule that
//    books the leftover.
// 5. Currencies: a SAR journal with a USD line and a USD invoice, a USD journal with SAR, USD and third-currency items, and a bank rate
//    that leaves money in the company currency only. What the items settle, what stays open of the last one and what is left come
//    from the server's preview, asked in the order the items were ticked; the mocks answer what the server answers.
// 6. Stale and capped decisions, the question that names its line, the rule form's own checks and the server's refusals by field, and the
//    read-only user (FIN-593) with direct links.
// 7. 390px: no sideways scroll on the rules list, the statement and the line page.

const WEB_ROOT = fileURLToPath(new URL('..', import.meta.url))
process.env.NUXT_ODOO_DB = 'liwan_finance_bank_rules_unused_scratch'
// This spec serves its own build on its own port: playwright.config.ts sets an Origin for :3000 which would fail same-origin checks.
test.use({ extraHTTPHeaders: {} })

const COMPANY = { id: 1, name: 'شركة المثال' }
const MANAGER_CAPS = ['finance.setup.read', 'finance.setup.manage', 'finance.bank.read', 'finance.bank.manage', 'finance.accounts.read']
const READER_CAPS = ['finance.bank.read']
// The heading of the page the route rules show a user who may not open a page.
const NO_ACCESS = 'لا تملك صلاحية فتح هذه الصفحة'
let CAPS = MANAGER_CAPS

function me() {
  return {
    id: 2,
    name: 'سارة القحطاني',
    login: 'sara',
    email: 'sara@example.com',
    lang: 'ar_001',
    tz: 'Asia/Riyadh',
    role: 'admin',
    roles: [],
    capabilities: CAPS,
    home_capabilities: CAPS,
    access_policy_version: 1,
    is_root_company: true,
    company: COMPANY,
    companies: [COMPANY],
    home_company_id: COMPANY.id,
    modules: ['liwan_finance'],
    entitlements: { 'finance.enabled': true, 'users.limit': null, 'storage.limit_mb': null },
    platform: {
      schema_version: 1,
      policy_revision: 1, is_demo: false, demo_expires_at: null,
      state: 'active',
      valid_until: null,
      read_only: false,
      readable_features: ['finance.enabled'],
      writable_features: ['finance.enabled'],
    },
    terminology: { ar: {}, en: {} },
  }
}

const DEFAULT_ROW = { segregation: 'off' as const, approval: 'off' as const, threshold: 0, process_id: null }
const makeSettings = (): FinanceSettings => ({
  modules: { assets: true, budgets: true, analytic: true, multi_currency: true, recurring: false, cheques: false, approvals: false },
  cheques_postdated: 'off',
  payment_reminders_enabled: false,
  payment_reminder_offsets: [-3, 0, 7],
  credit_open_cheques: 'count',
  vendor_withholding: 'suggest',
  statement_locked_lines: 'refuse_file',
  auto_match_scope: 'certain_only',
  locked_depreciation: 'carry_forward',
  locked_bill_date: 'first_open_period',
  recurring_on_lock: 'refuse_notify',
  scheduled_document_count: 0,
  fx_revaluation_method: 'open_items',
  fx_reversal: 'next_day',
  credit_limit_mode: 'off',
  account_default_credit_limit: 0,
  payment_posting_mode: 'immediate',
  approved_invoice_max_age_days: null,
  policy: {
    customer_invoice: { ...DEFAULT_ROW, invoice_date_on_post: 'keep' },
    vendor_bill: { ...DEFAULT_ROW },
    payment: { ...DEFAULT_ROW },
    entry: { ...DEFAULT_ROW },
  },
  branch_policy: 'own',
  policy_source: COMPANY,
  policy_inherited: false,
  policy_read_only: false,
  effective_source_revision: 1,
  own_policy: null,
  pending_approval_count: 0,
  can_manage: true,
  revision: 1,
})

const SETUP = {
  chart: { loaded: true, template: 'sa', accounts_count: 182 },
  company: {
    name: COMPANY.name, vat: '300000000000003', vat_registered: true, company_registry: '1010123456', street: 'طريق الملك فهد', city: 'الرياض',
    state: { id: 1, name: 'الرياض' }, country: { id: 1, name: 'السعودية' }, currency: 'SAR', missing_fields: [],
  },
  fiscal: {
    fiscalyear_last_day: 31, fiscalyear_last_month: 12, fiscalyear_lock_date: null,
    tax_lock_date: null, sale_lock_date: null, purchase_lock_date: null, hard_lock_date: null,
    transfer_account: { id: 7, name: '100001 Liquidity Transfer' },
    currency_exchange_journal: { id: 9, name: 'فروق العملة' },
    income_currency_exchange_account: { id: 41, name: '420001 أرباح فروق العملة' },
    expense_currency_exchange_account: { id: 51, name: '520001 خسائر فروق العملة' },
  },
  journals: { sale: 1, purchase: 1, bank: 1, cash: 1 },
  taxes: { sale_count: 2, purchase_count: 2, vat_15_present: true },
  zatca: { api_mode: 'sandbox', private_key_present: false, journals: [], onboarded: false },
  ready: true,
  blockers: [],
  warnings: [],
}

const BANK = { id: 3, name: 'البنك الأهلي' }
const FEE_ACCOUNT = { id: 40, name: '540001 رسوم بنكية' }
const VAT_ACCOUNT = { id: 41, name: '240001 ضريبة المدخلات' }
const VAT_15 = { id: 5, name: 'ضريبة القيمة المضافة 15%' }
const ACCOUNTS = [
  { id: 40, code: '540001', name: 'رسوم بنكية', account_type: 'expense', reconcile: false, currency: null, active: true },
  { id: 42, code: '540002', name: 'عمولات', account_type: 'expense', reconcile: false, currency: null, active: true },
  { id: 43, code: '110001', name: 'ذمم العملاء', account_type: 'asset_receivable', reconcile: true, currency: null, active: true },
  { id: 44, code: '990001', name: 'حساب نظامي', account_type: 'off_balance', reconcile: false, currency: null, active: true },
]

const ACCOUNT_REFS = ACCOUNTS.map(({ id, code, name }) => ({ id, name: `${code} ${name}` }))

const makeRules = (): FinanceReconcileModel[] => [
  {
    id: 1, name: 'رسوم بنكية', active: true, sequence: 10, configured: true, match_journals: [BANK], match_partners: [],
    match_amount: 'lower', match_amount_min: 0, match_amount_max: -1, match_label: 'contains', match_label_param: 'رسوم',
    lines: [{ id: 11, sequence: 10, account: FEE_ACCOUNT, partner: null, label: 'رسوم بنكية', amount_type: 'percentage', amount_string: '100.0', taxes: [VAT_15], analytic_distribution: [] }],
  },
  {
    id: 2, name: 'عمولة تحويل (ناقصة)', active: true, sequence: 20, configured: false, match_journals: [], match_partners: [],
    match_amount: null, match_amount_min: 0, match_amount_max: 0, match_label: 'contains', match_label_param: 'عمولة',
    lines: [{ id: 21, sequence: 10, account: null, partner: null, label: '', amount_type: 'fixed', amount_string: '5.0', taxes: [], analytic_distribution: [] }],
  },
]

const booking = (lines: Array<[typeof FEE_ACCOUNT, number]>) => ({
  rule: { id: 1, name: 'رسوم بنكية' },
  lines: lines.map(([account, amount]) => ({ account, partner: null, label: 'رسوم', amount, company_amount: amount, taxes: [], analytic_distribution: [] })),
  total: lines.reduce((sum, [, amount]) => sum + amount, 0),
  company_total: lines.reduce((sum, [, amount]) => sum + amount, 0),
  balanced: true,
})
// A fee is money out (a credit on the bank), so what the rule books is the opposite side: debits, positive like journal items.
const proposalFor = (id: number, amount: number): FinanceBankRuleProposal => {
  const gross = Math.abs(amount)
  return { id, state: 'pending', ...booking([[FEE_ACCOUNT, Math.round(gross / 1.15 * 100) / 100], [VAT_ACCOUNT, Math.round((gross - gross / 1.15) * 100) / 100]]) }
}

const LINES = [
  { id: 11, date: '2026-09-26', payment_ref: 'رسوم بنكية', partner: null, amount: -45.5 },
  { id: 12, date: '2026-09-27', payment_ref: 'رسوم تحويل', partner: null, amount: -15 },
  { id: 13, date: '2026-09-28', payment_ref: 'رسوم إيداع', partner: null, amount: -5 },
]
const PROPOSAL_IDS: Record<number, number> = { 11: 601, 12: 602, 13: 603 }
const FOREIGN_LINE_ID = 14
const FOREIGN_ITEM = {
  id: 901, date: '2026-09-10', entry: 'INV/2026/0002', label: 'فاتورة بالدولار', partner: { id: 1, name: 'شركة الأفق للتجارة' }, account: { id: 11, name: 'ذمم العملاء' },
  currency: 'USD', amount_residual: 375, amount_residual_currency: 100, amount_residual_line_currency: 100, estimated_exchange_difference: -2.5, exact: false,
}

let settings: FinanceSettings = makeSettings()
let rules: FinanceReconcileModel[] = makeRules()
let proposalsSaved = false
let decided = new Map<number, 'confirmed' | 'rejected'>()
let writes: Array<{ path: string; body: unknown }> = []
// What the next call is made to answer: a decision on a proposal the rule outlived, or a rule the server refuses on one field.
let staleDecisions = false
let ruleRefusal: { field: string } | null = null
let statementReads = 0
let previews: FinanceBankReconcile[] = []
// A vendor withholding refusal the preview answers for the bodies `when` accepts (T2 meets B1).
let withholdingRefusal: { when: (body: FinanceBankReconcile) => boolean; status: 422; answer: { code: string; message: string; field: string; details: Record<string, unknown> } } | null = null
// The automatic matching also reports a line vendor withholding refused.
let autoWithholding = false
// A line whose stored proposal vendor withholding now refuses: it books nothing and names the refusal.
let blockedLine: number | null = null

function bankLine(line: (typeof LINES)[number]): FinanceBankLine {
  const proposalId = PROPOSAL_IDS[line.id]!
  const reconciled = decided.get(line.id) === 'confirmed'
  return {
    ...line, foreign_currency: null, amount_currency: null, is_reconciled: reconciled, amount_residual: reconciled ? 0 : line.amount,
    proposal: proposalsSaved && !decided.has(line.id)
      ? line.id === blockedLine
        ? { ...proposalFor(proposalId, line.amount), lines: [], total: 0, company_total: 0, balanced: false, refusal: 'withholding_bill_first' }
        : proposalFor(proposalId, line.amount)
      : null,
  }
}
// A line of 375 SAR paid as 100 USD in a SAR journal: what is left of it is 100, in USD (its own currency), never 375.
const foreignLine = (): FinanceBankLine => ({
  id: FOREIGN_LINE_ID, date: '2026-09-29', payment_ref: 'تحويل وارد بالدولار', partner: null, amount: 375, foreign_currency: 'USD', amount_currency: 100,
  is_reconciled: decided.get(FOREIGN_LINE_ID) === 'confirmed', amount_residual: decided.get(FOREIGN_LINE_ID) === 'confirmed' ? 0 : 100, proposal: null,
})
const statement = (): FinanceBankStatementDetail => ({
  id: 1, name: 'BNK1/2026/0001', date: '2026-09-30', journal: BANK, currency: 'SAR', balance_start: 1000, balance_end: 1309, balance_end_real: 1309,
  lines_count: 4, lines: [...LINES.map(bankLine), foreignLine()],
})

// A USD journal: a line of 100 USD with open items in SAR, USD and a third currency (EUR); the server gives each one's figure in USD.
const USD_LINE_ID = 21
const usdItem = (id: number, entry: string, currency: string, company: number, own: number, inLine: number) => ({
  id, date: '2026-09-10', entry, label: entry, partner: null, account: { id: 11, name: 'ذمم العملاء' },
  currency, amount_residual: company, amount_residual_currency: own, amount_residual_line_currency: inLine, estimated_exchange_difference: 0, exact: false,
})
const USD_ITEMS = [usdItem(911, 'BILL/SAR', 'SAR', 375, 375, 100), usdItem(912, 'BILL/EUR', 'EUR', 360, 90, 96), usdItem(913, 'INV/USD', 'USD', 150, 40, 40)]
// 100 USD the bank turned into 420 SAR, against a 410 SAR bill: nothing is left in USD at the table rate, 10 SAR are.
const RATE_LINE_ID = 22
const RATE_ITEMS = [usdItem(914, 'BILL/RATE', 'SAR', 410, 410, 100)]
const usdStatement = (): FinanceBankStatementDetail => ({
  id: 2, name: 'BNK2/2026/0001', date: '2026-09-30', journal: { id: 4, name: 'بنك الدولار' }, currency: 'USD', balance_start: 0, balance_end: 200, balance_end_real: 200, lines_count: 2,
  lines: [
    { id: USD_LINE_ID, date: '2026-09-29', payment_ref: 'تحويل وارد بالدولار', partner: null, amount: 100, foreign_currency: null, amount_currency: null, is_reconciled: false, amount_residual: 100, proposal: null },
    { id: RATE_LINE_ID, date: '2026-09-29', payment_ref: 'تحويل بسعر البنك', partner: null, amount: 100, foreign_currency: null, amount_currency: null, is_reconciled: false, amount_residual: 100, proposal: null },
  ],
})

// What the reconcile preview answers for each line: its residual in its own currency and in SAR, and its open items.
const PREVIEW_LINES: Record<number, { currency: string; residual: number; company: number; items: typeof USD_ITEMS }> = {
  [FOREIGN_LINE_ID]: { currency: 'USD', residual: 100, company: 375, items: [FOREIGN_ITEM] },
  [USD_LINE_ID]: { currency: 'USD', residual: 100, company: 375, items: USD_ITEMS },
  [RATE_LINE_ID]: { currency: 'USD', residual: 100, company: 420, items: RATE_ITEMS },
}
const cents = (value: number) => Math.round(value * 100) / 100

/**
 * The server's preview: the items settle in the order given, each capped at what the ones before it leave of the line; an item
 * that comes after the line is settled is refused (422 on `move_line_ids`, naming it).
 */
function previewFor(lineId: number, body: FinanceBankReconcile): FinanceBankReconcilePreview | { refused: number } {
  const setup = PREVIEW_LINES[lineId]!
  let rest = setup.residual
  const refused = (body.move_line_ids ?? []).find((_id, index, ids) => index > 0 && cents(setup.residual - ids.slice(0, index).reduce((sum, earlier) => sum + setup.items.find(candidate => candidate.id === earlier)!.amount_residual_line_currency, 0)) <= 0)
  if (refused !== undefined) return { refused }
  const items = (body.move_line_ids ?? []).map((id) => {
    const item = setup.items.find(candidate => candidate.id === id)!
    const settled = Math.min(rest, item.amount_residual_line_currency)
    rest = cents(rest - settled)
    const share = settled / item.amount_residual_line_currency
    return { id, currency: item.currency, settled, settled_company: cents(item.amount_residual * share), open_residual: cents(item.amount_residual_currency * (1 - share)), exchange_difference: 0 }
  })
  const left = rest
  const leftCompany = cents(setup.company - items.reduce((sum, item) => sum + item.settled_company, 0))
  const chosen = body.account_id != null || body.reconcile_model_id != null
  return FinanceBankReconcilePreviewSchema.parse({ currency: setup.currency, company_currency: 'SAR', items, left, left_company: leftCompany, balanced: chosen || (left === 0 && leftCompany === 0) })
}

// A statement with 260 pending proposals and one whose rule no longer clears its line: the batch takes 200 and says so.
const MANY = 260
const manyStatement = (): FinanceBankStatementDetail => ({
  id: 3, name: 'BNK3/2026/0001', date: '2026-09-30', journal: BANK, currency: 'SAR', balance_start: 0, balance_end: -(MANY + 1) * 10, balance_end_real: -(MANY + 1) * 10, lines_count: MANY + 1,
  lines: Array.from({ length: MANY + 1 }, (_, index) => ({
    id: 300 + index, date: '2026-09-26', payment_ref: `رسوم ${index + 1}`, partner: null, amount: -10, foreign_currency: null, amount_currency: null, is_reconciled: false, amount_residual: -10,
    proposal: { ...proposalFor(3000 + index, -10), balanced: index !== MANY },
  })),
})

const autoReconcileAnswer = (apply: boolean): FinanceBankAutoReconcile => ({
  applied: apply,
  scope: 'rules_with_review',
  matched: [],
  proposed: LINES.map(line => ({ ...booking([[FEE_ACCOUNT, -line.amount]]), line_id: line.id, proposal_id: apply ? PROPOSAL_IDS[line.id]! : null })),
  review: [
    { line_id: FOREIGN_LINE_ID, reason: 'rule_unbalanced', candidates: [] },
    { line_id: 99, reason: 'failed', candidates: [], message: 'the time for matching rules in one request is spent; apply again for the lines left' },
    ...(autoWithholding ? [{ line_id: 98, reason: 'failed' as const, candidates: [], message: 'A bank line cannot pay a non-resident vendor without a bill', code: 'withholding_bill_first' }] : []),
  ],
})

function jsonFor(urlStr: string): unknown {
  const url = new URL(urlStr, 'http://127.0.0.1')
  const path = url.pathname
  if (path === '/api/v1/me') return me()
  if (path === '/api/v1/branding') return { name: COMPANY.name, logo_url: null, primary_color: '#14102a', font: 'IBM_Plex_Sans_Arabic' }
  if (path === '/api/v1/finance/sections') return { modules: settings.modules }
  if (path === '/api/v1/finance/settings') return settings
  if (path === '/api/v1/finance/settings/presets') return { items: [], total: 0 }
  if (path === '/api/v1/finance/setup') return SETUP
  if (path === '/api/v1/finance/accounts') return { items: ACCOUNTS, total: ACCOUNTS.length }
  if (path === '/api/v1/finance/journals') return { items: [{ id: 3, name: 'البنك الأهلي', code: 'BNK', type: 'bank', currency: 'SAR', default_account: null, active: true }], total: 1 }
  if (path === '/api/v1/finance/reconcile-models') {
    const archived = url.searchParams.get('archived') === 'true'
    const items = rules.filter(rule => rule.active !== archived)
    return { items, total: items.length }
  }
  const rule = path.match(/^\/api\/v1\/finance\/reconcile-models\/(\d+)$/)
  if (rule) return rules.find(item => item.id === Number(rule[1])) ?? null
  if (path === '/api/v1/finance/bank-statements/1') return statement()
  if (path === '/api/v1/finance/bank-statements/2') return usdStatement()
  if (path === '/api/v1/finance/bank-statements/3') return manyStatement()
  if (path === '/api/v1/finance/bank-statements') {
    const { lines: _lines, ...summary } = statement()
    return { items: [summary], total: 1 }
  }
  if (path === `/api/v1/finance/bank-statement-lines/${FOREIGN_LINE_ID}/reconcile-proposals`) return { items: [FOREIGN_ITEM], total: 1 }
  if (path === `/api/v1/finance/bank-statement-lines/${USD_LINE_ID}/reconcile-proposals`) return { items: USD_ITEMS, total: USD_ITEMS.length }
  if (path === `/api/v1/finance/bank-statement-lines/${RATE_LINE_ID}/reconcile-proposals`) return { items: RATE_ITEMS, total: RATE_ITEMS.length }
  if (path.startsWith('/api/v1/')) return { items: [], total: 0 }
  return null
}

async function freePort(): Promise<number> {
  return await new Promise((resolvePort, reject) => {
    const server = createNetServer()
    server.listen(0, '127.0.0.1', () => {
      const address = server.address()
      const port = typeof address === 'object' && address ? address.port : 0
      server.close(err => (err ? reject(err) : resolvePort(port)))
    })
    server.on('error', reject)
  })
}

function startStub(port: number) {
  const stub = createServer((req, res) => {
    const body = jsonFor(req.url ?? '/')
    if (body === null) {
      res.writeHead(404, { 'content-type': 'application/json' })
      res.end('{"code":"not_found","message":"not found"}')
      return
    }
    res.writeHead(200, { 'content-type': 'application/json' })
    res.end(JSON.stringify(body))
  })
  return new Promise<typeof stub>((resolveReady, reject) => {
    stub.listen(port, '127.0.0.1', () => resolveReady(stub))
    stub.on('error', reject)
  })
}


async function interceptApi(page: Page) {
  await page.context().addCookies([{ name: 'session_id', value: 'bank_rules_mock', url: baseUrl, httpOnly: true, sameSite: 'Lax' }])
  await page.route('**/api/v1/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const json = (status: number, payload: unknown) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(payload) })
    const body = () => JSON.parse(req.postData() ?? '{}')

    if (req.method() === 'PATCH' && path === '/api/v1/finance/settings') {
      const patch: FinanceSettingsPatch = FinanceSettingsPatchSchema.parse(body())
      writes.push({ path, body: patch })
      settings = { ...settings, ...(patch.auto_match_scope ? { auto_match_scope: patch.auto_match_scope } : {}), revision: settings.revision + 1, effective_source_revision: settings.effective_source_revision + 1 }
      if (patch.auto_match_scope === 'certain_only') proposalsSaved = false
      return json(200, settings)
    }
    if (req.method() === 'POST' && path === '/api/v1/finance/reconcile-models') {
      const create = FinanceReconcileModelCreateSchema.parse(body())
      writes.push({ path, body: create })
      if (ruleRefusal) return json(422, { code: 'invalid', message: `${ruleRefusal.field} is refused by the server`, field: ruleRefusal.field })
      const created: FinanceReconcileModel = {
        id: 3, name: create.name, active: true, sequence: create.sequence ?? 10, configured: true, match_journals: [], match_partners: [],
        match_amount: create.match_amount ?? null, match_amount_min: create.match_amount_min ?? 0, match_amount_max: create.match_amount_max ?? 0,
        match_label: create.match_label ?? null, match_label_param: create.match_label_param ?? '',
        lines: create.lines.map((line, index) => ({ id: 30 + index, sequence: line.sequence ?? 10, account: ACCOUNT_REFS.find(account => account.id === line.account_id) ?? null, partner: null, label: line.label ?? '', amount_type: line.amount_type, amount_string: String(line.amount_string), taxes: [], analytic_distribution: [] })),
      }
      rules = [...rules, created]
      return json(201, created)
    }
    const ruleWrite = path.match(/^\/api\/v1\/finance\/reconcile-models\/(\d+)(?:\/(archive|unarchive))?$/)
    if (ruleWrite && req.method() !== 'GET') {
      const id = Number(ruleWrite[1])
      const action = ruleWrite[2]
      const patch = action ? {} : FinanceReconcileModelPatchSchema.parse(body())
      writes.push({ path, body: patch })
      rules = rules.map(item => item.id === id ? { ...item, ...(action ? { active: action === 'unarchive' } : {}), ...(patch.name ? { name: patch.name } : {}) } : item)
      return json(200, rules.find(item => item.id === id))
    }
    if (req.method() === 'POST' && path === '/api/v1/finance/bank-statements/1/auto-reconcile') {
      const { apply } = body() as { apply: boolean }
      writes.push({ path, body: { apply } })
      if (apply) proposalsSaved = true
      return json(200, FinanceBankAutoReconcileSchema.parse(autoReconcileAnswer(apply)))
    }
    if (req.method() === 'GET' && /^\/api\/v1\/finance\/bank-statements\/1$/.test(path)) statementReads += 1
    const decide = path.match(/^\/api\/v1\/finance\/bank-statement-lines\/(\d+)\/proposal\/(confirm|reject)$/)
    if (req.method() === 'POST' && decide && staleDecisions) {
      // The rule was edited or archived meanwhile: its proposals are gone and the one asked about is refused.
      writes.push({ path, body: body() })
      proposalsSaved = false
      return json(409, { code: 'conflict', message: 'the proposal changed' })
    }
    if (req.method() === 'POST' && decide) {
      const lineId = Number(decide[1])
      const parsed = decide[2] === 'confirm' ? FinanceBankProposalConfirmSchema.parse(body()) : FinanceBankProposalRejectSchema.parse(body())
      writes.push({ path, body: parsed })
      decided.set(lineId, decide[2] === 'confirm' ? 'confirmed' : 'rejected')
      return json(200, bankLine(LINES.find(line => line.id === lineId)!))
    }
    if (req.method() === 'POST' && path === '/api/v1/finance/bank-statements/3/proposals/confirm') {
      const { proposal_ids } = FinanceBankProposalsBatchConfirmSchema.parse(body())
      writes.push({ path, body: { proposal_ids } })
      return json(200, { confirmed: [], failed: [] })
    }
    if (req.method() === 'POST' && path === '/api/v1/finance/bank-statements/1/proposals/confirm' && staleDecisions) {
      writes.push({ path, body: body() })
      proposalsSaved = false
      return json(422, { code: 'invalid', message: 'proposal_ids must name proposals of this statement' })
    }
    if (req.method() === 'POST' && path === '/api/v1/finance/bank-statements/1/proposals/confirm') {
      const { proposal_ids } = FinanceBankProposalsBatchConfirmSchema.parse(body())
      writes.push({ path, body: { proposal_ids } })
      const confirmed = proposal_ids.filter(id => id !== 603).map(id => Number(Object.keys(PROPOSAL_IDS).find(key => PROPOSAL_IDS[Number(key)] === id)))
      confirmed.forEach(lineId => decided.set(lineId, 'confirmed'))
      return json(200, {
        confirmed: confirmed.map(lineId => bankLine(LINES.find(line => line.id === lineId)!)),
        failed: proposal_ids.includes(603) ? [{ proposal_id: 603, line_id: 13, code: 'period_locked', message: 'locked' }] : [],
      })
    }
    const preview = path.match(/^\/api\/v1\/finance\/bank-statement-lines\/(\d+)\/reconcile-preview$/)
    if (req.method() === 'POST' && preview) {
      const parsed = FinanceBankReconcileSchema.parse(body())
      previews.push(parsed)
      if (withholdingRefusal?.when(parsed)) return json(withholdingRefusal.status, withholdingRefusal.answer)
      const answer = previewFor(Number(preview[1]), parsed)
      if ('refused' in answer) return json(422, { code: 'invalid', message: 'nothing is left for the item', field: 'move_line_ids', details: { move_line_id: answer.refused } })
      return json(200, answer)
    }
    const reconcile = path.match(/^\/api\/v1\/finance\/bank-statement-lines\/(\d+)\/reconcile$/)
    if (req.method() === 'POST' && reconcile) {
      const parsed = FinanceBankReconcileSchema.parse(body())
      writes.push({ path, body: parsed })
      decided.set(Number(reconcile[1]), 'confirmed')
      return json(200, foreignLine())
    }

    const answer = jsonFor(req.url())
    if (answer === null) return json(404, { code: 'not_found', message: 'not found' })
    return json(200, answer)
  })
}

let stub: ReturnType<typeof createServer> | undefined
let nitro: ChildProcess | undefined
let baseUrl = ''

test.describe('Finance B1 bank reconciliation rules (mocked)', () => {
  test.beforeAll(async () => {
    const stubPort = await freePort()
    const appPort = await freePort()
    stub = await startStub(stubPort)
    nitro = spawn(process.execPath, [resolve(WEB_ROOT, '.output/server/index.mjs')], {
      cwd: WEB_ROOT,
      env: {
        ...process.env,
        HOST: '127.0.0.1',
        PORT: String(appPort),
        NITRO_PORT: String(appPort),
        NITRO_HOST: '127.0.0.1',
        NUXT_ODOO_URL: `http://127.0.0.1:${stubPort}`,
        NUXT_ODOO_DB: 'liwan_finance_bank_rules_unused_scratch',
        NUXT_PUBLIC_WS_URL: '',
        NUXT_CUSTOMER_COMMERCIAL_ENABLED: 'false',
      },
      stdio: ['ignore', 'ignore', 'ignore'],
    })
    baseUrl = `http://127.0.0.1:${appPort}`
    const started = Date.now()
    while (Date.now() - started < 30_000) {
      try {
        if ((await fetch(`${baseUrl}/settings/apps/finance`)).status === 200) return
      } catch { /* still booting */ }
      await new Promise(wait => setTimeout(wait, 250))
    }
    throw new Error(`nuxt server did not become ready on ${baseUrl}`)
  })

  test.afterAll(async () => {
    if (nitro && nitro.exitCode === null) {
      const exited = new Promise<void>(done => nitro!.once('exit', () => done()))
      nitro.kill('SIGTERM')
      await Promise.race([exited, new Promise(wait => setTimeout(wait, 3000))])
      if (nitro.exitCode === null) nitro.kill('SIGKILL')
    }
    await new Promise<void>(done => (stub ? stub.close(() => done()) : done()))
  })

  test.beforeEach(() => {
    settings = makeSettings()
    rules = makeRules()
    proposalsSaved = false
    decided = new Map()
    writes = []
    staleDecisions = false
    ruleRefusal = null
    statementReads = 0
    previews = []
    withholdingRefusal = null
    autoWithholding = false
    blockedLine = null
    CAPS = MANAGER_CAPS
  })

  const writesTo = (suffix: string) => writes.filter(write => write.path.endsWith(suffix))

  test('saves the matching scope with its revision and asks before going back', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/settings/apps/finance?tab=compliance`)
    const select = page.getByTestId('finance-auto-match-scope-select')
    await expect(select).toBeEnabled()
    await select.click()
    await page.getByRole('option', { name: 'مع اقتراح القواعد للمراجعة' }).click()
    await expect.poll(() => writesTo('/finance/settings').length).toBe(1)
    expect(writes[0]!.body).toEqual({ auto_match_scope: 'rules_with_review', revision: 1 })

    await expect(select).toContainText('مع اقتراح القواعد للمراجعة')
    await select.click()
    await page.getByRole('option', { name: 'المؤكدة فقط' }).click()
    await expect(page.getByTestId('inline-confirm')).toContainText('الاقتراحات المعلّقة')
    expect(writesTo('/finance/settings')).toHaveLength(1)
    await page.getByTestId('inline-confirm-action').click()
    await expect.poll(() => writesTo('/finance/settings').length).toBe(2)
    expect(writes[1]!.body).toEqual({ auto_match_scope: 'certain_only', revision: 2 })
  })

  test('lists, creates, edits, archives and restores a rule', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/settings/apps/finance/reconcile-models`)
    await expect(page.getByTestId('finance-record-reconcile-models')).toBeVisible()
    await expect(page.getByTestId('finance-record-reconcile-models-scope-off')).toBeVisible()
    await expect(page.getByTestId('finance-record-reconcile-model-1')).toContainText('رسوم بنكية')
    await expect(page.getByRole('table').getByText('ناقصة', { exact: true })).toBeVisible()

    await page.getByTestId('finance-record-reconcile-model-new').click()
    await expect(page).toHaveURL(/\/settings\/apps\/finance\/reconcile-models\/new/)
    const name = page.getByTestId('finance-record-reconcile-model-form').locator('#finance-record-reconcile-model-name')
    await expect(name).toBeEnabled()
    await name.fill('عمولة الإيداع')
    await expect(page.getByTestId('finance-record-reconcile-model-problem')).toContainText('شرطًا واحدًا')
    await page.locator('#finance-record-reconcile-model-label-mode').click()
    await page.getByRole('option', { name: 'يحوي', exact: true }).click()
    await page.locator('#finance-record-reconcile-model-label-param').fill('إيداع')
    await page.getByTestId('finance-record-reconcile-model-next').click()
    await expect(page.getByTestId('finance-record-reconcile-model-save')).toBeDisabled()
    await page.locator('#finance-record-reconcile-model-account-0').click()
    await page.getByRole('option', { name: '540002 عمولات' }).click()
    await page.getByTestId('finance-record-reconcile-model-save').click()
    await expect.poll(() => writesTo('/finance/reconcile-models').length).toBe(1)
    expect(writes[0]!.body).toMatchObject({
      name: 'عمولة الإيداع', match_label: 'contains', match_label_param: 'إيداع',
      lines: [{ account_id: 42, amount_type: 'percentage', amount_string: '100' }],
    })
    await expect(page).toHaveURL(/\/settings\/apps\/finance\/reconcile-models(?:\?|$)/)
    await expect(page.getByTestId('finance-record-reconcile-model-3')).toContainText('عمولة الإيداع')

    await page.goto(`${baseUrl}/settings/apps/finance/reconcile-models/1/edit`)
    const edit = page.locator('#finance-record-reconcile-model-name')
    await expect(edit).toHaveValue('رسوم بنكية')
    await edit.fill('رسوم بنكية شهرية')
    await page.getByTestId('finance-record-reconcile-model-save').click()
    await expect.poll(() => writesTo('/reconcile-models/1').length).toBe(1)
    expect(writes.at(-1)!.body).toEqual({ name: 'رسوم بنكية شهرية' })

    await page.goto(`${baseUrl}/settings/apps/finance/reconcile-models`)
    await page.getByRole('button', { name: 'إجراءات القاعدة رسوم بنكية شهرية' }).click()
    await page.getByRole('menuitem', { name: 'أرشفة' }).click()
    await page.getByTestId('inline-confirm-action').click()
    await expect.poll(() => writesTo('/reconcile-models/1/archive').length).toBe(1)

    await page.goto(`${baseUrl}/settings/apps/finance/reconcile-models?archived=true`)
    await expect(page.getByTestId('finance-record-reconcile-model-1')).toBeVisible()
    await page.getByRole('button', { name: 'إجراءات القاعدة رسوم بنكية شهرية' }).click()
    await page.getByRole('menuitem', { name: 'إلغاء الأرشفة' }).click()
    await page.getByTestId('inline-confirm-action').click()
    await expect.poll(() => writesTo('/reconcile-models/1/unarchive').length).toBe(1)
  })

  test('runs the automatic matching, then confirms, rejects and confirms all with a failure shown', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/bank/statements/1`)
    await page.getByTestId('finance-bank-auto-check').click()
    await expect(page.getByTestId('finance-bank-auto-proposed')).toContainText('3')
    await expect(page.getByTestId('finance-bank-auto-unbalanced')).toBeVisible()
    // A line the time limit did not reach is not called refused: the text says to run the matching again.
    await expect(page.getByTestId('finance-bank-auto-failed')).toContainText('أعد المطابقة')
    expect(writes).toHaveLength(1)
    expect(writes[0]!.body).toEqual({ apply: false })
    await page.getByTestId('finance-bank-auto-apply').click()
    await expect.poll(() => writes.filter(write => write.path.endsWith('/auto-reconcile')).length).toBe(2)
    expect(writes[1]!.body).toEqual({ apply: true })

    await expect(page.getByTestId('finance-bank-proposal-rule-11')).toContainText('رسوم بنكية')
    // The question names the line, its amount and the rule, and it changes with the line it is about.
    await page.getByTestId('finance-bank-proposal-confirm-12').click()
    await expect(page.getByTestId('inline-confirm')).toContainText('رسوم تحويل')
    await expect(page.getByTestId('inline-confirm')).toContainText('15.00')
    await page.getByTestId('finance-bank-proposal-confirm-11').click()
    await expect(page.getByTestId('inline-confirm')).toContainText('45.50')
    await expect(page.getByTestId('inline-confirm')).not.toContainText('رسوم تحويل')
    await page.getByTestId('inline-confirm-action').click()
    await expect.poll(() => writesTo('/proposal/confirm').length).toBe(1)
    expect(writes.at(-1)!.body).toEqual({ proposal_id: 601 })
    await expect(page.getByTestId('finance-bank-proposal-confirm-11')).toHaveCount(0)

    await page.getByTestId('finance-bank-proposal-reject-12').click()
    await page.getByTestId('inline-confirm-action').click()
    await expect.poll(() => writesTo('/proposal/reject').length).toBe(1)
    expect(writes.at(-1)!.body).toEqual({ proposal_id: 602 })
  })

  test('confirms every pending proposal together and lists the line that was refused', async ({ page }) => {
    await interceptApi(page)
    proposalsSaved = true
    await page.goto(`${baseUrl}/finance/bank/statements/1`)
    await page.getByTestId('finance-bank-confirm-all').click()
    await page.getByTestId('inline-confirm-action').click()
    await expect.poll(() => writesTo('/proposals/confirm').length).toBe(1)
    expect(writes.at(-1)!.body).toEqual({ proposal_ids: [601, 602, 603] })
    await expect(page.getByTestId('finance-bank-proposal-batch-done')).toBeVisible()
    await expect(page.getByTestId('finance-bank-proposal-batch-failed')).toContainText('رسوم إيداع')
    await expect(page.getByTestId('finance-bank-proposal-batch-failed')).toContainText('مقفلة')
  })

  test('shows the proposal on the line page and rejects it with a reason', async ({ page }) => {
    await interceptApi(page)
    proposalsSaved = true
    await page.goto(`${baseUrl}/finance/bank/statements/1/lines/11`)
    const card = page.getByTestId('finance-bank-rule-proposal')
    await expect(card).toContainText('رسوم بنكية')
    await expect(card).toContainText('540001 رسوم بنكية')
    await page.getByTestId('finance-bank-rule-proposal-reject').click()
    await page.locator('#finance-bank-rule-proposal-reason').fill('ليست رسومًا')
    await page.getByTestId('inline-confirm-action').click()
    await expect.poll(() => writesTo('/proposal/reject').length).toBe(1)
    expect(writes.at(-1)!.body).toEqual({ proposal_id: 601, reason: 'ليست رسومًا' })
  })

  test('reconciles a 100 USD line of a SAR journal with the 100 USD invoice without a difference', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/bank/statements/1/lines/${FOREIGN_LINE_ID}`)
    await expect(page.getByTestId('finance-bank-foreign-amount')).toContainText('100.00')
    await expect(page.getByTestId('finance-bank-foreign-amount')).toContainText('USD')
    await expect(page.getByTestId('finance-bank-reconcile-line')).toContainText(/100\.00\s*USD/)
    await expect(page.getByTestId('finance-bank-reconcile-line')).not.toContainText(/375\.00\s*USD/)
    await expect(page.getByTestId('finance-bank-exchange-901')).toContainText('2.50')
    const row = page.getByRole('row').filter({ hasText: 'INV/2026/0002' })
    await row.getByRole('checkbox').click()
    await expect(page.getByTestId('finance-bank-selected-total')).toHaveText(/^\s*100\.00\s*USD\s*$/)
    await expect(page.getByTestId('finance-bank-difference-total')).toHaveText(/^\s*0\.00\s*USD\s*$/)
    await expect(page.getByTestId('finance-bank-writeoff')).toHaveCount(0)
    await page.getByTestId('finance-bank-reconcile-review').click()
    await page.getByTestId('inline-confirm-action').click()
    await expect.poll(() => writesTo('/reconcile').length).toBe(1)
    expect(writes.at(-1)!.body).toEqual({ move_line_ids: [901] })
  })

  test('books the leftover of a foreign-currency line with a rule found by search', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/bank/statements/1/lines/${FOREIGN_LINE_ID}`)
    await expect(page.getByTestId('finance-bank-difference-total')).toHaveText(/^\s*100\.00\s*USD\s*$/)
    await page.locator('#finance-bank-writeoff-mode').click()
    await page.getByRole('option', { name: 'بقاعدة مطابقة' }).click()
    await page.locator('#finance-bank-writeoff-rule').click()
    await page.getByRole('option', { name: 'رسوم بنكية' }).click()
    await page.getByTestId('finance-bank-reconcile-review').click()
    await page.getByTestId('inline-confirm-action').click()
    await expect.poll(() => writesTo('/reconcile').length).toBe(1)
    expect(writes.at(-1)!.body).toEqual({ reconcile_model_id: 1 })
  })

  test('shows what USD-journal items settle as the server says, and what stays open of the last one', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/bank/statements/2/lines/${USD_LINE_ID}`)
    await expect(page.getByTestId('finance-bank-reconcile-line')).toContainText(/100\.00\s*USD/)
    // Each item shows what it is worth on the line in USD and, when it is in another currency, its own remainder.
    await expect(page.getByTestId('finance-bank-item-currency-911')).toContainText(/375\.00\s*ر\.س/)
    await expect(page.getByTestId('finance-bank-item-currency-912')).toContainText(/90\.00\s*EUR/)
    await expect(page.getByTestId('finance-bank-item-currency-913')).toHaveCount(0)
    await page.getByRole('row').filter({ hasText: 'BILL/SAR' }).getByRole('checkbox').click()
    await expect(page.getByTestId('finance-bank-selected-total')).toHaveText(/^\s*100\.00\s*USD\s*$/)
    await expect(page.getByTestId('finance-bank-difference-total')).toHaveText(/^\s*0\.00\s*USD\s*$/)
    await page.getByRole('row').filter({ hasText: 'BILL/SAR' }).getByRole('checkbox').click()
    await page.getByRole('row').filter({ hasText: 'BILL/EUR' }).getByRole('checkbox').click()
    await expect(page.getByTestId('finance-bank-selected-total')).toHaveText(/^\s*96\.00\s*USD\s*$/)
    await expect(page.getByTestId('finance-bank-difference-total')).toHaveText(/^\s*4\.00\s*USD\s*$/)
    await expect(page.getByTestId('finance-bank-writeoff')).toBeVisible()
    await expect(page.getByTestId('finance-bank-reconcile-review')).toBeDisabled()
    // 96 and then 40 against 100: the second item takes the 4 left and stays open for 36; nothing is left to write off.
    await page.getByRole('row').filter({ hasText: 'INV/USD' }).getByRole('checkbox').click()
    await expect(page.getByTestId('finance-bank-selected-total')).toHaveText(/^\s*100\.00\s*USD\s*$/)
    await expect(page.getByTestId('finance-bank-difference-total')).toHaveText(/^\s*0\.00\s*USD\s*$/)
    await expect(page.getByTestId('finance-bank-item-open-913')).toContainText(/36\.00\s*USD/)
    await expect(page.getByTestId('finance-bank-writeoff')).toHaveCount(0)
    expect(previews.at(-1)).toEqual({ move_line_ids: [912, 913] })
    await page.getByTestId('finance-bank-reconcile-review').click()
    await page.getByTestId('inline-confirm-action').click()
    await expect.poll(() => writesTo('/reconcile').length).toBe(1)
    expect(writes.at(-1)!.body).toEqual({ move_line_ids: [912, 913] })
  })

  test('asks for an account when the bank rate leaves money in the company currency only, and books with that answer', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/bank/statements/2/lines/${RATE_LINE_ID}`)
    await page.getByRole('row').filter({ hasText: 'BILL/RATE' }).getByRole('checkbox').click()
    await expect(page.getByTestId('finance-bank-difference-total')).toHaveText(/^\s*0\.00\s*USD\s*$/)
    await expect(page.getByTestId('finance-bank-difference-company')).toContainText(/10\.00\s*ر\.س/)
    await expect(page.getByTestId('finance-bank-writeoff')).toBeVisible()
    // no rule can clear money left in the company currency only: the account is the one choice offered
    await expect(page.getByTestId('finance-bank-writeoff-hint')).toContainText('بعملة الشركة فقط')
    await expect(page.locator('#finance-bank-writeoff-mode')).toHaveCount(0)
    await expect(page.getByTestId('finance-bank-reconcile-review')).toBeDisabled()
    await page.locator('#finance-bank-writeoff-account').click()
    await page.getByRole('option', { name: '540002 عمولات' }).click()
    await page.locator('#finance-bank-writeoff-label').fill('فرق سعر البنك')
    await expect(page.getByTestId('finance-bank-reconcile-review')).toBeEnabled()
    // the button opened on the server's answer for the body it books; the label is not part of what the preview computes
    expect(previews).toContainEqual({ move_line_ids: [914], account_id: 42 })
    expect(previews.some(asked => 'label' in asked)).toBe(false)
    await page.getByTestId('finance-bank-reconcile-review').click()
    await page.getByTestId('inline-confirm-action').click()
    await expect.poll(() => writesTo('/reconcile').length).toBe(1)
    expect(writes.at(-1)!.body).toEqual({ move_line_ids: [914], account_id: 42, label: 'فرق سعر البنك' })
  })

  test('names an item ticked after the line is already settled and keeps the review closed', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/bank/statements/2/lines/${USD_LINE_ID}`)
    await page.getByRole('row').filter({ hasText: 'BILL/SAR' }).getByRole('checkbox').click()
    await expect(page.getByTestId('finance-bank-difference-total')).toHaveText(/^\s*0\.00\s*USD\s*$/)
    await page.getByRole('row').filter({ hasText: 'INV/USD' }).getByRole('checkbox').click()
    await expect(page.getByTestId('finance-bank-item-refused-913')).toBeVisible()
    await expect(page.getByTestId('finance-bank-reconcile-preview-error')).toContainText('تسوّي الحركة كلها')
    await expect(page.getByTestId('finance-bank-reconcile-review')).toBeDisabled()
    // ticked first, the same item settles what it can and the other stays open
    await page.getByRole('row').filter({ hasText: 'BILL/SAR' }).getByRole('checkbox').click()
    await expect(page.getByTestId('finance-bank-item-refused-913')).toHaveCount(0)
    await page.getByRole('row').filter({ hasText: 'BILL/SAR' }).getByRole('checkbox').click()
    await expect(page.getByTestId('finance-bank-reconcile-review')).toBeEnabled()
    expect(previews.at(-1)).toEqual({ move_line_ids: [913, 911] })
  })

  test('names on its row a bill vendor withholding keeps a bank line from settling, in Arabic and in English', async ({ page }) => {
    const details = { invoice_ids: [77], lines: {}, setup: [], full_amount: null, partner_ids: [], move_line_id: 911 }
    withholdingRefusal = {
      when: body => (body.move_line_ids ?? []).includes(911),
      status: 422,
      answer: { code: 'withholding_registration_required', message: 'Register the payment against the bill so its withholding is deducted.', field: 'move_line_ids', details },
    }
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/bank/statements/2/lines/${USD_LINE_ID}`)
    await page.getByRole('row').filter({ hasText: 'BILL/SAR' }).getByRole('checkbox').click()
    await expect(page.getByTestId('finance-bank-item-refused-911')).toContainText('يمنعه الاستقطاع من المورّد')
    await expect(page.getByTestId('finance-bank-reconcile-preview-error')).toContainText('سجّل دفعة على الفاتورة')
    await expect(page.getByTestId('finance-bank-reconcile-preview-error')).not.toContainText('تسوّي الحركة كلها')
    await expect(page.getByTestId('finance-bank-reconcile-review')).toBeDisabled()
    // Another item is not marked, and unticking the refused one clears the refusal.
    await expect(page.getByTestId('finance-bank-item-refused-913')).toHaveCount(0)
    await page.getByRole('row').filter({ hasText: 'BILL/SAR' }).getByRole('checkbox').click()
    await expect(page.getByTestId('finance-bank-item-refused-911')).toHaveCount(0)

    await page.context().addCookies([{ name: 'liwan-locale', value: 'en', url: baseUrl }])
    await page.goto(`${baseUrl}/finance/bank/statements/2/lines/${USD_LINE_ID}`)
    await page.getByRole('row').filter({ hasText: 'BILL/SAR' }).getByRole('checkbox').click()
    await expect(page.getByTestId('finance-bank-item-refused-911')).toContainText('Vendor withholding refuses it')
    await expect(page.getByTestId('finance-bank-reconcile-preview-error')).toContainText('Register a payment on the bill')
    await expect(page.locator('html')).toHaveAttribute('dir', 'ltr')
  })

  test('explains a rule that would pay a non-resident vendor without a bill, and how to book a bank charge', async ({ page }) => {
    withholdingRefusal = {
      when: body => body.reconcile_model_id != null,
      status: 422,
      answer: { code: 'withholding_bill_first', message: 'A bank line cannot pay a non-resident vendor without a bill.', field: 'reconcile_model_id', details: { invoice_ids: [], lines: {}, setup: [], full_amount: null, partner_ids: [5] } },
    }
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/bank/statements/1/lines/${FOREIGN_LINE_ID}`)
    await page.locator('#finance-bank-writeoff-mode').click()
    await page.getByRole('option', { name: 'بقاعدة مطابقة' }).click()
    await page.locator('#finance-bank-writeoff-rule').click()
    await page.getByRole('option', { name: 'رسوم بنكية' }).click()
    await expect(page.getByTestId('finance-bank-reconcile-preview-error')).toContainText('سجّل فاتورة المورّد أولًا')
    await expect(page.getByTestId('finance-bank-reconcile-preview-error')).toContainText('احذف المورّد من سطر القاعدة')
    await expect(page.getByTestId('finance-bank-reconcile-review')).toBeDisabled()
    expect(writesTo('/reconcile')).toHaveLength(0)
  })

  test('says a stored proposal vendor withholding refuses on its card, and confirm all counts it apart', async ({ page }) => {
    proposalsSaved = true
    blockedLine = 13
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/bank/statements/1`)
    await expect(page.getByTestId('finance-bank-proposal-batch-withholding')).toContainText('يمنعه الاستقطاع من المورّد')
    await expect(page.getByTestId('finance-bank-proposal-batch-unbalanced')).toHaveCount(0)
    await page.goto(`${baseUrl}/finance/bank/statements/1/lines/13`)
    const alert = page.getByTestId('finance-bank-rule-proposal-unbalanced')
    await expect(alert).toContainText('سجّل فاتورة المورّد أولًا')
    await expect(alert).not.toContainText('انتهى')
    await expect(page.getByTestId('finance-bank-rule-proposal-confirm')).toBeDisabled()
  })

  test('explains an account vendor withholding refuses for the leftover', async ({ page }) => {
    withholdingRefusal = {
      when: body => body.account_id != null,
      status: 422,
      answer: { code: 'withholding_bill_first', message: 'A bank line cannot pay a non-resident vendor without a bill.', field: 'account_id', details: { invoice_ids: [], lines: {}, setup: [], full_amount: null, partner_ids: [5] } },
    }
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/bank/statements/2/lines/${RATE_LINE_ID}`)
    await page.getByRole('row').filter({ hasText: 'BILL/RATE' }).getByRole('checkbox').click()
    await page.locator('#finance-bank-writeoff-account').click()
    await page.getByRole('option', { name: '540002 عمولات' }).click()
    await expect(page.getByTestId('finance-bank-reconcile-preview-error')).toContainText('سجّل فاتورة المورّد أولًا')
    await expect(page.getByTestId('finance-bank-reconcile-review')).toBeDisabled()
  })

  test('explains a payment whose withholding belongs to other bills on its row', async ({ page }) => {
    withholdingRefusal = {
      when: body => (body.move_line_ids ?? []).includes(911),
      status: 422,
      answer: { code: 'withholding_payment_reallocation', message: 'This payment carries the withholding of the bills it was registered against.', field: 'move_line_ids', details: { invoice_ids: [77], lines: {}, setup: [], full_amount: null, partner_ids: [], move_line_id: 911 } },
    }
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/bank/statements/2/lines/${USD_LINE_ID}`)
    await page.getByRole('row').filter({ hasText: 'BILL/SAR' }).getByRole('checkbox').click()
    await expect(page.getByTestId('finance-bank-item-refused-911')).toContainText('يمنعه الاستقطاع من المورّد')
    await expect(page.getByTestId('finance-bank-reconcile-preview-error')).toContainText('ألغها وسجّلها من جديد')
  })

  test('counts a line vendor withholding refused apart from the lines to match again', async ({ page }) => {
    autoWithholding = true
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/bank/statements/1`)
    await page.getByTestId('finance-bank-auto-check').click()
    await expect(page.getByTestId('finance-bank-auto-withholding')).toContainText('يمنع الاستقطاع من المورّد سطرًا واحدًا')
    await expect(page.getByTestId('finance-bank-auto-withholding')).toContainText('اختر الفاتورة أو القاعدة')
    await expect(page.getByTestId('finance-bank-auto-failed')).toContainText('لم يُسوَّ سطر واحد')
  })

  test('offers only the accounts a rule may book, and checks the priority and the amount pattern before saving', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/settings/apps/finance/reconcile-models/new`)
    const form = page.getByTestId('finance-record-reconcile-model-form')
    await expect(form.locator('#finance-record-reconcile-model-name')).toBeEnabled()
    await form.locator('#finance-record-reconcile-model-name').fill('قاعدة')
    await form.locator('#finance-record-reconcile-model-label-mode').click()
    await page.getByRole('option', { name: 'يحوي', exact: true }).click()
    await form.locator('#finance-record-reconcile-model-label-param').fill('رسوم')
    // A cleared priority is caught here, not by a 422.
    const priority = form.locator('#finance-record-reconcile-model-sequence')
    await priority.fill('')
    await expect(page.getByTestId('finance-record-reconcile-model-problem')).toContainText('الأولوية عدد صحيح')
    await priority.fill('-1')
    await expect(page.getByTestId('finance-record-reconcile-model-problem')).toContainText('الأولوية عدد صحيح')
    await priority.fill('10')
    await page.getByTestId('finance-record-reconcile-model-next').click()
    await form.locator('#finance-record-reconcile-model-account-0').click()
    await expect(page.getByRole('option', { name: '540001 رسوم بنكية' })).toBeVisible()
    await expect(page.getByRole('option', { name: '110001 ذمم العملاء' })).toHaveCount(0)
    await expect(page.getByRole('option', { name: '990001 حساب نظامي' })).toHaveCount(0)
    await page.getByRole('option', { name: '540001 رسوم بنكية' }).click()
    await expect(page.getByTestId('finance-record-reconcile-model-save')).toBeEnabled()
    // The line's partner can be chosen and cleared.
    await expect(form.locator('#finance-record-reconcile-model-partner-0')).toBeVisible()
    // A pattern that reads the amount needs a group that captures it.
    await form.locator('#finance-record-reconcile-model-type-0').click()
    await page.getByRole('option', { name: 'مبلغ يُقرأ من البيان' }).click()
    await form.locator('#finance-record-reconcile-model-value-0').fill('\\d+')
    await expect(page.getByTestId('finance-record-reconcile-model-problem')).toContainText('مجموعة تلتقطه')
    await form.locator('#finance-record-reconcile-model-value-0').fill('(?P<amount>\\d{1,10})')
    await expect(page.getByTestId('finance-record-reconcile-model-save')).toBeEnabled()
  })

  test('shows a server refusal under its field in Arabic, not the server text on top', async ({ page }) => {
    await interceptApi(page)
    ruleRefusal = { field: 'lines[0].account_id' }
    await page.goto(`${baseUrl}/settings/apps/finance/reconcile-models/new`)
    const form = page.getByTestId('finance-record-reconcile-model-form')
    await expect(form.locator('#finance-record-reconcile-model-name')).toBeEnabled()
    await form.locator('#finance-record-reconcile-model-name').fill('قاعدة')
    await form.locator('#finance-record-reconcile-model-label-mode').click()
    await page.getByRole('option', { name: 'يحوي', exact: true }).click()
    await form.locator('#finance-record-reconcile-model-label-param').fill('رسوم')
    await page.getByTestId('finance-record-reconcile-model-next').click()
    await form.locator('#finance-record-reconcile-model-account-0').click()
    await page.getByRole('option', { name: '540001 رسوم بنكية' }).click()
    await page.getByTestId('finance-record-reconcile-model-save').click()
    await expect(form).toContainText('لا يقبل هذا الحساب قيود القاعدة')
    await expect(form).not.toContainText('is refused by the server')
    // Editing the form answers the refusal.
    await form.locator('#finance-record-reconcile-model-line-label-0').fill('رسوم معدّلة')
    await expect(form).not.toContainText('لا يقبل هذا الحساب قيود القاعدة')
  })

  test('refreshes and explains a decision on a proposal its rule outlived', async ({ page }) => {
    await interceptApi(page)
    proposalsSaved = true
    staleDecisions = true
    await page.goto(`${baseUrl}/finance/bank/statements/1`)
    await expect(page.getByTestId('finance-bank-proposal-confirm-11')).toBeVisible()
    const reads = statementReads
    await page.getByTestId('finance-bank-proposal-confirm-11').click()
    await page.getByTestId('inline-confirm-action').click()
    await expect(page.getByTestId('finance-bank-proposal-batch')).toContainText('تغيّر الاقتراح')
    // The dead proposal is no longer offered: the statement was read again and holds none.
    await expect.poll(() => statementReads).toBeGreaterThan(reads)
    await expect(page.getByTestId('finance-bank-proposal-confirm-11')).toHaveCount(0)
  })

  test('explains a refused batch in Arabic and refreshes the list', async ({ page }) => {
    await interceptApi(page)
    proposalsSaved = true
    staleDecisions = true
    await page.goto(`${baseUrl}/finance/bank/statements/1`)
    await page.getByTestId('finance-bank-confirm-all').click()
    await page.getByTestId('inline-confirm-action').click()
    await expect(page.getByTestId('finance-bank-proposal-batch')).toContainText('لم تعد موجودة')
    await expect(page.getByTestId('finance-bank-proposal-batch')).not.toContainText('proposal_ids must name')
    await expect(page.getByTestId('finance-bank-confirm-all')).toHaveCount(0)
  })

  test('says that confirm all takes 200 of 260 and names the proposals left out', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/bank/statements/3`)
    await expect(page.getByTestId('finance-bank-proposal-batch-rest')).toContainText('60')
    await expect(page.getByTestId('finance-bank-proposal-batch-unbalanced')).toContainText('1')
    await page.getByTestId('finance-bank-confirm-all').click()
    await expect(page.getByTestId('inline-confirm')).toContainText('200')
    await expect(page.getByTestId('inline-confirm')).toContainText('261')
    await page.getByTestId('inline-confirm-action').click()
    await expect.poll(() => writesTo('/proposals/confirm').length).toBe(1)
    const ids = (writes.at(-1)!.body as { proposal_ids: number[] }).proposal_ids
    expect(ids).toHaveLength(200)
    expect(ids[0]).toBe(3000)
    expect(ids).not.toContain(3260)
  })

  test('names the side of each booked line on the proposal card', async ({ page }) => {
    await interceptApi(page)
    proposalsSaved = true
    await page.goto(`${baseUrl}/finance/bank/statements/1/lines/11`)
    const card = page.getByTestId('finance-bank-rule-proposal')
    await expect(card.getByText('مدين', { exact: true }).first()).toBeVisible()
    await expect(card.getByText('دائن', { exact: true })).toHaveCount(0)
    await expect(page.getByTestId('finance-bank-rule-proposal-total')).toContainText('45.50')
  })

  // FIN-593: a user who may only read the rules sees the list, and the pages that write answer with the no-access page.
  test('lets a reader see the rules and keeps the create and edit pages closed even by direct link', async ({ page }) => {
    CAPS = READER_CAPS
    await interceptApi(page)
    await page.goto(`${baseUrl}/settings/apps/finance/reconcile-models`)
    await expect(page.getByTestId('finance-record-reconcile-model-1')).toContainText('رسوم بنكية')
    await expect(page.getByTestId('finance-record-reconcile-model-new')).toHaveCount(0)
    await expect(page.getByRole('button', { name: /إجراءات القاعدة/ })).toHaveCount(0)

    await page.goto(`${baseUrl}/settings/apps/finance/reconcile-models/new`)
    await expect(page.getByTestId('finance-record-reconcile-model-form')).toHaveCount(0)
    await expect(page.getByRole('heading', { name: NO_ACCESS })).toBeVisible()

    await page.goto(`${baseUrl}/settings/apps/finance/reconcile-models/1/edit`)
    await expect(page.getByTestId('finance-record-reconcile-model-form')).toHaveCount(0)
    await expect(page.getByRole('heading', { name: NO_ACCESS })).toBeVisible()
    expect(writes).toHaveLength(0)
  })

  test('shows the no-access page to a user without any bank permission', async ({ page }) => {
    CAPS = []
    await interceptApi(page)
    await page.goto(`${baseUrl}/settings/apps/finance/reconcile-models`)
    await expect(page.getByRole('heading', { name: NO_ACCESS })).toBeVisible()
    await expect(page.getByTestId('finance-record-reconcile-models')).toHaveCount(0)
  })

  // On a touch screen the controls this part adds are 44px targets; the shared controls keep the sizes DESIGN.md gives them.
  test.describe('on a phone', () => {
    test.use({ isMobile: true, hasTouch: true, viewport: { width: 390, height: 900 } })
    for (const [name, path, targets] of [
    ['the rules list', '/settings/apps/finance/reconcile-models', []],
    ['the new rule panel', '/settings/apps/finance/reconcile-models/new', ['finance-record-reconcile-model-add-line']],
    ['the settings card', '/settings/apps/finance?tab=compliance', []],
    ['the statement', '/finance/bank/statements/1', ['finance-bank-confirm-all', 'finance-bank-proposal-confirm-mobile-11', 'finance-bank-proposal-reject-mobile-11']],
    ['the line page', '/finance/bank/statements/1/lines/11', ['finance-bank-rule-proposal-confirm', 'finance-bank-rule-proposal-reject']],
    ['the foreign line page', `/finance/bank/statements/1/lines/${FOREIGN_LINE_ID}`, []],
  ] as const) {
    test(`fits a 390px screen without sideways scroll: ${name}`, async ({ page }) => {
      await interceptApi(page)
      proposalsSaved = true
      await page.goto(`${baseUrl}${path}`)
      await expect(page.locator('main')).toBeVisible()
      await page.waitForLoadState('networkidle')
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      if (path === '/settings/apps/finance/reconcile-models/new') {
        const form = page.getByTestId('finance-record-reconcile-model-form')
        await form.locator('#finance-record-reconcile-model-name').fill('قاعدة')
        await form.locator('#finance-record-reconcile-model-label-mode').click()
        await page.getByRole('option', { name: 'يحوي', exact: true }).click()
        await form.locator('#finance-record-reconcile-model-label-param').fill('رسوم')
        await page.getByTestId('finance-record-reconcile-model-next').click()
        await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      }
      for (const target of targets) {
        const box = await page.getByTestId(target).boundingBox()
        expect(box, target).not.toBeNull()
        expect(box!.height, target).toBeGreaterThanOrEqual(43.5)
      }
    })
  }
  })
})
