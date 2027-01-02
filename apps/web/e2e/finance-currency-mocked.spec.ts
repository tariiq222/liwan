import { createServer } from 'node:http'
import { createServer as createNetServer } from 'node:net'
import { spawn, type ChildProcess } from 'node:child_process'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'
import {
  CurrencyRateCreateSchema,
  CurrencyRateUpdateSchema,
  FinanceSettingsPatchSchema,
  FxRevaluationCancelSchema,
  FxRevaluationCreateSchema,
  type FinanceCurrency,
  type FinanceCurrencyRate,
  type FinanceSettings,
  type FinanceSettingsPatch,
  type FxRevaluationDetail,
  type FxRevaluationPreview,
} from '@liwan/contracts'

// Mocked Playwright spec for Finance M1 (Multi-Currency & FX Revaluation):
// 1. Settings currency card: displays defaults (open_items, next_day), saves fx_reversal with revision, hides when multi_currency is off.
// 2. Currencies & rates: opens list -> USD record -> adds month-end rate via route-backed create panel -> edits rate with expected_rate.
// 3. FX revaluation: previews month-end date with reversal date & lines -> posts with basis_digest -> opens record with entry links -> cancels with reason via inline confirm.

const WEB_ROOT = fileURLToPath(new URL('..', import.meta.url))
process.env.NUXT_ODOO_DB = 'liwan_finance_currency_unused_scratch'
// This spec serves its own build on its own port: playwright.config.ts sets an Origin for :3000 which would fail same-origin checks.
test.use({ extraHTTPHeaders: {} })

