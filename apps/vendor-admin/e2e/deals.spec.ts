import { expect, test, type Page } from '@playwright/test'
import { expectNoSecondH1, fitsWidth, hydrated, login, open, RESTRICTED_EMAIL } from './commercial-helpers'
import { CONVERTED_CUSTOMER_ID, PAID_CUSTOMER_ID, TRIAL_CUSTOMER_ID, WAITING_AGREEMENT_ID } from './agreements-mock.mjs'
import { addVirtualAuthenticator, ageStepUp, emptyGuidePrices, issueKeys, loseIssueAnswer, requireStepUp, touchAgreement } from './support'

// The deal from the form to the invoice, against a mock that reads every body with the contract's schemas and prices it with the contract's functions.
const GAMMA = '00000000-0000-4000-8000-00000000c003'
const LEAD_1 = '00000000-0000-4000-8000-000000000001'
const WAITING = `/customers/${GAMMA}/agreements/${WAITING_AGREEMENT_ID}`
const AGREEMENT_URL = /\/customers\/[0-9a-f-]{36}\/agreements\/[0-9a-f-]{36}/

const figures = (page: Page) => page.getByTestId('agreement-figures')
const confirm = (page: Page, name: string) => page.getByTestId('agreement-next').getByRole('button', { name, exact: true })
async function openReady(page: Page, path: string) { await open(page, path); await hydrated(page) }

/** A new customer and the deal agreed with it, saved as a draft. The guide price of one application, five users and 10 GB is 199.00, its floor 159.00. */
async function newCustomerDeal(page: Page, amount: string, over: { slug?: string; trial?: string } = {}) {
  await openReady(page, '/customers/new')
  await page.getByLabel('اسم الشركة').fill('شركة الديم للخدمات')
  await page.getByTestId('deal-slug').fill(over.slug ?? 'aldeem')
  await page.getByLabel('اسم المسؤول').fill('نورة السالم')
  await page.getByLabel('بريد المسؤول').fill('noura@aldeem.example')
  await page.getByTestId('deal-apps').getByText('المشاريع').click()
  await page.getByTestId('deal-users').fill('5')
  await page.getByLabel('المبلغ المتكرر').fill(amount)
  await page.getByLabel('رسوم التأسيس').fill('300')
  if (over.trial) await page.getByTestId('deal-trial-days').fill(over.trial)
}

test.beforeEach(async ({ page }) => { await login(page) })

test('a new customer with its workspace address gets a draft, then the invoice with the agreed figures', async ({ page }) => {
  await newCustomerDeal(page, '199')
  await expect(page.getByTestId('deal-guide')).toContainText('199.00')
  await expect(page.getByTestId('deal-guide')).toContainText('159.00')
  await expect(figures(page)).toContainText('499.00')
  await page.getByTestId('customer-submit').click()
  await expect(page).toHaveURL(AGREEMENT_URL)
  await expectNoSecondH1(page)
  await expect(page.getByTestId('agreement-state')).toHaveText('مسودة')
  await page.getByTestId('agreement-issue').click()
  await expect(figures(page)).toContainText('499.00')
  await confirm(page, 'إصدار الفاتورة').click()
  await expect(page.getByTestId('agreement-done')).toContainText('صدرت الفاتورة')
  await expect(page.getByTestId('agreement-state')).toHaveText('صادرة')
  await page.getByTestId('agreement-withdraw').click()
  await page.getByLabel('السبب').fill('تراجع العميل')
  await confirm(page, 'سحب الاتفاق').click()
  await expect(page.getByTestId('agreement-state')).toHaveText('مسحوبة')
})

