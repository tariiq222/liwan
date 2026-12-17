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
  FinanceBankReconcileSchema,
  FinanceReconcileModelCreateSchema,
  FinanceReconcileModelPatchSchema,
  FinanceSettingsPatchSchema,
  type FinanceBankAutoReconcile,
  type FinanceBankLine,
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
// 5. 390px: no sideways scroll on the rules list, the statement and the line page.

const WEB_ROOT = fileURLToPath(new URL('..', import.meta.url))
process.env.NUXT_ODOO_DB = 'liwan_finance_bank_rules_unused_scratch'
// This spec serves its own build on its own port: playwright.config.ts sets an Origin for :3000 which would fail same-origin checks.
test.use({ extraHTTPHeaders: {} })

const COMPANY = { id: 1, name: 'شركة المثال' }
const CAPS = ['finance.setup.read', 'finance.setup.manage', 'finance.bank.read', 'finance.bank.manage', 'finance.accounts.read']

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
      policy_revision: 1,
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
  statement_locked_lines: 'refuse_file',
  auto_match_scope: 'certain_only',
  locked_depreciation: 'carry_forward',
  locked_bill_date: 'first_open_period',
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
    name: COMPANY.name, vat: '300000000000003', company_registry: '1010123456', street: 'طريق الملك فهد', city: 'الرياض',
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
}