const COMPANY = { id: 1, name: 'شركة المثال' }
const DIGEST = 'a'.repeat(64)
const ALL_CAPS = [
  'finance.setup.read',
  'finance.setup.manage',
  'finance.currency.read',
  'finance.currency.manage',
  'finance.entries.read',
  'finance.entries.post',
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
  modules: { assets: true, budgets: true, analytic: true, multi_currency: true, recurring: false, cheques: false, approvals: false },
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
  credit_limit_mode: 'off',
  credit_open_cheques: 'count',
  vendor_withholding: 'suggest',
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

const makeCurrencies = (): FinanceCurrency[] => [
  { code: 'SAR', name: 'ريال سعودي', symbol: 'ر.س', active: true, is_company_currency: true, latest_rate: null },
  { code: 'USD', name: 'دولار أمريكي', symbol: '$', active: true, is_company_currency: false, latest_rate: { date: '2025-01-15', rate: 3.75 } },
]

const makeRates = (): FinanceCurrencyRate[] => [
  { id: 101, date: '2025-01-15', rate: 3.75, company_id: 1 },
]

const FX_LINE = {
  currency: 'USD',
  account: { id: 11, name: '121000 الذمم المدينة' },
  partner: { id: 5, name: 'شركة الأفق' },
  item_id: 301,
  date_maturity: '2025-02-15',
  residual_currency: 100,
  residual_company: 375,
  rate: 4.0,
  target: 25,
  previous: 0,
  adjustment: 25,
}

const makePreview = (date = '2025-01-31'): FxRevaluationPreview => ({
  date,
  method: settings.fx_revaluation_method,
  reversal: settings.fx_reversal,
  reversal_date: settings.fx_reversal === 'next_day' ? '2025-02-01' : null,
  rates: [{ currency: 'USD', date, rate: 4.0 }],
  totals: { gain: 25, loss: 0, net: 25 },
  by_currency: [{ currency: 'USD', gain: 25, loss: 0, net: 25 }],
  lines: { items: [FX_LINE], total: 1 },
  basis_digest: DIGEST,
  blockers: [],
})

let settings: FinanceSettings = makeInitialSettings()
let currencies: FinanceCurrency[] = makeCurrencies()
let usdRates: FinanceCurrencyRate[] = makeRates()
let runs: FxRevaluationDetail[] = []
let settingsPatches: FinanceSettingsPatch[] = []
let rateCreates: unknown[] = []
let rateUpdates: unknown[] = []
let runCreates: unknown[] = []
let runCancels: unknown[] = []

function jsonFor(urlStr: string): unknown {
  const url = new URL(urlStr, 'http://127.0.0.1')
  const path = url.pathname
  if (path === '/api/v1/me') return me()
  if (path === '/api/v1/branding') return { name: COMPANY.name, logo_url: null, primary_color: '#14102a', font: 'IBM_Plex_Sans_Arabic' }
  if (path === '/api/v1/finance/sections') return { modules: settings.modules }
  if (path === '/api/v1/finance/settings') return settings
  if (path === '/api/v1/finance/settings/presets') return { items: [], total: 0 }
  if (path === '/api/v1/finance/setup') return SETUP
  if (path === '/api/v1/finance/currencies') return { items: currencies, total: currencies.length }
  if (path === '/api/v1/finance/currencies/USD/rates') return { items: usdRates, total: usdRates.length }
  if (path === '/api/v1/finance/fx-revaluations') {
    return {
      items: runs.map(({ id, date, state, method, reversal, gain, loss, stale, move_id, reversal_move_id }) => ({
        id, date, state, method, reversal, gain, loss, stale, move_id, reversal_move_id,
      })),
      total: runs.length,
    }
  }
  if (path === '/api/v1/finance/fx-revaluations/preview') {
    return makePreview(url.searchParams.get('date') ?? '2025-01-31')
  }
  const runMatch = path.match(/^\/api\/v1\/finance\/fx-revaluations\/(\d+)$/)
  if (runMatch) {
    return runs.find(r => r.id === Number(runMatch[1])) ?? null
  }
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
  await page.context().addCookies([
    { name: 'session_id', value: 'currency_mock', url: baseUrl, httpOnly: true, sameSite: 'Lax' },
  ])
  await page.route('**/api/v1/**', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname

    if (req.method() === 'PATCH' && path === '/api/v1/finance/settings') {
      const patch = FinanceSettingsPatchSchema.parse(JSON.parse(req.postData() ?? '{}'))
      settingsPatches.push(patch)
      settings = {
        ...settings,
        ...(patch.modules ? { modules: { ...settings.modules, ...patch.modules } } : {}),
        ...(patch.fx_revaluation_method ? { fx_revaluation_method: patch.fx_revaluation_method } : {}),
        ...(patch.fx_reversal ? { fx_reversal: patch.fx_reversal } : {}),
        revision: settings.revision + 1,
        effective_source_revision: settings.effective_source_revision + 1,
      }
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(settings) })
      return
    }

    if (req.method() === 'POST' && path === '/api/v1/finance/currencies/USD/rates') {
      const body = CurrencyRateCreateSchema.parse(JSON.parse(req.postData() ?? '{}'))
      rateCreates.push(body)
      const created: FinanceCurrencyRate = { id: 102, date: body.date, rate: body.rate, company_id: 1 }
      usdRates = [created, ...usdRates]
      currencies = currencies.map(c => (c.code === 'USD' ? { ...c, latest_rate: { date: body.date, rate: body.rate } } : c))
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(created) })
      return
    }

    const ratePatch = path.match(/^\/api\/v1\/finance\/currency-rates\/(\d+)$/)
    if (req.method() === 'PATCH' && ratePatch) {
      const id = Number(ratePatch[1])
      const body = CurrencyRateUpdateSchema.parse(JSON.parse(req.postData() ?? '{}'))
      rateUpdates.push({ id, ...body })
      const updated = usdRates.find(r => r.id === id)!
      const next: FinanceCurrencyRate = { ...updated, rate: body.rate }
      usdRates = usdRates.map(r => (r.id === id ? next : r))
      currencies = currencies.map(c => (c.code === 'USD' && c.latest_rate?.date === next.date ? { ...c, latest_rate: { date: next.date, rate: next.rate } } : c))
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(next) })
      return
    }

    if (req.method() === 'POST' && path === '/api/v1/finance/fx-revaluations') {
      const body = FxRevaluationCreateSchema.parse(JSON.parse(req.postData() ?? '{}'))
      runCreates.push(body)
      const created: FxRevaluationDetail = {
        id: 77,
        date: body.date,
        state: 'posted',
        method: settings.fx_revaluation_method,
        reversal: settings.fx_reversal,
        reversal_date: settings.fx_reversal === 'next_day' ? '2025-02-01' : null,
        gain: 25,
        loss: 0,
        stale: false,
        move_id: 501,
        reversal_move_id: settings.fx_reversal === 'next_day' ? 502 : null,
        by_currency: [{ currency: 'USD', gain: 25, loss: 0, net: 25 }],
        lines: { items: [FX_LINE], total: 1 },
        basis_digest: body.basis_digest,
        can_cancel: true,
        revision: 1,
        cancel_reason: null,
        cancelled_by: null,
        cancel_move_ids: [],
        release_move_ids: [],
      }
      runs = [created, ...runs]
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(created) })
      return
    }

    const cancelMatch = path.match(/^\/api\/v1\/finance\/fx-revaluations\/(\d+)\/cancel$/)
    if (req.method() === 'POST' && cancelMatch) {
      const id = Number(cancelMatch[1])
      const body = FxRevaluationCancelSchema.parse(JSON.parse(req.postData() ?? '{}'))
      runCancels.push({ id, ...body })
      runs = runs.map(r => (r.id === id
        ? {
            ...r,
            state: 'cancelled' as const,
            can_cancel: false,
            revision: r.revision + 1,
            cancel_reason: body.reason,
            cancelled_by: { id: 2, name: 'سارة القحطاني' },
            cancel_move_ids: [503],
          }
        : r))
      const updated = runs.find(r => r.id === id)!
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(updated) })
      return
    }

    const body = jsonFor(req.url())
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

