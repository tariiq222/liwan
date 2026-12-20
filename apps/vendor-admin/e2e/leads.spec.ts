import { expect, test, type Page } from '@playwright/test'
import { expectNoSecondH1, fitsWidth, login, navigateClient, open, RESTRICTED_EMAIL, rows } from './commercial-helpers'
import { mock } from './support'

// The leads inbox against the mock control service (leads-mock.mjs follows apps/control-plane/src/leads/http.ts):
// the list and its filters, a saved status, a stale revision, a failed save and a role without the grant.
test.beforeEach(async ({ page }) => { await login(page) })

const SHOTS = process.env.SHOTS_DIR
const LEAD_1 = '00000000-0000-4000-8000-000000000001'
const LEAD_2 = '00000000-0000-4000-8000-000000000002'
const LEAD_3 = '00000000-0000-4000-8000-000000000003'
const LEAD_TENANT = '00000000-0000-4000-8000-000000000004'
const choose = async (page: Page, testId: string, option: string) => {
  await page.getByTestId(testId).click()
  await page.getByRole('option', { name: option }).click()
}
const shoot = async (page: Page, name: string) => { if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }) }

test('the list is the list template: rows, paging and a record link that carries the filters', async ({ page }) => {
  await open(page, '/leads'); await expectNoSecondH1(page)
  await expect(page.locator('[data-template="list"]')).toHaveCount(1)
  await expect(rows(page)).toHaveCount(25)
  await expect(page.getByTestId('leads-result-count')).toContainText('30')
  await page.getByTestId('lead-row').filter({ visible: true }).first().click()
  await expect(page).toHaveURL(/\/leads\/00000000-0000-4000-8000-0000000000\d\d\?returnTo=\/leads/)
})

test('filters by status, assignee and text live in the URL and survive a refresh', async ({ page }) => {
  await open(page, '/leads')
  await page.goto('/leads?status=contacted')
  await expect(rows(page)).toHaveCount(1)
  await expect(rows(page).first()).toContainText('Sara Sales')
  await page.goto('/leads?assignee=unassigned&q=lead1%40acme')
  await expect(rows(page)).toHaveCount(1)
  await page.reload()
  await expect(rows(page)).toHaveCount(1)
  // A lead still held by someone who can no longer take leads can still be filtered by name.
  await page.goto('/leads?assignee=9')
  await expect(rows(page)).toHaveCount(1)
  await expect(rows(page).first()).toContainText('Former seller')
})

test('filters by source and by customer, and a tenant request says where it came from', async ({ page }) => {
  await open(page, '/leads?source=tenant_change')
  await expect(rows(page)).toHaveCount(1)
  await expect(rows(page).first()).toContainText('هدى العتيبي')
  await expect(page.getByText('طلب من عميل').filter({ visible: true }).first()).toBeVisible()
  await page.goto('/leads?customer_id=00000000-0000-4000-8000-0000000000c1')
  await expect(rows(page)).toHaveCount(1)
  await page.goto('/leads?source=website')
  await expect(page.getByTestId('leads-result-count')).toContainText('29')
  expect((await page.request.get('/api/vendor/v1/leads?source=phone')).status()).toBe(422)
  await shoot(page, 'leads-list-ar-1440')
})

test('a tenant request shows its topics, its numbers and its customer, and offers no link form', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await open(page, `/leads/${LEAD_TENANT}`)
  await expect(page.getByTestId('lead-source')).toContainText('طلب من عميل')
  const request = page.getByTestId('lead-request')
  await expect(request).toContainText('المستخدمون')
  await expect(request).toContainText('40')
  await expect(request).toContainText('المالية'); await expect(request).not.toContainText('finance')
  await expect(page.getByTestId('lead-customer-link')).toContainText('شركة النخيل للمقاولات')
  await expect(page.getByTestId('lead-customer-requests')).toHaveAttribute('href', /\/leads\?customer_id=00000000-0000-4000-8000-0000000000c1/)
  await expect(page.getByTestId('lead-customer-form')).toHaveCount(0)
  await shoot(page, 'lead-tenant-request-ar-1440')
  await page.setViewportSize({ width: 390, height: 844 })
  await page.reload()
  await expect(page.getByTestId('lead-request')).toBeVisible()
  expect(await fitsWidth(page)).toBe(true)
  await shoot(page, 'lead-tenant-request-ar-390')
})

test('ties a website lead to a new customer, then shows that customer and no form', async ({ page }) => {
  await open(page, `/leads/${LEAD_2}`)
  await expect(page.getByTestId('lead-customer-form')).toBeVisible()
  await expect(page.getByTestId('lead-customer-name')).toHaveValue('Company 2')
  await expect(page.getByTestId('lead-request')).toHaveCount(0)
  await shoot(page, 'lead-link-customer-ar-1440')
  await page.getByTestId('lead-customer-name').fill('Company Two')
  await page.getByTestId('lead-customer-submit').click()
  await expect(page.getByTestId('lead-customer-link')).toContainText('Company Two')
  await expect(page.getByTestId('lead-customer-form')).toHaveCount(0)
})

