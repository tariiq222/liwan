import { expect, test } from '@playwright/test'
import { collectBrowserErrors, heading, MOCK_STACK_ONLY, trackRefusedRequests } from './support/mock-pages'
import { login } from './support/tasmim6'

test.skip(process.env.E2E_PROJECT_POPUPS !== '1', MOCK_STACK_ONLY)

// The customer's statement portal against payments-mock-routes.mjs: public, so every visitor step runs signed out (only
// the mock's reset needs a session). Statement 3 has the access token `tok-3`, a credit of 4,905 that covers
// invoice 3 and lowers the payable invoice 2 to 15,000, a paid invoice 4 and one saved card.
const PORTAL = '/pay/statement/3?access_token=tok-3'

let errors: string[]

test.beforeEach(async ({ page }) => {
  errors = collectBrowserErrors(page)
  await login(page)
  expect((await page.request.post('/api/v1/__mock/reset-payments', { data: {} })).status()).toBe(200)
  await page.context().clearCookies()
})

test.afterEach(() => {
  expect(errors, 'no page error and no console error').toEqual([])
})

test('opens with no session, in Arabic RTL, and fits a 390px phone', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const asked: string[] = []
  page.on('request', request => { if (request.url().includes('/api/v1/')) asked.push(new URL(request.url()).pathname) })
  await page.goto(PORTAL)
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  await expect(heading(page, 'كشف الحساب')).toBeVisible()
  await expect(page.getByTestId('statement-balance')).toContainText('15,000.00 SAR')
  await expect(page.getByTestId('statement-credit')).toHaveText(/رصيدك لدى الجهة المصدرة:\s*4,905\.00 SAR/)
  await expect(page.getByTestId('statement-open-invoices')).toContainText('INV/2026/0003')
  await expect(page.getByTestId('statement-open-invoices')).toContainText('INV/2026/0002')
  await expect(page.getByTestId('statement-open-invoices')).not.toContainText('INV/2026/0004')
  await expect(page.getByTestId('statement-payments')).toContainText('PAY/2026/0004')
  await expect(page.getByTestId('statement-cards')).toContainText('1234')
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  expect(asked.filter(path => path === '/api/v1/me')).toEqual([])
})

test('a wrong token shows an invalid link and no data', async ({ page }) => {
  const withoutRefusals = trackRefusedRequests(page, '/api/v1/public/payments')
  await page.goto('/pay/statement/3?access_token=wrong')
  await expect(page.getByTestId('statement-invalid')).toBeVisible()
  await expect(page.getByTestId('statement-balance')).toHaveCount(0)
  await expect(page).not.toHaveURL(/\/login/)
  errors = withoutRefusals(errors)
})

test('a double click on pay starts one payment, and the return follows the invoice', async ({ page }) => {
  let starts = 0
  await page.route('https://gateway.example/**', route => route.fulfill({ status: 200, contentType: 'text/html', body: '<!doctype html><title>gateway</title>' }))
  page.on('request', request => { if (request.method() === 'POST' && request.url().includes('/transactions')) starts += 1 })
  await page.goto(PORTAL)
  await page.getByTestId('statement-open-invoices').getByRole('link', { name: 'ادفع الفاتورة INV/2026/0002' }).click()
  await expect(page.getByTestId('pay-submit')).toBeEnabled()
  await page.getByTestId('pay-submit').dblclick()
  await expect(page).toHaveURL(/gateway\.example/)
  expect(starts).toBe(1)
  await page.goto('/payment/paymob/return?success=true')
  await expect(page).toHaveURL(/\/pay\/statement\/3\/invoices\/2\?access_token=tok-3&returned=1$/)
  await expect(page.getByTestId('pay-status-confirming')).toBeVisible()
})

test('the pay page of a statement takes the credit off, and the invoice\'s own link does not', async ({ page }) => {
  await page.goto('/pay/statement/3/invoices/2?access_token=tok-3')
  await expect(page.getByTestId('pay-amount-due')).toContainText('15,000.00')
  await expect(page.getByTestId('pay-credit')).toContainText('1,905.00 SAR')
  await expect(page.getByTestId('pay-total')).toContainText('16,905.00 SAR')
  await expect(page.getByTestId('pay-submit')).toContainText('15,000.00 SAR')
  await page.goto('/pay/invoice/2?access_token=tok-2')
  await expect(page.getByTestId('pay-submit')).toContainText('16,905.00 SAR')
  await expect(page.getByTestId('pay-credit')).toHaveCount(0)
})

test('an invoice the credit covers is shown as covered with no way to pay, in the list, on its page and after a return', async ({ page }) => {
  await page.goto(PORTAL)
  const open = page.getByTestId('statement-open-invoices')
  await expect(open).toContainText('يغطيها رصيدك')
  await expect(open.getByRole('link', { name: 'ادفع الفاتورة INV/2026/0003' })).toHaveCount(0)
  await open.getByRole('link', { name: 'عرض الفاتورة INV/2026/0003' }).click()
  await expect(page.getByTestId('pay-settleable')).toBeVisible()
  await expect(page.getByTestId('pay-submit')).toHaveCount(0)
  await page.goto('/pay/statement/3/invoices/3?access_token=tok-3&returned=1')
  await expect(page.getByTestId('pay-settleable')).toBeVisible()
  await expect(page.getByTestId('pay-status-confirming')).toHaveCount(0)
  await expect(page.getByTestId('pay-amount-label')).toHaveText('المبلغ المدفوع')
  await expect(page.getByTestId('pay-amount-due')).toContainText('5,000.00')
  await expect(page.getByTestId('pay-credit')).toContainText('3,000.00 SAR')
  await expect(page.getByTestId('pay-receipt-reference')).toContainText('PAY-INV-3')
  await expect(page.getByTestId('pay-print-receipt')).toBeEnabled()
})