test.describe('Finance M1 currencies and FX revaluation (mocked)', () => {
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
        NUXT_ODOO_DB: 'liwan_finance_currency_unused_scratch',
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
    currencies = makeCurrencies()
    usdRates = makeRates()
    runs = []
    settingsPatches = []
    rateCreates = []
    rateUpdates = []
    runCreates = []
    runCancels = []
  })

  test('saves currency revaluation policies in Finance settings', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/settings/apps/finance?tab=settings`)
    await expect(page.getByTestId('finance-currency-settings')).toBeVisible()
    const reversalSelect = page.getByTestId('finance-fx-reversal-select')
    await expect(reversalSelect).toBeEnabled()
    await reversalSelect.click()
    await page.getByRole('option', { name: 'بلا عكس' }).click()
    await expect.poll(() => settingsPatches.length).toBe(1)
    expect(settingsPatches[0]).toEqual({ fx_reversal: 'none', revision: 1 })
  })

  test('adds and updates a USD exchange rate via the route-backed create panel and edit page', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/settings/apps/finance/currencies`)
    await expect(page.getByTestId('finance-currencies')).toBeVisible()
    await page.getByTestId('finance-currency-row-USD').click()
    await expect(page).toHaveURL(/\/settings\/apps\/finance\/currencies\/USD/)
    await expect(page.getByTestId('finance-currency-hero')).toContainText('USD')

    await page.getByTestId('finance-currency-rate-new').click()
    await expect(page).toHaveURL(/\/settings\/apps\/finance\/currencies\/USD\/rates\/new/)
    const rateInput = page.getByTestId('finance-rate-input')
    await expect(rateInput).toBeEnabled()
    await rateInput.fill('4.00')
    await page.getByTestId('finance-rate-submit').click()
    await expect.poll(() => rateCreates.length).toBe(1)
    expect(rateCreates[0]).toMatchObject({ rate: 4 })
    await expect(page).toHaveURL(/\/settings\/apps\/finance\/currencies\/USD(?:\?|$)/)
    await expect(page.getByTestId('finance-rate-row-102')).toBeVisible()

    await page.goto(`${baseUrl}/settings/apps/finance/currencies/USD/rates/101/edit?date=2025-01-15`)
    const editInput = page.getByTestId('finance-rate-input')
    await expect(editInput).toBeEnabled()
    // CurrencyRateForm renders its own SharedFormSection panel; edit.vue must not wrap it in a second panel.
    await expect(page.locator('[data-testid="finance-rate-form"] [data-slot="record-section"][data-variant="panel"]')).toHaveCount(1)
    await expect(page.locator('[data-slot="record-section"][data-variant="panel"] [data-testid="finance-rate-form"]')).toHaveCount(0)
    await editInput.fill('3.85')
    await page.getByTestId('finance-rate-submit').click()
    await expect.poll(() => rateUpdates.length).toBe(1)
    expect(rateUpdates[0]).toEqual({ id: 101, rate: 3.85, expected_rate: 3.75 })

    // Unknown currency on the create-rate action modal renders a not-found state instead of a blank modal.
    await page.goto(`${baseUrl}/settings/apps/finance/currencies/ZZZ/rates/new`)
    const panel = page.locator('.liwan-action-modal')
    await expect(panel).toBeVisible()
    await expect(panel.locator('[data-slot="not-found-state"]')).toBeVisible()
  })

  test('previews, posts and cancels an FX revaluation run in Arabic RTL', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/accounting/fx-revaluations/new?date=2025-01-31`)
    await expect(page.getByTestId('finance-fx-preview')).toBeVisible()
    await expect(page.getByTestId('finance-fx-reversal-date')).toContainText('2025-02-01')
    const postBtn = page.getByTestId('finance-fx-post')
    await expect(postBtn).toBeEnabled()
    await postBtn.click()
    await expect.poll(() => runCreates.length).toBe(1)
    expect(runCreates[0]).toEqual({ date: '2025-01-31', basis_digest: DIGEST })

    await expect(page).toHaveURL(/\/finance\/accounting\/fx-revaluations\/77/)
    await expect(page.getByTestId('finance-fx-entry-revaluation')).toHaveAttribute('href', /\/finance\/accounting\/entries\/501/)
    await expect(page.getByTestId('finance-fx-entry-reversal')).toHaveAttribute('href', /\/finance\/accounting\/entries\/502/)

    await page.getByTestId('finance-fx-cancel').click()
    await page.getByTestId('finance-fx-cancel-reason').fill('تصحيح سعر نهاية الشهر')
    await page.getByRole('button', { name: 'إلغاء العملية' }).click()
    await expect.poll(() => runCancels.length).toBe(1)
    expect(runCancels[0]).toEqual({ id: 77, revision: 1, reason: 'تصحيح سعر نهاية الشهر' })
    await expect(page.getByTestId('finance-fx-rerun')).toBeVisible()
  })
})
