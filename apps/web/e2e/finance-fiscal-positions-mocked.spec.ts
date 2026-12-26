import { createServer } from 'node:http'
import { createServer as createNetServer } from 'node:net'
import { spawn, type ChildProcess } from 'node:child_process'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page, type Route } from '@playwright/test'
import {
  FinanceFiscalPositionCreateSchema,
  FinanceFiscalPositionDetailSchema,
  FinanceFiscalPositionPatchSchema,
  FinanceFiscalPositionTransitionSchema,
  FinanceInvoiceCreateSchema,
  FinanceInvoiceDetailSchema,
  FinanceInvoiceTaxPreviewRequestSchema,
  FinancePartnerDetailSchema,
  FinancePartnerPatchSchema,
  FinancePartnerSchema,
  FinanceTaxSchema,
  type FinanceFiscalPositionDetail,
  type FinanceInvoiceDetail,
  type FinancePartnerDetail,
} from '@liwan/contracts'

const NO_WITHHOLDING = { mode: 'off', applicable: false, options: [], missing_line_indexes: [] }

// Mocked Playwright spec for Finance T1 (Fiscal Positions & Saudi Import VAT):
// 1. Settings CRUD: protected localization position, create via SharedCreatePanel, edit with 422 shared_tax_mapping &
//    409 conflict recovery, archive/unarchive with 422 position_in_use refusal.
// 2. Partner fiscal position override: automatic effective position, manual override set/clear, and read-only view
//    when caller lacks finance.taxes.manage (no fiscal_position_id sent on save).
// 3. Vendor bill live tax-preview & purchase_nature: purchase_nature_required warning, imported goods -> customs VAT
//    follow-up voucher prefill (100% division), and imported services reverse-charge preview.

const WEB_ROOT = fileURLToPath(new URL('..', import.meta.url))
process.env.NUXT_ODOO_DB = 'liwan_fiscal_positions_unused_scratch'
// This spec serves its own build on its own port: playwright.config.ts sets an Origin for :3000 which would fail same-origin checks.
test.use({ extraHTTPHeaders: {} })

const COMPANY = { id: 1, name: 'شركة المثال' }
const FULL_CAPS = [
  'finance.setup.read',
  'finance.taxes.read',
  'finance.taxes.manage',
  'finance.partners.read',
  'finance.partners.manage',
  'finance.invoices.read',
  'finance.invoices.manage',
  'finance.invoices.post',
  'finance.payment_terms.read',
  'finance.reports.read',
]

let activeCaps: string[] = [...FULL_CAPS]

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
    capabilities: activeCaps,
    home_capabilities: activeCaps,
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

const TAXES = [
  { id: 101, name: 'ضريبة المشتريات 15%', type_tax_use: 'purchase' as const, amount_type: 'percent' as const, amount: 15, price_include: false, price_include_editable: true, tax_account: null, active: true, used: false },
  { id: 102, name: 'ضريبة مبيعات 15%', type_tax_use: 'sale' as const, amount_type: 'percent' as const, amount: 15, price_include: false, price_include_editable: false, tax_account: null, active: true, used: true },
  { id: 103, name: 'صادرات خاضعة لنسبة 0%', type_tax_use: 'sale' as const, amount_type: 'percent' as const, amount: 0, price_include: false, price_include_editable: false, tax_account: null, active: true, used: false },
  { id: 104, name: 'معفاة 0%', type_tax_use: 'purchase' as const, amount_type: 'percent' as const, amount: 0, price_include: false, price_include_editable: true, tax_account: null, active: true, used: false },
  { id: 105, name: 'ضريبة استيراد بضائع 0%', type_tax_use: 'purchase' as const, amount_type: 'percent' as const, amount: 0, price_include: false, price_include_editable: true, tax_account: null, active: true, used: false },
  { id: 106, name: 'ضريبة جمارك استيراد 100%', type_tax_use: 'purchase' as const, amount_type: 'division' as const, amount: 100, price_include: false, price_include_editable: true, tax_account: null, active: true, used: false },
  { id: 107, name: 'ضريبة خدمات مستوردة 15% (احتساب عكسي)', type_tax_use: 'purchase' as const, amount_type: 'percent' as const, amount: 15, price_include: false, price_include_editable: true, tax_account: null, active: true, used: false },
].map(tax => FinanceTaxSchema.parse(tax))

