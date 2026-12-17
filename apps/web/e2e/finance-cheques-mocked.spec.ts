import { spawn, type ChildProcess } from 'node:child_process'
import { createServer } from 'node:http'
import { createServer as createNetServer } from 'node:net'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page, type Route } from '@playwright/test'
import {
  FinanceChequeCreateSchema,
  FinanceChequeDepositCreateSchema,
  FinanceInvoiceDetailSchema,
  FinancePaymentRegisterSchema,
  type FinanceChequeCreate,
  type FinanceChequeDepositCreate,
  type FinancePaymentRegister,
  type FinanceSettings,
} from '@liwan/contracts'

// Cheque pages against an upstream this spec owns. It needs a built server (`npm -w apps/web run build`)
// because it runs `.output/server/index.mjs`, and it picks free ports so it never touches :3000/:8069.
process.env.NUXT_ODOO_DB = 'liwan_cheques_unused_scratch'
test.use({ extraHTTPHeaders: {} })
const webRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')

const COMPANY = { id: 1, name: 'ليوان' }
const approval = {
  required: false, status: 'not_required', frozen: false, request_id: null, revision: null,
  document_revision: 0, allowed_actions: [], blocked_actions: [],
}
const journal = { id: 6, name: 'شيكات' }
const bankJournal = { id: 8, name: 'البنك' }

function cheque(overrides: Record<string, unknown> = {}) {
  return {
    id: 41, name: null, payment_type: 'inbound', is_cheque: true, partner_type: 'customer', state: 'draft',
    partner: { id: 4, name: 'الأفق' }, journal, date: '2026-12-01', memo: '', currency: 'SAR', amount: 250, net_amount: 250, withholding_lines: [],
    unallocated: 0, exchange_difference: 0, invoices: [], approval,
    cheque_status: 'draft', cheque_number: '1001', cheque_bank_name: 'الأهلي', maturity_date: '2026-12-20',
    allowed_actions: ['post', 'edit', 'cancel'], blocked_actions: [],
    ...overrides,
  }
}

function detail(row: ReturnType<typeof cheque>, overrides: Record<string, unknown> = {}) {
  return {
    ...row,
    approval: { ...approval, steps: null, events: null, cycle: null, process_revision: null },
    intended_allocations: [], amount_in_words: 'مئتان وخمسون ريالاً', is_sent: false,
    deposit: null, bounced_move: null, bounce_date: null, bounce_reason: null,
    ...overrides,
  }
}

const created = detail(cheque())
const posted = detail(cheque({
  id: 42, name: 'CHK/42', state: 'in_process', cheque_status: 'in_hand',
  allowed_actions: ['bounce', 'pdf', 'cancel', 'reset_to_draft'], blocked_actions: [],
}))
const bounced = detail(cheque({
  id: 42, name: 'CHK/42', state: 'in_process', cheque_status: 'bounced',
  allowed_actions: ['pdf'], blocked_actions: [],
}), { bounce_date: '2026-12-16', bounce_reason: 'رصيد غير كاف', bounced_move: { id: 77, name: 'CHK/77' } })
// A posted vendor bill of a non-resident vendor: a cheque registered against it previews its withholding like a payment.
const VENDOR = { id: 20, name: 'شركة برلين للمعدات' }
const vendorBill = FinanceInvoiceDetailSchema.parse({
  id: 31, name: 'BILL/2026/0031', move_type: 'in_invoice', state: 'posted', payment_state: 'not_paid', partner: VENDOR,
  journal: { id: 2, name: 'المشتريات' }, date: '2026-12-10', invoice_date: '2026-12-10', invoice_date_due: '2026-12-31',
  payment_term: null, currency: 'SAR', amount_untaxed: 1000, amount_tax: 0, amount_total: 1000, amount_residual: 1000,
  zatca_environment: null, ref: 'REF-31', fiscal_position: null, debit_origin: null, credit_origin: null, zatca: null,
  schedule: { auto_post: 'no', until: null, origin_id: null, author: null, held: null }, lines: [],
  approval: { ...approval, steps: null, events: null, cycle: null, process_revision: null },
  allowed_actions: ['register_payment'], blocked_actions: [],
})
const { lines: _lines, allowed_actions: _allowed, blocked_actions: _blocked, fiscal_position: _fp, debit_origin: _debit, credit_origin: _credit, zatca: _zatca, ref: _ref, ...billSummary } = vendorBill
const billListItem = { ...billSummary, approval }
const deducted = { tax: { id: 61, name: 'استقطاع 5% إيجار (مخصوم)' }, kind: 'D', base: 1000, amount: 50, currency: 'SAR', stage: 'estimated' }
let previewBlocked = false
let previews: FinancePaymentRegister[] = []

