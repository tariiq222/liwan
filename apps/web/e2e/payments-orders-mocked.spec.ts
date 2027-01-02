import { expect, test, type Page } from '@playwright/test'
import { collectBrowserErrors, currentRoute, heading, MOCK_STACK_ONLY, openPage, trackRefusedRequests } from './support/mock-pages'
import { login, open, rows } from './support/tasmim6'

test.skip(process.env.E2E_PROJECT_POPUPS !== '1', MOCK_STACK_ONLY)

// The company's online orders against payments-mock-routes.mjs: 101 open and unpaid, 102 paid, 103 cancelled with
// 1,150 SAR to give back in one refund, 104 cancelled (800 SAR, partial refunds on), 105 needs attention, 106 cancelled
// in OMR (23.625, partial on), 107 processing, 108-125 paid ones so the list has a second page of five.
const LIST = '/settings/apps/payments/orders'
const TITLE = 'الطلبات الإلكترونية'

let errors: string[]

test.beforeEach(async ({ page }) => {
  errors = collectBrowserErrors(page)
  await login(page)
  expect((await page.request.post('/api/v1/__mock/reset-payments', { data: {} })).status()).toBe(200)
})

test.afterEach(() => {
  expect(errors, 'no page error and no console error').toEqual([])
})

const numberLink = (page: Page, id: number) => page.getByTestId(`payment-orders-row-${id}`)
const count = (page: Page) => page.getByTestId('payment-orders-result-count')
const refundMoves = (page: Page) => page.getByTestId('payment-order-moves').locator('tbody').getByTestId('payment-order-move-refund')
const amountInput = (page: Page) => page.getByTestId('payment-order-refund-amount').locator('input')
const submit = (page: Page) => page.getByTestId('payment-order-refund-submit')

/** The bodies of the refund requests this page sends from now on. */
function trackRefunds(page: Page): unknown[] {
  const sent: unknown[] = []
  page.on('request', (request) => { if (request.method() === 'POST' && request.url().endsWith('/refunds')) sent.push(request.postDataJSON()) })
  return sent
}

async function record(page: Page, reference: string, amount?: string) {
  await expect(submit(page)).toBeEnabled()
  if (amount !== undefined) await amountInput(page).fill(amount)
  await page.getByTestId('payment-order-refund-reference').fill(reference)
  await submit(page).click()
}

/** The requests for the parent settings page's own data this page sends from now on. */
function trackParentRequests(page: Page): string[] {
  const sent: string[] = []
  page.on('request', (request) => {
    const { pathname } = new URL(request.url())
    if (/^\/api\/v1\/payments\/(providers|settings)$/.test(pathname)) sent.push(pathname)
  })
  return sent
}

async function choose(page: Page, filter: string, option: string) {
  await page.getByTestId(`payment-orders-filter-${filter}`).click()
  await page.getByRole('option', { name: option, exact: true }).click()
}

test('the list renders its first page of orders', async ({ page }) => {
  await openPage(page, LIST, TITLE)
  await expect(rows(page)).toHaveCount(20)
  await expect(numberLink(page, 101)).toHaveText('S00101')
  await expect(count(page)).toContainText('25')
})

for (const { filter, query, option, ids } of [
  { filter: 'refund_due', query: 'refund_due=true', option: 'عليها مبلغ مستحق', ids: [103, 104, 106] },
  { filter: 'needs_attention', query: 'needs_attention=true', option: 'تحتاج مراجعة', ids: [105] },
  { filter: 'state', query: 'state=cancelled', option: 'ملغى', ids: [103, 104, 106] },
]) {
  test(`the ${filter} filter writes the address and survives a refresh and back`, async ({ page }) => {
    const expectFiltered = async () => {
      await expect(page).toHaveURL(new RegExp(`${LIST}\\?${query}$`))
      await expect(rows(page)).toHaveCount(ids.length)
      for (const id of ids) await expect(numberLink(page, id)).toBeVisible()
      await expect(page.getByTestId(`payment-orders-filter-${filter}`)).toContainText(option)
    }
    await openPage(page, LIST, TITLE)
    await choose(page, filter, option)
    await expectFiltered()
    await page.reload()
    await expectFiltered()
    await numberLink(page, ids[0]!).click()
    await expect(page.getByTestId('payment-order-page')).toBeVisible()
    await page.goBack()
    await expectFiltered()
  })
}

