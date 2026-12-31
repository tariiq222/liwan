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
const OTHER_VENDOR = { id: 21, name: 'مؤسسة الرياض للتوريد' }
function makeBill(id: number, overrides: Record<string, unknown> = {}) {
  const name = `BILL/2026/00${id}`
  return FinanceInvoiceDetailSchema.parse({
    id, name, move_type: 'in_invoice', state: 'posted', payment_state: 'not_paid', partner: VENDOR,
    journal: { id: 2, name: 'المشتريات' }, date: '2026-12-10', invoice_date: '2026-12-10', invoice_date_due: '2026-12-31',
    payment_term: null, currency: 'SAR', amount_untaxed: 1000, amount_tax: 0, amount_total: 1000, amount_residual: 1000,
    zatca_environment: null, ref: `REF-${id}`, fiscal_position: null, debit_origin: null, credit_origin: null, reminder_email_missing: false, delivery: { status: 'not_sent', at: null, to: null, with_document: null }, zatca: null,
    schedule: { auto_post: 'no', until: null, origin_id: null, author: null, held: null }, lines: [],
    approval: { ...approval, steps: null, events: null, cycle: null, process_revision: null },
    allowed_actions: ['register_payment'], blocked_actions: [],
    ...overrides,
  })
}
const vendorBill = makeBill(31)
// More documents for the several-bills, mixed-party and received-cheque cases.
const bills = {
  31: vendorBill,
  32: makeBill(32, { amount_total: 500, amount_residual: 500 }),
  33: makeBill(33, { partner: OTHER_VENDOR }),
  34: makeBill(34, { currency: 'USD' }),
  35: makeBill(35, { name: 'INV/2026/0035', move_type: 'out_invoice' }),
} as const
const billListItems = Object.values(bills).map((bill) => {
  const { lines: _lines, allowed_actions: _allowed, blocked_actions: _blocked, fiscal_position: _fp, debit_origin: _debit, credit_origin: _credit, reminder_email_missing: _reminder, delivery: _delivery, zatca: _zatca, ref: _ref, ...summary } = bill
  return { ...summary, approval }
})
const deducted = { tax: { id: 61, name: 'استقطاع 5% إيجار (مخصوم)' }, kind: 'D', base: 1000, amount: 50, currency: 'SAR', stage: 'estimated' }
let previewBlocked = false
let previewDelay = 0
let previewFails = false
let billDelays: Record<number, number> = {}
let billFails = new Set<number>()
let previews: FinancePaymentRegister[] = []

// The server refuses a partial payment of several bills with deducted withholding and names the amount that pays them in full.
function withholdingPreview(body: FinancePaymentRegister) {
  const due = body.invoice_ids.reduce((sum, id) => sum + (bills[id as keyof typeof bills]?.amount_residual ?? 0), 0)
  const split = body.invoice_ids.length > 1 && body.amount < due - 0.005
  const blockers = previewBlocked
    ? [{ code: 'withholding_required', details: { invoice_ids: [31], lines: { 31: [0] }, setup: [], full_amount: null, partner_ids: [] } }]
    : split ? [{ code: 'withholding_split_required', details: { invoice_ids: body.invoice_ids, lines: {}, setup: [], full_amount: due, partner_ids: [] } }] : []
  return previewBlocked
    ? { amount: body.amount, net_amount: body.amount, currency: 'SAR', withholding_lines: [], blockers }
    : { amount: body.amount, net_amount: body.amount - 50, currency: 'SAR', withholding_lines: [deducted], blockers }
}

const withheldCheque = detail(cheque({
  id: 44, name: 'CHK/44', payment_type: 'outbound', partner_type: 'supplier', partner: VENDOR, state: 'in_process', cheque_status: 'issued',
  amount: 1000, net_amount: 950, withholding_lines: [{ ...deducted, stage: 'posted' }], allowed_actions: ['bounce', 'cancel'], blocked_actions: [],
}), { amount_in_words: 'تسعمئة وخمسون ريالاً' })
const reversedCheque = detail(cheque({
  id: 45, name: 'CHK/45', payment_type: 'outbound', partner_type: 'supplier', partner: VENDOR, state: 'in_process', cheque_status: 'bounced',
  amount: 1000, net_amount: 1000, withholding_lines: [{ ...deducted, stage: 'reversed' }], allowed_actions: ['pdf'], blocked_actions: [],
}), { amount_in_words: 'تسعمئة وخمسون ريالاً', bounce_date: '2026-12-16', bounce_reason: 'رصيد غير كاف', bounced_move: { id: 78, name: 'CHK/78' } })

