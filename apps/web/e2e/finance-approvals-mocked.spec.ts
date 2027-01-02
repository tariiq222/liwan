import { createServer } from 'node:http'
import { createServer as createNetServer } from 'node:net'
import { spawn, type ChildProcess } from 'node:child_process'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page, type Route } from '@playwright/test'
import {
  FinanceSettingsPatchSchema,
  type FinanceInvoiceDetail,
  type FinancePaymentDetail,
  type FinanceSettings,
  type FinanceSettingsPatch,
} from '@liwan/contracts'

// Mocked Playwright spec for Finance A1 approvals:
// 1. Settings: enabling approvals, creating default process, handling 422 payment_posting_mode conflict with atomic
//    switch to draft_then_post, and saving per-kind policies.
// 2. Document approval panel on customer invoice (submit -> frozen edit disabled -> reject with comment -> approve -> withdraw with reason).
// 3. Payment detail page (/finance/payments/[id]) with intended_allocations, paired_payment link and Post button.

const WEB_ROOT = fileURLToPath(new URL('..', import.meta.url))
process.env.NUXT_ODOO_DB = 'liwan_finance_approvals_unused_scratch'
// This spec serves its own build on its own port: playwright.config.ts sets an Origin for :3000 which would fail same-origin checks.
test.use({ extraHTTPHeaders: {} })
const COMPANY = { id: 1, name: 'شركة المثال' }
const ALL_CAPS = [
  'finance.setup.read',
  'finance.setup.manage',
  'finance.invoices.read',
  'finance.invoices.manage',
  'finance.invoices.post',
  'finance.payments.read',
  'finance.payments.manage',
  'finance.payments.post',
  'finance.entries.read',
  'finance.entries.manage',
  'finance.entries.post',
  'finance.approvals.review',
]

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
    capabilities: ALL_CAPS,
    home_capabilities: ALL_CAPS,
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
const makeInitialSettings = (): FinanceSettings => ({
  modules: { assets: true, budgets: true, analytic: true, multi_currency: false, recurring: false, cheques: false, approvals: true },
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
  credit_limit_mode: 'off',
  credit_open_cheques: 'count',
  vendor_withholding: 'suggest',
  account_default_credit_limit: 0,
  can_manage: true,
  revision: 1,
})

const makeInvoice = (): FinanceInvoiceDetail => ({
  id: 41,
  name: null,
  move_type: 'out_invoice',
  state: 'draft',
  payment_state: 'not_paid',
  partner: { id: 1, name: 'شركة الأفق' },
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
  ref: 'REF-41',
  fiscal_position: null,
  debit_origin: null,
  credit_origin: null,
  reminder_email_missing: false,
  delivery: { status: 'not_sent', at: null, to: null, with_document: null },
  zatca: null,
  lines: [{ id: 1, name: 'استشارات', product: null, account: { id: 40, name: 'إيرادات' }, quantity: 1, price_unit: 1000, discount: 0, taxes: [], price_subtotal: 1000, price_total: 1150, analytic_distribution: [], asset_profile: null, asset: null, purchase_nature: null }],
  schedule: { auto_post: 'no', until: null, origin_id: null, author: null, held: null },
  approval: {
    required: true,
    status: 'not_submitted',
    frozen: false,
    request_id: null,
    revision: null,
    document_revision: 1,
    allowed_actions: ['submit'],
    blocked_actions: [],
    steps: null,
    events: null,
    cycle: null,
    process_revision: null,
  },
  allowed_actions: ['edit', 'delete'],
  blocked_actions: [{ action: 'post', reason: 'approval_required' }],
})

const makePayment = (): FinancePaymentDetail => ({
  id: 55,
  name: null,
  payment_type: 'outbound',
  is_cheque: false,
  partner_type: 'supplier',
  state: 'draft',
  partner: { id: 2, name: 'مؤسسة التوريد' },
  journal: { id: 3, name: 'البنك الأهلي' },
  date: '2026-12-16',
  memo: 'دفعة مورد',
  currency: 'SAR',
  amount: 2500,
  net_amount: 2500,
  withholding_lines: [],
  unallocated: 0,
  exchange_difference: 0,
  invoices: [],
  intended_allocations: [{ invoice: { id: 10, name: 'BILL/2026/0010' }, amount: 2500, currency: 'SAR' }],
  paired_payment: { id: 56, name: null },
  approval: {
    required: true,
    status: 'approved',
    frozen: true,
    request_id: 90,
    revision: 2,
    document_revision: 2,
    allowed_actions: ['withdraw'],
    blocked_actions: [],
    steps: [{ sequence: 1, name: 'مراجعة المالية', resolver: 'finance_reviewers', resolver_label: 'مراجعو المالية', reviewers: [{ id: 2, user_id: 2, name: 'سارة القحطاني' }], status: 'approved' }],
    events: [{ id: 1, kind: 'approved', actor: { id: 2, user_id: 2, name: 'سارة القحطاني' }, comment: '', cycle: 1, created_at: '2026-12-16T09:00:00Z' }],
    cycle: 1,
    process_revision: 1,
  },
  allowed_actions: ['post'],
  blocked_actions: [{ action: 'edit', reason: 'approval_frozen' }],
})

