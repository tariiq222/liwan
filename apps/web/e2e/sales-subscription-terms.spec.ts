import { test, expect, type Page } from '@playwright/test'

// Runs against the isolated synthetic stack (MODULE_UI_PREVIEW=1): sales-mock-routes.mjs keeps state, reset before each
// test. `mock_caps=sales_subscriptions` adds the Subscriptions rights the terms need; under `mock_subscription=live` the
// customer already has a live subscription.
test.skip(process.env.E2E_PROJECT_POPUPS !== '1', 'the sales checks run on the isolated mock stack (deploy/ci/e2e-mock.sh)')

// Exercise the browser's UTC calendar independently of the company's Riyadh day.
test.use({ timezoneId: 'UTC' })

const LIVE_REASON = 'لهذا العميل اشتراك قائم أصلًا'
const TERMS = { cycle: 'monthly', founding_ends_on: '2099-01-01', admin_name: 'سارة القحطاني', admin_login: 'sara@nakheel.sa' }

async function login(page: Page) {
  await page.goto('/login')
  await expect(page.getByRole('button', { name: 'دخول', exact: true })).toBeEnabled()
  await page.getByLabel('اسم المستخدم').fill('admin')
  await page.getByLabel('كلمة المرور', { exact: true }).fill('admin')
  await page.getByRole('button', { name: 'دخول', exact: true }).click()
  await expect(page).not.toHaveURL(/\/login/)
}

async function useCookie(page: Page, name: string, value: string) {
  await page.context().addCookies([{ name, value, url: new URL(page.url()).origin }])
}

async function openTermsForm(page: Page) {
  const trigger = page.getByTestId('row-actions-menu')
  await expect(trigger).toBeEnabled()
  await trigger.click()
  await page.getByRole('menuitem', { name: 'شروط الاشتراك', exact: true }).click()
  await expect(page.getByTestId('sales-subscription-form')).toBeVisible()
}

async function fillTerms(page: Page) {
  const day = page.getByTestId('sales-subscription-founding-ends-input')
  await expect(day).toBeEnabled()
  await day.click()
  // Riyadh may already be in the next month, disabling every date in the browser's current month.
  await page.getByRole('button', { name: 'الشهر المقبل', exact: true }).click()
  await page.locator('[data-reka-calendar-cell-trigger]:not([data-disabled]):not([data-outside-view])').last().click()
  await page.getByTestId('sales-subscription-admin-name-input').fill(TERMS.admin_name)
  await page.getByTestId('sales-subscription-admin-login-input').fill(TERMS.admin_login)
}

test.beforeEach(async ({ page }) => {
  await login(page)
  const reset = await page.request.post('/api/v1/public/sales/__mock/reset', { data: {} })
  expect(reset.ok()).toBe(true)
  await useCookie(page, 'mock_caps', 'sales_subscriptions')
})

test('terms are added to a draft quotation, shown on it and removed', async ({ page }) => {
  await page.goto('/sales/1')
  await openTermsForm(page)
  await fillTerms(page)
  await page.getByTestId('sales-subscription-save').click()

  await expect(page.getByTestId('sales-subscription-form')).toHaveCount(0)
  await expect(page.getByTestId('sales-subscription-cycle')).toHaveText('شهري')
  await expect(page.getByTestId('sales-subscription-admin-name')).toContainText(TERMS.admin_name)
  await expect(page.getByTestId('sales-subscription-line-0')).toContainText('باقة أساسية')

  await openTermsForm(page)
  await page.getByTestId('sales-subscription-remove').click()
  await page.getByTestId('inline-confirm-action').click()
  await expect(page.getByTestId('sales-subscription-form')).toHaveCount(0)
  await expect(page.getByTestId('sales-subscription')).toHaveCount(0)
})

test('a refused save shows why and stores nothing', async ({ page }) => {
  await useCookie(page, 'mock_subscription', 'live')
  await page.goto('/sales/1')
  await openTermsForm(page)
  await fillTerms(page)
  await page.getByTestId('sales-subscription-save').click()

  await expect(page.getByTestId('sales-subscription-form-error')).toContainText(LIVE_REASON)
  await expect(page.getByTestId('sales-subscription-admin-name-input')).toHaveValue(TERMS.admin_name)
  await expect(page.getByTestId('sales-subscription')).toHaveCount(0)
})

test('a quotation that can no longer open its subscription is not sent, and says why', async ({ page }) => {
  const created = await page.request.post('/api/v1/sales/orders', { data: { customer_id: 1, lines: [{ kind: 'product', product_id: 1, quantity: 1 }] } })
  expect(created.status()).toBe(201)
  const { id } = await created.json() as { id: number }
  expect((await page.request.put(`/api/v1/sales/orders/${id}/subscription`, { data: TERMS })).ok()).toBe(true)
  await useCookie(page, 'mock_subscription', 'live')

  await page.goto(`/sales/${id}`)
  await expect(page.getByTestId('sales-subscription-problem')).toContainText(LIVE_REASON)
  await page.getByTestId('sales-send').click()
  await expect(page.getByTestId('sales-action-error')).toContainText(LIVE_REASON)
})