function withholdingPreview(body: FinancePaymentRegister) {
  const blockers = previewBlocked ? [{ code: 'withholding_required', details: { invoice_ids: [31], lines: { 31: [0] }, setup: [], full_amount: null, partner_ids: [] } }] : []
  return previewBlocked
    ? { amount: body.amount, net_amount: body.amount, currency: 'SAR', withholding_lines: [], blockers }
    : { amount: body.amount, net_amount: body.amount - 50, currency: 'SAR', withholding_lines: [deducted], blockers }
}

const young = cheque({ id: 43, name: 'CHK/43', state: 'in_process', cheque_status: 'in_hand', date: '2026-12-20', maturity_date: '2027-01-02', allowed_actions: [] })

let postdated: 'on' | 'off' = 'on'
let setupState = { incoming_ready: true, outgoing_ready: true, deposit_ready: true }
let current42 = posted

const settings = (): FinanceSettings => ({
  modules: { assets: true, budgets: true, analytic: true, multi_currency: false, recurring: false, cheques: true, approvals: false },
  cheques_postdated: postdated,
  statement_locked_lines: 'refuse_file',
  locked_depreciation: 'carry_forward',
  locked_bill_date: 'first_open_period',
  recurring_on_lock: 'refuse_notify',
  scheduled_document_count: 0,
  fx_revaluation_method: 'open_items',
  fx_reversal: 'next_day',
  credit_limit_mode: 'off',
  credit_open_cheques: 'count', vendor_withholding: 'suggest',
  account_default_credit_limit: 0,
  payment_posting_mode: 'immediate',
  approved_invoice_max_age_days: null,
  policy: {
    customer_invoice: { segregation: 'off', approval: 'off', threshold: 0, process_id: null, invoice_date_on_post: 'keep' },
    vendor_bill: { segregation: 'off', approval: 'off', threshold: 0, process_id: null },
    payment: { segregation: 'off', approval: 'off', threshold: 0, process_id: null },
    entry: { segregation: 'off', approval: 'off', threshold: 0, process_id: null },
  },
  branch_policy: 'own',
  policy_source: COMPANY,
  policy_inherited: false,
  policy_read_only: false,
  effective_source_revision: 1,
  own_policy: null,
  pending_approval_count: 0,
  can_manage: true,
  revision: 3,
})

const capabilities = [
  'finance.payments.read', 'finance.payments.manage', 'finance.payments.post',
  'finance.journals.read', 'finance.journals.manage', 'finance.accounts.manage', 'finance.entries.read',
  'finance.setup.read', 'finance.setup.manage', 'settings.company.read', 'finance.invoices.read', 'finance.invoices.manage',
]

function me() {
  return {
    id: 2, name: 'مدير النظام', login: 'admin', email: 'admin@example.com', lang: 'ar_001', tz: 'Asia/Riyadh',
    role: 'admin', roles: [], capabilities, home_capabilities: capabilities, access_policy_version: 1, is_root_company: true,
    company: COMPANY, companies: [COMPANY], home_company_id: COMPANY.id, modules: ['liwan_finance'],
    entitlements: { 'finance.enabled': true, 'users.limit': null, 'storage.limit_mb': null },
    platform: { schema_version: 1, policy_revision: 1, state: 'active', valid_until: null, read_only: false, readable_features: ['finance.enabled'], writable_features: ['finance.enabled'] },
    terminology: { ar: {}, en: {} },
    sections: { 'finance.cheques': true, 'finance.budgets': true, 'finance.assets': true, 'finance.analytic': true },
  }
}

const empty = { items: [], total: 0 }
let creates: FinanceChequeCreate[] = []
let deposits: FinanceChequeDepositCreate[] = []
let bounces: unknown[] = []
let settingPatches: unknown[] = []
let setups = 0