for (const { name, path, title } of [
  { name: 'the list', path: LIST, title: TITLE },
  { name: 'a record', path: `${LIST}/102`, title: 'الطلب S00102' },
]) {
  test(`${name} renders alone, without the payment settings or their requests`, async ({ page }) => {
    const sent = trackParentRequests(page)
    await openPage(page, path, title)
    await page.waitForLoadState('networkidle')
    await expect(page.getByTestId('payments-orders-row')).toHaveCount(0)
    await expect(page.getByTestId('payments-providers')).toHaveCount(0)
    expect(sent).toEqual([])
  })
}

test('the second page is written in the address and can be opened from it', async ({ page }) => {
  await openPage(page, LIST, TITLE)
  await expect(rows(page)).toHaveCount(20)
  await page.getByTestId('payment-orders-table').locator('xpath=following::*[@data-slot="list-footer"][1]').getByRole('button', { name: /2/ }).click()
  await expect(page).toHaveURL(new RegExp(`${LIST}\\?page=2$`))
  await expect(rows(page)).toHaveCount(5)
  await page.goto('/')
  await open(page, `${LIST}?page=2`)
  await expect(rows(page)).toHaveCount(5)
  await expect(numberLink(page, 121)).toBeVisible()
})

test('a record opened from a row returns to the list with its filters', async ({ page }) => {
  await openPage(page, `${LIST}?state=cancelled`, TITLE)
  await numberLink(page, 104).click()
  await expect(heading(page, 'الطلب S00104')).toBeVisible()
  expect(currentRoute(page)).toBe(`${LIST}/104?state=cancelled`)
  await page.getByRole('main').getByRole('link', { name: TITLE, exact: true }).click()
  await expect(page).toHaveURL(new RegExp(`${LIST}\\?state=cancelled$`))
  await expect(rows(page)).toHaveCount(3)
})

test('a record opens from its address and survives a refresh', async ({ page }) => {
  await openPage(page, `${LIST}/102`, 'الطلب S00102')
  await expect(page.getByTestId('payment-order-properties')).toContainText('مؤسسة النخيل')
  await page.reload()
  await expect(heading(page, 'الطلب S00102')).toBeVisible()
  await expect(page.getByTestId('payment-order-to-refund')).toContainText('لا يوجد مبلغ مستحق للاسترداد على هذا الطلب.')
  await expect(page.getByTestId('payment-order-refund')).toHaveCount(0)
})

test('an unknown order is not found', async ({ page }) => {
  const withoutRefusals = trackRefusedRequests(page, '/api/v1/payments/orders/999')
  await open(page, `${LIST}/999`)
  await expect(page.getByTestId('payment-order-page')).toContainText('هذا السجل غير متاح أو لم يعد موجودًا.')
  await expect(page.getByTestId('payment-order-properties')).toHaveCount(0)
  errors = withoutRefusals(errors)
})

test('the whole amount due is recorded when partial refunds are off', async ({ page }) => {
  const sent = trackRefunds(page)
  await openPage(page, `${LIST}/103`, 'الطلب S00103')
  await expect(page.getByTestId('payment-order-refund-fixed-amount')).toContainText('1,150.00')
  await expect(page.getByTestId('payment-order-refund-amount')).toHaveCount(0)
  await expect(refundMoves(page)).toHaveCount(0)
  await record(page, 'RF-103')
  await expect(refundMoves(page)).toHaveCount(1)
  await expect(page.getByTestId('payment-order-moves')).toContainText('RF-103')
  await expect(page.getByTestId('payment-order-refund')).toHaveCount(0)
  await expect(page.getByTestId('payment-order-to-refund')).toContainText('لا يوجد مبلغ مستحق')
  expect(sent).toEqual([{ amount: 1150, reference: 'RF-103' }])
})

