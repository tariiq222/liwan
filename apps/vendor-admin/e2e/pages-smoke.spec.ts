import { expect, test, type Page } from '@playwright/test'
import { expectNoSecondH1, fitsWidth, login, navigateClient, open, RESTRICTED_EMAIL } from './commercial-helpers'

// Every moved page renders against the stub control plane for an owner: an h1, no console errors,
// no raw translation keys, no horizontal overflow.
const ALPHA = '00000000-0000-4000-8000-00000000c001'
const AGREEMENT = '00000000-0000-4000-8000-0000000a0001'
const CATALOG_VERSION = '00000000-0000-4000-8000-000000000401'

const PAGES = [
  '/overview', '/customers', `/customers/${ALPHA}`, `/customers/${ALPHA}/agreements/new`, `/customers/${ALPHA}/agreements/${AGREEMENT}`,
  ...['subscription', 'invoices', 'workspace', 'operations', 'history'].map(tab => `/customers/${ALPHA}?tab=${tab}`), '/customers/new', '/operations', '/operations/op-1',
  '/catalog/guide-prices', '/catalog/releases', `/catalog/releases/${CATALOG_VERSION}`, '/invoices', '/invoices/inv-1', '/ai-billing-settings', '/audit',
]
// Entries that only redirect: the destination is what renders.
const REDIRECTS: Record<string, string> = { '/': '/overview', '/tenants/tenant-1': `/customers/${ALPHA}` }
const RAW_KEY = /^(vendor|commercial|adminAuth|app|states)\.[A-Za-z0-9_.]+$/

async function expectCleanPage(page: Page, path: string, errors: string[]) {
  await open(page, path)
  await expectNoSecondH1(page)
  const lines = (await page.locator('body').innerText()).split('\n').map(line => line.trim())
  expect(lines.filter(line => RAW_KEY.test(line)), `${path} shows raw keys`).toEqual([])
  expect(await fitsWidth(page), `${path} overflows`).toBe(true)
  expect(errors, `${path} logged errors`).toEqual([])
}

test.describe('vendor admin pages render', () => {
  test.use({ viewport: { width: 1440, height: 900 } })
  let errors: string[]
  test.beforeEach(async ({ page }) => {
    errors = []
    page.on('pageerror', error => errors.push(error.message))
    page.on('console', message => { if (message.type() === 'error') errors.push(message.text()) })
    await login(page)
  })

  for (const path of PAGES) test(`${path}`, async ({ page }) => { await expectCleanPage(page, path, errors) })
  for (const [from, to] of Object.entries(REDIRECTS)) {
    test(`${from} redirects to ${to}`, async ({ page }) => {
      await page.goto(from)
      await expect.poll(() => new URL(page.url()).pathname).toBe(to)
      await expectCleanPage(page, to, errors)
    })
  }
})

test.describe('removed pages', () => {
  for (const path of ['/plans', '/plans/new', '/addons', '/catalog', '/catalog/apps/pmo', `/customers/${ALPHA}/change`, `/customers/${ALPHA}/terms/new`]) {
    test(`${path} answers 404`, async ({ page }) => {
      await login(page)
      expect((await page.request.get(path)).status()).toBe(404)
    })
  }
})

test.describe('list states', () => {
  test.beforeEach(async ({ page }) => { await login(page) })

  test('an empty commercial list shows no table and no raw key', async ({ page }) => {
    await open(page, '/overview')
    await page.route('**/api/vendor/v1/commercial/clients**', route => route.fulfill({ json: { items: [], total: 0 } }))
    await navigateClient(page, '/customers')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('العملاء')
    await expect(page.locator('[data-slot="data-table"] tbody tr')).toHaveCount(0)
    expect((await page.locator('body').innerText()).split('\n').filter(line => RAW_KEY.test(line.trim()))).toEqual([])
  })

  test('an upstream failure shows the error state', async ({ page }) => {
    await open(page, '/overview')
    await page.route('**/api/vendor/v1/commercial/clients**', route => route.fulfill({ status: 503, json: { code: 'vendor_unavailable', message: 'down' } }))
    await navigateClient(page, '/customers')
    await expect(page.locator('[data-slot="error-state"]')).toBeVisible()
  })

  test('a refused list shows the forbidden state', async ({ page }) => {
    await open(page, '/overview')
    await page.route('**/api/vendor/v1/commercial/clients**', route => route.fulfill({ status: 403, json: { code: 'forbidden', message: 'no' } }))
    await navigateClient(page, '/customers')
    await expect(page.locator('[data-slot="forbidden-state"]')).toBeVisible()
  })
})

test.describe('restricted role', () => {
  test('cannot use the form of a new customer', async ({ page }) => {
    await login(page, RESTRICTED_EMAIL)
    await page.goto('/customers/new')
    await expect(page.getByRole('textbox')).toHaveCount(0)
  })
})