const methods = { inbound_payment_methods: [], outbound_payment_methods: [] }
const partner = { id: 4, name: 'الأفق', vat: '', company_registry: '', street: '', city: '', state: null, country: null, is_company: true, customer: true, vendor: false, active: true }

function jsonFor(pathname: string, query: URLSearchParams): unknown {
  if (pathname === '/api/v1/me') return me()
  if (pathname === '/api/v1/branding') return { name: 'ليوان', logo_url: null, primary_color: '#14102a', font: 'IBM_Plex_Sans_Arabic' }
  if (pathname === '/api/v1/finance/sections') return { modules: settings().modules }
  if (pathname === '/api/v1/finance/settings') return settings()
  if (pathname === '/api/v1/finance/cheques/summary') return {
    statuses: Object.fromEntries(['draft', 'in_hand', 'deposited', 'issued', 'cleared', 'bounced', 'canceled'].map(status => [status, { count: status === 'draft' ? 1 : 0, totals: [] }])),
    postdated_open_count: 1, maturing_soon_count: 0,
    setup: { ...setupState },
  }
  if (pathname === '/api/v1/finance/cheques') return { items: [cheque()], total: 1 }
  if (pathname === '/api/v1/finance/cheques/41') return created
  if (pathname === '/api/v1/finance/cheques/42') return current42
  if (pathname === '/api/v1/finance/cheques/deposits/eligible') return { items: [young], total: 1 }
  if (pathname === '/api/v1/finance/journals') return { items: [
    { id: 6, name: 'شيكات', code: 'CHK', type: 'bank', currency: 'SAR', default_account: null, active: true, bank_acc_number: null, bank_name: null, check_manual_sequencing: true, check_next_number: '1000', ...methods },
    { id: 8, name: 'البنك', code: 'BNK', type: 'bank', currency: 'SAR', default_account: null, active: true, bank_acc_number: 'SA00', bank_name: 'الأهلي', check_manual_sequencing: null, check_next_number: null, ...methods },
  ], total: 2 }
  if (pathname === '/api/v1/finance/partners') return { items: [partner], total: 1 }
  if (pathname === '/api/v1/finance/invoices') return { items: [billListItem], total: 1 }
  if (pathname === '/api/v1/finance/invoices/31') return vendorBill
  if (pathname.startsWith('/api/v1/')) return query.has('unused') ? null : empty
  return null
}

async function freePort(): Promise<number> {
  return await new Promise((resolvePort, reject) => {
    const server = createNetServer()
    server.listen(0, '127.0.0.1', () => {
      const address = server.address()
      const port = typeof address === 'object' && address ? address.port : 0
      server.close(error => error ? reject(error) : resolvePort(port))
    })
    server.on('error', reject)
  })
}

function startStub(port: number) {
  const stub = createServer((req, res) => {
    const url = new URL(req.url ?? '/', 'http://127.0.0.1')
    const body = jsonFor(url.pathname, url.searchParams)
    res.writeHead(body === null ? 404 : 200, { 'content-type': 'application/json' })
    res.end(JSON.stringify(body ?? { error: 'not_stubbed' }))
  })
  return new Promise<typeof stub>((resolveReady, reject) => {
    stub.listen(port, '127.0.0.1', () => resolveReady(stub))
    stub.on('error', reject)
  })
}