test('an address already taken is said at its field, and the corrected deal keeps what was typed', async ({ page }) => {
  await newCustomerDeal(page, '199', { slug: 'taken-address' })
  await page.getByTestId('customer-submit').click()
  await expect(page.getByTestId('deal-slug')).toHaveAttribute('aria-invalid', 'true')
  await expect(page.getByTestId('deal-users')).toHaveValue('5')
  await page.getByTestId('deal-slug').fill('aldeem')
  await page.getByTestId('customer-submit').click()
  await expect(page).toHaveURL(AGREEMENT_URL)
})

test('an incomplete deal moves the focus to the list of errors, and each names its field', async ({ page }) => {
  await openReady(page, '/customers/new')
  await page.getByTestId('customer-submit').click()
  const summary = page.locator('[data-slot="error-summary"]')
  await expect(summary).toBeFocused()
  await expect(summary.getByRole('link')).not.toHaveCount(0)
  await expect(page).toHaveURL(/\/customers\/new$/)
})

test('a deal opened from a request starts from it and ties the request to the new customer', async ({ page }) => {
  await openReady(page, `/leads/${LEAD_1}`)
  await page.getByTestId('lead-new-deal').click()
  await expect(page).toHaveURL(new RegExp(`/customers/new\\?lead=${LEAD_1}`))
  await expect(page.getByLabel('بريد المسؤول')).toHaveValue('lead1@acme.example')
  await expect(page.getByTestId('deal-users')).toHaveValue('11')
  await page.getByTestId('deal-slug').fill('almajd')
  await page.getByTestId('deal-apps').getByText('المشاريع').click()
  await page.getByLabel('المبلغ المتكرر').fill('400')
  await page.getByTestId('customer-submit').click()
  await expect(page).toHaveURL(AGREEMENT_URL)
  await openReady(page, `/leads/${LEAD_1}`)
  await expect(page.getByTestId('lead-customer-link')).toContainText('Al Majd')
})

test('a trial says its first invoice and its day before it starts', async ({ page }) => {
  await newCustomerDeal(page, '199', { trial: '14' })
  await page.getByTestId('customer-submit').click()
  await expect(page).toHaveURL(AGREEMENT_URL)
  await expect(figures(page)).toHaveAttribute('data-kind', 'trial')
  await page.getByTestId('agreement-issue').click()
  await confirm(page, 'بدء التجربة').click()
  await expect(page.getByTestId('agreement-done')).toContainText('بدأت التجربة')
})

test('an increase shows what is due for the days left, a reduction waits for the renewal', async ({ page }) => {
  await openReady(page, `/customers/${PAID_CUSTOMER_ID}/agreements/new`)
  await expect(page.getByTestId('deal-users')).toHaveValue('10')
  await page.getByTestId('deal-users').fill('15')
  // 20 of the 30 paid days are left: two thirds of the 150.00 rise.
  await page.getByLabel('المبلغ المتكرر').fill('750')
  await expect(figures(page)).toHaveAttribute('data-kind', 'increase')
  await expect(figures(page)).toContainText('100.00')
  await page.getByTestId('deal-users').fill('8')
  await page.getByTestId('deal-save').click()
  await expect(page).toHaveURL(/\/agreements\/new$/)
  await page.getByTestId('deal-starts-renewal').click()
  await expect(figures(page)).toHaveAttribute('data-kind', 'renewal')
  await page.getByTestId('deal-save').click()
  await expect(page).toHaveURL(AGREEMENT_URL)
  await page.getByTestId('agreement-issue').click()
  await confirm(page, 'جدولة عند التجديد').click()
  await expect(page.getByTestId('agreement-state')).toHaveText('مجدولة عند التجديد')
  // One agreement in progress at a time.
  await openReady(page, `/customers/${PAID_CUSTOMER_ID}/agreements/new`)
  await expect(page.getByTestId('deal-open-exists')).toBeVisible()
})

