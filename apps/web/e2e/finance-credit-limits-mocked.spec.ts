import { spawn, type ChildProcess } from 'node:child_process'
import { createServer } from 'node:http'
import { createServer as createNetServer } from 'node:net'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type Locator, type Page, type Route } from '@playwright/test'
import {
  FinancePartnerCreditLimitSchema,
  FinanceSettingsSchema,
  type FinanceInvoiceDetail,
  type FinancePartnerDetail,
  type FinancePartnerCreditLimit,
  type FinancePartnerCreditLimitPatch,
  type FinanceSettings,
  type FinanceSettingsPatch,
  type SalesOrder,
} from '@liwan/contracts'

// CL1 credit limits against an upstream this spec owns:
// 1. Finance settings `#credit-limits`: read, one-PATCH save of the mode and default, 409 draft-and-reload,
//    422 field focus, sector preset preview/apply including the credit-limit mode, and a viewer's read-only card.
// 2. Partner credit limit: the record section, the full-page editor (override, reset, zero exemption, unchanged
//    default refusal, stale 409, 422 field), list-origin preservation and the two read permissions / `can_manage`.
// 3. Sales order: warn confirmation with the non-blocking status alert and its clearing; block refusal with the
//    translated error and editable draft, then remediation and success.
// 4. Customer invoice: posting warns only and shows the alert after success; a credit note posts with no warning.
// 5. Arabic RTL and English LTR at 390 and 1440 with no horizontal overflow.
//
// It needs a built server (`npm -w apps/web run build`) because it runs `.output/server/index.mjs`; it picks free ports
// for the upstream stub and the app, so it never touches :3000/:8069 or a real database.
process.env.NUXT_ODOO_DB = 'liwan_credit_limits_unused_scratch'
test.use({ extraHTTPHeaders: {} })
const webRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')

type Mode = 'manager' | 'viewer' | 'partnersOnly'
let mode: Mode = 'manager'

const COMPANY = { id: 1, name: 'ليوان' }
const PARTNER: FinancePartnerDetail = {
  id: 1,
  name: 'شركة النخبة للتجارة',
  vat: '300123456700003',
  company_registry: '1010123456',
  street: 'طريق الملك فهد',
  city: 'الرياض',
  state: { id: 1, name: 'منطقة الرياض' },
  country: { id: 1, name: 'المملكة العربية السعودية' },
  is_company: true,
  customer: true,
  vendor: false,
  active: true,
  fiscal_position_override: null,
  effective_fiscal_position: null,
  non_resident: false,
}

const SETUP = {
  chart: { loaded: true, template: 'sa', accounts_count: 182 },
  company: {
    name: 'ليوان', vat: '300000000000003', vat_registered: true, company_registry: '1010101010', street: 'طريق الملك عبدالله', city: 'الرياض',
    state: { id: 1, name: 'منطقة الرياض' }, country: { id: 1, name: 'المملكة السعودية' }, currency: 'SAR', missing_fields: [],
  },
  fiscal: {
    fiscalyear_last_day: 31, fiscalyear_last_month: 12, fiscalyear_lock_date: null,
    tax_lock_date: null, sale_lock_date: null, purchase_lock_date: null, hard_lock_date: null, transfer_account: null,
    currency_exchange_journal: null, income_currency_exchange_account: null, expense_currency_exchange_account: null,
  },
  journals: { sale: 1, purchase: 1, bank: 1, cash: 1 },
  taxes: { sale_count: 4, purchase_count: 4, vat_15_present: true },
  zatca: { api_mode: 'sandbox', private_key_present: false, journals: [], onboarded: false },
  ready: true,
  blockers: [],
  warnings: [],
}

const DEFAULT_POLICY_ROW = { segregation: 'off' as const, approval: 'off' as const, threshold: 0, process_id: null }

function makeSettings(overrides: Partial<FinanceSettings> = {}): FinanceSettings {
  return FinanceSettingsSchema.parse({
    modules: { assets: true, budgets: true, analytic: true, multi_currency: false, recurring: false, cheques: false, approvals: false },
    cheques_postdated: 'off',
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
    policy_source: COMPANY,
    policy_inherited: false,
    policy_read_only: false,
    effective_source_revision: 1,
    own_policy: null,
    pending_approval_count: 0,
    credit_limit_mode: 'warn',
    credit_open_cheques: 'count',
    vendor_withholding: 'suggest',
    account_default_credit_limit: 7500,
    can_manage: true,
    revision: 1,
    ...overrides,
  })
}

function makeCreditLimit(overrides: Partial<FinancePartnerCreditLimit> = {}): FinancePartnerCreditLimit {
  return FinancePartnerCreditLimitSchema.parse({
    partner_id: 1,
    currency: 'SAR',
    credit_limit: 7500,
    use_partner_credit_limit: false,
    account_default_credit_limit: 7500,
    open_cheque_amount: 0,
    can_manage: true,
    ...overrides,
  })
}

function makeOrder(id: number, number: string, overrides: Partial<SalesOrder> = {}): SalesOrder {
  return {
    id,
    number,
    state: 'draft',
    locked: false,
    expired: false,
    source: 'staff',
    customer_answer: null,
    customer: { id: PARTNER.id, name: PARTNER.name },
    salesperson: null,
    validity_date: null,
    date: '2026-12-16T09:00:00Z',
    terms: '',
    currency: { id: 1, name: 'SAR', symbol: 'ر.س' },
    amount_untaxed: 100,
    amount_tax: 15,
    amount_total: 115,
    lines: [{
      id: id * 10 + 1, kind: 'product', product: { id: 1, name: 'خدمة استشارية' }, name: 'خدمة استشارية',
      quantity: 1, unit: 'وحدة', unit_price: 100, discount_percent: 0, amount_untaxed: 100, amount_tax: 15, amount_total: 115,
    }],
    actions: { edit: true, confirm: true, cancel: true, reopen: false, lock: false, unlock: false, duplicate: false, assign: false, send: false },
    resend_refused: false,
    support_refused: false,
    ...overrides,
  }
}

