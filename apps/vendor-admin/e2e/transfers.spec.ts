import { expect, test, type Page } from '@playwright/test'
import { login, open, fitsWidth } from './commercial-helpers'
import { RECEIPT_ID, TRANSFER_INVOICES } from './commercial-mock-routes.mjs'
test.beforeEach(async ({ page }) => { await login(page) })

type Sent = { url: string, body: unknown, type?: string, bytes?: number }
/** Records one POST and answers it, so the spec sees exactly what the browser sent. */
async function intercept(page: Page, pattern: string, status: number, answer: unknown) {
  const sent: Sent[] = []
  await page.route(pattern, async (route) => {
    const request = route.request()
    const type = request.headers()['content-type']
    sent.push({ url: request.url(), type, bytes: request.postDataBuffer()?.length, body: type?.includes('json') ? request.postDataJSON() : undefined })
    await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(answer) })
  })
  return sent
}
const PDF = Buffer.concat([Buffer.from('%PDF-1.7\n'), Buffer.alloc(4096, 1)])

test('sales records a transfer: receipt first, then the transfer with the invoice amount, then the outcome', async ({ page }) => {
  await open(page, '/invoices/inv-1')
  const uploads = await intercept(page, '**/api/vendor/v1/commercial/invoices/*/receipts', 201, { id: RECEIPT_ID })
  const recordings = await intercept(page, '**/api/vendor/v1/commercial/invoices/*/recorded-transfer', 201, { invoice_id: 'inv-1', order_id: 'order-1', state: 'awaiting_review', replay: false })
  await page.getByTestId('record-transfer-action').click()
  const confirm = page.getByRole('button', { name: 'سجّل الحوالة' })
  // The amount opens as the invoice total; nothing else is preset, and the confirm waits for the receipt and the reference.
  await expect(page.getByTestId('record-amount')).toHaveValue('300.00')
  await expect(confirm).toBeDisabled()
  await page.locator('input[type="file"]').setInputFiles({ name: 'receipt.pdf', mimeType: 'application/pdf', buffer: PDF })
  await page.getByTestId('record-reference').fill('BANK-REF-2210')
  await expect(confirm).toBeEnabled(); await confirm.click()
  await expect(page.getByTestId('recorded-transfer-outcome')).toContainText('لا يُفعَّل الحساب حتى توافق عليها المالية')
  expect(uploads).toHaveLength(1)
  expect(uploads[0]).toMatchObject({ type: 'application/pdf', bytes: PDF.length })
  expect(recordings[0]!.body).toMatchObject({ receipt_id: RECEIPT_ID, reference: 'BANK-REF-2210', amount: 30000 })
  await expect(page.getByTestId('record-transfer-failure')).toHaveCount(0)
})

test('a file that is not a PDF, JPEG or PNG, or is over 5 MB, is refused before anything is sent', async ({ page }) => {
  await open(page, '/invoices/inv-1')
  const uploads = await intercept(page, '**/api/vendor/v1/commercial/invoices/*/receipts', 201, { id: RECEIPT_ID })
  await page.getByTestId('record-transfer-action').click()
  await page.getByTestId('record-reference').fill('BANK-REF-2210')
  const confirm = page.getByRole('button', { name: 'سجّل الحوالة' })
  await page.locator('input[type="file"]').setInputFiles({ name: 'page.html', mimeType: 'text/html', buffer: Buffer.from('<p>x</p>') })
  await expect(page.getByText('اختر ملف PDF أو JPEG أو PNG.')).toBeVisible(); await expect(confirm).toBeDisabled()
  await page.locator('input[type="file"]').setInputFiles({ name: 'big.pdf', mimeType: 'application/pdf', buffer: Buffer.alloc(5 * 1024 * 1024 + 1) })
  await expect(page.getByText('الملف أكبر من 5 ميغابايت.')).toBeVisible(); await expect(confirm).toBeDisabled()
  expect(uploads).toHaveLength(0)
})

