import { spawn, type ChildProcess } from 'node:child_process'
import { createServer } from 'node:http'
import { createServer as createNetServer } from 'node:net'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type Locator, type Page, type Route } from '@playwright/test'
import {
  FinanceInvoiceDetailSchema,
  FinancePartnerDetailSchema,
  FinancePaymentDetailSchema,
  FinanceSettingsSchema,
  type FinanceInvoiceDetail,
  type FinancePartnerDetail,
  type FinancePaymentDetail,
  type FinancePaymentWithholdingLine,
  type FinanceSettings,
  type FinanceSettingsPatch,
} from '@liwan/contracts'

// T2 vendor withholding at settlement, against an upstream this spec owns:
// 1. The finance setup card: off/suggest/enforce with the effect of each, one PATCH at the held revision, a refused or stale
//    save, the archived-taxes link for a tax reader, and a viewer's read-only card.
// 2. The non-resident flag on the partner form and record: shared-establishment wording, the changed value alone is sent,
//    the root-company refusal at the control, and a read-only view without the partner right.
// 3. The vendor bill editor: the service line prompt (category, deducted or company-borne with the cost explained,
//    archived choices disabled with the reason, missing lines marked) writes a tax id into the line and nothing else.
// 4. The payment form: the server's withholding preview, its blockers with the way to fix each by right, and the register body.
// 5. The payment record: withholding rows and the net amount, estimated against realized and reversed.
// 6. Arabic RTL and English LTR at 390 and 1440 with no horizontal overflow.
//
// It needs a built server (`npm -w apps/web run build`) because it runs `.output/server/index.mjs`; it picks free ports
// for the upstream stub and the app, so it never touches :3000/:8069 or a real database.
process.env.NUXT_ODOO_DB = 'liwan_vendor_withholding_unused_scratch'
test.use({ extraHTTPHeaders: {} })
const webRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')

type Mode = 'manager' | 'viewer' | 'noFixRights' | 'taxReader'
let mode: Mode = 'manager'

const COMPANY = { id: 1, name: 'ليوان' }
const VENDOR = { id: 20, name: 'شركة برلين للمعدات' }
const CAPABILITIES: Record<Mode, string[]> = {
  manager: [
    'finance.setup.read', 'finance.setup.manage', 'finance.taxes.read', 'finance.taxes.manage', 'finance.partners.read', 'finance.partners.manage',
    'finance.invoices.read', 'finance.invoices.manage', 'finance.invoices.post', 'finance.payments.read', 'finance.payments.manage',
    'finance.payments.post', 'finance.payment_terms.read', 'settings.company.read',
  ],
  taxReader: ['finance.setup.read', 'finance.taxes.read', 'finance.partners.read', 'finance.invoices.read', 'finance.payments.read', 'finance.payments.manage', 'settings.company.read'],
  viewer: ['finance.setup.read', 'finance.partners.read', 'finance.invoices.read', 'finance.payments.read', 'settings.company.read'],
  noFixRights: ['finance.setup.read', 'finance.partners.read', 'finance.invoices.read', 'finance.payments.read', 'finance.payments.manage', 'settings.company.read'],
}