function makeInvoice(id: number, moveType: 'out_invoice' | 'out_refund'): FinanceInvoiceDetail {
  return {
    id,
    name: null,
    move_type: moveType,
    state: 'draft',
    payment_state: 'not_paid',
    partner: { id: PARTNER.id, name: PARTNER.name },
    journal: { id: 1, name: 'المبيعات' },
    date: '2026-12-16',
    invoice_date: '2026-12-16',
    invoice_date_due: '2026-12-30',
    payment_term: null,
    currency: 'SAR',
    amount_untaxed: 1000,
    amount_tax: 150,
    amount_total: 1150,
    amount_residual: 1150,
    zatca_environment: null,
    schedule: { auto_post: 'no', until: null, origin_id: null, author: null, held: null },
    ref: `REF-${id}`,
    fiscal_position: null,
    debit_origin: null,
    credit_origin: null,
    reminder_email_missing: false,
    delivery: { status: 'not_sent', at: null, to: null, with_document: null },
    zatca: null,
    lines: [{
      id: id * 10 + 1, name: 'استشارات', product: null, account: { id: 40, name: 'إيرادات' }, quantity: 1, price_unit: 1000,
      discount: 0, taxes: [], price_subtotal: 1000, price_total: 1150, analytic_distribution: [], asset_profile: null, asset: null, purchase_nature: null,
    }],
    approval: {
      required: false, status: 'not_required', frozen: false, request_id: null, revision: null, document_revision: 0,
      allowed_actions: [], blocked_actions: [], steps: null, events: null, cycle: null, process_revision: null,
    },
    allowed_actions: ['edit', 'delete', 'post'],
    blocked_actions: [],
  }
}

let settings: FinanceSettings = makeSettings()
let creditLimit: FinancePartnerCreditLimit = makeCreditLimit()
let orders: Record<number, SalesOrder> = {}
let invoices: Record<number, FinanceInvoiceDetail> = {}
let settingsPatches: Array<{ headers: Record<string, string>; body: FinanceSettingsPatch }> = []
let creditPatches: Array<{ headers: Record<string, string>; body: FinancePartnerCreditLimitPatch }> = []
let confirmRequests: Array<{ id: number; headers: Record<string, string> }> = []
let postRequests: number[] = []
let creditLimitReads = 0
let rejectNextSettingsPatch: { status: number; body: Record<string, unknown> } | null = null
let rejectNextCreditPatch: { status: number; body: Record<string, unknown> } | null = null
let confirmNext: { status: 200; warnings: Array<'credit_limit_exceeded'> } | { status: 422; code: string } = { status: 200, warnings: [] }
let postNext: { status: 200; warnings: Array<'credit_limit_exceeded'> } | { status: 422; code: string } = { status: 200, warnings: [] }

function resetState() {
  mode = 'manager'
  settings = makeSettings()
  creditLimit = makeCreditLimit()
  orders = { 7: makeOrder(7, 'S00007'), 8: makeOrder(8, 'S00008'), 9: makeOrder(9, 'S00009') }
  invoices = { 41: makeInvoice(41, 'out_invoice'), 42: makeInvoice(42, 'out_refund') }
  settingsPatches = []
  creditPatches = []
  confirmRequests = []
  postRequests = []
  creditLimitReads = 0
  rejectNextSettingsPatch = null
  rejectNextCreditPatch = null
  confirmNext = { status: 200, warnings: [] }
  postNext = { status: 200, warnings: [] }
}

const CAPABILITIES: Record<Mode, string[]> = {
  manager: [
    'finance.setup.read', 'finance.setup.manage', 'finance.partners.read', 'finance.partners.manage',
    'finance.invoices.read', 'finance.invoices.manage', 'finance.invoices.post',
    'sales.read', 'sales.orders.confirm', 'sales.quotations.manage', 'settings.company.read',
  ],
  viewer: ['finance.setup.read', 'finance.partners.read', 'finance.invoices.read', 'sales.read', 'settings.company.read'],
  partnersOnly: ['finance.partners.read', 'finance.invoices.read', 'sales.read', 'settings.company.read'],
}

function me() {
  const capabilities = CAPABILITIES[mode]
  return {
    id: 2, name: 'سارة القحطاني', login: 'sara', email: 'sara@example.com', lang: 'ar_001', tz: 'Asia/Riyadh',
    role: 'admin', roles: [], capabilities, home_capabilities: capabilities, access_policy_version: 1, is_root_company: true,
    company: COMPANY, companies: [COMPANY], home_company_id: COMPANY.id,
    modules: ['liwan_finance', 'liwan_sales'],
    entitlements: { 'finance.enabled': true, 'sales.enabled': true, 'payments.enabled': false, 'users.limit': null, 'storage.limit_mb': null },
    platform: {
      schema_version: 1, policy_revision: 1, is_demo: false, demo_expires_at: null, state: 'active', valid_until: null, read_only: false,
      readable_features: ['finance.enabled', 'sales.enabled'], writable_features: ['finance.enabled', 'sales.enabled'],
    },
    terminology: { ar: {}, en: {} },
  }
}

const PRESET_VALUES: Record<string, Record<string, unknown>> = {
  services: { modules: { cheques: false, multi_currency: true }, credit_limit_mode: 'off' },
  trading: { modules: { cheques: true, multi_currency: true }, credit_limit_mode: 'block', credit_open_cheques: 'count', policy: { vendor_bill: { segregation: 'creator_cannot_post' } } },
  contracting: { modules: { cheques: true, multi_currency: true }, credit_limit_mode: 'warn', credit_open_cheques: 'count', policy: { vendor_bill: { segregation: 'creator_cannot_post' } } },
  import_distribution: { modules: { cheques: true, multi_currency: true }, credit_limit_mode: 'block', credit_open_cheques: 'count', policy: { vendor_bill: { segregation: 'creator_cannot_post' } } },
}

function presetsFor(current: FinanceSettings) {
  return Object.entries(PRESET_VALUES).map(([key, values]) => {
    const modules = values.modules as Record<string, boolean>
    const moduleMatch = Object.entries(modules).every(([name, value]) => current.modules[name as keyof typeof current.modules] === value)
    const modeMatch = current.credit_limit_mode === values.credit_limit_mode
      && (values.credit_open_cheques === undefined || current.credit_open_cheques === values.credit_open_cheques)
    const policy = (values.policy as { vendor_bill: { segregation: string } } | undefined)?.vendor_bill
    const policyMatch = !policy || current.policy.vendor_bill.segregation === policy.segregation
    return { key, values, matches: moduleMatch && modeMatch && policyMatch }
  })
}