const young = cheque({ id: 43, name: 'CHK/43', state: 'in_process', cheque_status: 'in_hand', date: '2026-12-20', maturity_date: '2027-01-02', allowed_actions: [] })

let postdated: 'on' | 'off' = 'on'
let setupState = { incoming_ready: true, outgoing_ready: true, deposit_ready: true }
let current42 = posted

const settings = (): FinanceSettings => ({
  modules: { assets: true, budgets: true, analytic: true, multi_currency: false, recurring: false, cheques: true, approvals: false },
  cheques_postdated: postdated,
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
    platform: { schema_version: 1, policy_revision: 1, is_demo: false, demo_expires_at: null, state: 'active', valid_until: null, read_only: false, readable_features: ['finance.enabled'], writable_features: ['finance.enabled'] },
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
  if (pathname === '/api/v1/finance/cheques/44') return withheldCheque
  if (pathname === '/api/v1/finance/cheques/45') return reversedCheque
  if (pathname === '/api/v1/finance/invoices') return { items: billListItems, total: billListItems.length }
  const billMatch = /^\/api\/v1\/finance\/invoices\/(\d+)$/.exec(pathname)
  if (billMatch) return bills[Number(billMatch[1]) as keyof typeof bills] ?? null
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
      if (previewDelay) await new Promise(wait => setTimeout(wait, previewDelay))
      if (previewFails) await fulfill(route, { code: 'internal_error', message: 'server text' }, 500)
      else await fulfill(route, withholdingPreview(body))
      return
    }
    const billRoute = method === 'GET' ? /^\/api\/v1\/finance\/invoices\/(\d+)$/.exec(url.pathname) : null
    if (billRoute) {
      const id = Number(billRoute[1])
      if (billDelays[id]) await new Promise(wait => setTimeout(wait, billDelays[id]))
      if (billFails.has(id)) {
        await fulfill(route, { code: 'not_found', message: 'server text' }, 404)
        return
      }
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

test.beforeEach(async ({ page }) => {
  // The pages default their dates to today, and the fixtures and calendar picks assume a day after the fixtures' dates,
  // before the young cheque matures (2027-01-02) and before the last day of its month.
  await page.clock.install({ time: new Date('2026-12-21T12:00:00') })
  creates = []; deposits = []; bounces = []; settingPatches = []; setups = 0; previews = []; previewBlocked = false
  previewDelay = 0; previewFails = false; billDelays = {}; billFails = new Set()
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
  await page.getByTestId('settings-tab-compliance').click()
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

async function pickBill(page: Page, name: RegExp) {
  // Once a bill is picked the menu shows a search input with the same id: the trigger is the button.
  await page.locator('button#finance-cheque-invoices').click()
  await page.getByRole('option', { name }).click()
  await page.keyboard.press('Escape')
}

/** The two ways to submit a form that is held: Enter in a field, and a submit that bypasses a disabled button. */
async function trySubmit(page: Page) {
  await page.locator('#finance-cheque-amount').press('Enter')
  await page.getByTestId('finance-cheque-form').evaluate(form => (form as HTMLFormElement).requestSubmit())
}

async function openNewCheque(page: Page) {
  await routeCheques(page)
  await page.goto(`${origin}/finance/cheques/new`, { waitUntil: 'domcontentloaded' })
  await expect(page.getByTestId('finance-cheque-form')).toBeVisible()
  await expect(page.locator('#finance-cheque-amount')).toBeEnabled()
}

async function chooseMode(page: Page, name: string) {
  await page.locator('#finance-cheque-mode').click()
  await page.getByRole('option', { name }).click()
}

test('a cheque for a vendor bill shows the payment withholding preview and is written for the net', async ({ page }) => {
  await openBillCheque(page)
  await expect(page.getByTestId('finance-payment-withholding-preview')).toBeVisible()
  await expect(page.getByTestId('finance-payment-withholding-net')).toContainText('950.00')
  await expect(page.getByTestId('finance-payment-withholding-row-0')).toContainText('استقطاع 5% إيجار (مخصوم)')
  await expect(page.getByTestId('finance-cheque-net-note')).toContainText('يُكتب الشيك بالمبلغ الصافي')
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

test('a delayed withholding preview holds the cheque until it answers', async ({ page }) => {
  previewDelay = 1500
  await openBillCheque(page)
  await expect(page.getByTestId('finance-cheque-withholding-checking')).toBeVisible()
  await expect(page.getByTestId('finance-cheque-save')).toBeDisabled()
  await trySubmit(page)
  expect(creates).toEqual([])
  await expect(page.getByTestId('finance-payment-withholding-net')).toContainText('950.00')
  await expect(page.getByTestId('finance-cheque-save')).toBeEnabled()
  await page.getByTestId('finance-cheque-save').click()
  await expect.poll(() => creates.length).toBe(1)
})

test('a failed withholding preview holds the cheque and a retry releases it', async ({ page }) => {
  previewFails = true
  await openBillCheque(page)
  const error = page.getByTestId('finance-payment-withholding-error')
  await expect(error).toBeVisible()
  await expect(page.getByTestId('finance-cheque-save')).toBeDisabled()
  await trySubmit(page)
  expect(creates).toEqual([])
  previewFails = false
  await error.getByRole('button').click()
  await expect(page.getByTestId('finance-payment-withholding-net')).toContainText('950.00')
  await expect(page.getByTestId('finance-cheque-save')).toBeEnabled()
  await page.getByTestId('finance-cheque-save').click()
  await expect.poll(() => creates.length).toBe(1)
  expect(creates[0]).toMatchObject({ invoice_ids: [31], amount: 1000 })
})

test('a cheque is not sent for two bills before the second bill has loaded', async ({ page }) => {
  await openBillCheque(page)
  await expect(page.getByTestId('finance-payment-withholding-net')).toContainText('950.00')
  billDelays = { 32: 2500 }
  await pickBill(page, /BILL\/2026\/0032/)
  await expect(page.getByTestId('finance-cheque-bills-loading')).toBeVisible()
  await expect(page.getByTestId('finance-cheque-save')).toBeDisabled()
  await trySubmit(page)
  expect(creates).toEqual([])
  expect(previews.every(body => body.invoice_ids.length === 1)).toBe(true)
  await expect(page.locator('#finance-cheque-amount')).toHaveValue('1500')
  await expect(page.getByTestId('finance-payment-withholding-net')).toContainText(/1,?450\.00/)
  await expect(page.getByTestId('finance-cheque-save')).toBeEnabled()
  await page.getByTestId('finance-cheque-save').click()
  await expect.poll(() => creates.length).toBe(1)
  expect(creates[0]).toMatchObject({ invoice_ids: [31, 32], amount: 1500 })
})

test('a bill that fails to load shows its error with a retry and holds the cheque', async ({ page }) => {
  await openBillCheque(page)
  await expect(page.getByTestId('finance-payment-withholding-net')).toContainText('950.00')
  billFails = new Set([32])
  await pickBill(page, /BILL\/2026\/0032/)
  await expect(page.getByTestId('finance-cheque-bills-error')).toBeVisible()
  await expect(page.getByTestId('finance-cheque-save')).toBeDisabled()
  await trySubmit(page)
  expect(creates).toEqual([])
  expect(previews.every(body => body.invoice_ids.length === 1)).toBe(true)
  billFails = new Set()
  await page.getByTestId('finance-cheque-bills-retry').click()
  await expect(page.getByTestId('finance-cheque-bills-error')).toHaveCount(0)
  await expect(page.locator('#finance-cheque-amount')).toHaveValue('1500')
  await expect(page.getByTestId('finance-payment-withholding-net')).toContainText(/1,?450\.00/)
  await page.getByTestId('finance-cheque-save').click()
  await expect.poll(() => creates.length).toBe(1)
  expect(creates[0]).toMatchObject({ invoice_ids: [31, 32], amount: 1500 })
})

test('switching between an advance and open bills starts the amount over', async ({ page }) => {
  await openNewCheque(page)
  await page.locator('#finance-cheque-amount').fill('250')
  await chooseMode(page, 'تسوية فواتير مفتوحة')
  await expect(page.locator('#finance-cheque-amount')).toHaveValue('')
  await pickBill(page, /BILL\/2026\/0031/)
  await expect(page.locator('#finance-cheque-amount')).toHaveValue('1000')
  await page.locator('#finance-cheque-amount').fill('600')
  await chooseMode(page, 'شيك مستقل')
  await expect(page.locator('#finance-cheque-amount')).toHaveValue('')
  await chooseMode(page, 'تسوية فواتير مفتوحة')
  await expect(page.locator('#finance-cheque-amount')).toHaveValue('1000')
})

const PROBLEMS = [
  { bill: 33, key: 'different vendors', text: 'يجب أن تكون المستندات لجهة تعامل واحدة.' },
  { bill: 34, key: 'different currencies', text: 'يجب أن تكون المستندات بعملة واحدة.' },
  { bill: 35, key: 'a customer invoice with a bill', text: 'لا يمكن دفع نوعين مختلفين من المستندات معًا.' },
]
for (const { bill, key, text } of PROBLEMS) {
  test(`a cheque for ${key} shows the reason and asks no preview`, async ({ page }) => {
    await openBillCheque(page)
    await expect(page.getByTestId('finance-payment-withholding-net')).toContainText('950.00')
    const asked = previews.length
    await pickBill(page, new RegExp(`/00${bill}`))
    await expect(page.getByTestId('finance-cheque-problem')).toContainText(text)
    await expect(page.getByTestId('finance-payment-withholding-preview')).toHaveCount(0)
    await expect(page.getByTestId('finance-cheque-save')).toBeDisabled()
    await trySubmit(page)
    expect(creates).toEqual([])
    expect(previews).toHaveLength(asked)
  })
}

test('an amount above what is due shows the payment form message and asks no preview', async ({ page }) => {
  await openBillCheque(page)
  await expect(page.getByTestId('finance-payment-withholding-net')).toContainText('950.00')
  const asked = previews.length
  await page.locator('#finance-cheque-amount').fill('1200')
  await expect(page.getByText('المبلغ أكبر من الرصيد المتبقي.')).toBeVisible()
  await expect(page.getByTestId('finance-payment-withholding-preview')).toHaveCount(0)
  await expect(page.getByTestId('finance-cheque-save')).toBeDisabled()
  await trySubmit(page)
  expect(creates).toEqual([])
  expect(previews).toHaveLength(asked)
  // A partial amount of one bill is fine: the cheque is built from the body the preview answered.
  await page.locator('#finance-cheque-amount').fill('800')
  await expect(page.getByTestId('finance-payment-withholding-net')).toContainText('750.00')
  await page.getByTestId('finance-cheque-save').click()
  await expect.poll(() => creates.length).toBe(1)
  expect(creates[0]).toMatchObject({ invoice_ids: [31], amount: 800, journal_id: 8 })
})

test('a partial amount for several bills offers to keep the first bill and sends it with the previewed body', async ({ page }) => {
  await openBillCheque(page)
  await pickBill(page, /BILL\/2026\/0032/)
  await expect(page.locator('#finance-cheque-amount')).toHaveValue('1500')
  await page.locator('#finance-cheque-amount').fill('1200')
  await expect(page.getByTestId('finance-payment-withholding-blocker-withholding_split_required')).toBeVisible()
  await expect(page.getByTestId('finance-cheque-save')).toBeDisabled()
  await page.getByTestId('finance-payment-withholding-keep-first').click()
  await expect(page.locator('#finance-cheque-amount')).toHaveValue('1000')
  await expect(page.getByTestId('finance-payment-withholding-net')).toContainText('950.00')
  await page.getByTestId('finance-cheque-save').click()
  await expect.poll(() => creates.length).toBe(1)
  expect(creates[0]).toMatchObject({ invoice_ids: [31], amount: 1000 })
  expect(previews.at(-1)).toMatchObject({ invoice_ids: [31], amount: 1000 })
})

test('a partial amount for several bills can be paid in full from the refusal', async ({ page }) => {
  await openBillCheque(page)
  await pickBill(page, /BILL\/2026\/0032/)
  await expect(page.locator('#finance-cheque-amount')).toHaveValue('1500')
  await page.locator('#finance-cheque-amount').fill('1200')
  await expect(page.getByTestId('finance-payment-withholding-blocker-withholding_split_required')).toBeVisible()
  await page.getByTestId('finance-payment-withholding-pay-in-full').click()
  await expect(page.locator('#finance-cheque-amount')).toHaveValue('1500')
  await expect(page.getByTestId('finance-payment-withholding-net')).toContainText(/1,?450\.00/)
  await page.getByTestId('finance-cheque-save').click()
  await expect.poll(() => creates.length).toBe(1)
  expect(creates[0]).toMatchObject({ invoice_ids: [31, 32], amount: 1500 })
  expect(previews.at(-1)).toMatchObject({ invoice_ids: [31, 32], amount: 1500 })
})

test('a received cheque for a customer invoice is saved as before, with no preview and no hold', async ({ page }) => {
  await openNewCheque(page)
  await chooseMode(page, 'تسوية فواتير مفتوحة')
  await pickBill(page, /INV\/2026\/0035/)
  await expect(page.locator('#finance-cheque-amount')).toHaveValue('1000')
  await page.locator('#finance-cheque-journal').click()
  await page.getByRole('option', { name: /شيكات/ }).click()
  await page.locator('#finance-cheque-number').fill('1001')
  await page.locator('#finance-cheque-bank').fill('الأهلي')
  await expect(page.getByTestId('finance-cheque-save')).toBeEnabled()
  await page.getByTestId('finance-cheque-save').click()
  await expect.poll(() => creates.length).toBe(1)
  expect(creates[0]).toMatchObject({ invoice_ids: [35], amount: 1000, journal_id: 6, cheque_number: '1001' })
  expect(previews).toEqual([])
})

test('the record of a cheque written for the net shows the gross and the written amount', async ({ page }) => {
  await routeCheques(page)
  await page.goto(`${origin}/finance/cheques/44`, { waitUntil: 'domcontentloaded' })
  await expect(page.getByTestId('finance-cheque-amount')).toContainText('المبلغ الإجمالي')
  await expect(page.getByTestId('finance-cheque-amount')).toContainText(/1,?000\.00/)
  await expect(page.getByTestId('finance-cheque-written-amount')).toContainText('المبلغ المكتوب في الشيك')
  await expect(page.getByTestId('finance-cheque-written-amount')).toContainText('950.00')
  await expect(page.getByTestId('finance-cheque-amount-words')).toContainText('المكتوب في الشيك كتابةً')
  await expect(page.getByTestId('finance-cheque-withholding-section')).toBeVisible()
})

test('the record of a bounced withholding cheque keeps the gross label and the words the paper was written with', async ({ page }) => {
  await routeCheques(page)
  await page.goto(`${origin}/finance/cheques/45`, { waitUntil: 'domcontentloaded' })
  await expect(page.getByTestId('finance-cheque-withholding-section')).toBeVisible()
  await expect(page.getByTestId('finance-payment-withholding-reversed-note')).toBeVisible()
  await expect(page.getByTestId('finance-cheque-amount')).toContainText('المبلغ الإجمالي')
  await expect(page.getByTestId('finance-cheque-amount')).toContainText(/1,?000\.00/)
  await expect(page.getByTestId('finance-cheque-amount-words')).toContainText('المكتوب في الشيك كتابةً')
  await expect(page.getByTestId('finance-cheque-amount-words')).toContainText('تسعمئة وخمسون ريالاً')
  await expect(page.getByTestId('finance-cheque-written-amount')).toHaveCount(0)
})
