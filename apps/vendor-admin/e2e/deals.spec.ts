import { expect, test, type Page } from '@playwright/test'
import { expectNoSecondH1, fitsWidth, hydrated, login, open, RESTRICTED_EMAIL } from './commercial-helpers'
import { CANCELLED_CUSTOMER_ID, CANCELLED_USERS, CONVERTED_CUSTOMER_ID, INCREASE_AGREEMENT_ID, INCREASE_CUSTOMER_ID, ISSUED_AGREEMENT_ID, ISSUED_CUSTOMER_ID, PAID_AGREEMENT_ID, PAID_CUSTOMER_ID, SCHEDULED_AGREEMENT_ID, SCHEDULED_CUSTOMER_ID, TRIAL_AGREEMENT_ID, TRIAL_CUSTOMER_ID, WAITING_AGREEMENT_ID } from './agreements-mock.mjs'
import { addVirtualAuthenticator, ageStepUp, emptyGuidePrices, issueKeys, loseIssueAnswer, moveDeal, requireStepUp, touchAgreement } from './support'
import { AGREEMENT_FLOWS } from '@liwan/commercial-contracts/testing'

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
  await expect(page.getByTestId('agreement-turn')).toContainText('وافق Owner')
  await expect(page.getByTestId('agreement-issue')).toBeVisible()
  await page.getByLabel('المبلغ المتكرر').fill('390')
  await page.getByTestId('deal-save').click()
  // An edit is another deal: the approval is gone.
  await expect(page.getByTestId('agreement-state')).toHaveText('بانتظار موافقة المالك')
})

test('the owner sends a deal back with a reason, and the reason stays until the deal is saved again', async ({ page, context }) => {
  await addVirtualAuthenticator(context, page)
  await openReady(page, WAITING)
  await page.getByTestId('agreement-send-back').click()
  await confirm(page, 'إعادة للتعديل').click()
  await expect(page.getByTestId('agreement-state')).toHaveText('بانتظار موافقة المالك')
  await page.getByLabel('ما المطلوب تعديله؟').fill('ارفع المبلغ إلى أقل سعر')
  await confirm(page, 'إعادة للتعديل').click()
  await expect(page.getByTestId('agreement-done')).toContainText('أُعيدت الصفقة للبائع')
  await expect(page.getByTestId('agreement-returned')).toContainText('ارفع المبلغ إلى أقل سعر')
  await expect(page.getByTestId('agreement-state')).toHaveText('مسودة')
  // Sent back by mistake: the owner may still approve it as it is.
  await expect(page.getByTestId('agreement-approve')).toBeVisible()
  await expect(page.getByTestId('agreement-send-back')).toHaveCount(0)
  await openReady(page, '/overview')
  await page.locator('[data-kind="agreement_returned"]').getByRole('link').click()
  await hydrated(page)
  await page.getByLabel('المبلغ المتكرر').fill('390')
  await page.getByTestId('deal-save').click()
  await expect(page.getByTestId('agreement-returned')).toHaveCount(0)
  await expect(page.getByTestId('agreement-state')).toHaveText('بانتظار موافقة المالك')
})

test('the owner approves a deal that was sent back by mistake', async ({ page, context }) => {
  await addVirtualAuthenticator(context, page)
  await moveDeal(WAITING_AGREEMENT_ID, AGREEMENT_FLOWS.draft_returned)
  await openReady(page, WAITING)
  await page.getByTestId('agreement-approve').click()
  await page.getByLabel('السبب').fill('أُعيدت بالخطأ')
  await confirm(page, 'اعتماد').click()
  await expect(page.getByTestId('agreement-done')).toBeVisible()
  await expect(page.getByTestId('agreement-failure')).toHaveCount(0)
  await expect(page.getByTestId('agreement-returned')).toHaveCount(0)
  await expect(page.getByTestId('agreement-issue')).toBeVisible()
})