/** Reads for the server render (the upstream stub) and for the browser (through `page.route`). */
function jsonFor(pathname: string): unknown {
  if (pathname === '/api/v1/me') return me()
  if (pathname === '/api/v1/branding') return { name: 'ليوان', logo_url: null, primary_color: '#14102a', font: 'IBM_Plex_Sans_Arabic' }
  if (pathname === '/api/v1/finance/setup') return SETUP
  if (pathname === '/api/v1/finance/sections') return { modules: settings.modules }
  if (pathname === '/api/v1/finance/settings') return { ...settings, can_manage: mode === 'manager' }
  if (pathname === '/api/v1/finance/settings/presets') return { items: presetsFor(settings), total: 4 }
  if (pathname === '/api/v1/finance/partners/1') return PARTNER
  if (pathname === '/api/v1/finance/partners') return { items: [PARTNER], total: 1 }
  if (pathname === '/api/v1/finance/partners/1/credit-limit') {
    creditLimitReads += 1
    return { ...creditLimit, can_manage: mode === 'manager' }
  }
  const orderMatch = /^\/api\/v1\/sales\/orders\/(\d+)$/.exec(pathname)
  if (orderMatch) return orders[Number(orderMatch[1])] ?? null
  const invoiceMatch = /^\/api\/v1\/finance\/invoices\/(\d+)$/.exec(pathname)
  if (invoiceMatch) {
    const invoice = invoices[Number(invoiceMatch[1])]
    return invoice ? { ...invoice } : null
  }
  if (pathname.startsWith('/api/v1/')) return { items: [], total: 0 }
  return null
}

async function freePort(): Promise<number> {
  return await new Promise((resolvePort, reject) => {
    const server = createNetServer()
    server.listen(0, '127.0.0.1', () => {
      const address = server.address()
      const port = typeof address === 'object' && address ? address.port : 0
      server.close((error) => error ? reject(error) : resolvePort(port))
    })
    server.on('error', reject)
  })
}

function startStub(port: number) {
  const stub = createServer((req, res) => {
    const pathname = (req.url ?? '/').split('?')[0]
    const body = jsonFor(pathname)
    if (body === null || req.method !== 'GET') {
      res.writeHead(404, { 'content-type': 'application/json' })
      res.end('{"error":"not_odoo"}')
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

async function fulfillApi(route: Route) {
  const url = new URL(route.request().url())
  const body = jsonFor(url.pathname)
  if (body === null) {
    await route.fulfill({ status: 404, contentType: 'application/json', body: '{"code":"not_found","message":"not found"}' })
    return
  }
  await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })
}

function applySettingsPatch(body: FinanceSettingsPatch) {
  const nextMode = body.credit_limit_mode ?? settings.credit_limit_mode
  const nextOpenCheques = body.credit_open_cheques ?? settings.credit_open_cheques
  const nextDefault = body.account_default_credit_limit ?? settings.account_default_credit_limit
  const nextModules = { ...settings.modules, ...(body.modules ?? {}) }
  const nextPolicy = {
    ...settings.policy,
    ...(body.policy?.vendor_bill ? { vendor_bill: { ...settings.policy.vendor_bill, ...body.policy.vendor_bill } } : {}),
  }
  settings = {
    ...settings,
    credit_limit_mode: nextMode,
    credit_open_cheques: nextOpenCheques,
    account_default_credit_limit: nextDefault,
    modules: nextModules,
    policy: nextPolicy,
    revision: settings.revision + 1,
    effective_source_revision: settings.effective_source_revision + 1,
  }
  // The company default is CE's fallback; a partner following it reads the new amount, a custom one keeps its own.
  creditLimit = creditLimit.use_partner_credit_limit
    ? { ...creditLimit, account_default_credit_limit: nextDefault }
    : { ...creditLimit, account_default_credit_limit: nextDefault, credit_limit: nextDefault }
}

async function handleApi(route: Route) {
  const req = route.request()
  const url = new URL(req.url())
  const path = url.pathname
  if (req.method() === 'GET') {
    await fulfillApi(route)
    return
  }
  if (req.method() === 'PATCH' && path === '/api/v1/finance/settings') {
    const body = req.postDataJSON() as FinanceSettingsPatch
    settingsPatches.push({ headers: req.headers(), body })
    if (rejectNextSettingsPatch) {
      const refusal = rejectNextSettingsPatch
      rejectNextSettingsPatch = null
      await route.fulfill({ status: refusal.status, contentType: 'application/json', body: JSON.stringify(refusal.body) })
      return
    }
    if (body.revision !== settings.revision) {
      await route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ code: 'conflict', message: 'the finance settings changed since they were read' }) })
      return
    }
    applySettingsPatch(body)
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ...settings, can_manage: mode === 'manager' }) })
    return
  }
  if (req.method() === 'PATCH' && path === '/api/v1/finance/partners/1/credit-limit') {
    const body = req.postDataJSON() as FinancePartnerCreditLimitPatch
    creditPatches.push({ headers: req.headers(), body })
    if (rejectNextCreditPatch) {
      const refusal = rejectNextCreditPatch
      rejectNextCreditPatch = null
      await route.fulfill({ status: refusal.status, contentType: 'application/json', body: JSON.stringify(refusal.body) })
      return
    }
    if (body.expected_credit_limit !== creditLimit.credit_limit || body.expected_default_credit_limit !== creditLimit.account_default_credit_limit) {
      await route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ code: 'conflict', message: 'The credit limit changed since it was read. Refresh and retry.' }) })
      return
    }
    if (body.use_partner_credit_limit) {
      if (body.credit_limit === creditLimit.account_default_credit_limit) {
        await route.fulfill({ status: 422, contentType: 'application/json', body: JSON.stringify({ code: 'invalid', field: 'credit_limit', message: 'credit_limit must differ from account_default_credit_limit; reset to default instead' }) })
        return
      }
      creditLimit = { ...creditLimit, use_partner_credit_limit: true, credit_limit: body.credit_limit }
    } else {
      creditLimit = { ...creditLimit, use_partner_credit_limit: false, credit_limit: creditLimit.account_default_credit_limit }
    }
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ...creditLimit, can_manage: mode === 'manager' }) })
    return
  }
  const confirmMatch = /^\/api\/v1\/sales\/orders\/(\d+)\/confirm$/.exec(path)
  if (req.method() === 'POST' && confirmMatch) {
    const id = Number(confirmMatch[1])
    confirmRequests.push({ id, headers: req.headers() })
    const order = orders[id]
    if (!order) {
      await route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ code: 'not_found', message: 'not found' }) })
      return
    }
    if (confirmNext.status === 422) {
      await route.fulfill({ status: 422, contentType: 'application/json', body: JSON.stringify({ code: confirmNext.code, message: 'Order cannot be confirmed because the customer credit limit would be exceeded.' }) })
      return
    }
    orders[id] = {
      ...order,
      state: 'confirmed',
      actions: { edit: false, confirm: false, cancel: true, reopen: false, lock: true, unlock: false, duplicate: true, assign: false, send: false },
    }
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ...orders[id], warnings: confirmNext.warnings }) })
    return
  }
  const postMatch = /^\/api\/v1\/finance\/invoices\/(\d+)\/post$/.exec(path)
  if (req.method() === 'POST' && postMatch) {
    const id = Number(postMatch[1])
    postRequests.push(id)
    const invoice = invoices[id]
    if (!invoice) {
      await route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ code: 'not_found', message: 'not found' }) })
      return
    }
    if (postNext.status === 422) {
      await route.fulfill({ status: 422, contentType: 'application/json', body: JSON.stringify({ code: postNext.code, message: 'The document could not be posted.' }) })
      return
    }
    invoices[id] = {
      ...invoice,
      state: 'posted',
      name: invoice.move_type === 'out_refund' ? `RINV/2026/${id}` : `INV/2026/${id}`,
      allowed_actions: ['pdf'],
      blocked_actions: [],
    }
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ...invoices[id], warnings: postNext.warnings }) })
    return
  }
  await route.fulfill({ status: 404, contentType: 'application/json', body: '{"code":"not_found","message":"not found"}' })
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
    env: {
      ...process.env,
      HOST: '127.0.0.1',
      PORT: String(appPort),
      NITRO_PORT: String(appPort),
      NITRO_HOST: '127.0.0.1',
      NUXT_ODOO_URL: `http://127.0.0.1:${upstreamPort}`,
      NUXT_ODOO_DB: 'liwan_credit_limits_unused_scratch',
      NUXT_PUBLIC_WS_URL: '',
      NUXT_CUSTOMER_COMMERCIAL_ENABLED: 'false',
    },
    stdio: ['ignore', 'ignore', 'ignore'],
  })
  origin = `http://127.0.0.1:${appPort}`
  const started = Date.now()
  while (Date.now() - started < 30_000) {
    try {
      if ((await fetch(`${origin}/login`)).status === 200) return
    } catch { /* still booting */ }
    await new Promise(resolveWait => setTimeout(resolveWait, 250))
  }
  throw new Error(`nuxt server did not become ready on ${origin}`)
})