test('a refused recording says why and keeps the form', async ({ page }) => {
  await open(page, '/invoices/inv-1')
  await intercept(page, '**/api/vendor/v1/commercial/invoices/*/receipts', 201, { id: RECEIPT_ID })
  await intercept(page, '**/api/vendor/v1/commercial/invoices/*/recorded-transfer', 409, { code: 'transfer_reference_in_use' })
  await page.getByTestId('record-transfer-action').click()
  await page.locator('input[type="file"]').setInputFiles({ name: 'receipt.pdf', mimeType: 'application/pdf', buffer: PDF })
  await page.getByTestId('record-reference').fill('BANK-REF-2210')
  await page.getByRole('button', { name: 'سجّل الحوالة' }).click()
  await expect(page.getByTestId('record-transfer-failure')).toContainText('مرجع التحويل هذا مسجّل على فاتورة أخرى')
  await expect(page.getByTestId('record-reference')).toHaveValue('BANK-REF-2210')
})

test('finance approves a transfer someone else recorded', async ({ page }) => {
  await open(page, `/invoices/${TRANSFER_INVOICES.activated}`)
  const reviews = await intercept(page, '**/api/vendor/v1/commercial/invoices/*/transfer-review', 200, { invoice_id: TRANSFER_INVOICES.activated, decision: 'approve', replacement_invoice_id: null, due_at: null })
  await expect(page.getByTestId('transfer-review')).toContainText('سارة من المبيعات')
  await expect(page.getByTestId('transfer-review')).toContainText('BANK-REF-2210')
  await page.getByTestId('approve-transfer-action').click()
  await page.getByRole('button', { name: 'وافق', exact: true }).click()
  await expect(page.getByTestId('transfer-review-done')).toContainText('تمت الموافقة على الحوالة')
  expect(reviews[0]!.body).toEqual({ decision: 'approve' })
})

test('finance rejects with a reason, after being told what a rejection does', async ({ page }) => {
  await open(page, `/invoices/${TRANSFER_INVOICES.activated}`)
  const reviews = await intercept(page, '**/api/vendor/v1/commercial/invoices/*/transfer-review', 200,
    { invoice_id: TRANSFER_INVOICES.activated, decision: 'reject', replacement_invoice_id: 'inv-2', due_at: '2026-12-22T09:00:00.000Z' })
  await page.getByTestId('reject-transfer-action').click()
  // The consequence is on screen before the confirmation: 3 days to pay, the account stays active, then read-only.
  await expect(page.getByText('3 أيام ليدفعها')).toBeVisible()
  await expect(page.getByText('يبقى الحساب فعّالًا خلال هذه الأيام')).toBeVisible()
  await expect(page.getByText('يصبح للقراءة فقط')).toBeVisible()
  const confirm = page.getByRole('button', { name: 'ارفض', exact: true })
  await expect(confirm).toBeDisabled()
  await page.getByTestId('reject-reason').click(); await page.getByRole('option', { name: 'المبلغ لا يطابق الفاتورة' }).click()
  await expect(confirm).toBeEnabled(); await confirm.click()
  await expect(page.getByTestId('transfer-review-done')).toContainText('يستطيع العميل الدفع حتى')
  expect(reviews[0]!.body).toEqual({ decision: 'reject', reason_code: 'amount_mismatch' })
})

test('a rejection that states no due date shows none, and one refused while activation runs says to retry', async ({ page }) => {
  await open(page, `/invoices/${TRANSFER_INVOICES.activated}`)
  const confirm = () => page.getByRole('button', { name: 'ارفض', exact: true }).click()
  await page.route('**/api/vendor/v1/commercial/invoices/*/transfer-review', route => route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ code: 'fulfillment_pending' }) }))
  await page.getByTestId('reject-transfer-action').click()
  await page.getByTestId('reject-reason').click(); await page.getByRole('option', { name: 'لم يصل المال' }).click()
  await confirm()
  await expect(page.getByTestId('transfer-review-failure')).toContainText('حاول مرة أخرى بعد دقائق')
  await page.unroute('**/api/vendor/v1/commercial/invoices/*/transfer-review')
  await page.route('**/api/vendor/v1/commercial/invoices/*/transfer-review', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ invoice_id: TRANSFER_INVOICES.activated, decision: 'reject', replacement_invoice_id: null, due_at: null }) }))
  // The refusal leaves the confirmation open with the reason kept: the retry is one click.
  await confirm()
  await expect(page.getByTestId('transfer-review-done')).toHaveText('رُفضت الحوالة.')
})