const SETUP = {
  chart: { loaded: true, template: 'sa', accounts_count: 182 },
  company: {
    name: 'ليوان', vat: '300000000000003', vat_registered: true, company_registry: '1010101010', street: 'طريق الملك عبدالله', city: 'الرياض',
    state: { id: 1, name: 'منطقة الرياض' }, country: { id: 1, name: 'المملكة العربية السعودية' }, currency: 'SAR', missing_fields: [],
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
const makeSettings = (overrides: Partial<FinanceSettings> = {}): FinanceSettings => FinanceSettingsSchema.parse({
  modules: { assets: false, budgets: false, analytic: false, multi_currency: false, recurring: false, cheques: false, approvals: false },
  statement_locked_lines: 'refuse_file',
  auto_match_scope: 'certain_only',
  locked_depreciation: 'carry_forward',
  locked_bill_date: 'first_open_period',
  recurring_on_lock: 'refuse_notify',
  cheques_postdated: 'off',
  payment_reminders_enabled: false,
  payment_reminder_offsets: [-3, 0, 7],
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
  credit_limit_mode: 'off',
  credit_open_cheques: 'count',
  vendor_withholding: 'suggest',
  account_default_credit_limit: 0,
  can_manage: true,
  revision: 1,
  ...overrides,
})

const makePartner = (nonResident = false): FinancePartnerDetail => FinancePartnerDetailSchema.parse({
  ...VENDOR,
  vat: '',
  company_registry: '',
  street: 'Friedrichstrasse 10',
  city: 'Berlin',
  state: null,
  country: { id: 57, name: 'ألمانيا' },
  is_company: true,
  customer: false,
  vendor: true,
  active: true,
  non_resident: nonResident,
  fiscal_position_override: null,
  effective_fiscal_position: null,
})

const CUSTOMER = { id: 21, name: 'شركة العميل' }
const VAT = { id: 107, name: 'ضريبة خدمات مستوردة 15%' }
const wht = (id: number, name: string, kind: 'D' | 'G', category: string, rate: number, active: boolean) => ({ tax: { id, name }, kind, category, rate, active })
// The stock chart ships the deducted taxes archived; the company activated only the royalties one.
const OPTIONS = [
  wht(201, 'استقطاع 5% إيجار (مخصوم)', 'D', 'rental', 5, false),
  wht(202, 'استقطاع 5% إيجار (تتحمله الشركة)', 'G', 'rental', 5, true),
  wht(211, 'استقطاع 15% إتاوات (مخصوم)', 'D', 'royalties', 15, true),
  wht(212, 'استقطاع 15% إتاوات (تتحمله الشركة)', 'G', 'royalties', 15, true),
]
// The kind the server states for a tax of a line: the offered withholding taxes are D or G, every other tax is plain VAT (null).
const kindOfTax = (id: number) => OPTIONS.find(option => option.tax.id === id)?.kind ?? null
const TAX_NAMES = new Map<number, string>([[VAT.id, VAT.name], ...OPTIONS.map(option => [option.tax.id, option.tax.name] as [number, string])])

const APPROVAL = {
  required: false, status: 'not_required', frozen: false, request_id: null, revision: null, document_revision: 0,
  allowed_actions: [], blocked_actions: [], steps: null, events: null, cycle: null, process_revision: null,
}

function makeBill(id: number, over: { name: string | null; state: 'draft' | 'posted'; residual: number; total: number; lines?: unknown[]; moveType?: 'in_invoice' | 'out_invoice'; partner?: { id: number; name: string } }): FinanceInvoiceDetail {
  const posted = over.state === 'posted'
  return FinanceInvoiceDetailSchema.parse({
    id,
    name: over.name,
    move_type: over.moveType ?? 'in_invoice',
    state: over.state,
    payment_state: 'not_paid',
    partner: over.partner ?? VENDOR,
    journal: { id: 2, name: 'المشتريات' },
    date: '2026-12-10',
    invoice_date: '2026-12-10',
    invoice_date_due: '2026-12-31',
    payment_term: null,
    currency: 'SAR',
    amount_untaxed: over.total,
    amount_tax: 0,
    amount_total: over.total,
    amount_residual: over.residual,
    zatca_environment: null,
    ref: `REF-${id}`,
    fiscal_position: null,
    debit_origin: null,
    credit_origin: null,
    reminder_email_missing: false,
    delivery: { status: 'not_sent', at: null, to: null, with_document: null },
    zatca: null,
    schedule: { auto_post: 'no', until: null, origin_id: null, author: null, held: null },
    lines: over.lines ?? [],
    approval: APPROVAL,
    allowed_actions: posted ? ['register_payment'] : ['edit', 'post', 'delete'],
    blocked_actions: [],
  })
}

const billLine = (id: number, name: string, nature: 'service' | 'goods', price: number, taxes: Array<{ id: number; name: string }>) => ({
  id, name, product: null, account: { id: 50, name: 'مشتريات' }, quantity: 1, price_unit: price, discount: 0, taxes: taxes.map(tax => ({ ...tax, withholding: kindOfTax(tax.id) })),
  price_subtotal: price, price_total: price, analytic_distribution: [], asset_profile: null, asset: null, purchase_nature: nature,
})

const makePayment = (id: number, over: Partial<FinancePaymentDetail>): FinancePaymentDetail => FinancePaymentDetailSchema.parse({
  id,
  name: `BNK1/2026/00${id}`,
  payment_type: 'outbound',
  is_cheque: false,
  partner_type: 'supplier',
  state: 'in_process',
  partner: VENDOR,
  journal: { id: 3, name: 'البنك الأهلي' },
  date: '2026-12-16',
  memo: '',
  currency: 'SAR',
  amount: 1000,
  net_amount: 950,
  withholding_lines: [],
  unallocated: 0,
  exchange_difference: 0,
  invoices: [{ id: 31, name: 'BILL/2026/0031' }],
  intended_allocations: [],
  paired_payment: null,
  approval: APPROVAL,
  allowed_actions: ['cancel'],
  blocked_actions: [],
  ...over,
})

const row = (kind: 'D' | 'G', stage: FinancePaymentWithholdingLine['stage'], base: number, amount: number): FinancePaymentWithholdingLine => ({
  tax: kind === 'D' ? { id: 211, name: OPTIONS[2]!.tax.name } : { id: 212, name: OPTIONS[3]!.tax.name }, kind, base, amount, currency: 'SAR', stage,
})

type PreviewMode = 'deducted' | 'none' | 'required' | 'setup' | 'split' | 'failed'

function holdUntilReleased(): { held: Promise<void>; release: () => void } {
  let release!: () => void
  const held = new Promise<void>(resolveHold => { release = resolveHold })
  return { held, release }
}
let settings = makeSettings()
let partner = makePartner()
let bills: Record<number, FinanceInvoiceDetail> = {}
let payments: Record<number, FinancePaymentDetail> = {}
let previewMode: PreviewMode = 'deducted'
// Test control of the two preview routes: answers are held until released, and the next tax preview can be refused.
let holdPaymentPreview: Promise<void> | null = null
let holdTaxPreview: Promise<void> | null = null
let failNextTaxPreview = false
let refuseEveryTaxPreview: { field: string; reason: string } | null = null
let refuseNextTaxPreview: { field: string; reason: string } | null = null
let taxPreviewRequests: Array<{ lines: Array<{ tax_ids?: number[]; price_unit?: number; purchase_nature?: string | null }> }> = []
let withholdingMode: 'off' | 'suggest' | 'enforce' = 'enforce'
let settingsPatches: Array<{ headers: Record<string, string>; body: FinanceSettingsPatch }> = []
let partnerPatches: Array<Record<string, unknown>> = []
let billPatches: Array<{ lines: Array<{ tax_ids?: number[] }> }> = []
let previewRequests: Array<{ invoice_ids: number[]; amount: number }> = []
let registerRequests: Array<Record<string, unknown>> = []
let rejectNextSettingsPatch: { status: number; body: Record<string, unknown> } | null = null
let rejectNextPartnerPatch: { status: number; body: Record<string, unknown> } | null = null
let rejectNextBillPatch: { status: number; body: Record<string, unknown> } | null = null

function resetState() {
  mode = 'manager'
  settings = makeSettings()
  partner = makePartner(true)
  bills = {
    31: makeBill(31, { name: 'BILL/2026/0031', state: 'posted', residual: 1000, total: 1000 }),
    32: makeBill(32, { name: 'BILL/2026/0032', state: 'posted', residual: 500, total: 500 }),
    40: makeBill(40, { name: 'INV/2026/0040', state: 'posted', residual: 800, total: 800, moveType: 'out_invoice', partner: CUSTOMER }),
    70: makeBill(70, {
      name: null, state: 'draft', residual: 1500, total: 1500,
      lines: [billLine(701, 'استشارة هندسية', 'service', 1000, [VAT]), billLine(702, 'مواد مستوردة', 'goods', 500, [VAT])],
    }),
  }
  payments = {
    90: makePayment(90, { amount: 3000, net_amount: 2900, withholding_lines: [row('D', 'posted', 2000, 100), row('G', 'posted', 1000, 52.63)] }),
    91: makePayment(91, { state: 'draft', name: null, allowed_actions: ['post', 'edit'], withholding_lines: [row('D', 'estimated', 1000, 150)], amount: 1000, net_amount: 850, intended_allocations: [{ invoice: { id: 31, name: 'BILL/2026/0031' }, amount: 1000, currency: 'SAR' }], invoices: [] }),
    92: makePayment(92, { state: 'canceled', allowed_actions: ['reset_to_draft'], amount: 1000, net_amount: 1000, withholding_lines: [row('D', 'reversed', 1000, 150)] }),
  }
  previewMode = 'deducted'
  holdPaymentPreview = null
  holdTaxPreview = null
  refuseNextTaxPreview = null
  failNextTaxPreview = false
  refuseEveryTaxPreview = null
  taxPreviewRequests = []
  withholdingMode = 'enforce'
  settingsPatches = []
  partnerPatches = []
  billPatches = []
  previewRequests = []
  registerRequests = []
  rejectNextSettingsPatch = null
  rejectNextPartnerPatch = null
  rejectNextBillPatch = null
}

function me() {
  const capabilities = CAPABILITIES[mode]
  return {
    id: 2, name: 'سارة القحطاني', login: 'sara', email: 'sara@example.com', lang: 'ar_001', tz: 'Asia/Riyadh',
    role: 'admin', roles: [], capabilities, home_capabilities: capabilities, access_policy_version: 1, is_root_company: true,
    company: COMPANY, companies: [COMPANY], home_company_id: COMPANY.id,
    modules: ['liwan_finance'],
    entitlements: { 'finance.enabled': true, 'users.limit': null, 'storage.limit_mb': null },
    platform: {
      schema_version: 1, policy_revision: 1, is_demo: false, demo_expires_at: null, state: 'active', valid_until: null, read_only: false,
      readable_features: ['finance.enabled'], writable_features: ['finance.enabled'],
    },
    terminology: { ar: {}, en: {} },
  }
}

const summary = (detail: FinancePartnerDetail) => {
  const { fiscal_position_override: _o, effective_fiscal_position: _e, non_resident: _n, ...rest } = detail
  return rest
}

function jsonFor(pathname: string): unknown {
  if (pathname === '/api/v1/me') return me()
  if (pathname === '/api/v1/branding') return { name: 'ليوان', logo_url: null, primary_color: '#14102a', font: 'IBM_Plex_Sans_Arabic' }
  if (pathname === '/api/v1/finance/setup') return SETUP
  if (pathname === '/api/v1/finance/sections') return { modules: settings.modules }
  if (pathname === '/api/v1/finance/settings') return { ...settings, can_manage: mode === 'manager' }
  if (pathname === '/api/v1/finance/settings/presets') return { items: [], total: 0 }
  if (pathname === '/api/v1/finance/partners/20') return partner
  if (pathname === '/api/v1/finance/partners') return { items: [summary(partner)], total: 1 }
  if (pathname === '/api/v1/finance/countries') return { items: [{ id: 57, name: 'ألمانيا', code: 'DE' }], total: 1 }
  if (pathname === '/api/v1/finance/journals') return { items: [{ id: 3, name: 'البنك الأهلي', code: 'BNK1', type: 'bank', currency: 'SAR', default_account: null, active: true, bank_acc_number: 'SA00', bank_name: 'الأهلي', check_manual_sequencing: null, check_next_number: null, inbound_payment_methods: [], outbound_payment_methods: [] }], total: 1 }
  const billMatch = /^\/api\/v1\/finance\/invoices\/(\d+)$/.exec(pathname)
  if (billMatch) return bills[Number(billMatch[1])] ?? null
  const paymentMatch = /^\/api\/v1\/finance\/payments\/(\d+)$/.exec(pathname)
  if (paymentMatch) return payments[Number(paymentMatch[1])] ?? null
  if (pathname === '/api/v1/finance/invoices') {
    const summaryOf = ({ lines: _l, allowed_actions: _a, blocked_actions: _b, fiscal_position: _f, debit_origin: _d, credit_origin: _c, reminder_email_missing: _reminder, delivery: _delivery, zatca: _z, ref: _r, approval, ...rest }: FinanceInvoiceDetail) => ({
      ...rest,
      approval: { required: approval.required, status: approval.status, frozen: approval.frozen, request_id: approval.request_id, revision: approval.revision, document_revision: approval.document_revision, allowed_actions: approval.allowed_actions, blocked_actions: approval.blocked_actions },
    })
    const items = [bills[40]!, bills[31]!, bills[32]!].map(summaryOf)
    return { items, total: items.length }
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
      server.close(error => error ? reject(error) : resolvePort(port))
    })
    server.on('error', reject)
  })
}

