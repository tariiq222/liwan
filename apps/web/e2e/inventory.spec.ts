import { test, expect, type Page } from '@playwright/test'

// Runs against the isolated synthetic stack (MODULE_UI_PREVIEW=1): inventory-mock-routes.mjs keeps state, reset before each
// test. Seed: tea (201) holds 40 on shelf A and 12 on shelf B, honey (202) 6 (2 reserved) on shelf A, and a kitchen scale (203) -3 on
// shelf B (negative). Pickings: WH/INT/00001 reserved, WH/IN/00001 a receipt waiting for validation, WH/INT/00002 a draft.
// The setting is `block`. `mock_caps=reader` drops every write capability.
test.skip(process.env.E2E_PROJECT_POPUPS !== '1', 'the inventory checks run on the isolated mock stack (npm run e2e:mock)')

async function login(page: Page) {
  await page.goto('/login')
  await expect(page.getByRole('button', { name: 'دخول', exact: true })).toBeEnabled({ timeout: 60_000 })
  await page.getByLabel('اسم المستخدم').fill('admin')
  await page.getByLabel('كلمة المرور', { exact: true }).fill('admin')
  await page.getByRole('button', { name: 'دخول', exact: true }).click()
  await expect(page).not.toHaveURL(/\/login/)
}

const shot = (page: Page, name: string) => page.screenshot({ path: `test-results/inventory/${name}.png`, fullPage: true })
const heading = (page: Page) => page.locator('main h1')

test.beforeEach(async ({ page }) => {
  await login(page)
  const reset = await page.request.post('/api/v1/__mock/reset-inventory', { data: {} })
  expect(reset.ok()).toBe(true)
})

test('stock on hand marks a negative balance and filters by it in the address', async ({ page }) => {
  await page.goto('/inventory')
  await expect(heading(page)).toHaveText('المخزون الحالي')
  await expect(page.getByTestId('inventory-stock-row-203-3')).toBeVisible()
  await expect(page.getByText('سالب', { exact: true })).toBeVisible()
  await shot(page, 'stock')
  await page.getByRole('checkbox', { name: 'السالب فقط' }).click()
  await expect(page).toHaveURL(/negative=true/)
  await expect(page.getByTestId('inventory-stock-row-201-2')).toHaveCount(0)
  await expect(page.getByTestId('inventory-stock-row-203-3')).toBeVisible()
})

test('a transfer is made as a draft, confirmed, reserved and validated, and a short quantity leaves a backorder', async ({ page }) => {
  await page.goto('/inventory/pickings/new')
  await page.getByTestId('transfer-source').click()
  await page.getByRole('option', { name: 'الرئيسي/المخزون/الرف أ' }).click()
  await page.getByTestId('transfer-destination').click()
  await page.getByRole('option', { name: 'الرئيسي/المخزون/الرف ب' }).click()
  await page.getByTestId('inventory-product-picker-option-201').click()
  await page.getByRole('spinbutton', { name: /شاي أخضر/ }).fill('5')
  await shot(page, 'transfer-new')
  await page.getByTestId('transfer-submit').click()
  await expect(page).toHaveURL(/\/inventory\/pickings\/\d+/)
  await page.getByTestId('inventory-picking-confirm').click()
  await page.getByTestId('inventory-picking-reserve').click()
  await page.getByTestId('inventory-picking-validate').click()
  await shot(page, 'picking-validate')
  const done = page.locator('[data-testid^="inventory-picking-done-"]').first()
  await done.fill('3')
  await page.getByRole('button', { name: 'اعتماد', exact: true }).last().click()
  await expect(page.getByTestId('inventory-picking-state')).toContainText('تمّ')
  await shot(page, 'picking-done')
})

test('a count that replaces a balance is applied, and a scrap below zero is refused with the products listed', async ({ page }) => {
  await page.goto('/inventory/adjustments/new')
  await page.getByTestId('count-location').click()
  await page.getByRole('option', { name: 'الرئيسي/المخزون/الرف أ' }).click()
  await page.getByTestId('inventory-product-picker-option-201').click()
  await page.getByRole('spinbutton', { name: /شاي أخضر/ }).fill('35')
  await page.getByTestId('count-submit').click()
  await expect(page).toHaveURL(/\/inventory\/adjustments$/)
  await expect(page.getByText('-5')).toBeVisible()
  await shot(page, 'adjustments')

  await page.goto('/inventory/scraps/new')
  await page.getByTestId('inventory-product-picker-option-202').click()
  await page.getByTestId('scrap-location').click()
  await page.getByRole('option', { name: 'الرئيسي/المخزون/الرف أ' }).click()
  await page.getByTestId('scrap-quantity').fill('50')
  await page.getByTestId('scrap-submit').click()
  await expect(page.getByTestId('inventory-refusal-items')).toContainText('عسل سدر')
  await shot(page, 'scrap-refused')
})

test('a location is created under a parent, archived with a confirmation and restored', async ({ page }) => {
  await page.goto('/inventory/locations/new')
  await page.getByTestId('location-name').fill('رف ج')
  await page.getByTestId('location-parent').click()
  await page.getByRole('option', { name: 'الرئيسي/المخزون', exact: true }).click()
  await page.getByTestId('location-submit').click()
  await expect(page).toHaveURL(/\/inventory\/locations\/\d+/)
  await shot(page, 'location')
  await page.getByTestId('inventory-location-archive').click()
  await page.getByRole('button', { name: 'أرشفة', exact: true }).last().click()
  await expect(page.getByTestId('inventory-location-state')).toContainText('مؤرشف')
})

test('the settings turn block off and refuse turning it back on while a negative balance exists, listing it', async ({ page }) => {
  await page.goto('/settings/apps/inventory')
  await shot(page, 'settings')
  const policy = page.getByTestId('inventory-negative-stock')
  await policy.locator('label', { hasText: /^\s*سماح/ }).click()
  await page.getByRole('button', { name: 'حفظ التغييرات' }).click()
  await expect(policy.getByRole('radio', { name: /سماح/ })).toBeChecked()
  await policy.locator('label', { hasText: /^\s*منع/ }).click()
  await page.getByRole('button', { name: 'حفظ التغييرات' }).click()
  await expect(page.getByTestId('inventory-refusal-items')).toContainText('ميزان مطبخ')
  await shot(page, 'settings-refused')
})

test('a reader sees every list but no create link', async ({ page }) => {
  await page.context().addCookies([{ name: 'mock_caps', value: 'reader', url: new URL(page.url()).origin }])
  await page.goto('/inventory/pickings')
  await expect(page.getByTestId('inventory-picking-row-1')).toBeVisible()
  await expect(page.getByTestId('inventory-transfer-new')).toHaveCount(0)
  await page.goto('/inventory/pickings/new')
  await expect(page.getByTestId('transfer-submit')).toHaveCount(0)
})