const TAX_MAP = new Map(TAXES.map(tax => [tax.id, { id: tax.id, name: tax.name }]))

function makeInitialPositions(): FinanceFiscalPositionDetail[] {
  return [
    FinanceFiscalPositionDetailSchema.parse({
      id: 10,
      name: 'مورد خارج المملكة',
      auto_apply: true,
      protected: true,
      active: true,
      company: COMPANY,
      revision: 1,
      mappings: [
        { source: { id: 102, name: 'ضريبة مبيعات 15%' }, destination: { id: 103, name: 'صادرات خاضعة لنسبة 0%' }, protected: true },
      ],
      member_taxes: [{ id: 105, name: 'ضريبة استيراد بضائع 0%' }],
    }),
    FinanceFiscalPositionDetailSchema.parse({
      id: 20,
      name: 'إعفاء منطقة حرة',
      auto_apply: false,
      protected: false,
      active: true,
      company: COMPANY,
      revision: 1,
      mappings: [
        { source: { id: 101, name: 'ضريبة المشتريات 15%' }, destination: { id: 104, name: 'معفاة 0%' }, protected: false },
      ],
      member_taxes: [],
    }),
  ]
}

function makeInitialPartner(): FinancePartnerDetail {
  return FinancePartnerDetailSchema.parse({
    id: 20,
    name: 'شركة برلين للمعدات',
    is_company: true,
    customer: false,
    vendor: true,
    vat: 'DE123456789',
    company_registry: '',
    street: 'Friedrichstrasse 10',
    city: 'Berlin',
    state: null,
    country: { id: 57, name: 'ألمانيا' },
    active: true,
    fiscal_position_override: null,
    effective_fiscal_position: { id: 10, name: 'مورد خارج المملكة' },
    non_resident: true,
  })
}

function toPartnerSummary(detail: FinancePartnerDetail) {
  const { fiscal_position_override: _override, effective_fiscal_position: _effective, non_resident: _nonResident, ...summary } = detail
  return FinancePartnerSchema.parse(summary)
}

let positions: FinanceFiscalPositionDetail[] = makeInitialPositions()
let partner: FinancePartnerDetail = makeInitialPartner()
let createdBills: Map<number, FinanceInvoiceDetail> = new Map()
let partnerPatches: Record<string, unknown>[] = []
let failNextPatchWith: 'shared_tax_mapping' | 'conflict' | null = null
let failNextArchiveWithInUse = false

function toSummary(pos: FinanceFiscalPositionDetail) {
  return {
    id: pos.id,
    name: pos.name,
    auto_apply: pos.auto_apply,
    protected: pos.protected,
    active: pos.active,
    company: pos.company,
    revision: pos.revision,
  }
}