test('saves a status and shows it again after a reload', async ({ page }) => {
  await open(page, `/leads/${LEAD_1}`)
  await expect(page.getByTestId('lead-save')).toBeDisabled()
  await choose(page, 'lead-status', 'تم التواصل')
  await page.getByTestId('lead-save').click()
  await expect(page.getByTestId('lead-saved')).toBeVisible()
  await page.reload()
  await expect(page.getByTestId('lead-status')).toContainText('تم التواصل')
})

test('a stale revision loads the other person’s version and says the lead changed', async ({ page }) => {
  await open(page, `/leads/${LEAD_1}`)
  await mock('/__mock/lead-touched', 'POST', { id: LEAD_1, status: 'won' })
  await choose(page, 'lead-status', 'مؤهلة')
  await page.getByTestId('lead-save').click()
  await expect(page.getByTestId('lead-failure')).toContainText('عدّل شخص آخر')
  // The controls start over from the version now on the server.
  await expect(page.getByTestId('lead-status')).toContainText('تم البيع')
  await expect(page.getByTestId('lead-save')).toBeDisabled()
})

test('a failed save keeps what the person chose and offers to save again', async ({ page }) => {
  await open(page, `/leads/${LEAD_1}`)
  await mock('/__mock/lead-fail-next')
  await choose(page, 'lead-status', 'خسرناها')
  await choose(page, 'lead-assignee', 'Sara Sales')
  await page.getByTestId('lead-save').click()
  await expect(page.getByTestId('lead-failure')).toContainText('تعذّر حفظ التغيير')
  await expect(page.getByTestId('lead-status')).toContainText('خسرناها')
  await expect(page.getByTestId('lead-assignee')).toContainText('Sara Sales')
  await expect(page.getByTestId('lead-save')).toBeEnabled()
  await page.getByTestId('lead-save').click()
  await expect(page.getByTestId('lead-saved')).toBeVisible()
})

test('an assignee who can no longer take leads stays named and is kept when only the status is saved', async ({ page }) => {
  await open(page, `/leads/${LEAD_3}`)
  await expect(page.getByTestId('lead-assignee')).toContainText('Former seller')
  await choose(page, 'lead-status', 'تم البيع')
  await page.getByTestId('lead-save').click()
  await expect(page.getByTestId('lead-saved')).toBeVisible()
  await expect(page.getByTestId('lead-assignee')).toContainText('Former seller')
  await page.getByTestId('lead-assignee').click()
  await expect(page.getByRole('option', { name: 'Sara Sales' })).toBeVisible()
  await expect(page.getByRole('option', { name: 'Former seller' })).toBeVisible()
})

test('leaving with an unsaved choice asks first', async ({ page }) => {
  await open(page, `/leads/${LEAD_2}`)
  await choose(page, 'lead-status', 'خسرناها')
  await navigateClient(page, '/leads')
  await expect(page.getByRole('alertdialog').or(page.getByRole('dialog'))).toBeVisible()
  await expect(page).toHaveURL(new RegExp(`/leads/${LEAD_2}`))
})

test('a long link in the message wraps and the page does not scroll sideways at 390px', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await open(page, `/leads/${LEAD_1}`)
  await expect(page.getByTestId('lead-message')).toContainText('https://example.com/')
  expect(await fitsWidth(page)).toBe(true)
  await shoot(page, 'lead-detail-ar-390')
  await open(page, '/leads')
  expect(await fitsWidth(page)).toBe(true)
  await shoot(page, 'leads-list-ar-390')
  // A long English company name keeps its start visible in the Arabic list, on the phone and on the desktop table.
  await open(page, '/leads?q=lead1%40acme')
  await expect(rows(page).or(page.locator('li[data-shortcut-row]'))).toHaveCount(1)
  await shoot(page, 'leads-long-name-ar-390')
  await page.setViewportSize({ width: 1280, height: 800 })
  await page.reload()
  await expect(rows(page)).toHaveCount(1)
  await shoot(page, 'leads-long-name-ar-1280')
})

test('a role without the grant is refused the page and the data', async ({ page }) => {
  await login(page, RESTRICTED_EMAIL)
  await open(page, '/overview')
  await navigateClient(page, '/leads')
  await expect(page.getByText('ليس لديك صلاحية لفتح هذه الصفحة')).toBeVisible()
  await expect(page.getByTestId('lead-row')).toHaveCount(0)
  expect((await page.request.get('/api/vendor/v1/leads')).status()).toBe(403)
  await expect(page.getByRole('link', { name: 'صندوق الاستفسارات' })).toHaveCount(0)
})
