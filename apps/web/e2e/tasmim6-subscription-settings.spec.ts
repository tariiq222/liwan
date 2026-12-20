import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'
import { orderSchema, type SubscriptionView } from '@liwan/commercial-contracts'
import { expectNoSecondH1, fitsWidth, login, mobileRows, open, rows } from './tasmim6-commercial-helpers'
test.beforeEach(async ({ page }) => { await login(page) })

test('subscription settings keep plan usage branches invoices and explicit auto renew consent', async ({ page }) => {
 await open(page,'/subscription'); await expectNoSecondH1(page)
 await expect(page.locator('[data-slot="record-section"]')).toHaveCount(7)
 await expect(page.getByTestId('usage-metric')).toHaveCount(2); await expect(page.getByTestId('usage-metric').filter({has:page.locator('[data-known="false"]')})).toHaveCount(0)
 await expect(page.locator('[data-testid="usage-metric"][data-known="false"]')).toHaveCount(1)
 await expect(page.getByTestId('branch-row')).toHaveCount(1); await expect(page.locator('a[href^="/subscription/invoices/inv-"]')).toHaveCount(2)
 const control=page.locator('[data-slot="auto-renew"]'); await expect(control.getByRole('button')).toBeDisabled()
 await expect(page.locator('[data-slot="payment-method"] [data-slot="no-card"]')).toBeVisible(); await expect(control.locator('[data-slot="needs-card"]')).toBeVisible()
})
test('a saved card shows masked beside the auto-renew control and never prints its id', async ({ page }) => {
 const { subscription, savedCard } = JSON.parse(readFileSync(new URL('./commercial-fixtures.json', import.meta.url), 'utf8')) as { subscription: SubscriptionView; savedCard: { id: string } }
 // The page reads the subscription during the server render, which a browser route cannot answer: load another page first, then reach /subscription through the shell link so the browser makes the read.
 await open(page,'/subscription/branches')
 await page.route('**/api/commercial/v1/subscription', route => route.fulfill({ json: { ...subscription, auto_renew: { enabled: true, consent_at: '2026-10-01T08:00:00.000Z', payment_method: savedCard } } }))
 await page.getByTestId('context-link-subscription').click()
 const panel=page.getByTestId('payment-method')
 await expect(panel.locator('[data-slot="card-number"]')).toHaveText('•••• 4242'); await expect(panel.locator('[data-slot="card-expiry"]')).toHaveText('03/30')
 await expect(panel.locator('[data-slot="card-state"]')).toHaveAttribute('data-state','active'); await expect(panel.locator('[data-slot="auto-renew"]')).toBeVisible()
 expect(await panel.innerText()).not.toContain(savedCard.id)
})
test('an order that is no longer pending shows its note and never posts an order', async ({ page }) => {
 const orders:string[]=[]; page.on('request',r=>{if(r.method()==='POST'&&r.url().includes('/api/commercial/v1/orders'))orders.push(r.url())})
 await open(page,'/subscription/status?order=order-x'); await expect(page.getByRole('main')).toContainText('هذا الطلب لم يعد معلّقًا.'); expect(orders).toEqual([])
})
test('branches offer no add or request without subscription management', async ({ page }) => {
 await open(page,'/subscription'); let intercepted=0
 await page.route('**/api/v1/me',async route=>{const response=await route.fetch();const value=await response.json();intercepted++;await route.fulfill({json:{...value,capabilities:['access.users.read']}})})
 await page.getByTestId('context-link-subscription-branches').click(); await expect.poll(()=>intercepted).toBeGreaterThan(0)
 await expect(page.getByRole('link',{name:'أضف فرعًا'})).toHaveCount(0); await expect(page.getByRole('link',{name:'اطلب فرعًا إضافيًا'})).toHaveCount(0)
})
test('the add and the request panels open closeable over their pages and subscription pages fit the phone', async ({ page }) => {
 await open(page,'/subscription/branches/new'); await expect(page.getByRole('dialog')).toBeVisible()
 await page.getByRole('button',{name:'إغلاق',exact:true}).click(); await expect(page.getByRole('dialog')).toHaveCount(0)
 await open(page,'/subscription/requests/new?topic=branches'); await expect(page.getByRole('dialog')).toBeVisible(); await expect(page.getByRole('main').getByTestId('payment-method')).toBeVisible()
 await page.getByRole('button',{name:'إغلاق',exact:true}).click(); await expect(page.getByRole('dialog')).toHaveCount(0)
 await page.setViewportSize({width:390,height:844})
 for(const path of ['/subscription','/subscription/status?order=order-x','/subscription/branches','/subscription/branches/new','/subscription/requests/new']) {await open(page,path);expect(await fitsWidth(page)).toBe(true)}
})


test('a paid order in automatic recovery polls for its updated status', async ({ page }) => {
  await open(page, '/subscription/branches')
  const { subscription } = JSON.parse(readFileSync(new URL('./commercial-fixtures.json', import.meta.url), 'utf8')) as { subscription: SubscriptionView }
  const paidOrder = orderSchema.parse({
    id: 'order-recovering', customer_id: subscription.customer_id, subscription_id: subscription.id,
    kind: 'change', charge_id: 'charge-recovering', target_revision_id: subscription.applied?.id,
    expected_applied_revision_id: subscription.applied?.id ?? null,
    payment_state: 'paid', fulfillment_state: 'needs_intervention',
    effective_at: null, idempotency_key: 'recovery-fixture', request_digest: 'recovery-fixture',
    due_now: { currency: 'SAR', exponent: 2, minor: 1000 }, created_at: '2026-12-01T21:00:00Z',
  })
  let allowRefundResponse = false
  let updates = 0
  await page.route('**/api/commercial/v1/subscription', route => {
    if (allowRefundResponse) updates += 1
    return route.fulfill({ json: { ...subscription, pending_order: allowRefundResponse ? { ...paidOrder, payment_state: 'refund_pending' } : paidOrder } })
  })
  await page.getByTestId('context-link-subscription-status').click()
  const outcome = page.getByTestId('order-outcome')
  await expect(outcome).toHaveAttribute('data-outcome', 'recovering')
  await expect(outcome).toContainText('جارٍ معالجة الطلب تلقائيًا')
  allowRefundResponse = true
  await expect(outcome).toHaveAttribute('data-outcome', 'refund', { timeout: 10_000 })
  expect(updates).toBeGreaterThan(0)
})