test.afterAll(async () => {
  nitro?.kill('SIGTERM')
  await new Promise<void>(resolveClose => stub ? stub.close(() => resolveClose()) : resolveClose())
})

test.beforeEach(() => {
  resetState()
})

async function signIn(page: Page, locale?: 'ar' | 'en') {
  await page.context().addCookies([
    { name: 'session_id', value: 'credit_mock', url: origin, httpOnly: true, sameSite: 'Lax' },
    ...(locale ? [{ name: 'liwan-locale', value: locale, url: origin }] : []),
  ])
  await page.route('**/api/v1/**', handleApi)
}

async function openPage(page: Page, path: string, locale?: 'ar' | 'en') {
  await signIn(page, locale)
  await page.goto(`${origin}${path}`, { waitUntil: 'domcontentloaded' })
}

const settingsCard = (page: Page) => page.getByTestId('finance-credit-limit-card')
const saveBar = (page: Page) => page.getByTestId('settings-save-bar')
const saveButton = (page: Page) => page.getByTestId('settings-save-bar-save')
const amountInput = (page: Page) => page.locator('[data-testid="finance-credit-limit-default"] input')
const editor = (page: Page) => page.getByTestId('finance-partner-credit-limit-form')
const partnerSection = (page: Page) => page.getByTestId('finance-partner-credit-limit')
// SharedOptionCards hides the native radio input with `sr-only` inside its visible card `<label>`, so click the label.
const chooseOption = (root: Locator, label: string | RegExp) => root.locator('label.liwan-option-card', { hasText: label }).click()

async function openCreditSettings(page: Page) {
  await openPage(page, '/settings/apps/finance?tab=compliance#credit-limits')
  await expect(settingsCard(page)).toBeVisible({ timeout: 15_000 })
  await expect(page.locator('#credit-limits')).toHaveCount(1)
}

async function openPartnerEditor(page: Page, query = '') {
  await openPage(page, `/finance/partners/1/credit-limit${query}`)
  await expect(editor(page)).toBeVisible({ timeout: 15_000 })
}

// --- Finance settings -------------------------------------------------------------------------------------------

test('a manager edits mode and default limit in one PATCH and a reload serves the saved values', async ({ page }) => {
  await openCreditSettings(page)
  const card = settingsCard(page)
  await expect(card.getByRole('radio', { name: /تحذير فقط/ })).toBeChecked()
  await expect(amountInput(page)).toHaveValue('7500')
  await expect(page.getByTestId('finance-credit-limit-scope-note')).toContainText('الإعداد يخص هذه الشركة فقط')
  const documentsNote = page.getByTestId('finance-credit-limit-documents-note')
  await expect(documentsNote).toContainText('لا يُمنع ترحيل فواتير العملاء أبدًا')
  await expect(documentsNote).toContainText('الإشعارات الدائنة غير مشمولة بفحص الائتمان')
  await expect(documentsNote).toContainText('لا يعدّل الإعداد المستندات القائمة')

  await chooseOption(card, /منع تأكيد الطلب/)
  await amountInput(page).fill('12000')
  await expect(saveBar(page)).toBeVisible()
  await saveButton(page).click()
  await expect(saveBar(page)).toBeHidden()
  expect(settingsPatches).toHaveLength(1)
  expect(settingsPatches[0]?.body).toEqual({
    credit_limit_mode: 'block',
    account_default_credit_limit: 12000,
    revision: 1,
    effective_source_revision: 1,
  })
  expect(settingsPatches[0]?.headers['x-liwan-expected-company-id']).toBe('1')

  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(settingsCard(page)).toBeVisible({ timeout: 15_000 })
  await expect(settingsCard(page).getByRole('radio', { name: /منع تأكيد الطلب/ })).toBeChecked()
  await expect(amountInput(page)).toHaveValue('12000')
  expect(settingsPatches).toHaveLength(1)
})