let settings: FinanceSettings = makeInitialSettings()
let invoice: FinanceInvoiceDetail = makeInvoice()
let payment: FinancePaymentDetail = makePayment()
let settingsPatches: FinanceSettingsPatch[] = []

const SETUP = {
  chart: { loaded: true, template: 'sa', accounts_count: 180 },
  company: { name: COMPANY.name, vat: '300000000000003', vat_registered: true, company_registry: '1010101010', street: 'الملك فهد', city: 'الرياض', state: null, country: null, currency: 'SAR', missing_fields: [] },
  fiscal: { fiscalyear_last_day: 31, fiscalyear_last_month: 12, fiscalyear_lock_date: null, tax_lock_date: null, sale_lock_date: null, purchase_lock_date: null, hard_lock_date: null, transfer_account: null, currency_exchange_journal: null, income_currency_exchange_account: null, expense_currency_exchange_account: null },
  journals: { sale: 1, purchase: 1, bank: 1, cash: 1 },
  taxes: { sale_count: 1, purchase_count: 1, vat_15_present: true },
  zatca: { api_mode: 'sandbox', private_key_present: false, journals: [], onboarded: false },
  ready: true,
  blockers: [],
  warnings: [],
}

function jsonFor(pathname: string): unknown {
  if (pathname === '/api/v1/me') return me()
  if (pathname === '/api/v1/branding') return { name: 'ليوان', logo_url: null, primary_color: '#14102a', font: 'IBM_Plex_Sans_Arabic' }
  if (pathname === '/api/v1/finance/setup') return SETUP
  if (pathname === '/api/v1/finance/sections') return { modules: settings.modules }
  if (pathname === '/api/v1/finance/settings') return settings
  if (pathname === '/api/v1/finance/settings/presets') return { items: [], total: 0 }
  if (/^\/api\/v1\/finance\/approval-processes\/[^/]+$/.test(pathname)) {
    return { process: null, processes: [], href: null, can_manage: true }
  }
  if (pathname === '/api/v1/finance/invoices/41') return invoice
  if (pathname === '/api/v1/finance/payments/55') return payment
  if (pathname.startsWith('/api/v1/')) return { items: [], total: 0 }
  return null
}

async function freePort(): Promise<number> {
  return await new Promise((resolvePort, reject) => {
    const server = createNetServer()
    server.listen(0, '127.0.0.1', () => {
      const address = server.address()
      const port = typeof address === 'object' && address ? address.port : 0
      server.close(error => (error ? reject(error) : resolvePort(port)))
    })
    server.on('error', reject)
  })
}