function jsonFor(pathname: string): unknown {
  if (pathname === '/api/v1/me') return me()
  if (pathname === '/api/v1/branding') return { name: 'ليوان', logo_url: null, primary_color: '#14102a', font: 'IBM_Plex_Sans_Arabic' }
  if (pathname === '/api/v1/finance/sections') {
    return { modules: { assets: false, budgets: false, analytic: false, multi_currency: false, recurring: false, cheques: false, approvals: false } }
  }
  if (pathname === '/api/v1/finance/fiscal-positions') {
    return { items: positions.map(toSummary), total: positions.length }
  }
  const fpMatch = pathname.match(/^\/api\/v1\/finance\/fiscal-positions\/(\d+)$/)
  if (fpMatch) {
    return positions.find(item => item.id === Number(fpMatch[1])) ?? null
  }
  if (pathname === '/api/v1/finance/taxes') return { items: TAXES, total: TAXES.length }
  if (pathname === '/api/v1/finance/payment-terms') return { items: [], total: 0 }
  if (pathname === '/api/v1/finance/countries') return { items: [{ id: 57, name: 'ألمانيا', code: 'DE' }, { id: 192, name: 'السعودية', code: 'SA' }], total: 2 }
  if (pathname === '/api/v1/finance/partners') return { items: [toPartnerSummary(partner)], total: 1 }
  if (pathname === '/api/v1/finance/partners/20') return partner
  const invMatch = pathname.match(/^\/api\/v1\/finance\/invoices\/(\d+)$/)
  if (invMatch) return createdBills.get(Number(invMatch[1])) ?? null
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
    { name: 'session_id', value: 'fiscal_positions_mock', url: baseUrl, httpOnly: true, sameSite: 'Lax' },
  ])
  await page.route('**/api/v1/**', async (route: Route) => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname

    // Fiscal positions CRUD
    if (req.method() === 'POST' && path === '/api/v1/finance/fiscal-positions') {
      const body = FinanceFiscalPositionCreateSchema.parse(req.postDataJSON())
      const nextId = 30
      const created: FinanceFiscalPositionDetail = {
        id: nextId,
        name: body.name,
        auto_apply: false,
        protected: false,
        active: true,
        company: COMPANY,
        revision: 1,
        mappings: body.mappings.map(edge => ({
          source: TAX_MAP.get(edge.source_tax_id) ?? { id: edge.source_tax_id, name: `Tax ${edge.source_tax_id}` },
          destination: TAX_MAP.get(edge.destination_tax_id) ?? { id: edge.destination_tax_id, name: `Tax ${edge.destination_tax_id}` },
          protected: false,
        })),
        member_taxes: [],
      }
      positions = [...positions, created]
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(created) })
      return
    }

    const patchFp = path.match(/^\/api\/v1\/finance\/fiscal-positions\/(\d+)$/)
    if (req.method() === 'PATCH' && patchFp) {
      const id = Number(patchFp[1])
      const body = FinanceFiscalPositionPatchSchema.parse(req.postDataJSON())
      if (failNextPatchWith === 'shared_tax_mapping') {
        failNextPatchWith = null
        await route.fulfill({
          status: 422,
          contentType: 'application/json',
          body: JSON.stringify({
            code: 'invalid',
            field: 'mappings',
            message: 'destination tax is already mapped by another fiscal position',
            details: { reason: 'shared_tax_mapping' },
          }),
        })
        return
      }
      if (failNextPatchWith === 'conflict') {
        failNextPatchWith = null
        positions = positions.map(item => (item.id === id ? { ...item, revision: item.revision + 1 } : item))
        await route.fulfill({
          status: 409,
          contentType: 'application/json',
          body: JSON.stringify({ code: 'conflict', message: 'revision mismatch' }),
        })
        return
      }
      const existing = positions.find(item => item.id === id)
      if (!existing) {
        await route.fulfill({ status: 404, contentType: 'application/json', body: '{"code":"not_found","message":"not found"}' })
        return
      }
      const updated: FinanceFiscalPositionDetail = {
        ...existing,
        name: body.name ?? existing.name,
        revision: existing.revision + 1,
        mappings: body.mappings
          ? body.mappings.map(edge => ({
              source: TAX_MAP.get(edge.source_tax_id) ?? { id: edge.source_tax_id, name: `Tax ${edge.source_tax_id}` },
              destination: TAX_MAP.get(edge.destination_tax_id) ?? { id: edge.destination_tax_id, name: `Tax ${edge.destination_tax_id}` },
              protected: false,
            }))
          : existing.mappings,
      }
      positions = positions.map(item => (item.id === id ? updated : item))
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(updated) })
      return
    }

    const archiveFp = path.match(/^\/api\/v1\/finance\/fiscal-positions\/(\d+)\/(archive|unarchive)$/)
    if (req.method() === 'POST' && archiveFp) {
      const id = Number(archiveFp[1])
      const action = archiveFp[2]
      FinanceFiscalPositionTransitionSchema.parse(req.postDataJSON())
      if (action === 'archive' && failNextArchiveWithInUse) {
        failNextArchiveWithInUse = false
        await route.fulfill({
          status: 422,
          contentType: 'application/json',
          body: JSON.stringify({
            code: 'invalid',
            message: 'fiscal position is assigned to active partners',
            details: { reason: 'position_in_use' },
          }),
        })
        return
      }
      const existing = positions.find(item => item.id === id)
      if (!existing) {
        await route.fulfill({ status: 404, contentType: 'application/json', body: '{"code":"not_found","message":"not found"}' })
        return
      }
      const updated: FinanceFiscalPositionDetail = { ...existing, active: action === 'unarchive', revision: existing.revision + 1 }
      positions = positions.map(item => (item.id === id ? updated : item))
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(updated) })
      return
    }

    // Partner patch
    if (req.method() === 'PATCH' && path === '/api/v1/finance/partners/20') {
      const raw = req.postDataJSON() as Record<string, unknown>
      const parsed = FinancePartnerPatchSchema.parse(raw)
      partnerPatches.push(raw)
      if ('fiscal_position_id' in parsed) {
        const fpId = parsed.fiscal_position_id
        if (fpId === null || fpId === undefined) {
          partner = {
            ...partner,
            fiscal_position_override: null,
            effective_fiscal_position: { id: 10, name: 'مورد خارج المملكة' },
          }
        } else {
          const found = positions.find(item => item.id === fpId)
          const ref = found ? { id: found.id, name: found.name } : { id: fpId, name: `FP ${fpId}` }
          partner = {
            ...partner,
            fiscal_position_override: ref,
            effective_fiscal_position: ref,
          }
        }
      }
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(partner) })
      return
    }

    // Live tax preview
    if (req.method() === 'POST' && path === '/api/v1/finance/invoices/tax-preview') {
      const payload = FinanceInvoiceTaxPreviewRequestSchema.parse(req.postDataJSON())
      const firstLine = payload.lines[0]
      if (!firstLine) {
        await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ fiscal_position: null, lines: [], currency: 'SAR', withholding: NO_WITHHOLDING }) })
        return
      }
      if (payload.move_type === 'in_invoice' && !firstLine.purchase_nature) {
        await route.fulfill({
          status: 422,
          contentType: 'application/json',
          body: JSON.stringify({
            code: 'invalid',
            field: 'lines[0].purchase_nature',
            message: 'purchase nature is required for cross-border vendor bills',
            details: { reason: 'purchase_nature_required' },
          }),
        })
        return
      }
      const qty = firstLine.quantity ?? 1
      const base = qty * firstLine.price_unit * (1 - (firstLine.discount ?? 0) / 100)
      if (firstLine.purchase_nature === 'goods') {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            fiscal_position: { id: 10, name: 'مورد خارج المملكة' },
            lines: [{ taxes: [{ id: 105, name: 'ضريبة استيراد بضائع 0%', withholding: null }], untaxed: base, tax: 0, total: base }],
            currency: 'SAR',
            withholding: NO_WITHHOLDING,
          }),
        })
        return
      }
      if (firstLine.purchase_nature === 'customs_vat') {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            fiscal_position: { id: 10, name: 'مورد خارج المملكة' },
            lines: [{ taxes: [{ id: 106, name: 'ضريبة جمارك استيراد 100%', withholding: null }], untaxed: 0, tax: base, total: base }],
            currency: 'SAR',
            withholding: NO_WITHHOLDING,
          }),
        })
        return
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          fiscal_position: { id: 10, name: 'مورد خارج المملكة' },
          lines: [{ taxes: [{ id: 107, name: 'ضريبة خدمات مستوردة 15% (احتساب عكسي)', withholding: null }], untaxed: base, tax: 0, total: base }],
          currency: 'SAR',
          withholding: NO_WITHHOLDING,
        }),
      })
      return
    }

    // Create vendor bill
    if (req.method() === 'POST' && path === '/api/v1/finance/invoices') {
      const payload = FinanceInvoiceCreateSchema.parse(req.postDataJSON())
      const line = payload.lines[0]!
      const total = (line.quantity ?? 1) * (line.price_unit ?? 0)
      const bill: FinanceInvoiceDetail = FinanceInvoiceDetailSchema.parse({
        id: 70,
        name: null,
        move_type: payload.move_type,
        state: 'draft',
        payment_state: 'not_paid',
        partner: { id: partner.id, name: partner.name },
        journal: { id: 2, name: 'المشتريات' },
        date: payload.invoice_date ?? '2026-12-17',
        invoice_date: payload.invoice_date ?? '2026-12-17',
        invoice_date_due: payload.invoice_date_due ?? '2026-12-31',
        payment_term: null,
        currency: 'SAR',
        amount_untaxed: line.purchase_nature === 'customs_vat' ? 0 : total,
        amount_tax: line.purchase_nature === 'customs_vat' ? total : 0,
        amount_total: total,
        amount_residual: total,
        zatca_environment: null,
        ref: payload.ref ?? 'IMP-2026-01',
        fiscal_position: { id: 10, name: 'مورد خارج المملكة' },
        debit_origin: null,
        credit_origin: null,
        reminder_email_missing: false,
        delivery: { status: 'not_sent', at: null, to: null, with_document: null },
        zatca: null,
        schedule: { auto_post: 'no', until: null, origin_id: null, author: null, held: null },
        lines: [{
          id: 701,
          name: line.name ?? '',
          product: null,
          account: { id: 50, name: 'مشتريات' },
          quantity: line.quantity ?? 1,
          price_unit: line.price_unit ?? 0,
          discount: line.discount ?? 0,
          taxes: line.purchase_nature === 'goods' ? [{ id: 105, name: 'ضريبة استيراد بضائع 0%', withholding: null }] : [{ id: 106, name: 'ضريبة جمارك استيراد 100%', withholding: null }],
          price_subtotal: line.purchase_nature === 'customs_vat' ? 0 : total,
          price_total: total,
          analytic_distribution: [],
          asset_profile: null,
          asset: null,
          purchase_nature: line.purchase_nature ?? null,
        }],
        approval: {
          required: false,
          status: 'not_required',
          frozen: false,
          request_id: null,
          revision: null,
          document_revision: 1,
          allowed_actions: [],
          blocked_actions: [],
          steps: null,
          events: null,
          cycle: null,
          process_revision: null,
        },
        allowed_actions: ['edit', 'post', 'delete'],
        blocked_actions: [],
      })
      createdBills.set(bill.id, bill)
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(bill) })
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