test('the customer closes a covered invoice with the credit, and only by pressing the button', async ({ page }) => {
  const url = '**/api/v1/public/payments/statements/3/invoices/3?*'
  const sent: unknown[] = []
  page.on('request', request => { if (request.url().endsWith('/invoices/3/settlement')) sent.push(request.postDataJSON()) })
  await page.goto('/pay/statement/3/invoices/3?access_token=tok-3')
  await expect(page.getByTestId('settle-submit')).toBeEnabled()
  expect(sent).toEqual([])
  // The mock keeps no settled state (its reset needs a session): the read after the answer is worded here.
  await page.route(url, async route => {
    const answer = await route.fetch()
    await route.fulfill({ response: answer, json: { ...await answer.json(), status: 'paid', credit: 0, settleable: false, amount_paid: 8000 } })
  })
  await page.getByTestId('settle-submit').click()
  await expect(page.getByTestId('pay-paid')).toBeVisible()
  await expect(page.getByTestId('settle-submit')).toHaveCount(0)
  expect(sent).toEqual([{ access_token: 'tok-3' }])
})

test('a covered invoice that only credit notes would close has no button', async ({ page }) => {
  await page.route('**/api/v1/public/payments/statements/3/invoices/3?*', async route => {
    const answer = await route.fetch()
    await route.fulfill({ response: answer, json: { ...await answer.json(), settleable: false } })
  })
  await page.goto(PORTAL)
  // Before hydration the link is a full load that the server answers, past the route above.
  await expect(page.getByTestId('statement-cards').getByRole('button', { name: /حذف البطاقة/ })).toBeEnabled()
  await page.getByTestId('statement-open-invoices').getByRole('link', { name: 'عرض الفاتورة INV/2026/0003' }).click()
  await expect(page.getByTestId('pay-covered')).toContainText('تواصل مع الجهة المصدرة')
  await expect(page.getByTestId('settle-submit')).toHaveCount(0)
})

test('removing a card says automatic charges stop, then removes it', async ({ page }) => {
  await page.goto(PORTAL)
  const cards = page.getByTestId('statement-cards')
  await cards.getByRole('button', { name: /حذف البطاقة/ }).click()
  await expect(page.getByTestId('inline-confirm')).toContainText('ستتوقف الخصومات التلقائية')
  await page.getByTestId('inline-confirm-action').click()
  await expect(cards).toContainText('لا توجد بطاقات محفوظة')
})

test('a new card goes to the gateway only and is saved on return', async ({ page }) => {
  const ours: string[] = []
  let gatewayBody: Record<string, unknown> = {}
  page.on('request', request => { if (request.method() === 'POST' && request.url().includes('/api/v1/')) ours.push(request.postData() ?? '') })
  await page.route('https://api.moyasar.com/v1/tokens', async route => {
    gatewayBody = route.request().postDataJSON()
    await route.fulfill({ status: 201, contentType: 'application/json', headers: { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' }, body: JSON.stringify({ id: 'token_1', verification_url: 'https://bank.example/check' }) })
  })
  await page.route('https://bank.example/**', route => route.fulfill({ status: 200, contentType: 'text/html', body: '<!doctype html><title>bank</title>' }))
  await page.goto(PORTAL)
  await page.getByTestId('statement-add-card').click()
  await expect(page.getByTestId('statement-card-save')).toBeEnabled()
  await page.locator('input[autocomplete="cc-name"]').fill('Sara Ali')
  await page.locator('input[autocomplete="cc-number"]').fill('4111 1111 1111 1111')
  await page.locator('input[autocomplete="cc-exp-month"]').fill('12')
  await page.locator('input[autocomplete="cc-exp-year"]').fill('29')
  await page.locator('input[autocomplete="cc-csc"]').fill('123')
  await page.getByRole('checkbox').click()
  await page.getByTestId('statement-card-save').click()
  await expect(page).toHaveURL('https://bank.example/check')
  expect(gatewayBody).toMatchObject({ publishable_api_key: 'pk_test', number: '4111111111111111' })
  expect(gatewayBody).not.toHaveProperty('save_only')
  expect(ours.join()).not.toContain('4111')
  await page.goto('/pay/cards/return?id=token_1&status=active')
  await expect(page).toHaveURL(/\/pay\/statement\/3\?access_token=tok-3$/)
  await expect(page.getByTestId('statement-cards')).toContainText('4242')
})

test('the card return without a kept setup asks to reopen the link', async ({ page }) => {
  await page.goto('/pay/cards/return?id=token_1')
  await expect(page.getByTestId('card-return-lost')).toBeVisible()
})
