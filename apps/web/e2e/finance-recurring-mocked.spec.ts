import { createServer } from 'node:http'
import { createServer as createNetServer } from 'node:net'
import { spawn, type ChildProcess } from 'node:child_process'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page, type Route } from '@playwright/test'
import {
  FinanceEntryTemplatePatchSchema,
  FinanceScheduleInputSchema,
  FinanceSettingsPatchSchema,
  FinanceTemplateEntryCreateSchema,
  type FinanceEntryTemplateDetail,
  type FinanceInvoiceDetail,
  type FinanceSettings,
  type FinanceSettingsPatch,
  type JournalEntryDetail,
} from '@liwan/contracts'

// Mocked Playwright spec for Finance R1 (Recurring Entries & Schedules):
// 1. Settings: changing recurring_on_lock to next_open_day and confirming recurring disable while scheduled documents exist.
// 2. Recurring entry templates: list -> detail -> edit -> generate draft entry with optional schedule -> lands on scheduled entry.
// 3. Journal entry schedule lifecycle: list filter (held), held banner with reason + next step, dedicated schedule page, inline-confirmed stop.
// 4. Customer invoice & vendor bill schedule summary & schedule page.

const WEB_ROOT = fileURLToPath(new URL('..', import.meta.url))
process.env.NUXT_ODOO_DB = 'liwan_finance_recurring_unused_scratch'
test.use({ extraHTTPHeaders: {} })

