import { test, expect, type Page } from '@playwright/test'

// Runs against the isolated synthetic stack (MODULE_UI_PREVIEW=1): inventory-mock-routes.mjs keeps state, reset before each
// test. Stock is worth 890 (tea 40 + 12 at 12.5, honey 6 at 40), the books hold nothing, and a valued move sits in an open period,
// so switching the valuation is refused until a closing is posted. Days up to 2026-10-31 are locked.
// `mock_caps=reader` drops every manage right; `mock_stock_accounts=missing` leaves the stock journal and accounts unset.
test.skip(process.env.E2E_PROJECT_POPUPS !== '1', 'the inventory valuation checks run on the isolated mock stack (npm run e2e:mock)')

async function login(page: Page) {
  await page.goto('/login')
  await expect(page.getByRole('button', { name: 'دخول', exact: true })).toBeEnabled({ timeout: 60_000 })
  await page.getByLabel('اسم المستخدم').fill('admin')
  await page.getByLabel('كلمة المرور', { exact: true }).fill('admin')
  await page.getByRole('button', { name: 'دخول', exact: true }).click()
  await expect(page).not.toHaveURL(/\/login/)
}

const shot = (page: Page, name: string) => page.screenshot({ path: `test-results/inventory/${name}.png`, fullPage: true })

test.beforeEach(async ({ page }) => {
  await login(page)
  const reset = await page.request.post('/api/v1/__mock/reset-inventory', { data: {} })
  expect(reset.ok()).toBe(true)
})

test('switching the valuation is refused with stock held, and allowed once the closing is posted', async ({ page }) => {
  await page.goto('/settings/apps/inventory?tab=settings')
  await expect(page.getByTestId('settings-domain-tab-settings')).toHaveAttribute('aria-current', 'page')
  const valuation = page.getByTestId('inventory-valuation')
  await expect(valuation.getByRole('radio', { name: /دوري/ })).toBeChecked()
  await shot(page, 'valuation-settings')
  await valuation.locator('label', { hasText: /^\s*لحظي/ }).click()
  await page.getByRole('button', { name: 'حفظ التغييرات' }).click()
  await expect(page.getByTestId('inventory-valuation-in-use')).toContainText('4')
  await shot(page, 'valuation-refused')

  await page.getByTestId('inventory-valuation-closing-link').click()
  // The refused save leaves an unsaved draft, so leaving the page asks first.
  const dialog = page.getByTestId('unsaved-changes-dialog')
  await expect(dialog).toBeVisible()
  await dialog.getByRole('button', { name: 'المغادرة بدون حفظ' }).click()
  await expect(page).toHaveURL(/\/inventory\/valuation$/)
  await expect(page.locator('main h1')).toHaveText('تقييم المخزون')
  await expect(page.getByTestId('inventory-closing-debit')).toContainText('890.00')
  await expect(page.getByTestId('inventory-closing-credit')).toContainText('890.00')
  await shot(page, 'closing-preview')
  await page.getByTestId('inventory-closing-post').click()
  await page.getByRole('alert').getByRole('button', { name: 'ترحيل الإقفال', exact: true }).click()
  await expect(page.getByTestId('inventory-closing-result')).toContainText('STJ/2026/00001')
  await expect(page.getByTestId('inventory-closing-entry-link')).toHaveAttribute('href', /\/finance\/accounting\/entries\/\d+$/)
  await expect(page.getByTestId('inventory-closing-blocker-nothing_to_close')).toBeVisible()
  await expect(page.getByTestId('inventory-closing-post')).toBeDisabled()
  await shot(page, 'closing-posted')

  await page.goto('/settings/apps/inventory?tab=settings')
  await page.getByTestId('inventory-valuation').locator('label', { hasText: /^\s*لحظي/ }).click()
  await page.getByRole('button', { name: 'حفظ التغييرات' }).click()
  await expect(page.getByTestId('inventory-valuation').getByRole('radio', { name: /لحظي/ })).toBeChecked()
})

test('a reader sees the preview but cannot post it', async ({ page }) => {
  await page.context().addCookies([{ name: 'mock_caps', value: 'reader', url: new URL(page.url()).origin }])
  await page.goto('/inventory/valuation')
  await expect(page.getByTestId('inventory-closing-debit')).toContainText('890.00')
  await expect(page.getByTestId('inventory-closing-post')).toBeDisabled()
  await expect(page.getByTestId('inventory-closing-hint')).toContainText('إدارة')
  // The valuation card is the manager's: a reader's settings page has no such part.
  await page.goto('/settings/apps/inventory')
  await expect(page.getByTestId('inventory-negative-stock')).toBeVisible()
  await expect(page.getByTestId('inventory-valuation')).toHaveCount(0)
})

test('unset stock accounts block the closing and name why', async ({ page }) => {
  await page.context().addCookies([{ name: 'mock_stock_accounts', value: 'missing', url: new URL(page.url()).origin }])
  await page.goto('/inventory/valuation')
  await expect(page.getByTestId('inventory-closing-blocker-stock_accounts_missing')).toBeVisible()
  await expect(page.getByTestId('inventory-closing-post')).toBeDisabled()
  await shot(page, 'closing-blocked')
})

test('a tenant without Finance has no valuation card and no closing page link', async ({ page }) => {
  await page.context().addCookies([{ name: 'mock_feature_off', value: 'finance.enabled', url: new URL(page.url()).origin }])
  await page.goto('/settings/apps/inventory')
  await expect(page.getByTestId('inventory-negative-stock')).toBeVisible()
  await expect(page.getByTestId('inventory-valuation')).toHaveCount(0)
})
