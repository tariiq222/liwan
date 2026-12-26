import { spawn, type ChildProcess } from 'node:child_process'
import { createServer } from 'node:http'
import { createServer as createNetServer } from 'node:net'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type Locator, type Page, type Route } from '@playwright/test'
import { PurchaseSettingsPatchSchema, PurchaseSettingsPresetListSchema, PurchaseSettingsSchema, type PurchaseSettings, type PurchaseSettingsPatch, type PurchaseSettingsPreset } from '@liwan/contracts'

// The purchase settings page `/settings/apps/purchase` against an upstream this spec owns:
// 1. A manager changes the approval mode and the limit in one PATCH with the revision read; a reload serves the saved values.
// 2. A stale revision answers 409: the draft is kept, the card offers a reload and then shows the current values.
// 3. A 422 `approval_process_missing` is shown at the mode, then the default process is created and the gate reads ready.
// 4. A viewer (no `purchase.settings.manage`) reads the same fields disabled with a view-only note and no save bar or process button.
// 5. The presets card is absent while the list is empty and present, applying through the ordinary settings write, when it is not.
// 6. Arabic RTL and English LTR at 390 and 1440 with no horizontal overflow.
//
// It needs a built server (`npm -w apps/web run build`) because it runs `.output/server/index.mjs`; it picks free ports
// for the upstream stub and the app, so it never touches :3000/:8069 or a real database.
process.env.NUXT_ODOO_DB = 'liwan_purchase_settings_unused_scratch'
test.use({ extraHTTPHeaders: {} })
const webRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')

type Mode = 'manager' | 'viewer'
let mode: Mode = 'manager'

const COMPANY = { id: 1, name: 'ليوان' }
const CURRENCY = { id: 2, name: 'SAR', symbol: 'ر.س' }
const PROCESS = { id: 7, name: 'اعتماد أوامر الشراء' }

function makeSettings(overrides: Partial<PurchaseSettings> = {}): PurchaseSettings {
  return PurchaseSettingsSchema.parse({
    order_approval: 'off', order_threshold: 0, currency: CURRENCY, receipt_mode: 'manual', receipt_mode_effective: 'manual',
    approval: { process: null, ready: false, blocked_companies: [{ ...COMPANY, reason: 'no_process' }] }, revision: 1, can_manage: true, ...overrides,
  })
}

let settings: PurchaseSettings = makeSettings()
const servedSettings = (): PurchaseSettings => mode === 'manager'
  ? { ...settings, can_manage: true }
  : { ...settings, can_manage: false, approval: { ...settings.approval, blocked_companies: null } }
let presets: PurchaseSettingsPreset[] = []
let patches: Array<{ headers: Record<string, string>; body: PurchaseSettingsPatch }> = []
let processRequests = 0
let rejectNextPatch: { status: number; body: Record<string, unknown> } | null = null

function resetState() {
  mode = 'manager'
  settings = makeSettings()
  presets = []
  patches = []
  processRequests = 0
  rejectNextPatch = null
}

const CAPABILITIES: Record<Mode, string[]> = {
  manager: ['purchase.orders.read', 'purchase.settings.manage', 'settings.company.read'],
  viewer: ['purchase.orders.read', 'settings.company.read'],
}

function me() {
  const capabilities = CAPABILITIES[mode]
  return {
    id: 2, name: 'سارة القحطاني', login: 'sara', email: 'sara@example.com', lang: 'ar_001', tz: 'Asia/Riyadh',
    role: 'admin', roles: [], capabilities, home_capabilities: capabilities, access_policy_version: 1, is_root_company: true,
    company: COMPANY, companies: [COMPANY], home_company_id: COMPANY.id,
    modules: ['liwan_purchase'],
    entitlements: { 'purchase.enabled': true, 'users.limit': null, 'storage.limit_mb': null },
    platform: {
      schema_version: 1, policy_revision: 1, is_demo: false, demo_expires_at: null, state: 'active', valid_until: null, read_only: false,
      readable_features: ['purchase.enabled'], writable_features: ['purchase.enabled'],
    },
    terminology: { ar: {}, en: {} },
  }
}