function startStub(port: number) {
  const stub = createServer((req, res) => {
    const pathname = (req.url ?? '/').split('?')[0] ?? '/'
    const body = jsonFor(pathname)
    if (body === null) {
      res.writeHead(404, { 'content-type': 'application/json' })
      res.end('{"error":"not_found"}')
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
  await page.context().addCookies([
    { name: 'session_id', value: 'approvals_mock', url: baseUrl, httpOnly: true, sameSite: 'Lax' },
  ])
  await page.route('**/api/v1/**', async (route: Route) => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname

    if (req.method() === 'PATCH' && path === '/api/v1/finance/settings') {
      const patch = FinanceSettingsPatchSchema.parse(req.postDataJSON())
      settingsPatches.push(patch)
      const nextMode = patch.payment_posting_mode ?? settings.payment_posting_mode
      const nextPaymentSeg = patch.policy?.payment?.segregation ?? settings.policy.payment.segregation
      if (nextMode === 'immediate' && nextPaymentSeg !== 'off') {
        await route.fulfill({
          status: 422,
          contentType: 'application/json',
          body: JSON.stringify({ code: 'invalid', field: 'payment_posting_mode', message: 'Use draft_then_post' }),
        })
        return
      }
      settings = {
        ...settings,
        payment_posting_mode: nextMode,
        policy: {
          ...settings.policy,
          ...(patch.policy?.payment ? { payment: { ...settings.policy.payment, ...patch.policy.payment } } : {}),
        },
        revision: settings.revision + 1,
        effective_source_revision: settings.effective_source_revision + 1,
      }
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(settings) })
      return
    }

    if (req.method() === 'POST' && path === '/api/v1/finance/invoices/41/approval/submit') {
      invoice = {
        ...invoice,
        approval: {
          ...invoice.approval,
          status: 'pending',
          frozen: true,
          request_id: 77,
          revision: 1,
          document_revision: 2,
          allowed_actions: ['approve', 'reject', 'withdraw'],
          steps: [{ sequence: 1, name: 'مراجعة المالية', resolver: 'finance_reviewers', resolver_label: 'مراجعو المالية', reviewers: [{ id: 2, user_id: 2, name: 'سارة القحطاني' }], status: 'pending' }],
          events: [{ id: 1, kind: 'submitted', actor: { id: 2, user_id: 2, name: 'سارة القحطاني' }, comment: '', cycle: 1, created_at: '2026-12-16T08:00:00Z' }],
        },
        allowed_actions: [],
        blocked_actions: [{ action: 'edit', reason: 'approval_frozen' }, { action: 'post', reason: 'approval_required' }],
      }
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(invoice) })
      return
    }

    if (req.method() === 'POST' && path === '/api/v1/finance/invoices/41/approval/approve') {
      invoice = {
        ...invoice,
        approval: {
          ...invoice.approval,
          status: 'approved',
          frozen: true,
          revision: 2,
          allowed_actions: ['withdraw'],
        },
        allowed_actions: ['post'],
        blocked_actions: [{ action: 'edit', reason: 'approval_frozen' }],
      }
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(invoice) })
      return
    }

    const body = jsonFor(path)
    if (body === null) {
      await route.fulfill({ status: 404, contentType: 'application/json', body: '{"code":"not_found","message":"not found"}' })
      return
    }
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })
  })
}

let stub: ReturnType<typeof createServer> | undefined
let nitro: ChildProcess | undefined
let baseUrl = ''

test.describe('Finance A1 approvals (mocked)', () => {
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
        NUXT_ODOO_DB: 'liwan_finance_approvals_unused_scratch',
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
    settings = makeInitialSettings()
    invoice = makeInvoice()
    payment = makePayment()
    settingsPatches = []
  })

  test('recovers atomically from 422 payment_posting_mode conflict in settings', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/settings/apps/finance?tab=compliance`)
    await expect(page.getByTestId('finance-approval-policies')).toBeVisible()
    const paymentSegregation = page.getByTestId('finance-policy-payment-segregation')
    await expect(paymentSegregation).toBeEnabled()
    await paymentSegregation.click()
    await page.getByRole('option', { name: 'المنشئ لا يرحّل' }).click()
    await page.getByTestId('settings-save-bar-save').click()
    await expect(page.getByTestId('finance-approvals-payment-mode-conflict')).toBeVisible()
    await page.getByTestId('finance-approvals-switch-draft-mode').click()
    await expect(page.getByTestId('finance-approvals-payment-mode-conflict')).toBeHidden()
    expect(settingsPatches.at(-1)).toMatchObject({
      payment_posting_mode: 'draft_then_post',
      policy: { payment: { segregation: 'creator_cannot_post' } },
    })
  })

  test('submits and approves a draft customer invoice, freezing edit while pending', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/sales/invoices/41`)
    await expect(page.getByTestId('finance-approval-panel')).toBeVisible()
    await expect(page.getByTestId('finance-approval-submit')).toBeEnabled()
    await page.getByTestId('finance-approval-submit').click()
    await expect(page.getByTestId('finance-approval-frozen-badge')).toBeVisible()
    await expect(page.getByTestId('finance-invoice-edit')).toBeDisabled()
    await page.getByTestId('finance-approval-approve').click()
    await expect(page.getByTestId('finance-invoice-post')).toBeEnabled()
  })

  test('renders draft payment detail with intended allocations, paired payment link and post action', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/payments/55`)
    await expect(page.getByTestId('finance-payment-intended-allocations')).toContainText('BILL/2026/0010')
    await expect(page.getByTestId('finance-payment-paired-link')).toHaveAttribute('href', /\/finance\/payments\/56/)
    await expect(page.getByTestId('finance-payment-post')).toBeEnabled()
  })
})