function startStub(port: number) {
  const stub = createServer((req, res) => {
    const pathname = (req.url ?? '/').split('?')[0]!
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

const json = (route: Route, status: number, body: unknown) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })

function taxPreview(payload: { lines: Array<{ tax_ids?: number[]; purchase_nature?: string | null; price_unit?: number }> }) {
  const lines = payload.lines.map(line => ({ ids: line.tax_ids ?? [VAT.id], price: line.price_unit ?? 0 }))
  const duplicate = lines.findIndex(line => line.ids.filter(id => OPTIONS.some(option => option.tax.id === id)).length > 1)
  if (duplicate >= 0) return { refusal: { code: 'invalid', field: `lines[${duplicate}].tax_ids`, message: 'two withholding taxes', details: { reason: 'withholding_duplicate' } } }
  const covered = (ids: number[]) => ids.some(id => OPTIONS.some(option => option.tax.id === id))
  const missing = payload.lines.flatMap((line, index) => line.purchase_nature === 'service' && !covered(lines[index]!.ids) ? [index] : [])
  const applicable = withholdingMode !== 'off'
  return {
    body: {
      fiscal_position: null,
      lines: lines.map(line => ({ taxes: line.ids.map(id => ({ id, name: TAX_NAMES.get(id) ?? `Tax ${id}`, withholding: kindOfTax(id) })), untaxed: line.price, tax: 0, total: line.price })),
      currency: 'SAR',
      withholding: { mode: withholdingMode, applicable, options: applicable ? OPTIONS : [], missing_line_indexes: applicable ? missing : [] },
    },
  }
}

function paymentPreview(body: { invoice_ids: number[]; amount: number }) {
  const base = { amount: body.amount, currency: 'SAR' }
  const refusal = (code: string, over: Record<string, unknown>) => ({ code, details: { invoice_ids: [], lines: {}, setup: [], full_amount: null, partner_ids: [], ...over } })
  const blocked = (blockers: unknown[]) => ({ ...base, net_amount: body.amount, withholding_lines: [], blockers })
  // Only bill 32 has an uncovered service line; the server names it and its line, not every bill of the batch.
  if (previewMode === 'required') return blocked([refusal('withholding_required', { invoice_ids: [32], lines: { 32: [0] } })])
  if (previewMode === 'setup') return blocked([refusal('withholding_setup_missing', { invoice_ids: [31], setup: ['tax_active', 'withholding_sequence_id'] })])
  // The server refuses a split only for a partial amount across several bills; the full amount may be paid together.
  if (previewMode === 'split' && body.invoice_ids.length > 1 && body.amount < 1500) return blocked([refusal('withholding_split_required', { invoice_ids: body.invoice_ids, full_amount: 1500 })])
  if (previewMode === 'none') return { ...base, net_amount: body.amount, withholding_lines: [], blockers: [] }
  return { ...base, net_amount: body.amount - 75, withholding_lines: [row('D', 'estimated', body.amount, 75)], blockers: [] }
}

async function handleApi(route: Route) {
  const req = route.request()
  const path = new URL(req.url()).pathname
  if (req.method() === 'GET') {
    const body = jsonFor(path)
    if (body === null) return json(route, 404, { code: 'not_found', message: 'not found' })
    return json(route, 200, body)
  }
  if (req.method() === 'PATCH' && path === '/api/v1/finance/settings') {
    const body = req.postDataJSON() as FinanceSettingsPatch
    settingsPatches.push({ headers: req.headers(), body })
    if (rejectNextSettingsPatch) {
      const refusal = rejectNextSettingsPatch
      rejectNextSettingsPatch = null
      return json(route, refusal.status, refusal.body)
    }
    if (body.revision !== settings.revision) return json(route, 409, { code: 'conflict', message: 'the finance settings changed since they were read' })
    settings = { ...settings, vendor_withholding: body.vendor_withholding ?? settings.vendor_withholding, revision: settings.revision + 1, effective_source_revision: settings.effective_source_revision + 1 }
    return json(route, 200, { ...settings, can_manage: mode === 'manager' })
  }
  if (req.method() === 'PATCH' && path === '/api/v1/finance/partners/20') {
    const body = req.postDataJSON() as Record<string, unknown>
    partnerPatches.push(body)
    if (rejectNextPartnerPatch && 'non_resident' in body) {
      const refusal = rejectNextPartnerPatch
      rejectNextPartnerPatch = null
      return json(route, refusal.status, refusal.body)
    }
    partner = { ...partner, non_resident: typeof body.non_resident === 'boolean' ? body.non_resident : partner.non_resident }
    return json(route, 200, partner)
  }
  if (req.method() === 'POST' && path === '/api/v1/finance/invoices/tax-preview') {
    const payload = req.postDataJSON()
    taxPreviewRequests.push(payload)
    if (holdTaxPreview) await holdTaxPreview
    if (failNextTaxPreview) {
      failNextTaxPreview = false
      return json(route, 500, { code: 'internal', message: 'boom' })
    }
    if (refuseEveryTaxPreview) return json(route, 422, { code: 'invalid', field: refuseEveryTaxPreview.field, message: 'refused by the server', details: { reason: refuseEveryTaxPreview.reason } })
    if (refuseNextTaxPreview) {
      const refusal = refuseNextTaxPreview
      refuseNextTaxPreview = null
      return json(route, 422, { code: 'invalid', field: refusal.field, message: 'refused by the server', details: { reason: refusal.reason } })
    }
    const result = taxPreview(payload)
    return result.refusal ? json(route, 422, result.refusal) : json(route, 200, result.body)
  }
  if (req.method() === 'PATCH' && path === '/api/v1/finance/invoices/70') {
    const body = req.postDataJSON() as { lines: Array<{ tax_ids?: number[] }> }
    billPatches.push(body)
    if (rejectNextBillPatch) {
      const refusal = rejectNextBillPatch
      rejectNextBillPatch = null
      return json(route, refusal.status, refusal.body)
    }
    return json(route, 200, bills[70])
  }
  if (req.method() === 'POST' && path === '/api/v1/finance/payments/withholding-preview') {
    const body = req.postDataJSON() as { invoice_ids: number[]; amount: number }
    previewRequests.push({ invoice_ids: body.invoice_ids, amount: body.amount })
    if (holdPaymentPreview) await holdPaymentPreview
    if (previewMode === 'failed') return json(route, 500, { code: 'internal', message: 'boom' })
    return json(route, 200, paymentPreview(body))
  }
  if (req.method() === 'POST' && path === '/api/v1/finance/payments') {
    registerRequests.push(req.postDataJSON() as Record<string, unknown>)
    return json(route, 201, payments[90])
  }
  return json(route, 404, { code: 'not_found', message: 'not found' })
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
      NUXT_ODOO_DB: 'liwan_vendor_withholding_unused_scratch',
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

async function openPage(page: Page, path: string, locale?: 'ar' | 'en') {
  await page.context().addCookies([
    { name: 'session_id', value: 'withholding_mock', url: origin, httpOnly: true, sameSite: 'Lax' },
    ...(locale ? [{ name: 'liwan-locale', value: locale, url: origin }] : []),
  ])
  await page.route('**/api/v1/**', handleApi)
  await page.goto(`${origin}${path}`, { waitUntil: 'domcontentloaded' })
}

const card = (page: Page) => page.getByTestId('finance-vendor-withholding-card')
const saveBar = (page: Page) => page.getByTestId('settings-save-bar')
const saveButton = (page: Page) => page.getByTestId('settings-save-bar-save')
// SharedOptionCards hides the native radio input with `sr-only` inside its visible card `<label>`, so click the label.
const chooseOption = (root: Locator, label: string | RegExp) => root.locator('label.liwan-option-card', { hasText: label }).click()
const noSidewaysScroll = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)

async function openSetup(page: Page, locale?: 'ar' | 'en') {
  await openPage(page, '/settings/apps/finance?tab=compliance', locale)
  await expect(card(page)).toBeVisible({ timeout: 15_000 })
}

// --- Settings card ------------------------------------------------------------------------------------------------

test('FIN-620 a manager switches the withholding mode in one PATCH and a reload serves it', async ({ page }) => {
  await openSetup(page)
  const modeCards = page.getByTestId('finance-vendor-withholding-mode')
  await expect(modeCards.getByRole('radio', { name: /^اقتراح/ })).toBeChecked()
  for (const hint of [/لا تنبيه ولا إلزام/, /ينبّه عند غيابها/, /يُرفض الدفع ما دام/]) await expect(modeCards).toContainText(hint)
  await expect(page.getByTestId('finance-vendor-withholding-effect')).toContainText('لا يعدّل فواتير مرحّلة')
  await expect(page.getByTestId('finance-vendor-withholding-scope-note')).toContainText('يخص هذه الشركة فقط')
  await expect(page.getByTestId('finance-vendor-withholding-taxes-link')).toHaveAttribute('href', /\/settings\/apps\/finance\/taxes\?(?=.*archived=true)(?=.*kind=purchase)/)

  await chooseOption(card(page), /^إلزام/)
  await expect(saveBar(page)).toBeVisible()
  await saveButton(page).click()
  await expect(saveBar(page)).toBeHidden()
  expect(settingsPatches).toHaveLength(1)
  expect(settingsPatches[0]?.body).toEqual({ vendor_withholding: 'enforce', revision: 1, effective_source_revision: 1 })

  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(card(page)).toBeVisible({ timeout: 15_000 })
  await expect(card(page).getByRole('radio', { name: /^إلزام/ })).toBeChecked()
  expect(settingsPatches).toHaveLength(1)
})

test('FIN-621 a refused or stale withholding save keeps the draft and says why', async ({ page }) => {
  await openSetup(page)
  await chooseOption(card(page), /^إيقاف/)
  rejectNextSettingsPatch = { status: 422, body: { code: 'invalid', field: 'vendor_withholding', message: 'bad mode' } }
  await saveButton(page).click()
  await expect(card(page).getByText('اختر أحد الأوضاع المتاحة.')).toBeVisible()
  await expect(card(page).getByRole('radio', { name: /^إيقاف/ })).toBeChecked()

  settings = { ...settings, revision: 5, vendor_withholding: 'enforce' }
  await saveButton(page).click()
  const reload = card(page).getByRole('button', { name: 'تحميل القيم الحالية' })
  await expect(reload).toBeVisible()
  await reload.click()
  await expect(card(page).getByRole('radio', { name: /^إلزام/ })).toBeChecked()
  expect(settingsPatches.at(-1)?.body.revision).toBe(1)
})

test('FIN-622 a viewer sees the policy read-only and a caller without tax access gets no link', async ({ page }) => {
  mode = 'viewer'
  settings = makeSettings({ vendor_withholding: 'enforce' })
  await openSetup(page)
  await expect(page.getByTestId('finance-vendor-withholding-readonly')).toBeVisible()
  await expect(card(page).getByRole('radio', { name: /^إلزام/ })).toBeChecked()
  await expect(card(page).getByRole('radio', { name: /^إيقاف/ })).toBeDisabled()
  await expect(page.getByTestId('finance-vendor-withholding-taxes-link')).toHaveCount(0)
  await expect(saveBar(page)).toHaveCount(0)
})

// --- Partner flag -------------------------------------------------------------------------------------------------

test('FIN-623 the non-resident flag is shared, sent alone when changed and shown on the record', async ({ page }) => {
  partner = makePartner(false)
  await openPage(page, '/finance/partners/20/edit')
  const flag = page.getByTestId('finance-partner-non-resident')
  await expect(flag).toBeVisible({ timeout: 15_000 })
  await expect(page.getByText('مشترك لكل المنشأة: العلامة تخص الطرف التجاري')).toBeVisible()
  await expect(flag).not.toBeChecked()
  await flag.click()
  await page.getByRole('button', { name: 'حفظ التغييرات' }).click()
  await expect(page).toHaveURL(/\/finance\/partners\/20(\?|$)/)
  expect(partnerPatches.at(-1)).toMatchObject({ non_resident: true })
  const row_ = page.getByTestId('finance-partner-non-resident-row')
  await expect(row_).toContainText('غير مقيم')
  await expect(row_).toContainText('مشترك لكل المنشأة')

  // An unrelated edit never sends the flag, so it never needs the root-company right.
  await page.goto(`${origin}/finance/partners/20/edit`, { waitUntil: 'domcontentloaded' })
  await expect(flag).toBeChecked()
  await page.locator('#finance-partner-city').fill('Munich')
  await page.getByRole('button', { name: 'حفظ التغييرات' }).click()
  await expect(page).toHaveURL(/\/finance\/partners\/20(\?|$)/)
  expect(partnerPatches.at(-1)).not.toHaveProperty('non_resident')
})

test('FIN-624 a refused flag change names the root-company right at the control', async ({ page }) => {
  partner = makePartner(false)
  await openPage(page, '/finance/partners/20/edit')
  await page.getByTestId('finance-partner-non-resident').click()
  rejectNextPartnerPatch = { status: 403, body: { code: 'forbidden', message: 'root company right needed' } }
  await page.getByRole('button', { name: 'حفظ التغييرات' }).click()
  await expect(page.getByText('لا يمكنك تغيير علامة «غير مقيم» لهذا الطرف')).toBeVisible()
  await expect(page).toHaveURL(/\/finance\/partners\/20\/edit/)
})

test('FIN-625 without the partner right the record shows the flag and the editor is forbidden', async ({ page }) => {
  mode = 'viewer'
  partner = makePartner(true)
  await openPage(page, '/finance/partners/20')
  const row_ = page.getByTestId('finance-partner-non-resident-row')
  await expect(row_).toContainText('غير مقيم', { timeout: 15_000 })
  await expect(row_).toContainText('مشترك لكل المنشأة')
  await page.goto(`${origin}/finance/partners/20/edit`, { waitUntil: 'domcontentloaded' })
  await expect(page.getByTestId('finance-partner-non-resident')).toHaveCount(0)
  await expect(page.getByText('ليس لديك صلاحية').first()).toBeVisible()
})

// --- Vendor bill editor ---------------------------------------------------------------------------------------------

const lineBox = (page: Page, index: number) => page.getByTestId(`finance-line-withholding-${index}`)
const pickCategory = async (page: Page, index: number, label: string | RegExp) => {
  await page.getByTestId(`finance-line-withholding-category-${index}`).click()
  await page.getByRole('option', { name: label }).click()
}

async function openBillEditor(page: Page, locale?: 'ar' | 'en') {
  await openPage(page, '/finance/purchases/bills/70', locale)
  await page.getByTestId('finance-invoice-edit').click()
  await expect(page.getByTestId('finance-invoice-form')).toBeVisible({ timeout: 15_000 })
}

test('FIN-626 the service line prompts for a category, explains each choice and marks a missing line', async ({ page }) => {
  await openBillEditor(page)
  const box = lineBox(page, 0)
  await expect(box).toBeVisible({ timeout: 15_000 })
  await expect(box).toHaveAttribute('data-state', 'missing')
  await expect(page.getByTestId('finance-line-withholding-missing-0')).toContainText('ضريبة الاستقطاع مطلوبة قبل أن تُدفع هذه الفاتورة')
  await expect(page.getByTestId('finance-invoice-withholding-summary')).toContainText('البند 1')
  await expect(page.getByTestId('finance-line-withholding-1')).toHaveCount(0)

  // Rent: the deducted tax is still archived, so only the company-borne choice is open, with the reason and the way to the taxes.
  await pickCategory(page, 0, /الإيجار/)
  const kinds = page.getByTestId('finance-line-withholding-kind-0')
  await expect(kinds.locator('label.liwan-option-card', { hasText: 'تُخصم من المورّد' })).toContainText('مؤرشفة. على مدير الضرائب تفعيل هذه الضريبة')
  await expect(kinds.getByRole('radio', { name: /تُخصم من المورّد/ })).toBeDisabled()
  await expect(page.getByTestId('finance-line-withholding-pick-0')).toBeVisible()
  await expect(page.getByTestId('finance-line-withholding-open-taxes-0')).toHaveAttribute('href', /archived=true/)

  await chooseOption(kinds, /تتحملها الشركة/)
  await expect(kinds).toContainText('هذه تكلفة إضافية على الشركة')
  await expect(box).toHaveAttribute('data-state', 'covered')
  await expect(page.getByTestId('finance-invoice-withholding-summary')).toHaveCount(0)
  await expect(page.getByTestId('finance-line-preview-taxes-0')).toContainText('استقطاع 5% إيجار (تتحمله الشركة)')

  // Royalties: the deducted tax is active and preselected.
  await pickCategory(page, 0, /إتاوات/)
  await expect(kinds.getByRole('radio', { name: /تُخصم من المورّد/ })).toBeChecked()
  await expect(page.getByTestId('finance-line-preview-taxes-0')).toContainText('استقطاع 15% إتاوات (مخصوم)')
})

test('FIN-627 the chosen withholding tax is saved as a tax of the line and a refusal is explained', async ({ page }) => {
  await openBillEditor(page)
  await pickCategory(page, 0, /إتاوات/)
  await expect(page.getByTestId('finance-line-withholding-0')).toHaveAttribute('data-state', 'covered')
  rejectNextBillPatch = { status: 422, body: { code: 'invalid', field: 'lines[0].tax_ids', message: 'bad tax', details: { reason: 'withholding_tax_invalid' } } }
  await page.getByTestId('finance-invoice-submit').click()
  await expect(page.getByTestId('finance-invoice-form-error')).toContainText('ضريبة الاستقطاع هذه غير صالحة للشركة')
  expect(billPatches.at(-1)?.lines[0]?.tax_ids).toEqual([107, 211])
  expect(billPatches.at(-1)?.lines[1]?.tax_ids).toEqual([107])

  await page.getByTestId('finance-invoice-submit').click()
  await expect(page.getByTestId('finance-invoice-form')).toBeHidden()
  expect(billPatches).toHaveLength(2)
})

test('FIN-628 a suggested withholding only warns, and off shows no prompt', async ({ page }) => {
  withholdingMode = 'suggest'
  await openBillEditor(page)
  await expect(page.getByTestId('finance-line-withholding-missing-0')).toContainText('يُنصح بإضافة ضريبة استقطاع')
  await expect(page.getByTestId('finance-invoice-withholding-summary')).toContainText('يمكنك الحفظ ودفع الفاتورة')
})

test('FIN-629 with withholding off the editor shows no prompt', async ({ page }) => {
  withholdingMode = 'off'
  await openBillEditor(page)
  await expect(page.getByTestId('finance-line-preview-taxes-0')).toBeVisible({ timeout: 15_000 })
  await expect(page.getByTestId('finance-line-withholding-0')).toHaveCount(0)
})

test('FIN-630 two withholding taxes on a first load are refused at the line with a way to start again', async ({ page }) => {
  await openBillEditor(page)
  bills[70] = makeBill(70, {
    name: null, state: 'draft', residual: 1500, total: 1500,
    lines: [billLine(701, 'استشارة هندسية', 'service', 1000, [VAT, OPTIONS[2]!.tax, OPTIONS[3]!.tax])],
  })
  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.getByTestId('finance-invoice-edit').click()
  await expect(page.getByTestId('finance-invoice-tax-preview-error')).toContainText('يحمل أحد البنود أكثر من ضريبة استقطاع', { timeout: 15_000 })
  // No answer has ever arrived, so there are no options to show: the line itself offers the way out.
  const refused = page.getByTestId('finance-line-taxes-refused-0')
  await expect(refused).toContainText('يحمل أحد البنود أكثر من ضريبة استقطاع')
  await expect(page.getByTestId('finance-line-withholding-0')).toHaveCount(0)
  await page.getByTestId('finance-line-taxes-reset-0').click()
  await expect(page.getByTestId('finance-line-withholding-0')).toHaveAttribute('data-state', 'missing', { timeout: 15_000 })
  expect(taxPreviewRequests.at(-1)?.lines[0]).not.toHaveProperty('tax_ids')
  await expect(page.getByTestId('finance-invoice-tax-preview-error')).toHaveCount(0)
})

test('FIN-647 a refused answer leaves the control in place with the reason inside it', async ({ page }) => {
  await openBillEditor(page)
  await expect(lineBox(page, 0)).toBeVisible({ timeout: 15_000 })
  refuseNextTaxPreview = { field: 'lines[0].tax_ids', reason: 'withholding_tax_invalid' }
  await pickCategory(page, 0, /إتاوات/)
  await expect(lineBox(page, 0)).toContainText('ضريبة الاستقطاع هذه غير صالحة للشركة')
  await expect(page.getByTestId('finance-line-withholding-category-0')).toBeEnabled()
  // The next answer is fine and clears the refusal; nothing was lost on the way.
  await pickCategory(page, 0, /الإيجار/)
  await chooseOption(page.getByTestId('finance-line-withholding-kind-0'), /تتحملها الشركة/)
  await expect(lineBox(page, 0)).not.toContainText('ضريبة الاستقطاع هذه غير صالحة للشركة')
  await expect(lineBox(page, 0)).toHaveAttribute('data-state', 'covered')
})

test('FIN-644 "No tax" keeps the chosen withholding and choosing none returns to plain no tax', async ({ page }) => {
  await openBillEditor(page)
  await pickCategory(page, 0, /إتاوات/)
  await expect(lineBox(page, 0)).toHaveAttribute('data-state', 'covered')
  const noTax = page.getByRole('switch', { name: 'بدون ضريبة' }).first()
  await noTax.click()
  // The box still says covered because the line still sends the withholding tax, and only that.
  await expect(lineBox(page, 0)).toHaveAttribute('data-state', 'covered')
  await expect(page.getByTestId('finance-line-preview-taxes-0')).toContainText('استقطاع 15% إتاوات (مخصوم)')
  await expect(page.getByTestId('finance-line-preview-taxes-0')).not.toContainText(VAT.name)
  rejectNextBillPatch = { status: 422, body: { code: 'invalid', message: 'stay on the form' } }
  await page.getByTestId('finance-invoice-submit').click()
  await expect.poll(() => billPatches.length).toBe(1)
  expect(billPatches[0]?.lines[0]?.tax_ids).toEqual([211])

  await pickCategory(page, 0, /بلا استقطاع/)
  await expect(noTax).toBeChecked()
  await expect(lineBox(page, 0)).toHaveAttribute('data-state', 'missing')
  rejectNextBillPatch = { status: 422, body: { code: 'invalid', message: 'stay on the form' } }
  await page.getByTestId('finance-invoice-submit').click()
  await expect.poll(() => billPatches.length).toBe(2)
  expect(billPatches[1]?.lines[0]?.tax_ids).toEqual([])
})

test('FIN-646 while a new answer loads the editor shows no old total, tax, mark or pick and keeps the control in place', async ({ page }) => {
  await openBillEditor(page)
  await expect(lineBox(page, 0)).toHaveAttribute('data-state', 'missing', { timeout: 15_000 })
  await expect(page.getByTestId('finance-line-preview-taxes-0')).toBeVisible()
  await expect(page.getByTestId('finance-invoice-withholding-summary')).toBeVisible()
  const held = holdUntilReleased()
  holdTaxPreview = held.held
  const requestsBefore = taxPreviewRequests.length
  await page.getByTestId('finance-line-price-0').fill('1200')
  await expect.poll(() => taxPreviewRequests.length).toBe(requestsBefore + 1)
  // Nothing of the old answer is on screen; the control stays but cannot be used until the answer for this request arrives.
  await expect(page.getByTestId('finance-line-preview-taxes-0')).toHaveCount(0)
  await expect(page.getByTestId('finance-invoice-withholding-summary')).toHaveCount(0)
  await expect(page.getByTestId('finance-invoice-preview-fpos')).toHaveCount(0)
  await expect(lineBox(page, 0)).toBeVisible()
  await expect(lineBox(page, 0)).toHaveAttribute('aria-busy', 'true')
  await expect(lineBox(page, 0)).not.toHaveAttribute('data-state', 'missing')
  await expect(page.getByTestId('finance-line-withholding-category-0')).toBeDisabled()
  // A quick nature change while loading does not let the old answer decide anything either.
  await page.getByTestId('finance-line-purchase-nature-0').click()
  await page.getByRole('option', { name: 'سلع' }).click()
  await expect(page.getByTestId('finance-line-preview-taxes-0')).toHaveCount(0)

  held.release()
  await expect(page.getByTestId('finance-line-preview-taxes-0')).toBeVisible()
  // The goods line needs no withholding, so the fresh answer removes the control.
  await expect(lineBox(page, 0)).toHaveCount(0)
  await expect(page.getByTestId('finance-invoice-withholding-summary')).toHaveCount(0)
})

const noTaxSwitch = (page: Page) => page.getByRole('switch', { name: 'بدون ضريبة' }).first()
const previewedTaxes = (page: Page) => page.getByTestId('finance-line-preview-taxes-0')
const rejectBillSave = () => { rejectNextBillPatch = { status: 422, body: { code: 'invalid', message: 'stay on the form' } } }

test('FIN-650 "No tax" can be switched back and brings the taxes of the line back with the chosen withholding', async ({ page }) => {
  await openBillEditor(page)
  await pickCategory(page, 0, /إتاوات/)
  await expect(previewedTaxes(page)).toContainText(VAT.name)
  await expect(previewedTaxes(page)).toContainText('استقطاع 15% إتاوات (مخصوم)')
  await noTaxSwitch(page).click()
  await expect(previewedTaxes(page)).not.toContainText(VAT.name)
  await expect(previewedTaxes(page)).toContainText('استقطاع 15% إتاوات (مخصوم)')
  await noTaxSwitch(page).click()
  await expect(noTaxSwitch(page)).not.toBeChecked()
  await expect(previewedTaxes(page)).toContainText(VAT.name)
  await expect(previewedTaxes(page)).toContainText('استقطاع 15% إتاوات (مخصوم)')
  rejectBillSave()
  await page.getByTestId('finance-invoice-submit').click()
  await expect.poll(() => billPatches.length).toBe(1)
  expect(billPatches[0]?.lines[0]?.tax_ids).toEqual([107, 211])
})

test('FIN-651 with withholding off, and before any answer arrives, "No tax" still keeps the withholding the bill carries', async ({ page }) => {
  withholdingMode = 'off'
  bills[70] = makeBill(70, {
    name: null, state: 'draft', residual: 1000, total: 1000,
    lines: [billLine(701, 'استشارة هندسية', 'service', 1000, [VAT, OPTIONS[2]!.tax])],
  })
  // No answer ever arrives while the switch is used: what is kept comes from the kinds the saved bill states.
  const held = holdUntilReleased()
  holdTaxPreview = held.held
  await openBillEditor(page)
  await expect(lineBox(page, 0)).toHaveCount(0)
  await noTaxSwitch(page).click()
  rejectBillSave()
  await page.getByTestId('finance-invoice-submit').click()
  await expect.poll(() => billPatches.length).toBe(1)
  expect(billPatches[0]?.lines[0]?.tax_ids).toEqual([211])
  await noTaxSwitch(page).click()
  rejectBillSave()
  await page.getByTestId('finance-invoice-submit').click()
  await expect.poll(() => billPatches.length).toBe(2)
  expect(billPatches[1]?.lines[0]?.tax_ids).toEqual([107, 211])
  held.release()
})

test('FIN-652 a saved line whose only tax is withholding reopens with "No tax" on, and switching it off lets the server resolve VAT beside it', async ({ page }) => {
  bills[70] = makeBill(70, {
    name: null, state: 'draft', residual: 1000, total: 1000,
    lines: [billLine(701, 'استشارة هندسية', 'service', 1000, [OPTIONS[2]!.tax])],
  })
  await openBillEditor(page)
  await expect(noTaxSwitch(page)).toBeChecked()
  await expect(lineBox(page, 0)).toHaveAttribute('data-state', 'covered', { timeout: 15_000 })
  await noTaxSwitch(page).click()
  // The server resolves its default VAT for the line and the withholding the line kept is put back beside it.
  await expect(previewedTaxes(page)).toContainText(VAT.name)
  await expect(previewedTaxes(page)).toContainText('استقطاع 15% إتاوات (مخصوم)')
  rejectBillSave()
  await page.getByTestId('finance-invoice-submit').click()
  await expect.poll(() => billPatches.length).toBe(1)
  expect(billPatches[0]?.lines[0]?.tax_ids).toEqual([107, 211])
})

test('FIN-653 using the default taxes also switches "No tax" off and says a removed withholding was removed', async ({ page }) => {
  await openBillEditor(page)
  bills[70] = makeBill(70, {
    name: null, state: 'draft', residual: 1000, total: 1000,
    lines: [billLine(701, 'استشارة هندسية', 'service', 1000, [OPTIONS[2]!.tax, OPTIONS[3]!.tax])],
  })
  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.getByTestId('finance-invoice-edit').click()
  await expect(noTaxSwitch(page)).toBeChecked()
  await expect(page.getByTestId('finance-line-taxes-refused-0')).toBeVisible({ timeout: 15_000 })
  await page.getByTestId('finance-line-taxes-reset-0').click()
  await expect(noTaxSwitch(page)).not.toBeChecked()
  await expect(page.getByTestId('finance-line-withholding-removed-0')).toContainText('أُزيلت ضريبة الاستقطاع')
  await expect(lineBox(page, 0)).toHaveAttribute('data-state', 'missing', { timeout: 15_000 })
  // The notice stays until dismissed or the withholding is chosen again.
  await page.getByTestId('finance-line-withholding-removed-dismiss-0').click()
  await expect(page.getByTestId('finance-line-withholding-removed-0')).toHaveCount(0)
})

test('FIN-654 a line already on the default taxes that the server refuses offers the setup remedy instead of a reset', async ({ page }) => {
  await openBillEditor(page)
  bills[70] = makeBill(70, {
    name: null, state: 'draft', residual: 1000, total: 1000,
    lines: [billLine(701, 'استشارة هندسية', 'service', 1000, [OPTIONS[2]!.tax, OPTIONS[3]!.tax])],
  })
  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.getByTestId('finance-invoice-edit').click()
  await expect(page.getByTestId('finance-line-taxes-reset-0')).toBeVisible({ timeout: 15_000 })
  // The reset itself meets a refusal: the line is on the default taxes now, so the fault is the tax setup, not the line.
  refuseNextTaxPreview = { field: 'lines[0].tax_ids', reason: 'withholding_tax_invalid' }
  await page.getByTestId('finance-line-taxes-reset-0').click()
  await expect(page.getByTestId('finance-line-taxes-setup-0')).toHaveAttribute('href', /\/settings\/apps\/finance\/taxes/, { timeout: 15_000 })
  await expect(page.getByTestId('finance-line-taxes-reset-0')).toHaveCount(0)
  await expect(noTaxSwitch(page)).not.toBeChecked()
})

const pendingBill = () => {
  bills[70] = makeBill(70, {
    name: null, state: 'draft', residual: 1000, total: 1000,
    lines: [billLine(701, 'استشارة هندسية', 'service', 1000, [OPTIONS[2]!.tax])],
  })
}

test('FIN-656 a bill cannot be saved while a line waits for the server VAT, and the line says so', async ({ page }) => {
  pendingBill()
  await openBillEditor(page)
  await expect(noTaxSwitch(page)).toBeChecked()
  await expect(lineBox(page, 0)).toHaveAttribute('data-state', 'covered', { timeout: 15_000 })
  const held = holdUntilReleased()
  holdTaxPreview = held.held
  await noTaxSwitch(page).click()
  await expect(page.getByTestId('finance-line-taxes-pending-0')).toBeVisible()
  await expect(page.getByTestId('finance-invoice-submit')).toBeDisabled()
  await page.getByTestId('finance-line-price-0').press('Enter')
  expect(billPatches).toHaveLength(0)
  held.release()
  await expect(page.getByTestId('finance-line-taxes-pending-0')).toHaveCount(0)
  await expect(page.getByTestId('finance-invoice-submit')).toBeEnabled()
  rejectBillSave()
  await page.getByTestId('finance-invoice-submit').click()
  await expect.poll(() => billPatches.length).toBe(1)
  expect(billPatches[0]?.lines[0]?.tax_ids).toEqual([107, 211])
})

test('FIN-657 a failed answer keeps the bill unsaved with a retry that settles the line', async ({ page }) => {
  pendingBill()
  await openBillEditor(page)
  await expect(lineBox(page, 0)).toHaveAttribute('data-state', 'covered', { timeout: 15_000 })
  failNextTaxPreview = true
  await noTaxSwitch(page).click()
  await expect(page.getByTestId('finance-line-taxes-pending-retry-0')).toBeVisible({ timeout: 15_000 })
  await expect(page.getByTestId('finance-invoice-submit')).toBeDisabled()
  await page.getByTestId('finance-line-taxes-pending-retry-0').click()
  await expect(page.getByTestId('finance-line-taxes-pending-0')).toHaveCount(0)
  await expect(page.getByTestId('finance-invoice-submit')).toBeEnabled()
  rejectBillSave()
  await page.getByTestId('finance-invoice-submit').click()
  await expect.poll(() => billPatches.length).toBe(1)
  expect(billPatches[0]?.lines[0]?.tax_ids).toEqual([107, 211])
})

test('FIN-658 switching "No tax" off and on again before the answer loses no withholding', async ({ page }) => {
  pendingBill()
  await openBillEditor(page)
  await expect(lineBox(page, 0)).toHaveAttribute('data-state', 'covered', { timeout: 15_000 })
  const held = holdUntilReleased()
  holdTaxPreview = held.held
  await noTaxSwitch(page).click()
  await expect(page.getByTestId('finance-line-taxes-pending-0')).toBeVisible()
  await noTaxSwitch(page).click()
  await expect(noTaxSwitch(page)).toBeChecked()
  await expect(page.getByTestId('finance-line-taxes-pending-0')).toHaveCount(0)
  // Nothing is waiting any more, so the bill can be saved at once and still carries the withholding tax.
  await expect(page.getByTestId('finance-invoice-submit')).toBeEnabled()
  rejectBillSave()
  await page.getByTestId('finance-invoice-submit').click()
  await expect.poll(() => billPatches.length).toBe(1)
  expect(billPatches[0]?.lines[0]?.tax_ids).toEqual([211])
  held.release()
})

test('FIN-661 while a line waits, an incomplete bill says what to complete, marks the fields on save and then settles and saves', async ({ page }) => {
  pendingBill()
  await openBillEditor(page)
  await expect(lineBox(page, 0)).toHaveAttribute('data-state', 'covered', { timeout: 15_000 })
  const held = holdUntilReleased()
  holdTaxPreview = held.held
  await noTaxSwitch(page).click()
  await expect(page.getByTestId('finance-line-taxes-pending-0')).toBeVisible()
  await expect(page.getByTestId('finance-invoice-submit')).toBeDisabled()
  // A blank second line: nothing is being asked of the server any more, so the line says what is missing and saving can run.
  await page.getByRole('button', { name: 'إضافة بند' }).click()
  await expect(page.getByTestId('finance-line-taxes-pending-0')).toContainText('أكمل بنود الفاتورة أولًا')
  await expect(page.getByTestId('finance-invoice-submit')).toBeEnabled()
  await page.getByTestId('finance-invoice-submit').click()
  await expect(page.getByTestId('finance-line-name-1')).toHaveAttribute('aria-invalid', 'true')
  expect(billPatches).toHaveLength(0)
  // Completing the line asks the server again; the bill still cannot be saved until it answers.
  await page.getByTestId('finance-line-name-1').fill('خدمة إضافية')
  await page.getByTestId('finance-line-price-1').fill('200')
  await expect(page.getByTestId('finance-line-taxes-pending-0')).toContainText('يحدد الخادم ضرائب هذا البند')
  await expect(page.getByTestId('finance-invoice-submit')).toBeDisabled()
  held.release()
  await expect(page.getByTestId('finance-line-taxes-pending-0')).toHaveCount(0)
  await expect(page.getByTestId('finance-invoice-submit')).toBeEnabled()
  rejectBillSave()
  await page.getByTestId('finance-invoice-submit').click()
  await expect.poll(() => billPatches.length).toBe(1)
  expect(billPatches[0]?.lines[0]?.tax_ids).toEqual([107, 211])
  expect(billPatches[0]?.lines).toHaveLength(2)
})

test('FIN-662 a lasting refusal of a waiting line is resolved with the default taxes', async ({ page }) => {
  pendingBill()
  await openBillEditor(page)
  await expect(lineBox(page, 0)).toHaveAttribute('data-state', 'covered', { timeout: 15_000 })
  refuseEveryTaxPreview = { field: 'lines[0].tax_ids', reason: 'withholding_tax_invalid' }
  await noTaxSwitch(page).click()
  await expect(page.getByTestId('finance-line-taxes-pending-retry-0')).toBeVisible({ timeout: 15_000 })
  await page.getByTestId('finance-line-taxes-pending-retry-0').click()
  // The retry meets the same refusal: the way out is on the line.
  await expect(page.getByTestId('finance-line-taxes-pending-reset-0')).toBeVisible()
  await expect(page.getByTestId('finance-invoice-submit')).toBeDisabled()
  await page.getByTestId('finance-line-taxes-pending-reset-0').click()
  await expect(page.getByTestId('finance-line-taxes-pending-0')).toHaveCount(0)
  await expect(page.getByTestId('finance-line-withholding-removed-0')).toContainText('أُزيلت ضريبة الاستقطاع')
  await expect(noTaxSwitch(page)).not.toBeChecked()
  await expect(page.getByTestId('finance-invoice-submit')).toBeEnabled()
  rejectBillSave()
  await page.getByTestId('finance-invoice-submit').click()
  await expect.poll(() => billPatches.length).toBe(1)
  expect(billPatches[0]?.lines[0]).not.toHaveProperty('tax_ids')
})

test('FIN-659 a kind chosen while the answer loads is ignored and the same choice works afterwards', async ({ page }) => {
  await openBillEditor(page)
  await expect(lineBox(page, 0)).toBeVisible({ timeout: 15_000 })
  await pickCategory(page, 0, /إتاوات/)
  const kinds = page.getByTestId('finance-line-withholding-kind-0')
  await expect(kinds.getByRole('radio', { name: /تُخصم من المورّد/ })).toBeChecked()
  await expect(lineBox(page, 0)).toHaveAttribute('data-state', 'covered')
  const held = holdUntilReleased()
  holdTaxPreview = held.held
  await page.getByTestId('finance-line-price-0').fill('1500')
  await expect(lineBox(page, 0)).toHaveAttribute('aria-busy', 'true')
  await expect(kinds).toHaveAttribute('aria-disabled', 'true')
  // Playwright treats the aria-disabled group as not clickable, so force the click a user would make.
  await kinds.locator('label.liwan-option-card', { hasText: /تتحملها الشركة/ }).click({ force: true })
  // The click changed nothing: the deducted card is still the chosen one, natively too.
  await expect(kinds.getByRole('radio', { name: /تُخصم من المورّد/ })).toBeChecked()
  await expect(kinds.getByRole('radio', { name: /تتحملها الشركة/ })).not.toBeChecked()
  held.release()
  await expect(lineBox(page, 0)).not.toHaveAttribute('aria-busy', 'true')
  await chooseOption(kinds, /تتحملها الشركة/)
  await expect(kinds.getByRole('radio', { name: /تتحملها الشركة/ })).toBeChecked()
  await expect(previewedTaxes(page)).toContainText('استقطاع 15% إتاوات (تتحمله الشركة)')
})

test('FIN-660 the removed-withholding notice asks to choose again only while the line offers the control', async ({ page }) => {
  await openBillEditor(page)
  await expect(lineBox(page, 0)).toBeVisible({ timeout: 15_000 })
  await pickCategory(page, 0, /إتاوات/)
  await expect(lineBox(page, 0)).toHaveAttribute('data-state', 'covered')
  await page.getByTestId('finance-line-purchase-nature-0').click()
  await page.getByRole('option', { name: /سلع مستوردة/ }).click()
  const notice = page.getByTestId('finance-line-withholding-removed-0')
  await expect(notice).toContainText('لأن طبيعة التوريد تغيّرت')
  // A goods line takes no withholding: the control goes with the answer, and so does the request to choose again.
  await expect(lineBox(page, 0)).toHaveCount(0)
  await expect(notice).not.toContainText('اخترها من جديد')
})

test('FIN-655 the control keeps keyboard focus and ignores input while the next answer loads', async ({ page }) => {
  await openBillEditor(page)
  await expect(lineBox(page, 0)).toBeVisible({ timeout: 15_000 })
  const held = holdUntilReleased()
  holdTaxPreview = held.held
  await pickCategory(page, 0, /إتاوات/)
  const category = page.getByTestId('finance-line-withholding-category-0')
  await expect(lineBox(page, 0)).toHaveAttribute('aria-busy', 'true')
  await expect(category).toBeFocused()
  await expect(category).toHaveAttribute('aria-disabled', 'true')
  await expect(category).not.toHaveAttribute('disabled', /.*/)
  // Input in the meantime is ignored: the category still reads royalties after trying another one.
  await category.click({ force: true })
  await page.getByRole('option', { name: /الإيجار/ }).click()
  await expect(category).toContainText('إتاوات')
  held.release()
  await expect(lineBox(page, 0)).not.toHaveAttribute('aria-busy', 'true')
  await expect(category).not.toHaveAttribute('aria-disabled', 'true')
  await expect(category).toContainText('إتاوات')
})

// --- Payment form -------------------------------------------------------------------------------------------------

async function openPaymentForm(page: Page, ids = '31,32', locale?: 'ar' | 'en') {
  await openPage(page, `/finance/payments/new?invoice_ids=${ids}`, locale)
  await expect(page.getByTestId('finance-payment-form')).toBeVisible({ timeout: 15_000 })
}

test('FIN-631 the payment form previews the server withholding and registers without it in the body', async ({ page }) => {
  await openPaymentForm(page)
  const preview = page.getByTestId('finance-payment-withholding-preview')
  await expect(preview).toBeVisible()
  await expect(page.getByTestId('finance-payment-withholding-gross')).toContainText('1,500.00')
  await expect(page.getByTestId('finance-payment-withholding-net')).toContainText('1,425.00')
  await expect(page.getByTestId('finance-payment-withholding-row-0')).toContainText('استقطاع 15% إتاوات (مخصوم)')
  await expect(page.getByTestId('finance-payment-withholding-row-0')).toContainText('تقديري')
  await expect(page.getByTestId('finance-payment-withholding-estimate-note')).toBeVisible()
  expect(previewRequests.at(-1)).toEqual({ invoice_ids: [31, 32], amount: 1500 })

  await page.getByTestId('finance-payment-submit').click()
  await expect.poll(() => registerRequests.length).toBe(1)
  expect(registerRequests[0]).toMatchObject({ invoice_ids: [31, 32], amount: 1500 })
  expect(registerRequests[0]).not.toHaveProperty('withholding_lines')
  expect(registerRequests[0]).not.toHaveProperty('net_amount')
})

test('FIN-632 a payment that withholds nothing shows no withholding block', async ({ page }) => {
  previewMode = 'none'
  await openPaymentForm(page)
  await expect.poll(() => previewRequests.length).toBeGreaterThan(0)
  await expect(page.getByTestId('finance-payment-withholding-preview')).toHaveCount(0)
})

test('FIN-633 a missing withholding blocks registration and links each bill', async ({ page }) => {
  previewMode = 'required'
  await openPaymentForm(page)
  await expect(page.getByTestId('finance-payment-withholding-blocker-withholding_required')).toContainText('أحد بنود الخدمات لمورّد غير مقيم بلا ضريبة استقطاع')
  await expect(page.getByTestId('finance-payment-submit')).toBeDisabled()
  // Only the bill with the uncovered line is linked, with the line named; the other bill of the batch is not.
  const link = page.getByTestId('finance-payment-withholding-open-bill-32')
  await expect(link).toHaveAttribute('href', /\/finance\/purchases\/bills\/32\?returnTo=/)
  await expect(link).toContainText('البند 1')
  await expect(page.getByTestId('finance-payment-withholding-open-bill-31')).toHaveCount(0)
})

test('FIN-634 an archived withholding tax links to the taxes and blocks registration', async ({ page }) => {
  previewMode = 'setup'
  await openPaymentForm(page)
  await expect(page.getByTestId('finance-payment-withholding-open-taxes')).toHaveAttribute('href', /archived=true/)
  // Each missing piece names its own remedy; the sequence cannot be fixed from the taxes list, so it has no link of its own.
  await expect(page.getByTestId('finance-payment-withholding-setup-tax_active')).toContainText('فعّلها في الضرائب')
  await expect(page.getByTestId('finance-payment-withholding-setup-withholding_sequence_id')).toContainText('لا يمكن ذلك من قائمة الضرائب')
  await expect(page.getByTestId('finance-payment-submit')).toBeDisabled()
})

test('FIN-635 a partial amount over several bills asks for one payment per bill and keeping the first follows its due', async ({ page }) => {
  previewMode = 'split'
  await openPaymentForm(page)
  // The full amount of both bills is accepted by the server together.
  await expect(page.getByTestId('finance-payment-withholding-net')).toContainText('1,425.00')
  await expect(page.getByTestId('finance-payment-submit')).toBeEnabled()

  await page.locator('#finance-payment-amount').fill('1200')
  await expect(page.getByTestId('finance-payment-withholding-blocker-withholding_split_required')).toBeVisible()
  await expect(page.getByTestId('finance-payment-submit')).toBeDisabled()
  await page.getByTestId('finance-payment-withholding-keep-first').click()
  // The amount now follows the kept bill, so it never exceeds it and the preview is asked for that body.
  await expect(page.locator('#finance-payment-amount')).toHaveValue('1000')
  await expect(page.getByTestId('finance-payment-withholding-net')).toContainText('925.00')
  expect(previewRequests.at(-1)).toEqual({ invoice_ids: [31], amount: 1000 })
  await expect(page.getByTestId('finance-payment-submit')).toBeEnabled()
  await page.getByTestId('finance-payment-submit').click()
  await expect.poll(() => registerRequests.length).toBe(1)
  expect(registerRequests[0]).toMatchObject({ invoice_ids: [31], amount: 1000 })
})

test('FIN-648 a partial amount over several bills can be paid in full together instead', async ({ page }) => {
  previewMode = 'split'
  await openPaymentForm(page)
  await page.locator('#finance-payment-amount').fill('1200')
  await expect(page.getByTestId('finance-payment-withholding-blocker-withholding_split_required')).toBeVisible()
  await page.getByTestId('finance-payment-withholding-pay-in-full').click()
  await expect(page.locator('#finance-payment-amount')).toHaveValue('1500')
  await expect(page.getByTestId('finance-payment-withholding-blocker-withholding_split_required')).toHaveCount(0)
  await expect(page.getByTestId('finance-payment-submit')).toBeEnabled()
  expect(previewRequests.at(-1)).toEqual({ invoice_ids: [31, 32], amount: 1500 })
})

test('FIN-636 without the rights to fix, the blocker says to ask an authorized user and offers no link', async ({ page }) => {
  mode = 'noFixRights'
  previewMode = 'required'
  await openPaymentForm(page)
  const blocker = page.getByTestId('finance-payment-withholding-blocker-withholding_required')
  await expect(blocker).toContainText('اطلب من مستخدم مخوَّل معالجة ذلك')
  await expect(page.getByTestId('finance-payment-withholding-open-bill-31')).toHaveCount(0)
})

test('FIN-649 a tax reader without the manage right is not told to activate the tax and gets no link', async ({ page }) => {
  mode = 'taxReader'
  previewMode = 'setup'
  await openPaymentForm(page)
  await expect(page.getByTestId('finance-payment-withholding-setup-tax_active')).toContainText('اطلب من مدير الضرائب')
  await expect(page.getByTestId('finance-payment-withholding-open-taxes')).toHaveCount(0)
  await expect(page.getByTestId('finance-payment-submit')).toBeDisabled()
})

test('FIN-637 a failed preview blocks registration until a retry settles it', async ({ page }) => {
  previewMode = 'failed'
  await openPaymentForm(page)
  await expect(page.getByTestId('finance-payment-withholding-error')).toBeVisible()
  await expect(page.getByTestId('finance-payment-submit')).toBeDisabled()
  await page.locator('#finance-payment-memo').press('Enter')
  expect(registerRequests).toHaveLength(0)
  previewMode = 'deducted'
  await page.getByTestId('finance-payment-withholding-error').getByRole('button', { name: 'إعادة المحاولة' }).click()
  await expect(page.getByTestId('finance-payment-withholding-net')).toBeVisible()
  await expect(page.getByTestId('finance-payment-submit')).toBeEnabled()
  await page.getByTestId('finance-payment-submit').click()
  await expect.poll(() => registerRequests.length).toBe(1)
})

test('FIN-642 a delayed preview shows no old figure and registers nothing until its answer arrives', async ({ page }) => {
  await openPaymentForm(page)
  await expect(page.getByTestId('finance-payment-withholding-net')).toContainText('1,425.00')
  const held = holdUntilReleased()
  holdPaymentPreview = held.held
  await page.locator('#finance-payment-amount').fill('1200')
  await expect.poll(() => previewRequests.at(-1)?.amount).toBe(1200)
  // The 1,500 figures are gone, the button waits and says why, and submitting from the keyboard sends nothing.
  await expect(page.getByTestId('finance-payment-withholding-net')).toHaveCount(0)
  await expect(page.getByTestId('finance-payment-withholding-updating')).toBeVisible()
  await expect(page.getByTestId('finance-payment-withholding-checking')).toBeVisible()
  await expect(page.getByTestId('finance-payment-submit')).toBeDisabled()
  await page.locator('#finance-payment-memo').press('Enter')
  expect(registerRequests).toHaveLength(0)

  held.release()
  await expect(page.getByTestId('finance-payment-withholding-net')).toContainText('1,125.00')
  await expect(page.getByTestId('finance-payment-withholding-gross')).toContainText('1,200.00')
  await page.getByTestId('finance-payment-submit').click()
  await expect.poll(() => registerRequests.length).toBe(1)
  expect(registerRequests[0]).toMatchObject({ invoice_ids: [31, 32], amount: 1200 })
})

test('FIN-643 changing the amount quickly registers only the body whose preview settled', async ({ page }) => {
  await openPaymentForm(page)
  await expect(page.getByTestId('finance-payment-withholding-net')).toBeVisible()
  const amount = page.locator('#finance-payment-amount')
  await amount.fill('1300')
  await amount.fill('1100')
  // Within the debounce nothing is settled for 1,100 yet, whatever was shown before.
  await expect(page.getByTestId('finance-payment-submit')).toBeDisabled()
  await expect(page.getByTestId('finance-payment-withholding-net')).toContainText('1,025.00')
  await expect(page.getByTestId('finance-payment-submit')).toBeEnabled()
  await page.getByTestId('finance-payment-submit').click()
  await expect.poll(() => registerRequests.length).toBe(1)
  expect(registerRequests[0]).toMatchObject({ amount: 1100 })
})

test('FIN-645 turning a vendor bill payment into a customer receipt drops the vendor blocker', async ({ page }) => {
  previewMode = 'required'
  await openPaymentForm(page)
  await expect(page.getByTestId('finance-payment-withholding-blocker-withholding_required')).toBeVisible()
  await expect(page.getByTestId('finance-payment-submit')).toBeDisabled()
  const picker = page.getByTestId('finance-payment-invoices')
  await picker.click()
  await page.getByRole('option', { name: /BILL\/2026\/0031/ }).click()
  await page.getByRole('option', { name: /BILL\/2026\/0032/ }).click()
  await page.getByRole('option', { name: /INV\/2026\/0040/ }).click()
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('finance-payment-summary')).toContainText('شركة العميل')
  await expect(page.getByTestId('finance-payment-withholding-preview')).toHaveCount(0)
  await expect(page.getByTestId('finance-payment-submit')).toBeEnabled()
  await page.getByTestId('finance-payment-submit').click()
  await expect.poll(() => registerRequests.length).toBe(1)
  expect(registerRequests[0]).toMatchObject({ invoice_ids: [40], amount: 800 })
})