async function fulfill(route: Route, body: unknown, status = 200) {
  await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

async function routeCheques(page: Page) {
  await page.context().addCookies([{ name: 'session_id', value: 'cheque_mock', url: origin, httpOnly: true, sameSite: 'Lax' }])
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url())
    const method = route.request().method()
    if (method === 'POST' && url.pathname === '/api/v1/finance/cheques') {
      const body = FinanceChequeCreateSchema.parse(route.request().postDataJSON())
      creates.push(body)
      await fulfill(route, created, 201)
      return
    }
    if (method === 'POST' && url.pathname === '/api/v1/finance/payments/withholding-preview') {
      const body = FinancePaymentRegisterSchema.parse(route.request().postDataJSON())
      previews.push(body)
      await fulfill(route, withholdingPreview(body))
      return
    }
    if (method === 'POST' && url.pathname === '/api/v1/finance/cheques/42/bounce') {
      bounces.push(route.request().postDataJSON())
      current42 = bounced
      await fulfill(route, bounced)
      return
    }
    if (method === 'POST' && url.pathname === '/api/v1/finance/cheques/setup-journal') {
      setups += 1
      setupState = { incoming_ready: true, outgoing_ready: true, deposit_ready: true }
      await fulfill(route, { id: 6, name: 'شيكات', code: 'CHK', type: 'bank', currency: 'SAR', default_account: null, active: true, bank_acc_number: null, bank_name: null, check_manual_sequencing: true, check_next_number: '1000', ...methods }, 201)
      return
    }
    if (method === 'POST' && url.pathname === '/api/v1/finance/cheques/deposits') {
      const body = FinanceChequeDepositCreateSchema.parse(route.request().postDataJSON())
      deposits.push(body)
      await fulfill(route, { code: 'cheque_not_mature', message: 'server text' }, 422)
      return
    }
    if (method === 'PATCH' && url.pathname === '/api/v1/finance/settings') {
      settingPatches.push(route.request().postDataJSON())
      await fulfill(route, { code: 'postdated_cheques_open', field: 'cheques_postdated', message: 'server text' }, 422)
      return
    }
    const body = jsonFor(url.pathname, url.searchParams)
    await fulfill(route, body ?? { error: 'not_odoo' }, body === null ? 404 : 200)
  })
}

let origin = ''
let nitro: ChildProcess | undefined
let stub: ReturnType<typeof createServer> | undefined

test.beforeAll(async () => {
  const upstreamPort = await freePort()
  const appPort = await freePort()
  stub = await startStub(upstreamPort)
  nitro = spawn(process.execPath, [resolve(webRoot, '.output/server/index.mjs')], {
    cwd: webRoot,
    env: { ...process.env, HOST: '127.0.0.1', PORT: String(appPort), NITRO_PORT: String(appPort), NITRO_HOST: '127.0.0.1', NUXT_ODOO_URL: `http://127.0.0.1:${upstreamPort}`, NUXT_ODOO_DB: 'liwan_cheques_unused_scratch', NUXT_PUBLIC_WS_URL: '', NUXT_CUSTOMER_COMMERCIAL_ENABLED: 'false' },
    stdio: ['ignore', 'ignore', 'ignore'],
  })
  origin = `http://127.0.0.1:${appPort}`
  const started = Date.now()
  while (Date.now() - started < 30_000) {
    try { if ((await fetch(`${origin}/finance/cheques`)).status === 200) return } catch { /* still booting */ }
    await new Promise(resolveWait => setTimeout(resolveWait, 250))
  }
  throw new Error(`nuxt server did not become ready on ${origin}`)
})

test.afterAll(async () => {
  if (nitro && nitro.exitCode === null) {
    const exited = new Promise<void>(done => nitro!.once('exit', () => done()))
    nitro.kill('SIGTERM')
    await Promise.race([exited, new Promise(wait => setTimeout(wait, 3000))])
    if (nitro.exitCode === null) nitro.kill('SIGKILL')
  }
  await new Promise<void>(resolveClose => stub ? stub.close(() => resolveClose()) : resolveClose())
})

test.beforeEach(() => {
  creates = []; deposits = []; bounces = []; settingPatches = []; setups = 0; previews = []; previewBlocked = false
  postdated = 'on'; setupState = { incoming_ready: true, outgoing_ready: true, deposit_ready: true }; current42 = posted
})

test('shows the setup banner and creates the check journal in one click', async ({ page }) => {
  setupState = { incoming_ready: false, outgoing_ready: false, deposit_ready: false }
  await routeCheques(page)
  await page.goto(`${origin}/finance/cheques`, { waitUntil: 'domcontentloaded' })
  await expect(page.getByTestId('finance-cheque-setup')).toBeVisible()
  await page.getByTestId('finance-cheque-setup-journal').click()
  await expect(page.getByTestId('finance-cheque-setup')).toHaveCount(0)
  expect(setups).toBe(1)
})