test('a cancelled customer comes back with a new agreement, never below the users its workspace holds', async ({ page }) => {
  await openReady(page, `/customers/${CANCELLED_CUSTOMER_ID}?tab=subscription`)
  await expect(page.getByTestId('new-deal')).toHaveText('اتفاق جديد')
  // What ended is not stopped again, has no renewal, and its workspace reads as read-only.
  await expect(page.getByTestId('suspend-subscription')).toHaveCount(0)
  await expect(page.locator('[data-slot="ended-on"]')).toBeVisible()
  await expect(page.getByTestId('customer-badges')).toContainText('للقراءة فقط')
  await page.getByTestId('new-deal').click()
  await page.getByTestId('deal-apps').getByText('المشاريع').click()
  await page.getByTestId('deal-users').fill(String(CANCELLED_USERS - 2))
  await page.getByLabel('المبلغ المتكرر').fill('400')
  // It is priced as a first deal: the whole first period, with no credit for the old one.
  await expect(figures(page)).toHaveAttribute('data-kind', 'first')
  await page.getByTestId('deal-save').click()
  await expect(page).toHaveURL(AGREEMENT_URL)
  await page.getByTestId('agreement-issue').click()
  await confirm(page, 'إصدار الفاتورة').click()
  // The list of errors names the field it is about.
  await expect(page.getByRole('main')).toContainText(`المستخدمون: العميل يستخدم الآن ${CANCELLED_USERS}`)
  await expect(page.getByTestId('agreement-state')).toHaveText('مسودة')
  await page.getByTestId('deal-users').fill(String(CANCELLED_USERS))
  await page.getByLabel('المبلغ المتكرر').fill('600')
  await page.getByTestId('deal-save').click()
  await page.getByTestId('agreement-issue').click()
  await confirm(page, 'إصدار الفاتورة').click()
  await expect(page.getByTestId('agreement-state')).toHaveText('صادرة')
})

test('a draft is discarded after a confirmation, and another deal can start', async ({ page }) => {
  await openReady(page, WAITING)
  await page.getByTestId('agreement-discard').click()
  await confirm(page, 'سحب المسودة').click()
  await expect(page.getByTestId('agreement-state')).toHaveText('مسحوبة')
  await expect(page.getByTestId('deal-form')).toHaveCount(0)
  await openReady(page, `/customers/${GAMMA}/agreements/new`)
  await expect(page.getByTestId('deal-open-exists')).toHaveCount(0)
})

test('a deal sent back elsewhere refuses the approval and offers where it stands now', async ({ page }) => {
  await openReady(page, WAITING)
  await page.getByTestId('agreement-approve').click()
  await page.getByLabel('السبب').fill('أول عميل في قطاعه')
  await moveDeal(WAITING_AGREEMENT_ID, AGREEMENT_FLOWS.awaiting_payment)
  await confirm(page, 'اعتماد').click()
  await expect(page.getByTestId('agreement-failure')).toContainText('لم تعد الصفقة مسودة')
  await page.getByTestId('agreement-load-newer').click()
  await expect(page.getByTestId('agreement-state')).toHaveText('صادرة')
})

// Each row of the flow: what the line under the badge says and the one action offered, on the deal page and, for the line, in the customer's list.
type Deal = { customer: string; id: string }
const DRAFT: Deal = { customer: GAMMA, id: WAITING_AGREEMENT_ID }
const ISSUED: Deal = { customer: ISSUED_CUSTOMER_ID, id: ISSUED_AGREEMENT_ID }
const SCHEDULED: Deal = { customer: SCHEDULED_CUSTOMER_ID, id: SCHEDULED_AGREEMENT_ID }
const TRIAL: Deal = { customer: TRIAL_CUSTOMER_ID, id: TRIAL_AGREEMENT_ID }
const ACTIVE: Deal = { customer: PAID_CUSTOMER_ID, id: PAID_AGREEMENT_ID }
const pageOf = (deal: Deal) => `/customers/${deal.customer}/agreements/${deal.id}`
const STANDINGS: [keyof typeof AGREEMENT_FLOWS, Deal, string, string | null][] = [
  ['draft', DRAFT, 'الدور على البائع Sara Sales: إصدار الصفقة', 'agreement-issue'],
  ['draft_returned', DRAFT, 'الدور على البائع Sara Sales: تعديل الصفقة', 'deal-save'],
  ['awaiting_approval', DRAFT, 'دورك: الموافقة على الصفقة', 'agreement-approve'],
  ['awaiting_payment', ISSUED, 'الدور على العميل: دفع الفاتورة', null],
  ['transfer_under_review', ISSUED, 'دورك: مراجعة الحوالة البنكية', 'agreement-review-transfer'],
  ['draft_ending', DRAFT, 'لا إجراء مطلوب', null],
  ['transfer_rejected', ISSUED, 'بعد رفض حوالته', null],
  ['refunded', ISSUED, 'أُعيد المبلغ إلى العميل', 'agreement-withdraw'],
  ['delivering', ISSUED, 'يجري تطبيقها', null],
  ['delivery_stalled', ISSUED, 'تعثّر تجهيز مساحة العمل', 'agreement-repair'],
  ['setup_delayed', ISSUED, 'وإلا يُعاد المبلغ إلى العميل تلقائيًا', 'agreement-repair'],
  ['setup_held', ISSUED, 'لن يُعاد المبلغ تلقائيًا', 'agreement-repair'],
  ['setup_overdue', ISSUED, 'انتهت مهلة التجهيز', 'agreement-repair'],
  ['trial', TRIAL, 'تجربة حتى', null],
  ['trial_first_invoice', TRIAL, 'دفع أول فاتورة', null],
  ['active_unpaid', ACTIVE, 'الدور على العميل: دفع الفاتورة المستحقة في', null],
  ['active_under_review', ACTIVE, 'دورك: مراجعة الحوالة البنكية', 'agreement-review-transfer'],
  ['active_ending', ACTIVE, 'آخر يوم لاشتراك العميل', null],
  ['active', ACTIVE, 'التجديد', null],
  ['scheduled', SCHEDULED, 'تبدأ يوم التجديد', null],
  ['scheduled_usage_unknown', SCHEDULED, 'لا قراءة حديثة', null],
  ['scheduled_above_usage', SCHEDULED, 'تقليل استخدامه', null],
  ['scheduled_deferred', SCHEDULED, 'تقليل استخدامه', null],
  ['scheduled_ending', SCHEDULED, 'آخر يوم لاشتراك العميل', null],
  ['scheduled_refused', SCHEDULED, 'رفضته مساحة العمل', 'agreement-withdraw'],
]
const PRIMARY = ['agreement-issue', 'agreement-approve', 'agreement-review-transfer', 'agreement-repair']
/** Besides the next action: the owner may approve a returned draft as it is. */
const SECOND: Record<string, string> = { draft_returned: 'agreement-approve' }
test('a paid deal whose setup is late is refunded sooner from its page, with a reason', async ({ page }) => {
  await moveDeal(ISSUED.id, AGREEMENT_FLOWS.setup_delayed)
  let sent: unknown = null
  await page.route('**/api/vendor/v1/commercial/invoices/inv-1/refund-request', async route => { sent = route.request().postDataJSON(); await route.fulfill({ status: 201, json: {} }) })
  await openReady(page, pageOf(ISSUED))
  await page.getByTestId('agreement-refund').click()
  await page.getByTestId('agreement-confirm').getByRole('textbox').fill('العميل لا يستطيع الانتظار')
  await confirm(page, 'ردّ المبلغ الآن').click()
  await expect(page.getByTestId('agreement-done')).toContainText('طُلب ردّ المبلغ')
  expect(sent).toEqual({ reason: 'العميل لا يستطيع الانتظار' })
})