test('an agreement from before agreements reads as it was sold, and a change starts from terms a deal can hold', async ({ page }) => {
  await openReady(page, `/customers/${CONVERTED_CUSTOMER_ID}?tab=subscription`)
  const row = page.getByTestId('agreement-row')
  await expect(row).toContainText('قبل الاتفاقات')
  await row.getByRole('link').click()
  const terms = page.getByTestId('agreement-terms')
  await expect(terms).toContainText('التطبيقات الأساسية فقط')
  await expect(terms).toContainText('1500 MB')
  await openReady(page, `/customers/${CONVERTED_CUSTOMER_ID}/agreements/new`)
  await expect(page.getByTestId('deal-storage')).toHaveValue('2')
  await page.getByTestId('deal-save').click()
  await expect(page.locator('[data-slot="error-summary"]')).toBeFocused()
  await page.getByTestId('deal-apps').getByText('المشاريع').click()
  await page.getByTestId('deal-save').click()
  await expect(page).toHaveURL(AGREEMENT_URL)
})

test('a change shows its setup fee where it is billed, an AI balance the owner must approve, and an end that is too early', async ({ page }) => {
  await openReady(page, `/customers/${PAID_CUSTOMER_ID}/agreements/new`)
  await expect(page.getByLabel('رسوم التأسيس')).toHaveValue('0')
  await page.getByLabel('رسوم التأسيس').fill('250')
  await expect(figures(page)).toContainText('250.00')
  await page.getByTestId('deal-starts-renewal').click()
  await expect(figures(page)).toContainText('850.00')
  await page.getByTestId('deal-ai').fill('1000')
  await expect(page.getByTestId('deal-above-ai-default')).toHaveCount(0)
  await page.getByTestId('deal-ai').fill('1001')
  await expect(page.getByTestId('deal-above-ai-default')).toContainText('موافقة المالك')
  await page.getByText('بتاريخ', { exact: true }).click()
  await page.getByRole('button', { name: 'تاريخ الانتهاء' }).click()
  await page.locator('[data-today]').click()
  await page.getByTestId('deal-save').click()
  await expect(page.locator('[data-slot="error-summary"]')).toContainText('دورة دفع كاملة')
  await page.getByText('بالمدة', { exact: true }).click()
  await page.getByTestId('deal-save').click()
  await expect(page).toHaveURL(AGREEMENT_URL)
  await expect(page.getByTestId('agreement-waiting')).toContainText('رصيد الذكاء الاصطناعي')
})

test('a change inside the trial costs nothing now', async ({ page }) => {
  await openReady(page, `/customers/${TRIAL_CUSTOMER_ID}/agreements/new`)
  await page.getByTestId('deal-users').fill('8')
  await page.getByLabel('المبلغ المتكرر').fill('500')
  await expect(figures(page)).toHaveAttribute('data-kind', 'trial_change')
  await expect(figures(page)).toContainText('800.00')
})

test('the owner finds the waiting draft on the overview, approves it with the passkey, and it can be issued', async ({ page, context }) => {
  await addVirtualAuthenticator(context, page)
  await openReady(page, '/overview')
  await page.locator('[data-kind="agreement_approval"]').getByRole('link').click()
  await expect(page).toHaveURL(new RegExp(WAITING))
  await expect(page.getByTestId('agreement-waiting')).toBeVisible()
  await expect(page.getByTestId('agreement-issue')).toHaveCount(0)
  await page.getByTestId('agreement-approve').click()
  await page.getByLabel('السبب').fill('أول عميل في قطاعه')
  await confirm(page, 'اعتماد').click()
  await expect(page.getByTestId('agreement-approval')).toContainText('Owner')
  await expect(page.getByTestId('agreement-issue')).toBeVisible()
  await page.getByLabel('المبلغ المتكرر').fill('390')
  await page.getByTestId('deal-save').click()
  // An edit is another deal: the approval is gone.
  await expect(page.getByTestId('agreement-state')).toHaveText('بانتظار موافقة المالك')
})