const COMPANY = { id: 1, name: 'شركة المثال' }
const ALL_CAPS = [
  'finance.setup.read',
  'finance.setup.manage',
  'finance.invoices.read',
  'finance.invoices.manage',
  'finance.invoices.post',
  'finance.entries.read',
  'finance.entries.manage',
  'finance.entries.post',
  'finance.accounts.read',
  'finance.journals.read',
  'finance.partners.read',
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
const NO_APPROVAL_SUMMARY = { required: false, status: 'not_required' as const, frozen: false, request_id: null, revision: null, document_revision: 0, allowed_actions: [], blocked_actions: [] }
const NO_APPROVAL_DETAIL = { ...NO_APPROVAL_SUMMARY, steps: null, events: null, cycle: null, process_revision: null }
const NO_SCHEDULE = { auto_post: 'no' as const, until: null, origin_id: null, author: null, held: null }

const makeInitialSettings = (): FinanceSettings => ({
  modules: { assets: true, budgets: true, analytic: true, multi_currency: false, recurring: true, cheques: false, approvals: false },
  cheques_postdated: 'off',
  payment_reminders_enabled: false,
  payment_reminder_offsets: [-3, 0, 7],
  statement_locked_lines: 'refuse_file',
  auto_match_scope: 'certain_only',
  locked_depreciation: 'carry_forward',
  locked_bill_date: 'first_open_period',
  recurring_on_lock: 'refuse_notify',
  scheduled_document_count: 2,
  fx_revaluation_method: 'open_items',
  fx_reversal: 'next_day',
  credit_limit_mode: 'off', credit_open_cheques: 'count', vendor_withholding: 'suggest',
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

const makeTemplate = (): FinanceEntryTemplateDetail => ({
  id: 1,
  name: 'إيجار المقر الشهري',
  journal: { id: 2, name: 'عمليات متنوعة' },
  ref: 'RENT',
  lines: [
    {
      id: 101,
      sequence: 1,
      name: 'مصروف الإيجار',
      account: { id: 501, name: '510100 مصروف إيجار المكاتب' },
      partner: null,
      analytic_distribution: [],
      direction: 'debit',
      kind: 'input',
      formula: null,
    },
    {
      id: 102,
      sequence: 2,
      name: 'ذمم إيجار مستحقة',
      account: { id: 201, name: '210200 مصاريف مستحقة' },
      partner: null,
      analytic_distribution: [],
      direction: 'credit',
      kind: 'computed',
      formula: 'L1',
    },
  ],
})

const makeEntries = (): Record<number, JournalEntryDetail> => ({
  41: {
    id: 41,
    name: null,
    state: 'draft',
    date: '2027-01-31',
    ref: 'RENT-JAN',
    journal: { id: 2, name: 'عمليات متنوعة' },
    currency: 'SAR',
    amount_total: 12000,
    schedule: { auto_post: 'monthly', until: '2027-12-31', origin_id: 41, author: { id: 2, name: 'سارة القحطاني' }, held: null },
    approval: NO_APPROVAL_DETAIL,
    allowed_actions: ['edit', 'delete', 'post', 'schedule', 'unschedule'],
    blocked_actions: [],
    lines: [
      { id: 1, account: { id: 501, name: '510100 مصروف إيجار المكاتب' }, partner: null, name: 'مصروف الإيجار', debit: 12000, credit: 0, analytic_distribution: [] },
      { id: 2, account: { id: 201, name: '210200 مصاريف مستحقة' }, partner: null, name: 'ذمم إيجار مستحقة', debit: 0, credit: 12000, analytic_distribution: [] },
    ],
  },
  42: {
    id: 42,
    name: null,
    state: 'draft',
    date: '2026-11-30',
    ref: 'RENT-NOV',
    journal: { id: 2, name: 'عمليات متنوعة' },
    currency: 'SAR',
    amount_total: 12000,
    schedule: { auto_post: 'monthly', until: '2027-06-30', origin_id: 14, author: { id: 2, name: 'سارة القحطاني' }, held: { reason: 'period_locked' } },
    approval: NO_APPROVAL_DETAIL,
    allowed_actions: ['edit', 'delete', 'post', 'schedule', 'unschedule'],
    blocked_actions: [],
    lines: [
      { id: 3, account: { id: 501, name: '510100 مصروف إيجار المكاتب' }, partner: null, name: 'مصروف الإيجار', debit: 12000, credit: 0, analytic_distribution: [] },
      { id: 4, account: { id: 201, name: '210200 مصاريف مستحقة' }, partner: null, name: 'ذمم إيجار مستحقة', debit: 0, credit: 12000, analytic_distribution: [] },
    ],
  },
})

const makeBaseInvoices = (): Record<number, FinanceInvoiceDetail> => ({
  51: {
    id: 51,
    name: null,
    move_type: 'out_invoice',
    state: 'draft',
    payment_state: 'not_paid',
    partner: { id: 1, name: 'شركة الأفق' },
    journal: { id: 1, name: 'المبيعات' },
    date: '2027-01-15',
    invoice_date: '2027-01-10',
    invoice_date_due: '2027-02-15',
    payment_term: null,
    currency: 'SAR',
    amount_untaxed: 1000,
    amount_tax: 150,
    amount_total: 1150,
    amount_residual: 1150,
    zatca_environment: null,
    ref: 'SUB-01',
    fiscal_position: null,
    debit_origin: null,
    credit_origin: null,
    reminder_email_missing: false,
    delivery: { status: 'not_sent', at: null, to: null, with_document: null },
    zatca: null,
    schedule: { auto_post: 'monthly', until: null, origin_id: 51, author: { id: 2, name: 'سارة القحطاني' }, held: null },
    approval: NO_APPROVAL_DETAIL,
    allowed_actions: ['edit', 'delete', 'post', 'schedule', 'unschedule'],
    blocked_actions: [],
    lines: [{ id: 1, name: 'اشتراك شهري', product: null, account: { id: 40, name: 'إيرادات' }, quantity: 1, price_unit: 1000, discount: 0, taxes: [], price_subtotal: 1000, price_total: 1150, analytic_distribution: [], asset_profile: null, asset: null, purchase_nature: null }],
  },
  61: {
    id: 61,
    name: null,
    move_type: 'in_invoice',
    state: 'draft',
    payment_state: 'not_paid',
    partner: { id: 2, name: 'شركة العقارات' },
    journal: { id: 3, name: 'المشتريات' },
    date: '2027-01-15',
    invoice_date: '2027-01-10',
    invoice_date_due: '2027-02-15',
    payment_term: null,
    currency: 'SAR',
    amount_untaxed: 5000,
    amount_tax: 750,
    amount_total: 5750,
    amount_residual: 5750,
    zatca_environment: null,
    ref: '',
    fiscal_position: null,
    debit_origin: null,
    credit_origin: null,
    reminder_email_missing: false,
    delivery: { status: 'not_sent', at: null, to: null, with_document: null },
    zatca: null,
    schedule: { auto_post: 'monthly', until: null, origin_id: 61, author: { id: 2, name: 'سارة القحطاني' }, held: { reason: 'supplier_invoice_required' } },
    approval: NO_APPROVAL_DETAIL,
    allowed_actions: ['edit', 'delete', 'post', 'schedule', 'unschedule'],
    blocked_actions: [],
    lines: [{ id: 2, name: 'إيجار شهري', product: null, account: { id: 501, name: 'مصروف الإيجار' }, quantity: 1, price_unit: 5000, discount: 0, taxes: [], price_subtotal: 5000, price_total: 5750, analytic_distribution: [], asset_profile: null, asset: null, purchase_nature: null }],
  },
})

// The two withholding hold reasons of a scheduled vendor bill, on the same draft bill as the supplier-invoice hold.
const makeInvoices = (): Record<number, FinanceInvoiceDetail> => {
  const base = makeBaseInvoices()
  const held = (id: number, reason: 'withholding_invalid' | 'withholding_required'): FinanceInvoiceDetail => ({ ...base[61]!, id, schedule: { ...base[61]!.schedule, origin_id: id, held: { reason } } })
  return { ...base, 62: held(62, 'withholding_invalid'), 63: held(63, 'withholding_required') }
}

const SETUP = {
  chart: { loaded: true, template: 'sa', accounts_count: 180 },
  company: { name: COMPANY.name, vat: '300000000000003', vat_registered: true, company_registry: '1010101010', street: 'الملك فهد', city: 'الرياض', state: null, country: null, currency: 'SAR', missing_fields: [] },
  fiscal: { fiscalyear_last_day: 31, fiscalyear_last_month: 12, fiscalyear_lock_date: null, tax_lock_date: null, sale_lock_date: null, purchase_lock_date: null, hard_lock_date: null, transfer_account: null },
  journals: { sale: 1, purchase: 1, bank: 1, cash: 1 },
  taxes: { sale_count: 1, purchase_count: 1, vat_15_present: true },
  zatca: { api_mode: 'sandbox', private_key_present: false, journals: [], onboarded: false },
  ready: true,
  blockers: [],
  warnings: [],
}

let settings: FinanceSettings = makeInitialSettings()
let template: FinanceEntryTemplateDetail = makeTemplate()
let entries: Record<number, JournalEntryDetail> = makeEntries()
let invoices: Record<number, FinanceInvoiceDetail> = makeInvoices()
let settingsPatches: FinanceSettingsPatch[] = []
let generateHeaders: Record<string, string> = {}

function entrySummary(item: JournalEntryDetail) {
  const { lines: _l, allowed_actions: _a, blocked_actions: _b, ...rest } = item
  return { ...rest, approval: NO_APPROVAL_SUMMARY }
}

function invoiceSummary(item: FinanceInvoiceDetail) {
  const { lines: _l, ref: _r, fiscal_position: _f, debit_origin: _d, credit_origin: _c, reminder_email_missing: _reminder, delivery: _delivery, zatca: _z, allowed_actions: _a, blocked_actions: _b, ...rest } = item
  return { ...rest, approval: NO_APPROVAL_SUMMARY }
}

function jsonFor(pathname: string, searchParams: URLSearchParams): unknown {
  if (pathname === '/api/v1/me') return me()
  if (pathname === '/api/v1/branding') return { name: 'ليوان', logo_url: null, primary_color: '#14102a', font: 'IBM_Plex_Sans_Arabic' }
  if (pathname === '/api/v1/finance/setup') return SETUP
  if (pathname === '/api/v1/finance/sections') return { modules: settings.modules }
  if (pathname === '/api/v1/finance/settings') return settings
  if (pathname === '/api/v1/finance/settings/presets') return { items: [], total: 0 }
  if (pathname === '/api/v1/finance/journals') {
    return { items: [{ id: 2, name: 'عمليات متنوعة', code: 'MISC', type: 'general', active: true, default_account: null }], total: 1 }
  }
  if (pathname === '/api/v1/finance/accounts') {
    return {
      items: [
        { id: 501, code: '510100', name: 'مصروف إيجار المكاتب', account_type: 'expense', reconcile: false, active: true, used: false },
        { id: 201, code: '210200', name: 'مصاريف مستحقة', account_type: 'liability_current', reconcile: true, active: true, used: false },
      ],
      total: 2,
    }
  }
  if (pathname === '/api/v1/finance/entry-templates') {
    return { items: [{ id: template.id, name: template.name, journal: template.journal, ref: template.ref }], total: 1 }
  }
  if (pathname === `/api/v1/finance/entry-templates/${template.id}`) return template
  if (pathname === '/api/v1/finance/entries/summary') {
    const all = Object.values(entries)
    return { total: all.length, draft: all.filter(item => item.state === 'draft').length, posted: 0, cancel: 0 }
  }
  if (pathname === '/api/v1/finance/entries') {
    const sched = searchParams.get('schedule')
    const filtered = Object.values(entries).filter(item => !sched || (sched === 'held' ? Boolean(item.schedule.held) : item.schedule.auto_post !== 'no'))
    return { items: filtered.map(entrySummary), total: filtered.length }
  }
  const entryMatch = /^\/api\/v1\/finance\/entries\/(\d+)$/.exec(pathname)
  if (entryMatch) return entries[Number(entryMatch[1])] ?? null
  if (pathname === '/api/v1/finance/invoices/summary') {
    const moveType = searchParams.get('move_type')
    const rows = Object.values(invoices).filter(item => !moveType || item.move_type === moveType)
    return { total: rows.length, draft: rows.length, posted: 0, cancel: 0 }
  }
  if (pathname === '/api/v1/finance/invoices') {
    const moveType = searchParams.get('move_type')
    const sched = searchParams.get('schedule')
    const rows = Object.values(invoices).filter(item => (!moveType || item.move_type === moveType)
      && (!sched || (sched === 'held' ? Boolean(item.schedule.held) : item.schedule.auto_post !== 'no')))
    return { items: rows.map(invoiceSummary), total: rows.length }
  }
  const invoiceMatch = /^\/api\/v1\/finance\/invoices\/(\d+)$/.exec(pathname)
  if (invoiceMatch) return invoices[Number(invoiceMatch[1])] ?? null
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
    const url = new URL(req.url ?? '/', `http://127.0.0.1:${port}`)
    const body = jsonFor(url.pathname, url.searchParams)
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
    { name: 'session_id', value: 'recurring_mock', url: baseUrl, httpOnly: true, sameSite: 'Lax' },
  ])
  await page.route('**/api/v1/**', async (route: Route) => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname

    if (req.method() === 'PATCH' && path === '/api/v1/finance/settings') {
      const patch = FinanceSettingsPatchSchema.parse(req.postDataJSON())
      settingsPatches.push(patch)
      settings = {
        ...settings,
        ...(patch.recurring_on_lock ? { recurring_on_lock: patch.recurring_on_lock } : {}),
        modules: { ...settings.modules, ...(patch.modules ?? {}) },
        revision: settings.revision + 1,
      }
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(settings) })
      return
    }

    if (req.method() === 'PATCH' && path === `/api/v1/finance/entry-templates/${template.id}`) {
      const patch = FinanceEntryTemplatePatchSchema.parse(req.postDataJSON())
      template = {
        ...template,
        ...(patch.name !== undefined ? { name: patch.name } : {}),
        ...(patch.ref !== undefined ? { ref: patch.ref } : {}),
      }
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(template) })
      return
    }

    if (req.method() === 'POST' && path === `/api/v1/finance/entry-templates/${template.id}/entries`) {
      const body = FinanceTemplateEntryCreateSchema.parse(req.postDataJSON())
      generateHeaders = req.headers()
      const amount = body.amounts[0]?.amount ?? 0
      const created: JournalEntryDetail = {
        id: 99,
        name: null,
        state: 'draft',
        date: body.date,
        ref: body.ref ?? template.ref,
        journal: template.journal,
        currency: 'SAR',
        amount_total: amount,
        schedule: body.schedule
          ? { auto_post: body.schedule.auto_post, until: body.schedule.until, origin_id: 99, author: { id: 2, name: 'سارة القحطاني' }, held: null }
          : NO_SCHEDULE,
        approval: NO_APPROVAL_DETAIL,
        allowed_actions: ['edit', 'delete', 'post', 'schedule', ...(body.schedule ? ['unschedule' as const] : [])],
        blocked_actions: [],
        lines: [
          { id: 901, account: template.lines[0]!.account, partner: null, name: template.lines[0]!.name, debit: amount, credit: 0, analytic_distribution: [] },
          { id: 902, account: template.lines[1]!.account, partner: null, name: template.lines[1]!.name, debit: 0, credit: amount, analytic_distribution: [] },
        ],
      }
      entries[99] = created
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(created) })
      return
    }

    const entrySchedule = /^\/api\/v1\/finance\/entries\/(\d+)\/schedule$/.exec(path)
    if (entrySchedule) {
      const id = Number(entrySchedule[1])
      const existing = entries[id]
      if (!existing) {
        await route.fulfill({ status: 404, contentType: 'application/json', body: '{"code":"not_found","message":"not found"}' })
        return
      }
      if (req.method() === 'PUT') {
        const input = FinanceScheduleInputSchema.parse(req.postDataJSON())
        entries[id] = {
          ...existing,
          schedule: { auto_post: input.auto_post, until: input.until, origin_id: existing.schedule.origin_id ?? id, author: { id: 2, name: 'سارة القحطاني' }, held: null },
          allowed_actions: ['edit', 'delete', 'post', 'schedule', 'unschedule'],
        }
        await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(entries[id]) })
        return
      }
      if (req.method() === 'DELETE') {
        entries[id] = {
          ...existing,
          schedule: NO_SCHEDULE,
          allowed_actions: ['edit', 'delete', 'post', 'schedule'],
        }
        await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(entries[id]) })
        return
      }
    }

    const invoiceSchedule = /^\/api\/v1\/finance\/invoices\/(\d+)\/schedule$/.exec(path)
    if (invoiceSchedule) {
      const id = Number(invoiceSchedule[1])
      const existing = invoices[id]
      if (!existing) {
        await route.fulfill({ status: 404, contentType: 'application/json', body: '{"code":"not_found","message":"not found"}' })
        return
      }
      if (req.method() === 'PUT') {
        const input = FinanceScheduleInputSchema.parse(req.postDataJSON())
        invoices[id] = {
          ...existing,
          schedule: { auto_post: input.auto_post, until: input.until, origin_id: existing.schedule.origin_id ?? id, author: { id: 2, name: 'سارة القحطاني' }, held: null },
          allowed_actions: ['edit', 'delete', 'post', 'schedule', 'unschedule'],
        }
        await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(invoices[id]) })
        return
      }
    }

    const body = jsonFor(path, url.searchParams)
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