// --- Payment record -----------------------------------------------------------------------------------------------

test('FIN-638 a posted payment shows its deducted and company-borne rows and the net amount', async ({ page }) => {
  await openPage(page, '/finance/payments/90')
  const section = page.getByTestId('finance-payment-withholding-section')
  await expect(section).toBeVisible({ timeout: 15_000 })
  await expect(section.getByTestId('finance-payment-withholding-row-0')).toContainText('مخصوم من المورّد')
  await expect(section.getByTestId('finance-payment-withholding-row-0')).toContainText('فعلي')
  await expect(section.getByTestId('finance-payment-withholding-row-1')).toContainText('تتحمله الشركة')
  await expect(section.getByTestId('finance-payment-withholding-net')).toContainText('2,900.00')
  await expect(page.getByTestId('finance-payment-net-amount')).toContainText('2,900.00')
  await expect(section.getByTestId('finance-payment-withholding-estimate-note')).toHaveCount(0)
})

test('FIN-639 a draft shows estimates and a cancelled payment shows its withholding reversed', async ({ page }) => {
  await openPage(page, '/finance/payments/91')
  const section = page.getByTestId('finance-payment-withholding-section')
  await expect(section.getByTestId('finance-payment-withholding-row-0')).toContainText('تقديري', { timeout: 15_000 })
  await expect(section.getByTestId('finance-payment-withholding-estimate-note')).toBeVisible()
  await page.goto(`${origin}/finance/payments/92`, { waitUntil: 'domcontentloaded' })
  await expect(page.getByTestId('finance-payment-withholding-row-0')).toContainText('معكوس')
  await expect(page.getByTestId('finance-payment-withholding-reversed-note')).toBeVisible()
  // A cancelled payment received nothing: the gross stays as history, the net is not shown as received.
  await expect(page.getByTestId('finance-payment-withholding-net')).toHaveCount(0)
  await expect(page.getByTestId('finance-payment-net-amount')).toHaveCount(0)
})