test('a partial refund is refused above the amount due, then recorded once', async ({ page }) => {
  const withoutRefusals = trackRefusedRequests(page, '/api/v1/payments/orders/104/refunds')
  const sent = trackRefunds(page)
  await openPage(page, `${LIST}/104`, 'الطلب S00104')
  await record(page, 'RF-104', '900')
  await expect(page.getByTestId('payment-order-refund-form')).toContainText('المبلغ أكبر من المستحق للاسترداد.')
  expect(sent).toEqual([])
  await record(page, 'RF-104', '100.5')
  await expect(refundMoves(page)).toHaveCount(1)
  await expect(page.getByTestId('payment-order-to-refund')).toContainText('699.50')

  // The same amount and reference again is a replay.
  await expect(page.getByTestId('payment-order-refund-reference')).toHaveValue('')
  await record(page, 'RF-104', '100.5')
  await expect(page.getByTestId('payment-order-refund-error')).toContainText('قد يكون هذا الاسترداد مسجّلًا من قبل')
  await expect(refundMoves(page)).toHaveCount(1)
  await expect(page.getByTestId('payment-order-to-refund')).toContainText('699.50')
  expect(sent).toHaveLength(2)
  errors = withoutRefusals(errors)
})

test('a partial refund keeps the three decimals of its currency', async ({ page }) => {
  const sent = trackRefunds(page)
  await openPage(page, `${LIST}/106`, 'الطلب S00106')
  await record(page, 'RF-106', '23.626')
  await expect(page.getByTestId('payment-order-refund-form')).toContainText('المبلغ أكبر من المستحق للاسترداد.')
  expect(sent).toEqual([])
  await record(page, 'RF-106', '3.125')
  await expect(refundMoves(page)).toHaveCount(1)
  await expect(page.getByTestId('payment-order-moves')).toContainText('3.125')
  await expect(page.getByTestId('payment-order-to-refund')).toContainText('20.500')
  expect(sent).toEqual([{ amount: 3.125, reference: 'RF-106' }])
})

test('a reader without the refund capability sees the reason and no form', async ({ page, baseURL }) => {
  await page.context().addCookies([{ name: 'mock_caps', value: 'no_refund', url: baseURL! }])
  await openPage(page, `${LIST}/103`, 'الطلب S00103')
  await expect(page.getByTestId('payment-order-refund-unavailable')).toHaveText('تسجيل الاسترداد يحتاج صلاحية لا يملكها حسابك.')
  await expect(page.getByTestId('payment-order-refund-form')).toHaveCount(0)
  await expect(page.getByTestId('payment-order-refund-submit')).toHaveCount(0)
})

test('the entry row of the payment settings opens the list', async ({ page }) => {
  await open(page, '/settings/apps/payments')
  await page.getByTestId('payments-orders-row').click()
  await expect(page).toHaveURL(new RegExp(`${LIST}$`))
  await expect(heading(page, TITLE)).toBeVisible()
  await expect(rows(page)).toHaveCount(20)
})

test('the payments tab of the integrations settings opens a page', async ({ page }) => {
  await open(page, '/settings/integrations')
  await page.getByRole('main').getByRole('link', { name: 'بوابات الدفع', exact: true }).click()
  await expect(page).toHaveURL(/\/settings\/apps\/payments$/)
  await expect(page.getByTestId('payments-orders-row')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'لا تملك صلاحية فتح هذه الصفحة' })).toHaveCount(0)
})

test('the payments tab takes a reader of orders alone to the list, and the payment settings refuse them', async ({ page, baseURL }) => {
  await page.context().addCookies([{ name: 'mock_caps', value: 'order_reader', url: baseURL! }])
  await open(page, '/settings/integrations')
  const tab = page.getByRole('main').getByRole('link', { name: 'بوابات الدفع', exact: true })
  await expect(tab).toHaveAttribute('href', LIST)
  await tab.click()
  await expect(heading(page, TITLE)).toBeVisible()
  await expect(rows(page)).toHaveCount(20)
  const withoutRefusals = trackRefusedRequests(page, '/settings/apps/payments')
  await page.goto('/settings/apps/payments')
  await expect(page.getByRole('heading', { name: 'لا تملك صلاحية فتح هذه الصفحة' })).toBeVisible()
  await expect(page.getByTestId('payments-orders-row')).toHaveCount(0)
  errors = withoutRefusals(errors)
})