test('every standing of a deal says whose turn it is and offers only the next action', async ({ page }) => {
  for (const [name, deal, line, next] of STANDINGS) {
    // A draft that waits for nobody is priced above the floor.
    if (name === 'draft') await touchAgreement(deal.id, { recurring_minor: 80000 })
    await moveDeal(deal.id, AGREEMENT_FLOWS[name])
    await openReady(page, pageOf(deal))
    await expect(page.getByTestId('agreement-turn'), name).toContainText(line)
    if (next) await expect(page.getByTestId(next), name).toBeVisible()
    for (const other of PRIMARY.filter(id => id !== next && id !== SECOND[name])) await expect(page.getByTestId(other), `${name}: ${other}`).toHaveCount(0)
    if (next === 'agreement-review-transfer') await expect(page.getByTestId(next), name).toHaveAttribute('href', /\/invoices\/inv-1\?/)
    await expect(page.getByTestId('agreement-scheduled-notice'), name).toHaveCount(['scheduled_above_usage', 'scheduled_deferred', 'scheduled_refused'].includes(name) ? 1 : 0)
    await open(page, `/customers/${deal.customer}?tab=subscription`)
    await expect(page.getByTestId('agreement-row').first().getByTestId('agreement-turn'), name).toContainText(line)
    if (name === 'draft') await touchAgreement(deal.id, { recurring_minor: 40000 })
  }
})

test('a scheduled agreement above usage says the numbers, on its page and on the overview', async ({ page }) => {
  await moveDeal(SCHEDULED_AGREEMENT_ID, AGREEMENT_FLOWS.scheduled_above_usage)
  await openReady(page, '/overview')
  const item = page.locator('[data-kind="agreement_above_usage"]')
  await expect(item).toContainText('المستخدمون: يستخدم العميل 12، والمتفق عليه 5')
  await item.getByRole('link').click()
  await expect(page.getByTestId('agreement-scheduled-notice')).toContainText('المستخدمون: يستخدم 12، والمتفق عليه 5')
  await expect(page.getByTestId('agreement-terms')).toContainText('المستخدمون5')
  // The customer has agreement 1 until the renewal: 400.00 and the setup fee of 250.00 that day, nothing before it.
  const renewal = /\d{2}\/\d{2}\/\d{4}/.exec((await page.getByTestId('agreement-turn').textContent())!)![0]
  await expect(figures(page)).toHaveAttribute('data-kind', 'renewal')
  const figure = (label: string) => figures(page).locator('dl > div').filter({ has: page.getByText(label, { exact: true }) }).locator('dd')
  await expect(figure('إجمالي فاتورة التجديد')).toContainText('650.00')
  await expect(figure('المستحق الآن')).toContainText(/(^|\D)0\.00/)
  await expect(figure('يوم الاستحقاق')).toContainText(renewal); await expect(figure('يوم البداية')).toContainText(renewal)
  await expect(figures(page)).not.toContainText('إجمالي أول فاتورة')
  await expect(page.getByTestId('agreement-withdraw')).toBeVisible()
})