// --- Language and width -------------------------------------------------------------------------------------------

for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
  test(`FIN-640 the withholding surfaces fit ${viewport.width}px in Arabic and English without sideways scroll`, async ({ page }) => {
    await page.setViewportSize(viewport)
    previewMode = 'required'
    await openSetup(page)
    expect(await noSidewaysScroll(page)).toBe(true)
    await openPaymentForm(page)
    await expect(page.getByTestId('finance-payment-withholding-blocker-withholding_required')).toBeVisible()
    expect(await noSidewaysScroll(page)).toBe(true)
    await openBillEditor(page)
    await pickCategory(page, 0, /الإيجار/)
    await expect(page.getByTestId('finance-line-withholding-kind-0')).toBeVisible()
    expect(await noSidewaysScroll(page)).toBe(true)
    await openPage(page, '/finance/payments/90')
    await expect(page.getByTestId('finance-payment-withholding-section')).toBeVisible({ timeout: 15_000 })
    expect(await noSidewaysScroll(page)).toBe(true)
  })
}

test('FIN-641 the card, the editor prompt and the payment block speak English left to right', async ({ page }) => {
  await openSetup(page, 'en')
  await expect(page.locator('html')).toHaveAttribute('dir', 'ltr')
  await expect(card(page)).toContainText('Vendor withholding')
  await expect(card(page)).toContainText('Changing the setting never edits posted bills')
  previewMode = 'required'
  await openPaymentForm(page, '31,32', 'en')
  await expect(page.getByTestId('finance-payment-withholding-blocker-withholding_required')).toContainText('has no withholding tax')
  await openBillEditor(page, 'en')
  await expect(page.getByTestId('finance-line-withholding-missing-0')).toContainText('Withholding tax required before this bill can be paid')
})