test('links to journal settings instead of one-click setup when incoming_ready is already true', async ({ page }) => {
  setupState = { incoming_ready: true, outgoing_ready: false, deposit_ready: false }
  await routeCheques(page)
  await page.goto(`${origin}/finance/cheques`, { waitUntil: 'domcontentloaded' })
  await expect(page.getByTestId('finance-cheque-setup')).toBeVisible()
  await expect(page.getByTestId('finance-cheque-setup-journal')).toHaveCount(0)
  await expect(page.getByTestId('finance-cheque-setup-journals')).toHaveAttribute('href', '/settings/apps/finance/journals')

  await page.goto(`${origin}/finance/cheques/new`, { waitUntil: 'domcontentloaded' })
  await expect(page.getByTestId('finance-cheque-form')).toBeVisible()
  await page.locator('#finance-cheque-direction').click()
  await page.getByRole('option', { name: 'صادر' }).click()
  await expect(page.getByTestId('finance-cheque-setup')).toBeVisible()
  await expect(page.getByTestId('finance-cheque-setup-journal')).toHaveCount(0)
  await expect(page.getByTestId('finance-cheque-setup-journals')).toHaveAttribute('href', '/settings/apps/finance/journals')
})

test('hides the maturity field while post-dated cheques are off', async ({ page }) => {
  postdated = 'off'
  await routeCheques(page)
  await page.goto(`${origin}/finance/cheques/new`, { waitUntil: 'domcontentloaded' })
  await expect(page.getByTestId('finance-cheque-form')).toBeVisible()
  await expect(page.locator('#finance-cheque-maturity')).toHaveCount(0)
})

test('creates an incoming post-dated cheque', async ({ page }) => {
  await routeCheques(page)
  await page.goto(`${origin}/finance/cheques/new`, { waitUntil: 'domcontentloaded' })
  await expect(page.getByTestId('finance-cheque-form')).toBeVisible()
  await page.locator('#finance-cheque-mode').click()
  await page.getByRole('option', { name: 'شيك مستقل' }).click()
  await page.locator('#finance-cheque-partner').click()
  await page.getByRole('option', { name: 'الأفق' }).click()
  await page.locator('#finance-cheque-amount').fill('250')
  await page.locator('#finance-cheque-journal').click()
  await page.getByRole('option', { name: /شيكات/ }).click()
  await page.locator('#finance-cheque-number').fill('1001')
  await page.locator('#finance-cheque-bank').fill('الأهلي')
  await page.locator('#finance-cheque-maturity').click()
  await page.locator('[data-reka-calendar-cell-trigger]:not([data-disabled]):not([data-outside-view])').last().click()
  await page.getByTestId('finance-cheque-save').click()
  await expect(page).toHaveURL(/\/finance\/cheques\/41/)
  expect(creates[0]).toMatchObject({ payment_type: 'inbound', partner_id: 4, cheque_number: '1001', cheque_bank_name: 'الأهلي' })
  expect(creates[0]?.maturity_date).toMatch(/^\d{4}-\d{2}-\d{2}$/)
  expect(creates[0]).not.toHaveProperty('invoice_ids')
})

test('refuses a deposit that includes a cheque not yet payable', async ({ page }) => {
  await routeCheques(page)
  await page.goto(`${origin}/finance/cheques/deposits/new`, { waitUntil: 'domcontentloaded' })
  await expect(page.getByTestId('finance-cheque-deposit-list')).toBeVisible()
  await expect(page.getByTestId('finance-cheque-deposit-form')).toBeVisible()
  await page.locator('#finance-deposit-journal').click()
  await page.getByRole('option', { name: 'شيكات' }).click()
  await page.locator('#finance-deposit-bank').click()
  await page.getByRole('option', { name: 'البنك' }).click()
  await page.getByRole('checkbox').check()
  await expect(page.getByTestId('finance-cheque-deposit-immature')).toBeVisible()
  await expect(page.getByTestId('finance-cheque-deposit-save')).toBeDisabled()
  expect(deposits).toEqual([])
})

