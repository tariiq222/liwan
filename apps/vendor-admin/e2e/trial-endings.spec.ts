import { expect, test, type Page, type Route } from '@playwright/test'
import { hydrated, login, navigateClient, open } from './commercial-helpers'

// The screens of a trial that ends, a subscription that stops for non-payment and one that is cancelled: the trial dialog shows the old and the new end,
// ending a subscription now names what it voids, a refund names the day the customer asked, and our suspension stands beside the subscription's own state.
// Set B4_SHOTS to a folder to also save a screenshot of each at 1440 and 390 (the review of these screens uses them).
const SHOTS = process.env.B4_SHOTS
const shot = async (page: Page, name: string) => { if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}-${page.viewportSize()?.width}.png`, fullPage: false }) }

type Patch = Record<string, unknown>
/** Serves the customer's subscription as a patched copy, wherever the page reads it, and its invoices as given. */
async function serve(page: Page, patch: Patch, invoices?: Record<string, unknown>[]) {
  const patched = async (route: Route, pick: (body: any) => any, put: (body: any, sub: any) => any) => {
    const response = await route.fetch(); const body = await response.json()
    await route.fulfill({ response, json: put(body, { ...pick(body), ...patch }) })
  }
  await page.route('**/api/vendor/v1/commercial/customers/00000000-0000-4000-8000-00000000c001', route => patched(route, body => body.subscription, (body, sub) => ({ ...body, subscription: sub })))
  await page.route('**/api/vendor/v1/commercial/subscriptions/sub-alpha', route => patched(route, body => body, (_body, sub) => sub))
  if (invoices) await page.route('**/api/vendor/v1/commercial/invoices?**', route => route.fulfill({ json: { items: invoices, total: invoices.length, summary: { outstanding: [] } } }))
}
const money = (minor: number) => ({ currency: 'SAR', exponent: 2, minor })
const invoice = (over: Record<string, unknown> = {}) => ({ id: 'inv-open', number: 'INV-0042', customer_id: '00000000-0000-4000-8000-00000000c001', customer_name: 'شركة ألفا', subscription_id: 'sub-alpha', order_id: null, kind: 'renewal', status: 'issued', currency: 'SAR', lines: [],
  subtotal: money(300000), tax: money(45000), total: money(345000), period_start: '2027-01-15', period_end: '2027-02-15', issued_at: '2027-01-08T08:00:00.000Z', due_at: '2027-01-14T21:00:00.000Z', paid_at: null, tax_label: null, official_tax_invoice: false,
  adjustments: [], bank_transfer_claim: null, transfer_review: null, refund: { refundable: false, first_payment: false, until: null, window_days: 14, locks_subscription: false }, voidable: true, void_block: null, ...over })
const TRIAL_END = '2027-02-01T09:00:00.000Z'

async function customerPage(page: Page, patch: Patch, invoices?: Record<string, unknown>[]) {
  await open(page, '/customers')
  await hydrated(page)
  await serve(page, patch, invoices)
  await navigateClient(page, '/customers/00000000-0000-4000-8000-00000000c001?tab=subscription')
  await expect(page.getByTestId('customer-badges')).toBeVisible()
}

for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
  test.describe(`trial endings, ${viewport.width}px`, () => {
    test.use({ viewport })
    test.beforeEach(async ({ page }) => { await login(page) })
    // The page reads its data again after an action: a handler still fetching that answer when the test ends is dropped with the page, and is no failure.
    test.afterEach(async ({ page }) => { await page.unrouteAll({ behavior: 'ignoreErrors' }) })

    test('extending a running trial shows the old and the new end before confirming, and sends the days and the reason', async ({ page }) => {
      await customerPage(page, { state: 'trialing', trial_ends_at: TRIAL_END, trial_reopenable: false })
      // No way to end a trial by hand any more.
      await expect(page.getByRole('button', { name: 'إنهاء التجربة الآن' })).toHaveCount(0)
      await page.getByTestId('trial-extend').click()
      await page.getByLabel('عدد الأيام').fill('7')
      const dates = page.getByTestId('trial-dates')
      await expect(dates).toContainText('01/02/2027'); await expect(dates).toContainText('08/02/2027')
      await page.getByLabel('السبب').last().fill('العميل ما زال يجرّب النظام')
      await shot(page, 'vendor-trial-extend')
      let sent: unknown
      await page.route('**/api/vendor/v1/commercial/trials/sub-alpha/extend', async (route) => { sent = route.request().postDataJSON(); await route.fulfill({ json: { customer_id: '00000000-0000-4000-8000-00000000c001', trial_ends_at: '2027-02-08T09:00:00.000Z' } }) })
      await page.getByTestId('inline-confirm-action').last().click()
      await expect.poll(() => sent).toEqual({ days: 7, reason: 'العميل ما زال يجرّب النظام' })
    })

    test('a stopped trial is reopened, and says why when it cannot be', async ({ page }) => {
      await customerPage(page, { state: 'suspended', trial_ends_at: '2027-01-01T09:00:00.000Z', trial_reopenable: true })
      await page.getByTestId('trial-extend').click()
      await expect(page.getByTestId('trial-dates')).toContainText('01/01/2027')
      await shot(page, 'vendor-trial-reopen')
      await page.unrouteAll({ behavior: 'ignoreErrors' })
      await serve(page, { state: 'suspended', trial_ends_at: '2027-01-01T09:00:00.000Z', trial_reopenable: false })
      await navigateClient(page, '/customers')
      await navigateClient(page, '/customers/00000000-0000-4000-8000-00000000c001?tab=subscription')
      await expect(page.getByTestId('trial-not-reopenable')).toContainText('دفع العميل عن فترة')
      // A stopped trial has no days remaining, whatever date its end holds.
      await expect(page.getByTestId('trial-facts')).not.toContainText('الأيام المتبقية')
      await shot(page, 'vendor-trial-not-reopenable')
      await page.unrouteAll({ behavior: 'ignoreErrors' })
      await serve(page, { state: 'suspended', trial_ends_at: '2027-01-01T09:00:00.000Z', trial_reopenable: false, used_period_unpaid: true })
      await navigateClient(page, '/customers')
      await navigateClient(page, '/customers/00000000-0000-4000-8000-00000000c001?tab=subscription')
      await expect(page.getByTestId('trial-not-reopenable')).toContainText('فترة استخدمها')
      await shot(page, 'vendor-trial-owes-used-period')
    })

    test('ending a subscription now names the unpaid invoices it voids and the one for a period the customer used', async ({ page }) => {
      const rejected = invoice({ id: 'inv-rejected', status: 'void', transfer_review: { state: 'rejected', activated: true, receipt_id: '00000000-0000-4000-8000-0000000000a1', reference: 'R-1', value_date: '2027-01-10', recorded_by: 'a', recorded_by_name: null, reviewed_by: 'b', reviewed_by_name: null, reviewed_at: '2027-01-12T09:00:00.000Z', reason_code: 'not_received', replacement_invoice_id: 'inv-owed' } })
      await customerPage(page, { state: 'suspended', trial_ends_at: null }, [invoice({ id: 'inv-owed', number: 'INV-0043' }), rejected])
      await page.getByTestId('cancel-now-action').click()
      await expect(page.getByTestId('cancel-now-voided')).toContainText('1')
      await expect(page.getByTestId('cancel-now-used')).toBeVisible()
      await page.getByLabel('السبب (من 3 إلى 1000 حرف)').last().fill('انتهى العقد')
      await shot(page, 'vendor-cancel-now')
      let sent: unknown
      await page.route('**/api/vendor/v1/commercial/subscriptions/sub-alpha/cancel-now', async (route) => { sent = route.request().postDataJSON(); await route.fulfill({ json: {} }) })
      await page.getByTestId('inline-confirm-action').last().click()
      await expect.poll(() => sent).toEqual({ reason: 'انتهى العقد' })
    })

    test('our suspension is a second badge beside the subscription state, and resuming is offered for it', async ({ page }) => {
      await customerPage(page, { state: 'suspended', trial_ends_at: null, vendor_suspended: true })
      await expect(page.getByTestId('vendor-suspension-badge')).toBeVisible()
      await expect(page.getByTestId('resume-subscription')).toBeVisible()
      await shot(page, 'vendor-suspension-beside-state')
    })

    test('a refund after the window closed asks for the day the customer asked, not after today', async ({ page }) => {
      await page.route('**/api/vendor/v1/commercial/invoices/inv-2', async (route) => {
        const response = await route.fetch(); const body = await response.json()
        await route.fulfill({ response, json: { ...body, paid_at: '2026-01-05T09:00:00.000Z', refund: { ...body.refund, refundable: false, first_payment: true, until: '2026-01-19T23:59:59+03:00' } } })
      })
      await open(page, '/invoices')
      await navigateClient(page, '/invoices/inv-2')
      const action = page.getByTestId('request-refund-action')
      await expect(action).toBeEnabled()
      await action.click()
      const date = page.getByTestId('request-refund-date')
      await expect(date).toBeVisible()
      await date.fill('2026-01-10')
      await page.getByLabel('السبب').last().fill('العميل طلب الاسترداد داخل المهلة')
      await shot(page, 'vendor-refund-request-day')
      let sent: Record<string, unknown> | undefined
      await page.route('**/api/vendor/v1/commercial/invoices/inv-2/refund-request', async (route) => { sent = route.request().postDataJSON(); await route.fulfill({ status: 422, json: { code: 'refund_request_date_invalid', message: 'x', field: 'requested_on' } }) })
      await page.getByTestId('inline-confirm-action').last().click()
      await expect.poll(() => sent).toMatchObject({ requested_on: '2026-01-10', reason: 'العميل طلب الاسترداد داخل المهلة' })
      await expect(page.getByTestId('request-refund-failure')).toContainText('يوم طلب العميل')
    })

    test('finance dismisses a customer\'s transfer claim with a reason', async ({ page }) => {
      await page.route('**/api/vendor/v1/commercial/invoices/inv-1', async (route) => {
        const response = await route.fetch(); const body = await response.json()
        await route.fulfill({ response, json: { ...body, status: 'issued', paid_at: null, bank_transfer_claim: { value_date: '2027-01-10', sender_reference: 'أحمد', claimed_at: '2027-01-11T09:00:00.000Z' } } })
      })
      await open(page, '/invoices')
      await navigateClient(page, '/invoices/inv-1')
      await page.getByTestId('claim-dismiss-action').click()
      await page.getByTestId('claim-dismiss-reason').click()
      await page.getByRole('option').first().click()
      await shot(page, 'vendor-claim-dismiss')
      let sent: unknown
      await page.route('**/api/vendor/v1/commercial/invoices/inv-1/transfer-claim/dismiss', async (route) => { sent = route.request().postDataJSON(); await route.fulfill({ json: { invoice_id: 'inv-1' } }) })
      await page.getByTestId('inline-confirm-action').last().click()
      await expect.poll(() => sent).toEqual({ reason_code: 'not_received' })
    })
  })
}