test('a manager stops counting uncollected cheques in the exposure with a one-key PATCH', async ({ page }) => {
  await openCreditSettings(page)
  const card = settingsCard(page)
  const openCheques = page.getByTestId('finance-credit-open-cheques')
  await expect(openCheques.getByRole('radio', { name: /احتسابها حتى يحصّلها البنك/ })).toBeChecked()
  await chooseOption(openCheques, /عدم احتسابها/)
  await expect(saveBar(page)).toBeVisible()
  await saveButton(page).click()
  await expect(saveBar(page)).toBeHidden()
  expect(settingsPatches).toHaveLength(1)
  expect(settingsPatches[0]?.body).toEqual({ credit_open_cheques: 'ignore', revision: 1, effective_source_revision: 1 })
  expect(settings.credit_open_cheques).toBe('ignore')
  await expect(card.getByTestId('finance-credit-open-cheques').getByRole('radio', { name: /عدم احتسابها/ })).toBeChecked()
})

test('a stale settings save keeps the draft, offers a reload and then shows the current values', async ({ page }) => {
  await openCreditSettings(page)
  const card = settingsCard(page)
  await chooseOption(card, /منع تأكيد الطلب/)
  await amountInput(page).fill('9000')
  rejectNextSettingsPatch = { status: 409, body: { code: 'conflict', message: 'the finance settings changed since they were read' } }
  await saveButton(page).click()
  await expect(card.getByRole('alert')).toContainText('غيّر شخص آخر هذه الإعدادات بعد فتحك الصفحة')
  // The draft is retained and the card asks to load the current values.
  await expect(card.getByRole('radio', { name: /منع تأكيد الطلب/ })).toBeChecked()
  await expect(amountInput(page)).toHaveValue('9000')
  const reload = card.getByRole('button', { name: 'تحميل القيم الحالية' })
  await expect(reload).toBeVisible()
  // The current values moved elsewhere in the meantime.
  settings = makeSettings({ credit_limit_mode: 'off', account_default_credit_limit: 8000, revision: 2 })
  await reload.click()
  await expect(card.getByRole('radio', { name: /إيقاف الفحص/ })).toBeChecked()
  await expect(amountInput(page)).toHaveValue('8000')
  await expect(card.getByRole('alert')).toHaveCount(0)
  await expect(saveBar(page)).toBeHidden()
})

test('a 422 on the default limit marks the field, focuses it and keeps the draft', async ({ page }) => {
  await openCreditSettings(page)
  await amountInput(page).fill('12000')
  rejectNextSettingsPatch = { status: 422, body: { code: 'invalid', field: 'account_default_credit_limit', message: 'server text' } }
  await saveButton(page).click()
  const defaultField = page.getByTestId('finance-credit-limit-default')
  await expect(defaultField.getByText('أدخل مبلغًا صحيحًا غير سالب بخانات العملة. استخدم 0 لعدم وجود حد أقصى.', { exact: true })).toBeVisible()
  await expect(amountInput(page)).toBeFocused()
  await expect(amountInput(page)).toHaveValue('12000')
  await expect(amountInput(page)).toHaveAttribute('aria-invalid', 'true')
  expect(settingsPatches).toHaveLength(1)
  await expect(page.getByText('تم حفظ التغييرات', { exact: true })).toHaveCount(0)
})

test('an empty or non-numeric default is refused before sending and focuses the amount field', async ({ page }) => {
  await openCreditSettings(page)
  await amountInput(page).fill('')
  await expect(saveBar(page)).toBeVisible()
  await saveButton(page).click()
  await expect(page.getByTestId('finance-credit-limit-default')).toContainText('أدخل مبلغًا؛ استخدم 0 لعدم وجود حد أقصى.')
  await expect(amountInput(page)).toBeFocused()
  await amountInput(page).fill('-5')
  await saveButton(page).click()
  await expect(page.getByTestId('finance-credit-limit-default')).toContainText('أدخل مبلغًا صحيحًا غير سالب بخانات العملة. استخدم 0 لعدم وجود حد أقصى.')
  expect(settingsPatches).toHaveLength(0)
})

test('the trading preset previews the credit-limit mode change and applies it with the section switches', async ({ page }) => {
  await openPage(page, '/settings/apps/finance?tab=settings')
  const presets = page.getByTestId('finance-presets')
  await expect(presets).toBeVisible({ timeout: 15_000 })
  await chooseOption(presets, /^تجارة/)
  const modeChange = page.getByTestId('finance-preset-change-credit_limit_mode')
  await expect(modeChange).toBeVisible()
  await expect(modeChange).toContainText('حدود الائتمان للعملاء')
  await expect(modeChange).toContainText('تحذير فقط')
  await expect(modeChange).toContainText('منع تأكيد الطلب')
  await expect(page.getByTestId('finance-preset-change-credit_limit_mode')).toHaveCount(1)

  const card = presets.locator('xpath=ancestor::form[1]')
  await card.getByRole('button', { name: 'تطبيق القالب' }).click()
  await page.getByTestId('inline-confirm-action').click()
  await expect.poll(() => settingsPatches.length).toBe(1)
  expect(settingsPatches[0]?.body).toMatchObject({
    credit_limit_mode: 'block',
    modules: { cheques: true, multi_currency: true },
    policy: { vendor_bill: { segregation: 'creator_cannot_post' } },
    revision: 1,
  })
  expect(settings.credit_limit_mode).toBe('block')
  await expect(page.getByTestId('finance-preset-preview')).toHaveCount(0)
  await chooseOption(presets, /^تجارة/)
  await expect(page.getByTestId('finance-preset-same')).toBeVisible()
})

test('a viewer reads the card disabled with a view-only badge and a removed save bar; the editor is read-only', async ({ page }) => {
  mode = 'viewer'
  await openCreditSettings(page)
  const card = settingsCard(page)
  await expect(card.getByText('عرض فقط', { exact: true })).toBeVisible()
  await expect(page.getByTestId('finance-credit-limit-readonly')).toContainText('تعديل حدود الائتمان يحتاج صلاحية إدارة إعداد المالية')
  await expect(amountInput(page)).toBeDisabled()
  await expect(card.getByRole('radio', { name: /تحذير فقط/ })).toBeDisabled()
  await expect(saveBar(page)).toBeHidden()

  await page.goto(`${origin}/finance/partners/1/credit-limit`, { waitUntil: 'domcontentloaded' })
  await expect(editor(page)).toBeVisible({ timeout: 15_000 })
  await expect(page.getByTestId('finance-partner-credit-limit-view-only')).toContainText('عرض فقط')
  await expect(editor(page).getByRole('radio', { name: /اتباع الحد الافتراضي/ })).toBeDisabled()
  await expect(page.getByTestId('finance-partner-credit-limit-save')).toHaveCount(0)
  await expect(page.getByTestId('finance-partner-credit-limit-form')).toContainText('SAR')
})