test('while a transfer waits for finance the invoice offers no refund, no direct confirmation and no second recording', async ({ page }) => {
  for (const id of [TRANSFER_INVOICES.activated, TRANSFER_INVOICES.held]) {
    await open(page, `/invoices/${id}`)
    await expect(page.getByTestId('transfer-review')).toBeVisible()
    for (const testid of ['request-refund-action', 'refund-window', 'bank-transfer-action', 'record-transfer-action', 'bank-transfer-section']) await expect(page.getByTestId(testid), `${id} ${testid}`).toHaveCount(0)
  }
})

test('an owner sees one section with both ways to enter a transfer, each with its own line', async ({ page }) => {
  await open(page, '/invoices/inv-1')
  const section = page.getByTestId('bank-transfer-section')
  await expect(section).toHaveCount(1)
  await expect(section.getByRole('heading', { name: 'الدفع بحوالة بنكية' })).toBeVisible()
  await expect(page.getByTestId('record-transfer-block')).toContainText('تسجيل بإيصال')
  await expect(page.getByTestId('confirm-transfer-block')).toContainText('تأكيد وصول المال')
  await expect(page.getByTestId('record-transfer-action')).toBeVisible(); await expect(page.getByTestId('bank-transfer-action')).toBeVisible()
})

test('nobody reviews a transfer they recorded: the actions are hidden and the page says why', async ({ page }) => {
  await open(page, `/invoices/${TRANSFER_INVOICES.self}`)
  await expect(page.getByTestId('transfer-self-review')).toBeVisible()
  await expect(page.getByTestId('approve-transfer-action')).toHaveCount(0)
  await expect(page.getByTestId('reject-transfer-action')).toHaveCount(0)
})

test('the receipt downloads as a file', async ({ page }) => {
  await open(page, `/invoices/${TRANSFER_INVOICES.held}`)
  const [download] = await Promise.all([page.waitForEvent('download'), page.getByTestId('receipt-download').click()])
  expect(download.suggestedFilename()).toBe(`receipt-${RECEIPT_ID}.pdf`)
})

test('the process log pages at 25, newest first, with plain steps, Riyadh time and links', async ({ page }) => {
  await open(page, '/customers/00000000-0000-4000-8000-00000000c001?tab=history')
  const steps = page.getByTestId('process-step')
  await expect(steps).toHaveCount(25)
  await expect(steps.first()).toContainText('أُرفق إيصال دفع')
  await expect(steps.first().locator('time')).toContainText('19/12/2026 15:00')
  await expect(steps.first().getByTestId('process-invoice-link')).toBeVisible()
  await expect(steps.nth(3)).toContainText('رفضت المالية الحوالة')
  await expect(steps.nth(3)).toContainText('السبب: المبلغ لا يطابق الفاتورة')
  await expect(steps.nth(3)).toContainText('منى من المالية')
  // A reason that only repeats the step ("recorded with a receipt") is not shown.
  await expect(steps.first()).not.toContainText('السبب')
  await expect(steps.nth(1)).toContainText('سارة من المبيعات'); await expect(steps.nth(1)).not.toContainText('السبب')
  await expect(steps.nth(2)).toContainText('منى من المالية'); await expect(steps.nth(2)).not.toContainText('السبب')
  await page.getByRole('button', { name: 'التالي' }).click()
  await expect(page).toHaveURL(/page=2/); await expect(steps).toHaveCount(25)
  await page.getByRole('button', { name: 'التالي' }).click()
  await expect(page).toHaveURL(/page=3/); await expect(steps).toHaveCount(10)
  await page.reload(); await expect(steps).toHaveCount(10)
})

test('the billing settings offer both ways a recorded transfer activates, each explained', async ({ page }) => {
  await open(page, '/billing-settings')
  const options = page.getByTestId('transfer-activation')
  await expect(options).toContainText('فور أن تسجّلها المبيعات'); await expect(options).toContainText('بعد موافقة المالية فقط')
  await expect(options).toContainText('3 أيام')
  await expect(page.getByRole('radio', { name: /فور أن تسجّلها المبيعات/ })).toBeChecked()
  await page.getByText('بعد موافقة المالية فقط').click()
  await expect(page.getByRole('radio', { name: /بعد موافقة المالية فقط/ })).toBeChecked()
})

test('the new screens fit a phone', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  for (const path of [`/invoices/${TRANSFER_INVOICES.activated}`, '/invoices/inv-1', '/customers/00000000-0000-4000-8000-00000000c001?tab=history', '/billing-settings']) {
    await open(page, path); expect(await fitsWidth(page), path).toBe(true)
  }
})