test.describe('Finance T1 fiscal positions and Saudi import VAT (mocked)', () => {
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
        NUXT_ODOO_DB: 'liwan_fiscal_positions_unused_scratch',
        NUXT_PUBLIC_WS_URL: '',
        NUXT_CUSTOMER_COMMERCIAL_ENABLED: 'false',
      },
      stdio: ['ignore', 'ignore', 'ignore'],
    })
    baseUrl = `http://127.0.0.1:${appPort}`
    const started = Date.now()
    while (Date.now() - started < 30_000) {
      try {
        if ((await fetch(`${baseUrl}/settings/apps/finance/fiscal-positions`)).status === 200) return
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
    activeCaps = [...FULL_CAPS]
    positions = makeInitialPositions()
    partner = makeInitialPartner()
    createdBills = new Map()
    partnerPatches = []
    failNextPatchWith = null
    failNextArchiveWithInUse = false
  })

  test('manages fiscal positions: protected detail, create panel, edit error recovery and archive lifecycle', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/settings/apps/finance/fiscal-positions`)
    await expect(page.getByTestId('finance-record-fiscal-positions')).toBeVisible()
    await expect(page.getByTestId('finance-fiscal-position-link-10')).toContainText('مورد خارج المملكة')
    await expect(page.getByTestId('finance-fiscal-position-link-20')).toContainText('إعفاء منطقة حرة')

    // Protected automatic localization position detail: shows protected banner, member taxes, Edit, and no Archive button.
    await page.getByTestId('finance-fiscal-position-link-10').click()
    await expect(page).toHaveURL(/\/settings\/apps\/finance\/fiscal-positions\/10/)
    await expect(page.getByTestId('finance-fiscal-position-protected-banner')).toBeVisible()
    await expect(page.getByTestId('finance-fiscal-position-member-taxes')).toContainText('ضريبة استيراد بضائع 0%')
    await expect(page.getByTestId('finance-fiscal-position-edit')).toBeVisible()
    await expect(page.getByTestId('finance-fiscal-position-archive-toggle')).toHaveCount(0)

    // Create a new manual position via the route-backed create panel.
    await page.goto(`${baseUrl}/settings/apps/finance/fiscal-positions`)
    await page.getByTestId('finance-record-fiscal-position-new').click()
    await expect(page).toHaveURL(/\/settings\/apps\/finance\/fiscal-positions\/new/)
    await page.getByTestId('finance-fiscal-position-name').fill('مشتريات معفاة خاصة')
    await page.getByTestId('finance-fiscal-position-add-mapping').click()
    await page.getByTestId('finance-fpos-source-0').click()
    await page.getByRole('option', { name: /ضريبة المشتريات 15%/ }).click()
    await page.getByTestId('finance-fpos-dest-0').click()
    await page.getByRole('option', { name: /معفاة 0%/ }).click()
    await page.getByTestId('finance-record-fiscal-position-save').click()
    await expect(page).toHaveURL(/\/settings\/apps\/finance\/fiscal-positions\/30/)
    await expect(page.getByRole('heading', { name: 'مشتريات معفاة خاصة' })).toBeVisible()

    // Edit: recover from 422 shared_tax_mapping (dedicated tax CTA) and 409 conflict (reload CTA), then save.
    await page.getByTestId('finance-fiscal-position-edit').click()
    await expect(page).toHaveURL(/\/settings\/apps\/finance\/fiscal-positions\/30\/edit/)
    await page.getByTestId('finance-fiscal-position-name').fill('مشتريات معفاة محدثة')

    failNextPatchWith = 'shared_tax_mapping'
    await page.getByTestId('finance-record-fiscal-position-save').click()
    await expect(page.getByTestId('finance-fiscal-position-error')).toBeVisible()
    await expect(page.getByTestId('finance-fiscal-position-create-tax')).toHaveAttribute('href', '/settings/apps/finance/taxes/new')

    failNextPatchWith = 'conflict'
    await page.getByTestId('finance-record-fiscal-position-save').click()
    await expect(page.getByTestId('finance-fiscal-position-reload')).toBeVisible()
    await page.getByTestId('finance-fiscal-position-reload').click()
    await expect(page.getByTestId('finance-fiscal-position-name')).toHaveValue('مشتريات معفاة خاصة')

    await page.getByTestId('finance-fiscal-position-name').fill('مشتريات معفاة محدثة')
    await page.getByTestId('finance-record-fiscal-position-save').click()
    await expect.poll(() => new URL(page.url()).pathname).toBe('/settings/apps/finance/fiscal-positions/30')
    await expect(page.getByRole('heading', { name: 'مشتريات معفاة محدثة' })).toBeVisible()

    // Archive refusal (422 position_in_use) followed by clean archive and restore.
    failNextArchiveWithInUse = true
    await page.getByTestId('finance-fiscal-position-archive-toggle').click()
    await page.getByRole('alert').getByRole('button', { name: 'أرشفة' }).click()
    await expect(page.getByText(/مستخدم حاليًا في جهات تعامل/)).toBeVisible()

    await page.getByRole('alert').getByRole('button', { name: 'أرشفة' }).click()
    await expect(page.getByTestId('finance-fiscal-position-state')).toContainText('مؤرشف')
    await expect(page.getByRole('alert')).toHaveCount(0)

    await page.getByTestId('finance-fiscal-position-archive-toggle').click()
    await page.getByRole('alert').getByRole('button', { name: 'إلغاء الأرشفة' }).click()
    await expect(page.getByTestId('finance-fiscal-position-state')).toContainText('نشط')
    await expect(page.getByRole('alert')).toHaveCount(0)
  })

  test('sets, clears and guards partner fiscal position override by finance.taxes.manage', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/partners/20`)
    await expect(page.getByTestId('finance-partner-effective-fiscal-position')).toContainText('مورد خارج المملكة')
    await expect(page.getByTestId('finance-partner-fiscal-position-override')).toHaveCount(0)

    // Assign manual override.
    await page.goto(`${baseUrl}/finance/partners/20/edit`)
    await page.getByTestId('finance-partner-fiscal-position').click()
    await page.getByRole('option', { name: 'إعفاء منطقة حرة' }).click()
    await page.getByRole('button', { name: 'حفظ التغييرات' }).click()
    await expect(page).toHaveURL(/\/finance\/partners\/20(\?|$)/)
    await expect(page.getByTestId('finance-partner-fiscal-position-override')).toContainText('إعفاء منطقة حرة')
    expect(partnerPatches.at(-1)).toMatchObject({ fiscal_position_id: 20 })

    // Clear override back to automatic.
    await page.goto(`${baseUrl}/finance/partners/20/edit`)
    await page.getByTestId('finance-partner-fiscal-position').click()
    await page.getByRole('option', { name: /تلقائي/ }).click()
    await page.getByRole('button', { name: 'حفظ التغييرات' }).click()
    await expect(page).toHaveURL(/\/finance\/partners\/20(\?|$)/)
    await expect(page.getByTestId('finance-partner-fiscal-position-override')).toHaveCount(0)
    expect(partnerPatches.at(-1)).toMatchObject({ fiscal_position_id: null })

    // Without finance.taxes.manage, the field is read-only and fiscal_position_id is omitted from PATCH.
    activeCaps = FULL_CAPS.filter(cap => cap !== 'finance.taxes.manage')
    partnerPatches = []
    await page.goto(`${baseUrl}/finance/partners/20/edit`)
    await expect(page.getByTestId('finance-partner-fiscal-position')).toHaveCount(0)
    await expect(page.getByTestId('finance-partner-fiscal-position-readonly')).toContainText('مورد خارج المملكة')
    await page.locator('#finance-partner-city').fill('Munich')
    await page.getByRole('button', { name: 'حفظ التغييرات' }).click()
    await expect(page).toHaveURL(/\/finance\/partners\/20(\?|$)/)
    expect(partnerPatches.at(-1)).toBeDefined()
    expect(partnerPatches.at(-1)).not.toHaveProperty('fiscal_position_id')
  })

  test('previews Saudi import VAT on vendor bills and chains imported goods to a prefilled customs VAT bill', async ({ page }) => {
    await interceptApi(page)
    await page.goto(`${baseUrl}/finance/purchases/bills/new`)
    await page.locator('#finance-invoice-partner').click()
    await page.getByRole('option', { name: 'شركة برلين للمعدات' }).click()
    await page.locator('#finance-invoice-ref').fill('IMP-2026-01')
    await page.getByTestId('finance-line-name-0').fill('معدات صناعية مستوردة')
    await page.getByTestId('finance-line-price-0').fill('1000')

    // Missing purchase_nature triggers live preview warning.
    await expect(page.getByTestId('finance-invoice-tax-preview-error')).toBeVisible()

    // Selecting imported goods resolves 0% import goods tax and shows customs guidance.
    await page.getByTestId('finance-line-purchase-nature-0').click()
    await page.getByRole('option', { name: 'سلع مستوردة (المورد الخارجي)' }).click()
    await expect(page.getByTestId('finance-invoice-preview-fpos')).toContainText('مورد خارج المملكة')
    await expect(page.getByTestId('finance-line-preview-taxes-0')).toContainText('ضريبة استيراد بضائع 0%')
    await expect(page.getByTestId('finance-import-goods-guidance')).toBeVisible()

    // Saving opens the draft bill detail with fiscal position in aside and customs follow-up CTA.
    await page.getByTestId('finance-invoice-submit').click()
    await expect(page).toHaveURL(/\/finance\/purchases\/bills\/70/)
    await expect(page.getByTestId('finance-invoice-fiscal-position')).toContainText('مورد خارج المملكة')
    await expect(page.getByTestId('finance-customs-followup')).toBeVisible()

    // Clicking "Record customs VAT bill" prefills purchase_nature=customs_vat and ref.
    await page.getByTestId('finance-record-customs-bill').click()
    await expect(page).toHaveURL(/\/finance\/purchases\/bills\/new\?.*purchase_nature=customs_vat/)
    await expect(page.locator('#finance-invoice-ref')).toHaveValue('IMP-2026-01')
    await expect(page.getByTestId('finance-customs-vat-guidance')).toBeVisible()

    // Live preview for 100% division customs VAT vs 15% imported services reverse charge.
    await page.locator('#finance-invoice-partner').click()
    await page.getByRole('option', { name: 'شركة برلين للمعدات' }).click()
    await page.getByTestId('finance-line-name-0').fill('ضريبة جمارك البيان الجمركي')
    await page.getByTestId('finance-line-price-0').fill('150')
    await expect(page.getByTestId('finance-line-preview-taxes-0')).toContainText('ضريبة جمارك استيراد 100%')

    await page.getByTestId('finance-line-purchase-nature-0').click()
    await page.getByRole('option', { name: 'خدمات مستوردة (احتساب عكسي)' }).click()
    await expect(page.getByTestId('finance-import-service-guidance')).toBeVisible()
    await expect(page.getByTestId('finance-line-preview-taxes-0')).toContainText('ضريبة خدمات مستوردة 15% (احتساب عكسي)')
  })
})