const BANK = { id: 3, name: 'البنك الأهلي' }
const FEE_ACCOUNT = { id: 40, name: '540001 رسوم بنكية' }
const VAT_ACCOUNT = { id: 41, name: '240001 ضريبة المدخلات' }
const VAT_15 = { id: 5, name: 'ضريبة القيمة المضافة 15%' }
const ACCOUNTS = [
  { id: 40, code: '540001', name: 'رسوم بنكية', account_type: 'expense', reconcile: false, currency: null, active: true },
  { id: 42, code: '540002', name: 'عمولات', account_type: 'expense', reconcile: false, currency: null, active: true },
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
const proposalFor = (id: number, amount: number): FinanceBankRuleProposal => ({
  id, state: 'pending', ...booking([[FEE_ACCOUNT, Math.round(amount / 1.15 * 100) / 100], [VAT_ACCOUNT, Math.round((amount - amount / 1.15) * 100) / 100]]),
})

const LINES = [
  { id: 11, date: '2026-09-26', payment_ref: 'رسوم بنكية', partner: null, amount: -45.5 },
  { id: 12, date: '2026-09-27', payment_ref: 'رسوم تحويل', partner: null, amount: -15 },
  { id: 13, date: '2026-09-28', payment_ref: 'رسوم إيداع', partner: null, amount: -5 },
]
const PROPOSAL_IDS: Record<number, number> = { 11: 601, 12: 602, 13: 603 }
const FOREIGN_LINE_ID = 14
const FOREIGN_ITEM = {
  id: 901, date: '2026-09-10', entry: 'INV/2026/0002', label: 'فاتورة بالدولار', partner: { id: 1, name: 'شركة الأفق للتجارة' }, account: { id: 11, name: 'ذمم العملاء' },
  currency: 'USD', amount_residual: 375, amount_residual_currency: 100, estimated_exchange_difference: -2.5, exact: false,
}

let settings: FinanceSettings = makeSettings()
let rules: FinanceReconcileModel[] = makeRules()
let proposalsSaved = false
let decided = new Map<number, 'confirmed' | 'rejected'>()
let writes: Array<{ path: string; body: unknown }> = []

function bankLine(line: (typeof LINES)[number]): FinanceBankLine {
  const proposalId = PROPOSAL_IDS[line.id]!
  const reconciled = decided.get(line.id) === 'confirmed'
  return {
    ...line, foreign_currency: null, amount_currency: null, is_reconciled: reconciled, amount_residual: reconciled ? 0 : line.amount,
    proposal: proposalsSaved && !decided.has(line.id) ? proposalFor(proposalId, line.amount) : null,
  }
}
const foreignLine = (): FinanceBankLine => ({
  id: FOREIGN_LINE_ID, date: '2026-09-29', payment_ref: 'تحويل وارد بالدولار', partner: null, amount: 375, foreign_currency: 'USD', amount_currency: 100,
  is_reconciled: decided.get(FOREIGN_LINE_ID) === 'confirmed', amount_residual: decided.get(FOREIGN_LINE_ID) === 'confirmed' ? 0 : 375, proposal: null,
})
const statement = (): FinanceBankStatementDetail => ({
  id: 1, name: 'BNK1/2026/0001', date: '2026-09-30', journal: BANK, currency: 'SAR', balance_start: 1000, balance_end: 1309, balance_end_real: 1309,
  lines_count: 4, lines: [...LINES.map(bankLine), foreignLine()],
})

const autoReconcileAnswer = (apply: boolean): FinanceBankAutoReconcile => ({
  applied: apply,
  scope: 'rules_with_review',
  matched: [],
  proposed: LINES.map(line => ({ ...booking([[FEE_ACCOUNT, line.amount]]), line_id: line.id, proposal_id: apply ? PROPOSAL_IDS[line.id]! : null })),
  review: [{ line_id: FOREIGN_LINE_ID, reason: 'rule_unbalanced', candidates: [] }],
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
  if (path === '/api/v1/finance/bank-statements') {
    const { lines: _lines, ...summary } = statement()
    return { items: [summary], total: 1 }
  }
  if (path === `/api/v1/finance/bank-statement-lines/${FOREIGN_LINE_ID}/reconcile-proposals`) return { items: [FOREIGN_ITEM], total: 1 }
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
    const decide = path.match(/^\/api\/v1\/finance\/bank-statement-lines\/(\d+)\/proposal\/(confirm|reject)$/)
    if (req.method() === 'POST' && decide) {
      const lineId = Number(decide[1])
      const parsed = decide[2] === 'confirm' ? FinanceBankProposalConfirmSchema.parse(body()) : FinanceBankProposalRejectSchema.parse(body())
      writes.push({ path, body: parsed })
      decided.set(lineId, decide[2] === 'confirm' ? 'confirmed' : 'rejected')
      return json(200, bankLine(LINES.find(line => line.id === lineId)!))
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
  })

  const writesTo = (suffix: string) => writes.filter(write => write.path.endsWith(suffix))

  test('saves the matching scope with its revision and asks before going back', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/settings/apps/finance?tab=sections`)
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
    await expect(page.getByTestId('finance-record-reconcile-model-save')).toBeDisabled()
    await name.fill('عمولة الإيداع')
    await expect(page.getByTestId('finance-record-reconcile-model-problem')).toContainText('شرطًا واحدًا')
    await page.locator('#finance-record-reconcile-model-label-mode').click()
    await page.getByRole('option', { name: 'يحوي', exact: true }).click()
    await page.locator('#finance-record-reconcile-model-label-param').fill('إيداع')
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
    expect(writes).toHaveLength(1)
    expect(writes[0]!.body).toEqual({ apply: false })
    await page.getByTestId('finance-bank-auto-apply').click()
    await expect.poll(() => writes.filter(write => write.path.endsWith('/auto-reconcile')).length).toBe(2)
    expect(writes[1]!.body).toEqual({ apply: true })

    await expect(page.getByTestId('finance-bank-proposal-rule-11')).toContainText('رسوم بنكية')
    await page.getByTestId('finance-bank-proposal-confirm-11').click()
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

  test('shows a foreign-currency line with its exchange difference and books the leftover with a rule', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/bank/statements/1/lines/${FOREIGN_LINE_ID}`)
    await expect(page.getByTestId('finance-bank-foreign-amount')).toContainText('USD')
    await expect(page.getByTestId('finance-bank-exchange-901')).toContainText('2.50')
    await page.locator('#finance-bank-writeoff-mode').click()
    await page.getByRole('option', { name: 'بقاعدة مطابقة' }).click()
    await page.locator('#finance-bank-writeoff-rule').click()
    await page.getByRole('option', { name: 'رسوم بنكية' }).click()
    await page.getByTestId('finance-bank-reconcile-review').click()
    await page.getByTestId('inline-confirm-action').click()
    await expect.poll(() => writesTo('/reconcile').length).toBe(1)
    expect(writes.at(-1)!.body).toEqual({ reconcile_model_id: 1 })
  })

  // On a touch screen the controls this part adds are 44px targets; the shared controls keep the sizes DESIGN.md gives them.
  test.describe('on a phone', () => {
    test.use({ isMobile: true, hasTouch: true, viewport: { width: 390, height: 900 } })
    for (const [name, path, targets] of [
    ['the rules list', '/settings/apps/finance/reconcile-models', []],
    ['the new rule panel', '/settings/apps/finance/reconcile-models/new', ['finance-record-reconcile-model-add-line']],
    ['the settings card', '/settings/apps/finance?tab=sections', []],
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
      for (const target of targets) {
        const box = await page.getByTestId(target).boundingBox()
        expect(box, target).not.toBeNull()
        expect(box!.height, target).toBeGreaterThanOrEqual(43.5)
      }
    })
  }
  })
})
