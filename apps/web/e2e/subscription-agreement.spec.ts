import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'
import { aiTopupRequestSchema, customerAgreementAnswerSchema, type SubscriptionView } from '@liwan/commercial-contracts'
import { fitsWidth, login, open } from './tasmim6-commercial-helpers'

// The agreement on the subscription page and the AI balance purchase, against the stub control plane (commercial-mock-routes.mjs).
// The page reads the subscription while it renders on the server, which a browser route cannot answer: load another page first, then reach /subscription through the shell link so the browser makes the reads.
const { subscription } = JSON.parse(readFileSync(new URL('./commercial-fixtures.json', import.meta.url), 'utf8')) as { subscription: SubscriptionView }
const terms = (over: Record<string, unknown> = {}) => ({
  id: '00000000-0000-4000-8000-000000000050', version: 1, status: 'active', issued_at: '2026-10-01T08:00:00.000Z', apps: ['pmo', 'ai', 'hr'], users: 10, storage_mb: 20480, extra_branches: 1,
  ai_allowance_units: null, trial_days: 0, cadence: { unit: 'month', count: 1 }, term_months: 12, end_date: null, recurring_minor: 150000, setup_fee_minor: 0, currency: 'SAR', exponent: 2, starts: 'now', ...over,
})
const waiting = (over: Record<string, unknown> = {}) => terms({ id: '00000000-0000-4000-8000-000000000051', version: 2, status: 'issued', ...over })
test.beforeEach(async ({ page }) => { await login(page) })

async function reopenSubscription(page: import('@playwright/test').Page, answer: unknown, view: unknown = subscription) {
  await open(page, '/subscription/branches')
  await page.route('**/api/commercial/v1/agreement', route => route.fulfill({ json: customerAgreementAnswerSchema.parse(answer) }))
  await page.route('**/api/commercial/v1/subscription', route => route.fulfill({ json: view }))
  await page.getByTestId('context-link-subscription').click()
}

test('the subscription page shows the agreement in force: applications, capacity, amount, term and next renewal', async ({ page }) => {
  await open(page, '/subscription')
  const agreement = page.getByTestId('agreement')
  await expect(agreement.getByTestId('agreement-apps').getByRole('listitem')).toHaveCount(3)
  await expect(agreement.getByTestId('agreement-users')).toContainText('10')
  await expect(agreement.getByTestId('agreement-storage')).toContainText('20')
  await expect(agreement.getByTestId('agreement-branches')).toContainText('1')
  await expect(agreement.getByTestId('agreement-amount')).toContainText('1,500.00')
  await expect(agreement.getByTestId('agreement-term')).toContainText('12')
  await expect(agreement.getByTestId('agreement-renewal')).toBeVisible()
  await expect(page.getByTestId('pending-agreement')).toHaveCount(0)
  // Nothing of how the deal was priced reaches the page.
  const text = await page.getByRole('main').innerText()
  expect(text).not.toMatch(/guide|floor|seller|السعر الاسترشادي|الحد الأدنى للسعر|البائع/i)
  for (const word of ['باقة', 'خطة']) expect(text).not.toContain(word)
})

test('a change that starts on the renewal day shows beside the agreement in force, with its date and amount', async ({ page }) => {
  await reopenSubscription(page, { active: terms(), pending: waiting({ starts: 'renewal', users: 15, recurring_minor: 210000 }) })
  const pending = page.getByTestId('pending-agreement')
  await expect(pending).toBeVisible()
  await expect(pending.getByTestId('agreement-starts')).toBeVisible()
  await expect(pending.getByTestId('agreement-amount')).toContainText('2,100.00')
  await expect(pending.getByTestId('agreement-users')).toContainText('15')
  await expect(page.getByTestId('agreement').getByTestId('agreement-amount')).toContainText('1,500.00')
  await expect(page.getByTestId('pending-agreement-payment')).toHaveCount(0)
})

test('an unpaid first deal is one card with the first invoice total and the way to pay it', async ({ page }) => {
  await reopenSubscription(page, { active: null, pending: waiting({ version: 1, setup_fee_minor: 100000 }) }, { ...subscription, state: 'pending', current_period: null, applied: null, target: null, renewal_at: null })
  const pending = page.getByTestId('pending-agreement')
  await expect(pending.getByTestId('agreement-setup-fee')).toContainText('1,000.00')
  await expect(pending.getByTestId('agreement-amount')).toContainText('1,500.00')
  await expect(pending.getByTestId('agreement-first-total')).toContainText('2,500.00')
  // One card: no empty agreement card above it.
  await expect(page.getByTestId('agreement')).toHaveCount(0)
  await expect(page.getByTestId('pending-agreement-payment')).toHaveAttribute('data-state', 'awaiting_payment')
  await expect(page.getByTestId('pending-agreement-pay')).toHaveAttribute('href', /\/subscription\/pay\/order-pay-1$/)
  await expect(page.getByTestId('ai-balance')).toHaveCount(0)
})