/** Reads for the server render (the upstream stub) and for the browser (through `page.route`). */
function jsonFor(pathname: string): unknown {
  if (pathname === '/api/v1/me') return me()
  if (pathname === '/api/v1/branding') return { name: 'ليوان', logo_url: null, primary_color: '#14102a', font: 'IBM_Plex_Sans_Arabic' }
  if (pathname === '/api/v1/purchase/settings') return servedSettings()
  if (pathname === '/api/v1/purchase/settings/presets') return PurchaseSettingsPresetListSchema.parse({ items: presets, total: presets.length })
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

async function handleApi(route: Route) {
  const req = route.request()
  const path = new URL(req.url()).pathname
  if (req.method() === 'GET') {
    const body = jsonFor(path)
    await (body === null ? json(route, 404, { code: 'not_found', message: 'not found' }) : json(route, 200, body))
    return
  }
  if (req.method() === 'PATCH' && path === '/api/v1/purchase/settings') {
    const body = PurchaseSettingsPatchSchema.parse(req.postDataJSON())
    patches.push({ headers: req.headers(), body })
    if (rejectNextPatch) {
      const refusal = rejectNextPatch
      rejectNextPatch = null
      await json(route, refusal.status, refusal.body)
      return
    }
    if (body.revision !== settings.revision) {
      await json(route, 409, { code: 'conflict', message: 'the purchase settings changed since they were read' })
      return
    }
    const { revision: _revision, ...changes } = body
    settings = { ...settings, ...changes, revision: settings.revision + 1 }
    await json(route, 200, servedSettings())
    return
  }
  if (req.method() === 'POST' && path === '/api/v1/purchase/settings/approval/default-process') {
    processRequests += 1
    settings = { ...settings, approval: { process: PROCESS, ready: true, blocked_companies: [] } }
    await json(route, 200, servedSettings())
    return
  }
  await json(route, 404, { code: 'not_found', message: 'not found' })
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
      NUXT_ODOO_DB: 'liwan_purchase_settings_unused_scratch',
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

async function openSettings(page: Page, locale?: 'ar' | 'en') {
  await page.context().addCookies([
    { name: 'session_id', value: 'purchase_mock', url: origin, httpOnly: true, sameSite: 'Lax' },
    ...(locale ? [{ name: 'liwan-locale', value: locale, url: origin }] : []),
  ])
  await page.route('**/api/v1/**', handleApi)
  await page.goto(`${origin}/settings/apps/purchase`, { waitUntil: 'domcontentloaded' })
  await expect(page.getByTestId('purchase-approval-card')).toBeVisible({ timeout: 15_000 })
}

const approvalCard = (page: Page) => page.getByTestId('purchase-approval-card')
const saveBar = (page: Page) => page.getByTestId('settings-save-bar')
const saveButton = (page: Page) => page.getByTestId('settings-save-bar-save')
const thresholdInput = (page: Page) => page.locator('[data-testid="purchase-order-threshold"] input')
// SharedOptionCards hides the native radio input with `sr-only` inside its visible card `<label>`, so click the label.
const chooseOption = (root: Locator, label: string | RegExp) => root.locator('label.liwan-option-card', { hasText: label }).click()

test('a manager changes the mode and the limit in one PATCH and a reload serves the saved values', async ({ page }) => {
  await openSettings(page)
  const card = approvalCard(page)
  await expect(card.getByRole('radio', { name: /بلا اعتماد/ })).toBeChecked()
  await expect(thresholdInput(page)).toBeDisabled()
  await expect(page.getByTestId('purchase-order-threshold')).toContainText('ر.س')

  await chooseOption(card, /اعتماد ما يتجاوز حدًّا/)
  await expect(thresholdInput(page)).toBeEnabled()
  await thresholdInput(page).fill('25000')
  await expect(saveBar(page)).toBeVisible()
  await saveButton(page).click()
  await expect(saveBar(page)).toBeHidden()
  expect(patches).toHaveLength(1)
  expect(patches[0]?.body).toEqual({ order_approval: 'above_threshold', order_threshold: 25000, revision: 1 })
  expect(patches[0]?.headers['x-liwan-expected-company-id']).toBe('1')

  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(card.getByRole('radio', { name: /اعتماد ما يتجاوز حدًّا/ })).toBeChecked()
  await expect(thresholdInput(page)).toHaveValue('25000')
})

test('a limit that is not an amount is refused before sending', async ({ page }) => {
  await openSettings(page)
  await chooseOption(approvalCard(page), /اعتماد ما يتجاوز حدًّا/)
  await thresholdInput(page).fill('abc')
  // The shared money field shows its validation once the reader leaves the field (payments settings do the same).
  await thresholdInput(page).blur()
  await expect(page.getByTestId('purchase-order-threshold')).toContainText('اكتب مبلغًا صحيحًا لا يقل عن صفر.')
  await saveButton(page).click()
  expect(patches).toHaveLength(0)
})

test('a stale save keeps the draft, offers a reload and then shows the current values', async ({ page }) => {
  await openSettings(page)
  const card = approvalCard(page)
  await chooseOption(card, /اعتماد كل الأوامر/)
  // Someone else saved in the meantime, so the revision this page holds is stale.
  settings = makeSettings({ order_approval: 'above_threshold', order_threshold: 900, revision: 2 })
  await saveButton(page).click()
  await expect(card.getByRole('alert')).toContainText('غيّر شخص آخر هذه الإعدادات بعد فتحك الصفحة')
  await expect(card.getByRole('radio', { name: /اعتماد كل الأوامر/ })).toBeChecked()
  const reload = card.getByRole('button', { name: 'تحميل القيم الحالية' })
  await expect(reload).toBeVisible()
  await reload.click()
  await expect(card.getByRole('radio', { name: /اعتماد ما يتجاوز حدًّا/ })).toBeChecked()
  await expect(thresholdInput(page)).toHaveValue('900')
  await expect(card.getByRole('alert')).toHaveCount(0)
})

test('approval without a published process is refused at the mode, then the default process makes the gate ready', async ({ page }) => {
  await openSettings(page)
  const card = approvalCard(page)
  await expect(page.getByTestId('purchase-approval-process-status')).toContainText('غير جاهزة')
  await chooseOption(card, /اعتماد كل الأوامر/)
  rejectNextPatch = { status: 422, body: { code: 'approval_process_missing', field: 'order_approval', message: 'No approval process is published' } }
  await saveButton(page).click()
  await expect(card.getByRole('alert')).toContainText('لا توجد عملية اعتماد منشورة لأوامر الشراء')
  await expect(card.getByRole('radio', { name: /اعتماد كل الأوامر/ })).toBeChecked()

  await card.getByTestId('purchase-create-default-process').click()
  await expect(card.getByText('إنشاء عملية اعتماد من مرحلتين؟')).toBeVisible()
  expect(processRequests).toBe(0)
  await card.getByRole('button', { name: 'إنشاء العملية' }).click()
  await expect(page.getByTestId('purchase-approval-process-status')).toContainText('جاهزة')
  await expect(card.getByText('العملية «اعتماد أوامر الشراء» منشورة وجاهزة للبتّ.')).toBeVisible()
  await expect(card.getByTestId('purchase-create-default-process')).toHaveCount(0)
  expect(processRequests).toBe(1)

  // The draft survived the refresh and now saves.
  await saveButton(page).click()
  await expect(saveBar(page)).toBeHidden()
  expect(patches.at(-1)?.body.order_approval).toBe('always')
})

test('a viewer reads the fields disabled with a view-only note, no save bar and no process button', async ({ page }) => {
  mode = 'viewer'
  await openSettings(page)
  await expect(page.getByTestId('purchase-settings-readonly')).toContainText('إدارة إعدادات المشتريات')
  await expect(approvalCard(page).getByRole('radio', { name: /بلا اعتماد/ })).toBeDisabled()
  await expect(thresholdInput(page)).toBeDisabled()
  await expect(page.getByTestId('purchase-create-default-process')).toHaveCount(0)
  await expect(saveBar(page)).toHaveCount(0)
  await expect(page.getByTestId('purchase-receipt-effective')).toContainText('يدوي')
  await expect(page.getByTestId('purchase-presets')).toHaveCount(0)
})

test('the receipt card shows the mode in force and the presets card is absent while the list is empty', async ({ page }) => {
  await openSettings(page)
  await expect(page.getByTestId('purchase-receipt-mode').getByRole('radio', { name: /يدوي/ })).toBeChecked()
  await expect(page.getByTestId('purchase-receipt-effective')).toContainText('يدوي')
  await expect(page.getByTestId('purchase-presets')).toHaveCount(0)
})

test('a preset the server offers is listed on the Settings tab and says when the settings already match it', async ({ page }) => {
  presets = [{ key: 'trading', values: { receipt_mode: 'manual' }, matches: true }, { key: 'services', values: { receipt_mode: 'manual' }, matches: true }]
  await openSettings(page)
  await expect(page.getByTestId('settings-domain-tab-purchase')).toHaveAttribute('aria-current', 'page')
  await page.getByTestId('settings-domain-tab-settings').click()
  await expect(page.getByTestId('settings-domain-tab-settings')).toHaveAttribute('aria-current', 'page')
  await expect(page).toHaveURL(/tab=settings/)
  const list = page.getByTestId('purchase-presets')
  await expect(list).toBeVisible()
  await chooseOption(list, /^تجارة/)
  await expect(page.getByTestId('purchase-preset-same')).toBeVisible()
  expect(patches).toHaveLength(0)
})

for (const { locale, dir } of [{ locale: 'ar' as const, dir: 'rtl' }, { locale: 'en' as const, dir: 'ltr' }]) {
  for (const width of [390, 1440]) {
    test(`the purchase settings fit without sideways scroll in ${locale} at ${width}px`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width, height: 900 })
      await openSettings(page, locale)
      await expect(page.locator('html')).toHaveAttribute('dir', dir)
      await expect(page.getByTestId('purchase-receipt-effective')).toBeVisible()
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      await page.screenshot({ path: testInfo.outputPath(`purchase-settings.${locale}.${width}.png`), fullPage: true })
    })
  }
}