// --- Partner credit limit ---------------------------------------------------------------------------------------

test('the partner record shows the configured limit and its edit link; the editor saves a custom limit and keeps the list origin', async ({ page }) => {
  await openPage(page, '/finance/partners/1?returnTo=%2Ffinance%2Fpartners%3Fkind%3Dcustomer')
  await expect(partnerSection(page)).toBeVisible({ timeout: 15_000 })
  await expect(page.getByTestId('finance-partner-credit-limit-current')).toContainText('7,500.00')
  await expect(page.getByTestId('finance-partner-credit-limit-kind')).toHaveText('يتبع الحد الافتراضي للشركة')
  await expect(page.getByTestId('finance-partner-credit-limit-default')).toContainText('7,500.00')
  const editLink = page.getByTestId('finance-partner-credit-limit-edit')
  await expect(editLink).toHaveAttribute('href', /\/finance\/partners\/1\/credit-limit\?listOrigin=/)

  await editLink.click()
  await expect(editor(page)).toBeVisible()
  expect(page.url()).toContain('/finance/partners/1/credit-limit')
  expect(page.url()).toContain('listOrigin=')
  await expect(page.getByTestId('finance-partner-credit-limit-partner')).toHaveText(PARTNER.name)
  await expect(editor(page).getByRole('radio', { name: /اتباع الحد الافتراضي للشركة/ })).toBeChecked()
  await expect(editor(page).getByRole('radio', { name: /اتباع الحد الافتراضي للشركة/ })).toHaveAccessibleName(/7,500\.00 SAR/)

  await chooseOption(editor(page), /تحديد حد مخصص/)
  const amount = page.locator('[data-testid="finance-partner-credit-limit-amount"] input')
  await expect(amount).toHaveValue('7500')
  await amount.fill('12000')
  await page.getByTestId('finance-partner-credit-limit-save').click()
  await expect.poll(() => creditPatches.length).toBe(1)
  expect(creditPatches[0]?.body).toEqual({
    expected_credit_limit: 7500,
    expected_default_credit_limit: 7500,
    use_partner_credit_limit: true,
    credit_limit: 12000,
  })
  expect(creditPatches[0]?.headers['x-liwan-expected-company-id']).toBe('1')

  // Saving returns to the partner record with the list origin preserved, showing the new value.
  await expect(editor(page)).toHaveCount(0)
  await expect(page).toHaveURL(/\/finance\/partners\/1\?returnTo=%2Ffinance%2Fpartners%3Fkind%3Dcustomer|\/finance\/partners\/1\?returnTo=\/finance\/partners\?kind=customer/)
  await expect(page.getByTestId('finance-partner-credit-limit-current')).toContainText('12,000.00')
  await expect(page.getByTestId('finance-partner-credit-limit-kind')).toHaveText('حد مخصص')
})

test('the partner record shows the uncollected cheque amount as its own figure only while some count', async ({ page }) => {
  creditLimit = { ...creditLimit, open_cheque_amount: 2500 }
  await openPage(page, '/finance/partners/1')
  await expect(partnerSection(page)).toBeVisible({ timeout: 15_000 })
  const figure = page.getByTestId('finance-partner-credit-limit-open-cheques')
  await expect(figure).toContainText('2,500.00')
  await expect(page.getByTestId('finance-partner-credit-limit-open-cheques-hint')).toContainText('لم يحصّلها البنك بعد')
  creditLimit = { ...creditLimit, open_cheque_amount: 0 }
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(partnerSection(page)).toBeVisible({ timeout: 15_000 })
  await expect(figure).toHaveCount(0)
})

test('the editor resets a custom limit to the company default and can exempt with zero', async ({ page }) => {
  creditLimit = makeCreditLimit({ use_partner_credit_limit: true, credit_limit: 12000 })
  await openPartnerEditor(page)
  await expect(editor(page).getByRole('radio', { name: /تحديد حد مخصص/ })).toBeChecked()
  await expect(page.locator('[data-testid="finance-partner-credit-limit-amount"] input')).toHaveValue('12000')
  await chooseOption(editor(page), /اتباع الحد الافتراضي للشركة/)
  await page.getByTestId('finance-partner-credit-limit-save').click()
  await expect.poll(() => creditPatches.length).toBe(1)
  expect(creditPatches[0]?.body).toEqual({
    expected_credit_limit: 12000,
    expected_default_credit_limit: 7500,
    use_partner_credit_limit: false,
  })
  await expect(editor(page)).toHaveCount(0)
  await expect(page.getByTestId('finance-partner-credit-limit-kind')).toHaveText('يتبع الحد الافتراضي للشركة')
  await expect(page.getByTestId('finance-partner-credit-limit-current')).toContainText('7,500.00')

  // Zero against a positive default is a valid custom exemption.
  await page.getByTestId('finance-partner-credit-limit-edit').click()
  await chooseOption(editor(page), /تحديد حد مخصص/)
  const amount = page.locator('[data-testid="finance-partner-credit-limit-amount"] input')
  await amount.fill('0')
  await page.getByTestId('finance-partner-credit-limit-save').click()
  await expect.poll(() => creditPatches.length).toBe(2)
  expect(creditPatches[1]?.body).toEqual({
    expected_credit_limit: 7500,
    expected_default_credit_limit: 7500,
    use_partner_credit_limit: true,
    credit_limit: 0,
  })
  await expect(editor(page)).toHaveCount(0)
  await expect(page.getByTestId('finance-partner-credit-limit-kind')).toHaveText('حد مخصص')
  await expect(page.getByTestId('finance-partner-credit-limit-current')).toContainText('0.00')
})

test('a custom limit equal to the company default is refused at the field before sending', async ({ page }) => {
  await openPartnerEditor(page)
  await chooseOption(editor(page), /تحديد حد مخصص/)
  const amount = page.locator('[data-testid="finance-partner-credit-limit-amount"] input')
  await expect(amount).toHaveValue('7500')
  await page.getByTestId('finance-partner-credit-limit-save').click()
  await expect(page.getByTestId('finance-partner-credit-limit-amount')).toContainText('الحد المخصص يجب أن يختلف عن الحد الافتراضي للشركة')
  await expect(amount).toBeFocused()
  expect(creditPatches).toHaveLength(0)
})