test('an agreement that could not be read says so and leaves the rest of the page', async ({ page }) => {
  await open(page, '/subscription/branches')
  await page.route('**/api/commercial/v1/agreement', route => route.fulfill({ status: 503, json: { code: 'unavailable', message: 'down' } }))
  await page.getByTestId('context-link-subscription').click()
  await expect(page.getByTestId('agreement').getByRole('status')).toBeVisible()
  await expect(page.getByTestId('payment-method')).toBeVisible()
})

test('the AI balance is bought in two steps: choose, see and confirm the amount, then pay; nothing is ordered before the confirmation', async ({ page }) => {
  const posts: Array<Record<string, unknown>> = []
  page.on('request', request => { if (request.method() === 'POST' && request.url().includes('/api/commercial/v1/ai-topups')) posts.push(request.postDataJSON()) })
  await open(page, '/subscription')
  await page.getByTestId('ai-balance').getByRole('link').click()
  await expect(page).toHaveURL(/\/subscription\/ai-balance$/)
  const amounts = page.getByRole('radio')
  await expect(page.getByTestId('page-header-trail')).not.toContainText('رجوع')
  await expect(amounts).toHaveCount(4)
  await expect(amounts.first()).toBeEnabled()
  await expect(page.getByTestId('ai-balance-continue')).toBeDisabled()
  await amounts.nth(1).check({ force: true })
  await page.getByTestId('ai-balance-continue').click()
  const confirm = page.getByTestId('inline-confirm')
  await expect(confirm).toContainText('100.00')
  expect(posts).toEqual([])
  await page.getByTestId('inline-confirm-action').click()
  await expect(page).toHaveURL(/\/subscription\/pay\/order-topup-1$/)
  expect(posts).toHaveLength(1)
  expect(aiTopupRequestSchema.parse(posts[0])).toMatchObject({ amount_minor: 10000, expected_subscription_revision: subscription.revision })
  await expect(page.getByTestId('pay-amount')).toContainText('100.00')
  // The same amount bought again from a later page is a new order, not the first one.
  await open(page, '/subscription/ai-balance')
  await expect(page.getByRole('radio').first()).toBeEnabled()
  await page.getByRole('radio').nth(1).check({ force: true })
  await page.getByTestId('ai-balance-continue').click()
  await page.getByTestId('inline-confirm-action').click()
  await expect(page).toHaveURL(/\/subscription\/pay\/order-topup-\d+$/)
  expect(posts).toHaveLength(2)
  expect(posts[1]!.idempotency_key).not.toBe(posts[0]!.idempotency_key)
})

for (const [code, status, words] of [
  ['revision_conflict', 409, 'تغيّر اشتراكك'], ['ai_topup_amount_not_offered', 422, 'غير معروض'], ['ai_balance_limit_exceeded', 422, 'الحد الأقصى'],
  ['subscription_change_pending', 409, 'ما زالت دفعة'], ['subscription_suspended', 409, 'معلّق'],
] as const) {
  test(`a refused purchase (${code}) is said in words and leaves the choice in place`, async ({ page }) => {
    await open(page, '/subscription/ai-balance')
    await page.route('**/api/commercial/v1/ai-topups', route => (route.request().method() === 'POST' ? route.fulfill({ status, json: { code, message: 'Refused' } }) : route.continue()))
    await expect(page.getByRole('radio').first()).toBeEnabled()
    await page.getByRole('radio').first().check({ force: true })
    await page.getByTestId('ai-balance-continue').click()
    await page.getByTestId('inline-confirm-action').click()
    await expect(page.getByTestId('ai-balance-refusal')).toContainText(words)
    await expect(page).toHaveURL(/\/subscription\/ai-balance$/)
  })
}

test('a reader who does not manage the subscription is offered no balance purchase and the page says why', async ({ page }) => {
  await open(page, '/subscription')
  await page.route('**/api/v1/me', async route => { const response = await route.fetch(); const value = await response.json(); await route.fulfill({ json: { ...value, capabilities: ['access.users.read'] } }) })
  await page.getByTestId('context-link-subscription-branches').click()
  await page.getByTestId('context-link-subscription').click()
  await expect(page.getByTestId('agreement')).toBeVisible()
  await expect(page.getByTestId('ai-balance')).toHaveCount(0)
})

test('the agreement and the balance purchase fit the phone', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  for (const path of ['/subscription', '/subscription/ai-balance']) { await open(page, path); expect(await fitsWidth(page)).toBe(true) }
})