test('approving without a recent confirmation asks for the passkey', async ({ page }) => {
  await requireStepUp(); await ageStepUp()
  await openReady(page, WAITING)
  await page.getByTestId('agreement-approve').click()
  await page.getByLabel('السبب').fill('أول عميل في قطاعه')
  const asked = page.waitForRequest(request => request.url().includes('/step-up'))
  await confirm(page, 'اعتماد').click()
  await asked
  await expect(page.getByTestId('agreement-approval')).toHaveCount(0)
})

test('a draft changed by someone else is loaded again without losing what was typed', async ({ page }) => {
  await openReady(page, WAITING)
  await page.getByTestId('deal-users').fill('20')
  await touchAgreement(WAITING_AGREEMENT_ID, { recurring_minor: 45000 })
  await page.getByTestId('deal-save').click()
  await page.getByTestId('agreement-load-newer').click()
  await expect(page.getByTestId('agreement-merged')).toBeVisible()
  await expect(page.getByTestId('deal-users')).toHaveValue('20')
  await page.getByTestId('deal-save').click()
  await expect(page.getByTestId('agreement-done')).toContainText('حُفظت المسودة')
})

test('an invoice whose answer was lost is asked for again with the same key', async ({ page }) => {
  await newCustomerDeal(page, '199')
  await page.getByTestId('customer-submit').click()
  await expect(page).toHaveURL(AGREEMENT_URL)
  await loseIssueAnswer()
  await page.getByTestId('agreement-issue').click()
  await confirm(page, 'إصدار الفاتورة').click()
  await expect(page.getByTestId('agreement-failure')).toBeVisible()
  await confirm(page, 'إصدار الفاتورة').click()
  await expect(page.getByTestId('agreement-done')).toContainText('صدرت الفاتورة')
  const keys = await issueKeys()
  expect(keys).toHaveLength(2)
  expect(keys[1]).toBe(keys[0])
})

test('the guide prices are saved with a reason, and an empty table says every deal needs approval', async ({ page }) => {
  await openReady(page, '/catalog/guide-prices')
  await expect(page.getByLabel('مستخدم إضافي: العدد المشمول بلا مقابل')).toHaveValue('3')
  await expect(page.getByLabel('جيجابايت تخزين إضافي: العدد المشمول بلا مقابل')).toHaveValue('10')
  const floor = page.getByLabel('المشاريع: أقل سعر')
  await floor.fill('500')
  await page.getByLabel('السبب').fill('مراجعة الأسعار')
  await page.getByTestId('settings-save-bar-save').click()
  await expect(page.locator('[data-slot="error-summary"]')).toBeFocused()
  await floor.fill('120')
  await page.getByTestId('settings-save-bar-save').click()
  await expect(page.getByTestId('settings-saved-bar')).toBeVisible()
  await emptyGuidePrices()
  await openReady(page, '/catalog/guide-prices')
  await expect(page.getByTestId('guide-prices-empty')).toContainText('كل صفقة تحتاج الآن إلى موافقة المالك')
})

test('a role without the sales grant sees neither the deal nor the guide prices', async ({ page }) => {
  await login(page, RESTRICTED_EMAIL)
  for (const path of [`/customers/${GAMMA}/agreements/new`, WAITING, '/catalog/guide-prices']) {
    await page.goto(path)
    await expect(page.getByText('ليس لديك صلاحية لفتح هذه الصفحة')).toBeVisible()
    await expect(page.getByRole('textbox')).toHaveCount(0)
  }
  expect((await page.request.get('/api/vendor/v1/commercial/guide-prices')).status()).toBe(403)
  expect((await page.request.get('/api/vendor/v1/commercial/agreements')).status()).toBe(403)
})

test('the deal and the guide prices fit a phone', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  for (const path of ['/customers/new', `/customers/${PAID_CUSTOMER_ID}/agreements/new`, WAITING, '/catalog/guide-prices']) {
    await open(page, path)
    expect(await fitsWidth(page), path).toBe(true)
  }
})