test('a stale partner limit answers 409, keeps the draft, and reloading shows the current limit before saving', async ({ page }) => {
  await openPartnerEditor(page)
  await chooseOption(editor(page), /تحديد حد مخصص/)
  const amount = page.locator('[data-testid="finance-partner-credit-limit-amount"] input')
  await amount.fill('12000')
  // Another session changed the limit after this page was read.
  creditLimit = makeCreditLimit({ use_partner_credit_limit: true, credit_limit: 9000 })
  await page.getByTestId('finance-partner-credit-limit-save').click()
  const conflict = page.getByTestId('finance-partner-credit-limit-conflict')
  await expect(conflict).toBeVisible()
  await expect(conflict).toContainText('تغيّر حد الائتمان أو الحد الافتراضي منذ فتح الصفحة')
  await expect(editor(page).getByRole('radio', { name: /تحديد حد مخصص/ })).toBeChecked()
  await expect(amount).toHaveValue('12000')
  expect(creditPatches).toHaveLength(1)

  await page.getByTestId('finance-partner-credit-limit-reload').click()
  await expect(page.getByTestId('finance-partner-credit-limit-conflict')).toHaveCount(0)
  await expect(amount).toHaveValue('9000')
  await amount.fill('13000')
  await page.getByTestId('finance-partner-credit-limit-save').click()
  await expect.poll(() => creditPatches.length).toBe(2)
  expect(creditPatches[1]?.body).toEqual({
    expected_credit_limit: 9000,
    expected_default_credit_limit: 7500,
    use_partner_credit_limit: true,
    credit_limit: 13000,
  })
  await expect(editor(page)).toHaveCount(0)
  await expect(page.getByTestId('finance-partner-credit-limit-current')).toContainText('13,000.00')
})

test('a 422 on the custom amount shows under the field, focuses it and keeps the draft for a retry', async ({ page }) => {
  await openPartnerEditor(page)
  await chooseOption(editor(page), /تحديد حد مخصص/)
  const amount = page.locator('[data-testid="finance-partner-credit-limit-amount"] input')
  await amount.fill('14000')
  rejectNextCreditPatch = {
    status: 422,
    body: { code: 'invalid', field: 'credit_limit', message: 'credit_limit must differ from account_default_credit_limit; reset to default instead' },
  }
  await page.getByTestId('finance-partner-credit-limit-save').click()
  await expect(page.getByTestId('finance-partner-credit-limit-amount')).toContainText('المبلغ غير صالح. يجب أن يكون غير سالب، وبخانات العملة، ومختلفًا عن الحد الافتراضي للشركة.')
  await expect(amount).toBeFocused()
  await expect(amount).toHaveAttribute('aria-invalid', 'true')
  // The server's English text is never shown, the form stays on the page and the draft is kept.
  await expect(editor(page)).not.toContainText('credit_limit must differ')
  await expect(amount).toHaveValue('14000')
  expect(creditPatches).toHaveLength(1)

  await page.getByTestId('finance-partner-credit-limit-save').click()
  await expect.poll(() => creditPatches.length).toBe(2)
  expect(creditPatches[1]?.body).toEqual({
    expected_credit_limit: 7500,
    expected_default_credit_limit: 7500,
    use_partner_credit_limit: true,
    credit_limit: 14000,
  })
  await expect(editor(page)).toHaveCount(0)
  await expect(page.getByTestId('finance-partner-credit-limit-current')).toContainText('14,000.00')
})

test('a partner page without the finance setup read hides the section and a direct editor link is forbidden without a fetch', async ({ page }) => {
  mode = 'partnersOnly'
  await openPage(page, '/finance/partners/1')
  await expect(page.getByRole('heading', { level: 1 })).toContainText(PARTNER.name)
  await expect(page.getByTestId('finance-partner-credit-limit')).toHaveCount(0)
  await expect(page.getByTestId('finance-partner-credit-limit-edit')).toHaveCount(0)
  expect(creditLimitReads).toBe(0)

  await page.goto(`${origin}/finance/partners/1/credit-limit`, { waitUntil: 'domcontentloaded' })
  await expect(page.getByRole('heading', { level: 1, name: 'لا تملك صلاحية فتح هذه الصفحة' })).toBeVisible({ timeout: 15_000 })
  await expect(page.getByTestId('finance-partner-credit-limit-form')).toHaveCount(0)
  expect(creditLimitReads).toBe(0)
  expect(creditPatches).toHaveLength(0)
})

// --- Sales order ------------------------------------------------------------------------------------------------

test('warn mode confirms the order, shows the non-blocking status alert once, and clears it on navigation and reload', async ({ page }) => {
  confirmNext = { status: 200, warnings: ['credit_limit_exceeded'] }
  await openPage(page, '/sales/7')
  await expect(page.getByTestId('sales-confirm')).toBeVisible({ timeout: 15_000 })
  await expect(page.getByTestId('sales-credit-warning')).toHaveCount(0)
  await page.getByTestId('sales-confirm').click()
  const warning = page.getByTestId('sales-credit-warning')
  await expect(warning).toBeVisible()
  await expect(warning).toHaveAttribute('role', 'status')
  await expect(warning).toContainText('تم تأكيد الطلب مع تجاوز حد الائتمان')
  await expect(warning).toContainText('تحذير فقط')
  // No balances or server warning prose in the alert.
  await expect(warning).not.toContainText('115')
  await expect(warning).not.toContainText('7500')
  await expect(warning).not.toContainText('credit limit would be exceeded')
  await expect(page.getByTestId('sales-confirm')).toHaveCount(0)
  expect(confirmRequests).toHaveLength(1)

  // Moving to another record clears it even before the former record is read again.
  await page.goto(`${origin}/sales/8`, { waitUntil: 'domcontentloaded' })
  await expect(page.getByTestId('sales-confirm')).toBeVisible({ timeout: 15_000 })
  await expect(page.getByTestId('sales-credit-warning')).toHaveCount(0)
  // A reload of the confirmed order shows no warning: GET responses never carry action warnings.
  await page.goto(`${origin}/sales/7`, { waitUntil: 'domcontentloaded' })
  await expect(page.getByTestId('sales-lines-panel')).toBeVisible({ timeout: 15_000 })
  await expect(page.getByTestId('sales-credit-warning')).toHaveCount(0)
  expect(orders[7]?.state).toBe('confirmed')
})