test.describe('Finance R1 recurring entries & schedules (mocked)', () => {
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
        NUXT_ODOO_DB: 'liwan_finance_recurring_unused_scratch',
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
    template = makeTemplate()
    entries = makeEntries()
    invoices = makeInvoices()
    settingsPatches = []
    generateHeaders = {}
  })

  test('saves recurring_on_lock policy and requires inline confirmation before disabling recurring', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/settings/apps/finance?tab=compliance`)
    const lockSelect = page.getByTestId('finance-recurring-on-lock-select')
    await expect(lockSelect).toBeVisible()
    await expect(lockSelect).toBeEnabled()
    await lockSelect.click()
    await page.getByRole('option', { name: 'الترحيل في أول تاريخ مفتوح' }).click()
    await expect.poll(() => settingsPatches.length).toBe(1)
    expect(settingsPatches[0]).toEqual({ recurring_on_lock: 'next_open_day', revision: 1 })

    await page.getByTestId('settings-tab-settings').click()
    const recurringSwitch = page.getByTestId('finance-module-switch-recurring')
    await expect(recurringSwitch).toBeEnabled()
    await recurringSwitch.click()
    const confirm = page.getByTestId('finance-recurring-disable-confirm')
    await expect(confirm).toBeVisible()
    expect(settingsPatches).toHaveLength(1)
    await confirm.getByRole('button', { name: 'إطفاء القسم' }).click()
    await expect.poll(() => settingsPatches.length).toBe(2)
    expect(settingsPatches[1]).toEqual({ modules: { recurring: false }, revision: 2 })
  })

  test('edits a recurring template and generates a scheduled draft entry from it', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/accounting/templates`)
    await expect(page.getByTestId('finance-template-row-1')).toBeVisible()
    await page.getByTestId('finance-template-row-1').click()
    await expect(page).toHaveURL(/\/finance\/accounting\/templates\/1/)
    await expect(page.getByTestId('finance-template-lines')).toContainText('L1')

    await page.getByTestId('finance-template-edit-btn').click()
    await expect(page).toHaveURL(/\/finance\/accounting\/templates\/1\/edit/)
    await expect(page.getByTestId('finance-template-form')).toContainText('بند L1')
    await expect(page.getByTestId('finance-template-form')).not.toContainText('{seq}')
    const refInput = page.getByTestId('finance-template-ref')
    await expect(refInput).toBeEnabled()
    await refInput.fill('RENT-2027')
    await page.getByTestId('finance-template-submit').click()
    await expect(page).toHaveURL(/\/finance\/accounting\/templates\/1(?:\?|$)/)
    await expect(page.getByTestId('finance-template-hero')).toContainText('RENT-2027')

    await page.getByTestId('finance-template-generate-btn').click()
    await expect(page).toHaveURL(/\/finance\/accounting\/templates\/1\/entries\/new/)
    await page.locator('#finance-generate-date').click()
    await page.locator('[data-reka-calendar-cell-trigger]:not([data-outside-view])').first().click()
    await page.getByTestId('finance-generate-amount-1').fill('12000')
    await page.getByTestId('finance-generate-schedule-toggle').click()
    await page.getByTestId('finance-template-generate-submit').click()

    await expect(page).toHaveURL(/\/finance\/accounting\/entries\/99/)
    expect(generateHeaders['idempotency-key']).toBeTruthy()
    await expect(page.getByTestId('finance-schedule-summary')).toContainText('شهريًا')
  })

  test('filters held journal entries, edits a schedule, and stops it with inline confirmation', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/accounting/entries`)
    await expect(page.getByTestId('finance-entry-schedule-chip-41')).toBeVisible()
    await expect(page.getByTestId('finance-entry-schedule-chip-42')).toContainText('معلّق')

    await page.getByTestId('finance-entry-filter-schedule').click()
    await page.getByRole('option', { name: 'معلّق' }).click()
    await expect(page).toHaveURL(/schedule=held/)
    await expect(page.getByTestId('finance-entry-row-42')).toBeVisible()
    await expect(page.getByTestId('finance-entry-row-41')).toBeHidden()

    await page.getByTestId('finance-entry-row-42').click()
    await expect(page.getByTestId('finance-schedule-held-banner')).toContainText('فترة مقفلة')
    await expect(page.getByTestId('finance-schedule-origin-link')).toHaveAttribute('href', /\/finance\/accounting\/entries\/14/)

    await page.getByTestId('finance-schedule-edit-btn').click()
    await expect(page).toHaveURL(/\/finance\/accounting\/entries\/42\/schedule/)
    await page.getByTestId('finance-schedule-frequency').click()
    await page.getByRole('option', { name: 'ربع سنوي' }).click()
    await page.getByTestId('finance-schedule-submit').click()

    await expect(page).toHaveURL(/\/finance\/accounting\/entries\/42(?:\?|$)/)
    await expect(page.getByTestId('finance-schedule-held-banner')).toBeHidden()
    await expect(page.getByTestId('finance-schedule-summary')).toContainText('ربع سنوي')

    await page.getByTestId('finance-schedule-stop-btn').click()
    const stopConfirm = page.getByTestId('finance-schedule-stop-confirm')
    await expect(stopConfirm).toBeVisible()
    await stopConfirm.getByRole('button', { name: 'إيقاف الجدولة' }).click()
    await expect(page.getByTestId('finance-schedule-state')).toContainText('غير مجدول')
  })

  test('shows schedule summary and schedule editor on customer invoices and held banner on vendor bills', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/sales/invoices`)
    await expect(page.getByTestId('finance-invoice-schedule-chip-51')).toContainText('شهريًا')
    await page.getByTestId('finance-invoice-row-51').click()
    await expect(page.getByTestId('finance-schedule-summary')).toContainText('شهريًا')
    await page.getByTestId('finance-schedule-edit-btn').click()
    await expect(page).toHaveURL(/\/finance\/sales\/invoices\/51\/schedule/)
    await expect(page.getByTestId('finance-schedule-form')).toBeVisible()

    await page.goto(`${baseUrl}/finance/purchases/bills/61`)
    await expect(page.getByTestId('finance-schedule-held-banner')).toContainText('فاتورة المورد الضريبية')
    await expect(page.getByTestId('finance-schedule-summary')).toContainText('2027-01-15')
    await page.getByTestId('finance-schedule-edit-btn').click()
    await expect(page).toHaveURL(/\/finance\/purchases\/bills\/61\/schedule/)
    await expect(page.getByTestId('finance-schedule-starts-on')).toContainText('2027-01-15')
  })

  test('explains both withholding hold reasons of a scheduled vendor bill with their next step', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/purchases/bills/62`)
    const banner = page.getByTestId('finance-schedule-held-banner')
    await expect(banner).toContainText('أحد بنود الفاتورة يحمل ضريبة استقطاع لا تصلح له')
    await expect(banner).toContainText('صحّح ضريبة الاستقطاع في بنود الفاتورة')

    await page.goto(`${baseUrl}/finance/purchases/bills/63`)
    await expect(banner).toContainText('بند خدمات لهذا المورّد غير المقيم بلا ضريبة استقطاع')
    await expect(banner).toContainText('أضف ضريبة الاستقطاع إلى كل بند خدمات')
  })
})
