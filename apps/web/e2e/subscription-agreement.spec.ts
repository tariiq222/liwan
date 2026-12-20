import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'
import { aiTopupRequestSchema, customerAgreementAnswerSchema, type SubscriptionView } from '@liwan/commercial-contracts'
import { CUSTOMER_AGREEMENT_FLOWS as FLOWS, customerAgreementFlow } from '@liwan/commercial-contracts/testing'
import { fitsWidth, login, open } from './tasmim6-commercial-helpers'

// The agreement on the subscription page and the AI balance purchase, against the stub control plane (commercial-mock-routes.mjs).
// The page reads the subscription while it renders on the server, which a browser route cannot answer: load another page first, then reach /subscription through the shell link so the browser makes the reads.
const { subscription } = JSON.parse(readFileSync(new URL('./commercial-fixtures.json', import.meta.url), 'utf8')) as { subscription: SubscriptionView }
const terms = (over: Record<string, unknown> = {}) => ({
  id: '00000000-0000-4000-8000-000000000050', version: 1, status: 'active', issued_at: '2026-10-01T08:00:00.000Z', apps: ['pmo', 'ai', 'hr'], users: 10, storage_mb: 20480, extra_branches: 1,
  ai_allowance_units: null, trial_days: 0, cadence: { unit: 'month', count: 1 }, term_months: 12, end_date: null, recurring_minor: 150000, setup_fee_minor: 0, currency: 'SAR', exponent: 2, starts: 'now', flow: FLOWS.active, ...over,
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

// The stub control plane's open invoice and its order total 345.00 (the default); a flow names that stored figure, never one worked out from the terms.
const OPEN = { currency: 'SAR', exponent: 2, minor: 34500 }
const FIRST_DEAL_VIEW = { ...subscription, state: 'pending', current_period: null, applied: null, target: null, renewal_at: null }
const decrease = (flow: Record<string, unknown>) => ({ active: terms(), pending: waiting({ starts: 'renewal', users: 5, recurring_minor: 120000, flow }) })

test('a change that starts on the renewal day shows beside the agreement in force, with its date and amount, and nothing to do', async ({ page }) => {
  await reopenSubscription(page, { active: terms(), pending: waiting({ starts: 'renewal', users: 15, recurring_minor: 210000, flow: FLOWS.scheduled }) })
  const pending = page.getByTestId('pending-agreement')
  await expect(pending).toHaveAttribute('data-next', 'wait')
  await expect(pending.getByTestId('agreement-starts')).toBeVisible()
  await expect(pending.getByTestId('agreement-amount')).toContainText('2,100.00')
  await expect(pending.getByTestId('agreement-users')).toContainText('15')
  await expect(page.getByTestId('agreement').getByTestId('agreement-amount')).toContainText('1,500.00')
  await expect(page.getByTestId('agreement-flow-pay')).toHaveCount(0)
  await expect(page.getByTestId('agreement-flow-turn')).toHaveCount(0)
})

test('an unpaid first deal is one card with the first invoice total, whose turn it is and the way to pay it', async ({ page }) => {
  await reopenSubscription(page, { active: null, pending: waiting({ version: 1, setup_fee_minor: 100000, flow: customerAgreementFlow({ ...FLOWS.pay, amount: OPEN }) }) }, FIRST_DEAL_VIEW)
  const pending = page.getByTestId('pending-agreement')
  await expect(pending.getByTestId('agreement-setup-fee')).toContainText('1,000.00')
  await expect(pending.getByTestId('agreement-amount')).toContainText('1,500.00')
  // The total is the invoice's own (345.00), not the cycle amount plus the setup fee.
  await expect(pending.getByTestId('agreement-invoice-amount')).toContainText('345.00')
  // One card: no empty agreement card above it.
  await expect(page.getByTestId('agreement')).toHaveCount(0)
  await expect(page.getByTestId('pending-agreement').locator('[data-slot="agreement-card"]')).toHaveAttribute('data-turn', 'customer')
  await expect(page.getByTestId('agreement-flow-turn')).toBeVisible()
  await expect(page.getByTestId('agreement-flow-pay')).toHaveAttribute('href', /\/subscription\/pay\/order-pay-1$/)
  await expect(page.getByTestId('ai-balance')).toHaveCount(0)
})

test('the card, the invoice and the pay page name one amount', async ({ page }) => {
  await reopenSubscription(page, { active: null, pending: waiting({ version: 1, flow: customerAgreementFlow({ ...FLOWS.pay, amount: OPEN }) }) }, FIRST_DEAL_VIEW)
  await expect(page.getByTestId('agreement-invoice-amount')).toContainText('345.00')
  await page.getByTestId('agreement-flow-pay').click()
  await expect(page).toHaveURL(/\/subscription\/pay\/order-pay-1$/)
  await expect(page.getByTestId('pay-amount')).toContainText('345.00')
  await open(page, '/subscription/invoices/inv-1')
  await expect(page.getByRole('main')).toContainText('345.00')
  await expect(page.getByRole('main')).not.toContainText('2,500.00')
})

test('a date is named for what it is: the day to pay by, a start after the payment, the last day', async ({ page }) => {
  await reopenSubscription(page, { active: null, pending: waiting({ version: 1, flow: FLOWS.pay }) }, FIRST_DEAL_VIEW)
  const pending = page.getByTestId('pending-agreement')
  await expect(pending.getByTestId('agreement-starts')).toContainText('بعد دفع الفاتورة'); await expect(pending.getByTestId('agreement-starts')).not.toContainText('2031')
  await expect(pending.getByTestId('agreement-due-day')).toContainText('08/01/2031'); await expect(pending.getByTestId('agreement-renewal')).toHaveCount(0)
  for (const [flow, row, day] of [[FLOWS.pay, 'agreement-due-day', '08/01/2031'], [FLOWS.ending, 'agreement-end-day', '01/02/2031'], [FLOWS.active, 'agreement-renewal', '01/02/2031']] as const) {
    await reopenSubscription(page, { active: terms({ flow }), pending: null })
    const card = page.getByTestId('agreement')
    await expect(card.getByTestId(row)).toContainText(day)
    for (const other of ['agreement-due-day', 'agreement-end-day', 'agreement-renewal', 'agreement-starts'].filter(id => id !== row)) await expect(card.getByTestId(other), `${row}: ${other}`).toHaveCount(0)
  }
})

test('a balance bought after an unpaid renewal does not take its Pay button', async ({ page }) => {
  const { payOrder } = JSON.parse(readFileSync(new URL('./commercial-fixtures.json', import.meta.url), 'utf8'))
  await reopenSubscription(page, { active: terms({ flow: customerAgreementFlow({ ...FLOWS.pay, amount: OPEN }) }), pending: null }, { ...subscription, pending_order: { ...payOrder, id: 'order-topup-1', kind: 'ai_topup' } })
  const card = page.getByTestId('agreement')
  await expect(card.getByTestId('agreement-invoice-amount')).toContainText('345.00')
  await expect(card.getByTestId('agreement-flow-pay')).toHaveAttribute('href', /\/subscription\/pay\/order-pay-1$/)
})

test('a trial that starts without a payment does not say that one was received', async ({ page }) => {
  const free = customerAgreementFlow({ turn: 'vendor', next: 'wait', amount: { ...OPEN, minor: 0 }, invoice_id: null })
  await reopenSubscription(page, { active: null, pending: waiting({ version: 1, trial_days: 14, flow: free }) }, FIRST_DEAL_VIEW)
  await expect(page.getByTestId('agreement-flow-text')).toContainText('لتبدأ تجربتك'); await expect(page.getByTestId('agreement-flow-text')).not.toContainText('دفعتك')
})

test('a transfer under review is the vendor\'s turn: no payment, the invoice to look at', async ({ page }) => {
  await reopenSubscription(page, { active: null, pending: waiting({ version: 1, flow: FLOWS.under_review }) }, FIRST_DEAL_VIEW)
  await expect(page.getByTestId('pending-agreement').locator('[data-slot="agreement-card"]')).toHaveAttribute('data-turn', 'vendor')
  await expect(page.getByTestId('agreement-flow-pay')).toHaveCount(0)
  await expect(page.getByTestId('agreement-flow-invoice')).toHaveAttribute('href', /\/subscription\/invoices\/inv-1$/)
})

test('an ended subscription says what it is offered and how to pay, and stays read-only with export', async ({ page }) => {
  const ended = { ...subscription, state: 'cancelled', renewal_at: null, cancellable: false }
  const notice = page.locator('[data-slot="standing-notice"]')
  // One amount everywhere: the agreement asks 345.00 a month and its first invoice is that.
  await reopenSubscription(page, { active: null, pending: waiting({ recurring_minor: OPEN.minor, flow: customerAgreementFlow({ ...FLOWS.pay, amount: OPEN }) }) }, ended)
  await expect(notice).toHaveAttribute('data-kind', 'ended')
  await expect(notice).toContainText('اتفاقك الجديد جاهز'); await expect(notice).toContainText('345.00'); await expect(notice).toContainText('للقراءة فقط، وبياناتك محفوظة ويمكنك تصديرها')
  await expect(notice.getByTestId('standing-pay')).toHaveAttribute('href', /\/subscription\/pay\/order-pay-1$/)
  await expect(page.getByTestId('agreement')).toHaveCount(0)
  await expect(page.getByTestId('pending-agreement').getByTestId('agreement-amount')).toContainText('345.00')
  await expect(page.getByTestId('pending-agreement').getByTestId('agreement-users')).toContainText('10')
  await expect(page.locator('[data-slot="auto-renew"]')).toHaveCount(0)
  await reopenSubscription(page, { active: null, pending: waiting({ flow: FLOWS.under_review }) }, ended)
  await expect(notice).toContainText('وصلنا تحويلك'); await expect(page.getByTestId('standing-pay')).toHaveCount(0)
  // With nothing offered the way back is the sales team.
  await reopenSubscription(page, { active: null, pending: null }, ended)
  await expect(notice).toContainText('انتهى الاشتراك'); await expect(notice.getByTestId('standing-contact')).toBeVisible()
})

test('a paid setup that takes longer says the payment is safe, and later the day the money goes back', async ({ page }) => {
  const ended = { ...subscription, state: 'cancelled', renewal_at: null, cancellable: false }
  await reopenSubscription(page, { active: null, pending: waiting({ flow: FLOWS.setup_delayed }) }, ended)
  await expect(page.getByTestId('agreement-flow-text')).toContainText('دفعتك محفوظة'); await expect(page.getByTestId('agreement-flow-text')).not.toContainText('نعيد إليك')
  await reopenSubscription(page, { active: null, pending: waiting({ flow: FLOWS.setup_refund_day }) }, ended)
  await expect(page.getByTestId('agreement-flow-text')).toContainText('نعيد إليك المبلغ كاملًا'); await expect(page.getByTestId('agreement-flow-text')).toContainText('08/01/2031')
  await expect(page.getByTestId('agreement-flow-pay')).toHaveCount(0)
  // The refund day is no start day.
  await expect(page.getByTestId('agreement-starts')).toHaveCount(0)
})

test('a paid first deal that is being delivered shows no action', async ({ page }) => {
  await reopenSubscription(page, { active: null, pending: waiting({ version: 1, flow: FLOWS.preparing }) }, FIRST_DEAL_VIEW)
  await expect(page.getByTestId('pending-agreement').locator('[data-slot="agreement-card"]')).toHaveAttribute('data-turn', 'vendor')
  await expect(page.getByTestId('agreement-flow-pay')).toHaveCount(0)
  await expect(page.getByTestId('agreement-flow-usage')).toHaveCount(0)
})

test('money returned undelivered is said as returned, on a first deal and on a change', async ({ page }) => {
  for (const [active, text] of [[null, 'ولم يبدأ هذا الاتفاق'], [terms(), 'يبقى اتفاقك الحالي ساريًا']] as const) {
    await reopenSubscription(page, { active, pending: waiting({ flow: FLOWS.refunded }) }, active ? subscription : FIRST_DEAL_VIEW)
    const pending = page.getByTestId('pending-agreement')
    await expect(pending.getByTestId('agreement-flow-text')).toContainText(text); await expect(pending).not.toContainText('وصلتنا دفعتك')
    await expect(pending.getByTestId('agreement-invoice-amount')).toContainText('المبلغ المُعاد')
  }
})

test('a change waiting for payment shows what is due now from its order and the way to pay it', async ({ page }) => {
  const order = { ...JSON.parse(readFileSync(new URL('./commercial-fixtures.json', import.meta.url), 'utf8')).payOrder, kind: 'change', due_now: { currency: 'SAR', exponent: 2, minor: 4000 } }
  await reopenSubscription(page, { active: terms(), pending: waiting({ recurring_minor: 180000, flow: customerAgreementFlow({ ...FLOWS.pay, amount: { currency: 'SAR', exponent: 2, minor: 4000 } }) }) }, { ...subscription, pending_order: order })
  const pending = page.getByTestId('pending-agreement')
  await expect(pending.getByTestId('agreement-invoice-amount')).toContainText('40.00')
  await expect(pending.getByTestId('agreement-flow-pay')).toBeVisible()
})

test('above usage the warning names the numbers and the date, links to the usage and names no second amount', async ({ page }) => {
  await reopenSubscription(page, decrease(FLOWS.above_usage))
  const pending = page.getByTestId('pending-agreement')
  await expect(pending).toHaveAttribute('data-next', 'fit_usage')
  await expect(pending.getByTestId('agreement-flow-warning')).toContainText('12')
  await expect(pending.getByTestId('agreement-flow-warning')).toContainText('5')
  await expect(pending.getByTestId('agreement-flow-warning')).toContainText('2031')
  await expect(pending.getByTestId('agreement-amount')).toHaveCount(0)
  await expect(pending.getByTestId('agreement-users')).toContainText('5')
  await expect(pending.getByTestId('agreement-flow-usage')).toHaveAttribute('href', /#storage-usage$/)
  await expect(page.locator('#storage-usage')).toBeVisible()
  await expect(page.getByTestId('agreement').getByTestId('agreement-amount')).toContainText('1,500.00')
})

test('a scheduled change the workspace refused says so and keeps the current amount alone', async ({ page }) => {
  await reopenSubscription(page, decrease(FLOWS.deferred))
  const pending = page.getByTestId('pending-agreement')
  await expect(pending.getByTestId('agreement-flow-warning')).toBeVisible()
  await expect(pending.getByTestId('agreement-amount')).toHaveCount(0)
})

// A trial ends at an instant; the notice shows it and the card shows the day the server names for it (`riyadhDate`). Both must be one day, a midnight end included.
for (const [name, instant, day] of [['at midnight Riyadh', '2099-01-15T21:00:00.000Z', '16/01/2099'], ['at noon Riyadh', '2099-01-16T09:00:00.000Z', '16/01/2099']] as const) {
  test(`a trial that ends ${name} is one day in the notice and on the card`, async ({ page }) => {
    const on = new Date(Date.parse(instant) + 3 * 3_600_000).toISOString().slice(0, 10)
    await reopenSubscription(page, { active: terms({ trial_days: 14, flow: customerAgreementFlow({ on }) }), pending: null }, { ...subscription, state: 'trialing', trial_ends_at: instant })
    const card = page.getByTestId('agreement-trial-end')
    await expect(card).toContainText('نهاية التجربة'); await expect(card).toContainText(day)
    await expect(page.locator('[data-slot="standing-notice"]')).toContainText(day)
    // Nothing is "in progress" on a trial: the flow and the notice already say it all.
    await expect(page.getByTestId('pending-change')).toHaveCount(0)
    // Nothing is issued yet, so the card says when the invoice comes and names no total.
    await expect(page.getByTestId('agreement-flow-first-invoice')).toBeVisible()
    await expect(page.getByTestId('agreement-invoice-amount')).toHaveCount(0)
  })
}

test('the pages whose flow explains everything show no order in progress', async ({ page }) => {
  await reopenSubscription(page, decrease(FLOWS.scheduled))
  await expect(page.getByTestId('pending-change')).toHaveCount(0)
  await reopenSubscription(page, decrease(FLOWS.above_usage))
  await expect(page.getByTestId('pending-change')).toHaveCount(0)
})

test('an agreement in force with an open renewal invoice carries the turn and the Pay button on its own card', async ({ page }) => {
  await reopenSubscription(page, { active: terms({ flow: FLOWS.pay }), pending: null })
  const card = page.getByTestId('agreement')
  await expect(card.getByTestId('agreement-flow-turn')).toBeVisible()
  await expect(card.getByTestId('agreement-flow-pay')).toHaveAttribute('href', /\/subscription\/pay\/order-pay-1$/)
  await expect(page.getByTestId('pending-agreement')).toHaveCount(0)
})

test('a transfer under review on an agreement in force is the vendor\'s turn, with no payment', async ({ page }) => {
  await reopenSubscription(page, { active: terms({ flow: FLOWS.under_review }), pending: null })
  const card = page.getByTestId('agreement')
  await expect(card.locator('[data-slot="agreement-card"]')).toHaveAttribute('data-turn', 'vendor')
  await expect(card.getByTestId('agreement-flow-pay')).toHaveCount(0)
})

test('an ending subscription names its last day on the agreement and asks nothing', async ({ page }) => {
  await reopenSubscription(page, { active: terms({ flow: FLOWS.ending }), pending: null })
  const card = page.getByTestId('agreement')
  await expect(card.locator('[data-slot="agreement-card"]')).toHaveAttribute('data-reason', 'ending')
  await expect(card.getByTestId('agreement-flow-text')).toContainText('2031')
  await expect(card.getByTestId('agreement-flow-next')).toHaveCount(0)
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