test('block mode refuses confirmation with a translated error, keeps the draft editable, then confirms after remediation', async ({ page }) => {
  confirmNext = { status: 422, code: 'credit_limit_exceeded' }
  await openPage(page, '/sales/9')
  await expect(page.getByTestId('sales-confirm')).toBeVisible({ timeout: 15_000 })
  await page.getByTestId('sales-confirm').click()
  const failure = page.getByTestId('sales-action-error')
  await expect(failure).toBeVisible()
  await expect(failure).toHaveAttribute('role', 'alert')
  await expect(failure).toContainText('لم يُؤكَّد الطلب لأن حد الائتمان للعميل سيُتجاوز')
  await expect(failure).toContainText('بقي عرض السعر مسودة ويمكن تعديله')
  // The server's English prose and any balance are not shown.
  await expect(failure).not.toContainText('Order cannot be confirmed')
  await expect(failure).not.toContainText('115')
  await expect(failure).not.toContainText('7500')
  await expect(page.getByTestId('sales-credit-warning')).toHaveCount(0)
  // The quote stayed a draft and its edit action is still offered.
  await expect(page.getByTestId('sales-confirm')).toBeEnabled()
  await page.getByTestId('row-actions-menu').click()
  await expect(page.getByRole('menuitem', { name: 'تعديل', exact: true })).toBeVisible()
  await page.keyboard.press('Escape')
  expect(orders[9]?.state).toBe('draft')
  expect(confirmRequests).toHaveLength(1)

  // After the limit is remediated another attempt succeeds and the error clears without a warning.
  confirmNext = { status: 200, warnings: [] }
  await page.getByTestId('sales-confirm').click()
  await expect(page.getByTestId('sales-action-error')).toHaveCount(0)
  await expect(page.getByTestId('sales-confirm')).toHaveCount(0)
  await expect(page.getByTestId('sales-credit-warning')).toHaveCount(0)
  expect(orders[9]?.state).toBe('confirmed')
  expect(confirmRequests).toHaveLength(2)
})

// --- Customer invoices ------------------------------------------------------------------------------------------

test('posting a customer invoice warns only, shows the status alert after success and clears it on reload', async ({ page }) => {
  postNext = { status: 200, warnings: ['credit_limit_exceeded'] }
  await openPage(page, '/finance/sales/invoices/41')
  const post = page.getByTestId('finance-invoice-post')
  await expect(post).toBeVisible({ timeout: 15_000 })
  await expect(page.getByTestId('finance-invoice-credit-warning')).toHaveCount(0)
  await post.click()
  const warning = page.getByTestId('finance-invoice-credit-warning')
  await expect(warning).toBeVisible()
  await expect(warning).toHaveAttribute('role', 'status')
  await expect(warning).toContainText('تم ترحيل الفاتورة مع تجاوز حد الائتمان')
  await expect(warning).toContainText('تحذير غير مانع')
  await expect(page.getByTestId('finance-invoice-state')).toHaveText('مرحّل')
  await expect(page.getByTestId('finance-invoice-action-error')).toHaveCount(0)
  await expect(warning).not.toContainText('1150')
  await expect(warning).not.toContainText('7500')
  expect(postRequests).toEqual([41])

  // GET responses carry no warnings: a reload of the posted invoice shows the record without the alert.
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.getByTestId('finance-invoice-state')).toHaveText('مرحّل', { timeout: 15_000 })
  await expect(page.getByTestId('finance-invoice-credit-warning')).toHaveCount(0)
  expect(invoices[41]?.state).toBe('posted')
})

test('posting a credit note never shows a credit-limit warning', async ({ page }) => {
  postNext = { status: 200, warnings: [] }
  await openPage(page, '/finance/sales/credit-notes/42')
  const post = page.getByTestId('finance-invoice-post')
  await expect(post).toBeVisible({ timeout: 15_000 })
  await post.click()
  await expect(page.getByTestId('finance-invoice-state')).toHaveText('مرحّل')
  await expect(page.getByTestId('finance-invoice-credit-warning')).toHaveCount(0)
  await expect(page.getByTestId('finance-invoice-action-error')).toHaveCount(0)
  expect(postRequests).toEqual([42])
  expect(invoices[42]?.move_type).toBe('out_refund')
})

test('a failed invoice post shows its error without a credit warning, and a retry that posts warns', async ({ page }) => {
  postNext = { status: 422, code: 'invalid' }
  await openPage(page, '/finance/sales/invoices/41')
  const post = page.getByTestId('finance-invoice-post')
  await expect(post).toBeVisible({ timeout: 15_000 })
  await post.click()
  await expect(page.getByTestId('finance-invoice-action-error')).toBeVisible()
  await expect(page.getByTestId('finance-invoice-credit-warning')).toHaveCount(0)
  await expect(page.getByTestId('finance-invoice-state')).toHaveText('مسودة')
  expect(invoices[41]?.state).toBe('draft')

  postNext = { status: 200, warnings: ['credit_limit_exceeded'] }
  await post.click()
  await expect(page.getByTestId('finance-invoice-action-error')).toHaveCount(0)
  await expect(page.getByTestId('finance-invoice-credit-warning')).toBeVisible()
  await expect(page.getByTestId('finance-invoice-state')).toHaveText('مرحّل')
  expect(postRequests).toEqual([41, 41])
})

// --- Arabic RTL and English LTR at phone and desktop widths -----------------------------------------------------

for (const { locale, dir } of [{ locale: 'ar' as const, dir: 'rtl' }, { locale: 'en' as const, dir: 'ltr' }]) {
  for (const width of [390, 1440]) {
    test(`credit-limit surfaces fit without sideways scroll in ${locale} at ${width}px`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width, height: 900 })
      confirmNext = { status: 200, warnings: ['credit_limit_exceeded'] }
      await openPage(page, '/sales/7', locale)
      await expect(page.locator('html')).toHaveAttribute('dir', dir)
      await expect(page.getByTestId('sales-confirm')).toBeVisible({ timeout: 15_000 })
      await page.getByTestId('sales-confirm').click()
      await expect(page.getByTestId('sales-credit-warning')).toBeVisible()
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      await page.screenshot({ path: testInfo.outputPath(`sales-credit-warning.${locale}.${width}.png`), fullPage: true })

      await page.goto(`${origin}/finance/partners/1/credit-limit`, { waitUntil: 'domcontentloaded' })
      await expect(editor(page)).toBeVisible({ timeout: 15_000 })
      await expect(page.locator('html')).toHaveAttribute('dir', dir)
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      await page.screenshot({ path: testInfo.outputPath(`partner-credit-limit.${locale}.${width}.png`), fullPage: true })
    })
  }
}