test('bounces a posted cheque from the inline confirm', async ({ page }) => {
  await routeCheques(page)
  await page.goto(`${origin}/finance/cheques/42`, { waitUntil: 'domcontentloaded' })
  await page.getByTestId('row-actions-menu').click()
  await page.getByRole('menuitem', { name: 'تسجيل ارتداد' }).click()
  await expect(page.getByTestId('finance-cheque-bounce')).toBeVisible()
  await page.locator('#finance-cheque-bounce-date').click()
  await page.locator('[data-reka-calendar-cell-trigger]:not([data-disabled]):not([data-outside-view])').last().click()
  await page.getByTestId('finance-cheque-bounce-reason').fill('رصيد غير كاف')
  await page.getByTestId('inline-confirm-action').click()
  await expect(page.getByText('مرتد', { exact: true })).toBeVisible()
  await expect(page.getByTestId('finance-cheque-bounced-move-link')).toHaveAttribute('href', /\/finance\/accounting\/entries\/77/)
  expect(bounces).toHaveLength(1)
  expect(bounces[0]?.bounce_date).toMatch(/^\d{4}-\d{2}-\d{2}$/)
  expect(bounces[0]?.reason).toBe('رصيد غير كاف')
})

test('keeps post-dated cheques on when open ones still exist', async ({ page }) => {
  await routeCheques(page)
  await page.goto(`${origin}/settings/apps/finance`, { waitUntil: 'domcontentloaded' })
  await page.getByTestId('settings-tab-sections').click()
  const card = page.getByTestId('finance-cheques-settings')
  await expect(card).toBeVisible()
  await card.getByTestId('finance-cheques-postdated').click()
  await expect(card.getByText('ما زالت شيكات مؤجلة مفتوحة. سوِّها قبل إيقاف هذا الخيار.')).toBeVisible()
  expect(settingPatches).toEqual([{ cheques_postdated: 'off', revision: 3 }])
})

async function openBillCheque(page: Page) {
  await routeCheques(page)
  await page.goto(`${origin}/finance/cheques/new`, { waitUntil: 'domcontentloaded' })
  await expect(page.getByTestId('finance-cheque-form')).toBeVisible()
  await page.locator('#finance-cheque-mode').click()
  await page.getByRole('option', { name: 'تسوية فواتير مفتوحة' }).click()
  await page.locator('#finance-cheque-invoices').click()
  await page.getByRole('option', { name: /BILL\/2026\/0031/ }).click()
  await page.keyboard.press('Escape')
  await expect(page.locator('#finance-cheque-amount')).toHaveValue('1000')
  await page.locator('#finance-cheque-journal').click()
  await page.getByRole('option', { name: /البنك/ }).click()
}

test('a cheque for a vendor bill shows the payment withholding preview and is written for the net', async ({ page }) => {
  await openBillCheque(page)
  await expect(page.getByTestId('finance-payment-withholding-preview')).toBeVisible()
  await expect(page.getByTestId('finance-payment-withholding-net')).toContainText('950.00')
  await expect(page.getByTestId('finance-payment-withholding-row-0')).toContainText('استقطاع 5% إيجار (مخصوم)')
  expect(previews.at(-1)).toEqual({ invoice_ids: [31], amount: 1000, payment_date: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/), journal_id: 8 })
  await page.getByTestId('finance-cheque-save').click()
  await expect.poll(() => creates.length).toBe(1)
  expect(creates[0]).toMatchObject({ invoice_ids: [31], amount: 1000, journal_id: 8 })
  expect(creates[0]).not.toHaveProperty('withholding_lines')
})

test('a cheque for a vendor bill is not sent while the withholding preview refuses it', async ({ page }) => {
  previewBlocked = true
  await openBillCheque(page)
  await expect(page.getByTestId('finance-payment-withholding-blocker-withholding_required')).toBeVisible()
  await expect(page.getByTestId('finance-payment-withholding-open-bill-31')).toHaveAttribute('href', /\/finance\/purchases\/bills\/31/)
  await expect(page.getByTestId('finance-cheque-save')).toBeDisabled()
  expect(creates).toEqual([])
})

test('a received cheque asks no withholding preview', async ({ page }) => {
  await routeCheques(page)
  await page.goto(`${origin}/finance/cheques/new`, { waitUntil: 'domcontentloaded' })
  await page.locator('#finance-cheque-mode').click()
  await page.getByRole('option', { name: 'شيك مستقل' }).click()
  await page.locator('#finance-cheque-partner').click()
  await page.getByRole('option', { name: 'الأفق' }).click()
  await page.locator('#finance-cheque-amount').fill('250')
  await expect(page.getByTestId('finance-payment-withholding-preview')).toHaveCount(0)
  expect(previews).toEqual([])
})