test('a deal whose invoice was paid no longer says that something is due', async ({ page }) => {
  for (const [name, due] of [['awaiting_payment', 1], ['transfer_under_review', 1], ['delivering', 0], ['delivery_stalled', 0], ['refunded', 0]] as const) {
    await moveDeal(ISSUED.id, AGREEMENT_FLOWS[name])
    await openReady(page, pageOf(ISSUED))
    await expect(figures(page), name).toContainText('1,100.00')
    await expect(figures(page).getByText('المستحق الآن', { exact: true }), name).toHaveCount(due)
    await expect(page.getByTestId('agreement-withdraw'), name).toHaveCount(name === 'awaiting_payment' || name === 'refunded' ? 1 : 0)
    // The card names the same due day as the line under the badge.
    if (name === 'awaiting_payment') await expect(figures(page)).toContainText(/\d{2}\/\d{2}\/\d{4}/.exec((await page.getByTestId('agreement-turn').textContent())!)![0])
  }
})

test('an increase issued ten days ago still asks what its order asks', async ({ page }) => {
  // 20 of the 30 days are left today, which would make it 100.00; all 30 were left when it was issued.
  await openReady(page, pageOf({ customer: INCREASE_CUSTOMER_ID, id: INCREASE_AGREEMENT_ID }))
  await expect(figures(page)).toHaveAttribute('data-kind', 'increase')
  await expect(figures(page).locator('dl > div').filter({ has: page.getByText('المستحق الآن', { exact: true }) }).locator('dd')).toHaveText(/(^|\D)150\.00/)
  await open(page, `/customers/${INCREASE_CUSTOMER_ID}?tab=subscription`)
  await expect(page.getByText(/(^|\D)150\.00/)).toBeVisible()
  // Issuing one today stores the amount it showed.
  await openReady(page, `/customers/${PAID_CUSTOMER_ID}/agreements/new`)
  await page.getByTestId('deal-users').fill('15')
  await page.getByLabel('المبلغ المتكرر').fill('750')
  await page.getByTestId('deal-save').click()
  await expect(page).toHaveURL(AGREEMENT_URL)
  await page.getByTestId('agreement-issue').click()
  await confirm(page, 'إصدار الفاتورة').click()
  await expect(page.getByTestId('agreement-state')).toHaveText('صادرة')
  await expect(figures(page)).toContainText('100.00')
})

test('a phone shows the decision before the terms, and a draft under edit its form first', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const top = async (id: string) => (await page.getByTestId(id).boundingBox())!.y
  await openReady(page, WAITING)
  expect(await top('agreement-next')).toBeLessThan(await top('deal-form'))
  await openReady(page, pageOf(SCHEDULED))
  expect(await top('agreement-next')).toBeLessThan(await top('agreement-terms'))
  await openReady(page, pageOf(ISSUED))
  expect(await top('agreement-next')).toBeLessThan(await top('agreement-terms'))
  await moveDeal(DRAFT.id, AGREEMENT_FLOWS.draft_returned)
  await openReady(page, WAITING)
  expect(await top('deal-form')).toBeLessThan(await top('agreement-next'))
})

test('approving without a recent confirmation asks for the passkey', async ({ page }) => {
  await requireStepUp(); await ageStepUp()
  await openReady(page, WAITING)
  await page.getByTestId('agreement-approve').click()
  await page.getByLabel('السبب').fill('أول عميل في قطاعه')
  const asked = page.waitForRequest(request => request.url().includes('/step-up'))
  await confirm(page, 'اعتماد').click()
  await asked
  await expect(page.getByTestId('agreement-state')).toHaveText('بانتظار موافقة المالك')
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
  await moveDeal(WAITING_AGREEMENT_ID, AGREEMENT_FLOWS.draft_returned)
  await page.setViewportSize({ width: 390, height: 844 })
  for (const path of ['/customers/new', `/customers/${PAID_CUSTOMER_ID}/agreements/new`, WAITING, '/catalog/guide-prices']) {
    await open(page, path)
    expect(await fitsWidth(page), path).toBe(true)
  }
})
