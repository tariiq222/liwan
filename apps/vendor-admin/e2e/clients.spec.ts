import { expect, test } from '@playwright/test'
import { expectNoSecondH1, fitsWidth, hydrated, login, mobileRows, navigateClient, open, RESTRICTED_EMAIL, rows } from './commercial-helpers'
test.beforeEach(async ({ page }) => { await login(page) })

test('the client list creates a client under customers and carries its return target', async ({ page }) => {
 await open(page, '/customers'); await expectNoSecondH1(page)
 await expect(page.locator('[data-template="list"]')).toHaveCount(1)
 await expect(page.getByTestId('vendor-customer-new')).toBeVisible()
 await page.getByTestId('vendor-customer-new').click()
 await expect(page).toHaveURL(/\/customers\/new/)
 expect(new URL(page.url()).searchParams.get('returnTo')).toContain('/customers')
})

test('a workspace with a customer opens that customer on the workspace tab', async ({ page }) => {
 await page.goto('/tenants/tenant-1')
 await expect.poll(() => new URL(page.url()).pathname).toBe('/customers/00000000-0000-4000-8000-00000000c001')
 expect(new URL(page.url()).searchParams.get('tab')).toBe('workspace')
 await expect(page.getByTestId('customer-tab-workspace')).toHaveAttribute('aria-current', 'page')
})

test('the customer tabs live in the URL and survive a refresh', async ({ page }) => {
 await open(page, '/customers/00000000-0000-4000-8000-00000000c001'); await expectNoSecondH1(page)
 await expect(page.getByTestId('customer-tab-summary')).toHaveAttribute('aria-current', 'page')
 await page.getByTestId('customer-tab-history').click()
 await expect.poll(() => new URL(page.url()).searchParams.get('tab')).toBe('history')
 await page.reload(); await hydrated(page)
 await expect(page.getByTestId('customer-tab-history')).toHaveAttribute('aria-current', 'page')
 await page.goBack()
 await expect(page.getByTestId('customer-tab-summary')).toHaveAttribute('aria-current', 'page')
})

test('a customer without a workspace says none is set up on the workspace and operations tabs', async ({ page }) => {
 for (const tab of ['workspace', 'operations']) {
  await open(page, `/customers/00000000-0000-4000-8000-00000000c003?tab=${tab}`)
  await expect(page.getByText('لم تُجهَّز مساحة عمل بعد')).toBeVisible()
 }
})

test('the operations tab keeps the allowed operations and revoke confirmation inline', async ({ page }) => {
 await open(page, '/customers/00000000-0000-4000-8000-00000000c001?tab=operations'); await expectNoSecondH1(page)
 await page.getByRole('combobox').click(); await expect(page.getByRole('option')).toHaveCount(2)
 await expect(page.getByRole('option')).toContainText(['فحص نسخة','فحص الصحة']); await page.keyboard.press('Escape')
 await page.getByRole('button',{name:'تعطيل العمليات'}).click(); await expect(page.getByTestId('inline-confirm')).toBeVisible(); await expect(page.getByRole('dialog')).toHaveCount(0)
})

test('the workspace tab shows the workspace properties', async ({ page }) => {
 await open(page, '/customers/00000000-0000-4000-8000-00000000c001?tab=workspace')
 await expect(page.locator('[data-slot="properties-panel"]').filter({ hasText: 'target-tenant-1' })).toBeVisible()
})

test('a workspace without a customer keeps its own page with the summary, workspace and operations tabs', async ({ page }) => {
 await open(page, '/overview')
 await page.route('**/api/vendor/v1/commercial/customers**', route => route.fulfill({ json: { items: [], total: 0 } }))
 await navigateClient(page, '/tenants/tenant-1'); await expectNoSecondH1(page)
 await expect(page).toHaveURL(/\/tenants\/tenant-1/)
 await expect(page.locator('[data-template="record"]')).toHaveCount(1)
 await expect(page.locator('[data-slot="record-tabs"] a')).toHaveCount(3)
})

test('on a 390px phone the rows keep their information and fit the width', async ({ page }) => {
 await page.setViewportSize({width:390,height:844}); await open(page,'/customers')
 await expect(mobileRows(page).first()).toBeVisible(); await expect(page.locator('table')).toBeHidden(); expect(await fitsWidth(page)).toBe(true)
 await open(page,'/customers/00000000-0000-4000-8000-00000000c001?tab=operations'); expect(await fitsWidth(page)).toBe(true)
})

test('the tenants board shows the turn, the capacity and the money of each deal', async ({ page }) => {
 await page.setViewportSize({ width: 1440, height: 900 }); await open(page, '/customers')
 for (const name of ['الدور', 'التطبيقات', 'السعة', 'المبلغ المتفق عليه', 'التجديد أو نهاية التجربة', 'المستحق']) await expect(page.getByRole('columnheader', { name })).toBeVisible()
 const beta = rows(page).filter({ hasText: 'شركة بيتا' })
 await expect(beta.getByTestId('client-turn')).toHaveAttribute('data-turn', 'customer')
 await expect(beta.getByTestId('client-turn')).toHaveAttribute('data-next', 'pay')
 await expect(beta.getByTestId('customer-due')).toContainText('345')
 const alpha = rows(page).filter({ hasText: 'شركة ألفا' })
 await expect(alpha).toContainText('25 مستخدمًا'); await expect(alpha).toContainText('50 GB')
 await expect(alpha.getByTestId('customer-seller')).toHaveText('سارة الحربي')
 // Every column is on screen at 1440px, the seller under the company, and the apps are named, never shown by id.
 expect(await page.evaluate(() => { const box = document.querySelector('table')!.parentElement!; return box.scrollWidth <= box.clientWidth })).toBe(true)
 await expect(page.locator('main')).not.toContainText(/\b(pmo|hr|crm|finance)\b/)
})

test('a role that is no audience of deals gets the customers and their status, no workflow and no money', async ({ page }) => {
 await login(page, RESTRICTED_EMAIL); await open(page, '/customers')
 for (const name of ['المبلغ المتفق عليه', 'المستحق']) await expect(page.getByRole('columnheader', { name })).toHaveCount(0)
 await expect(page.getByTestId('customer-seller')).toHaveCount(0)
 await expect(page.getByTestId('customer-due')).toHaveCount(0)
 await expect(page.getByTestId('client-turn')).toHaveCount(0)
 await expect(page.getByRole('columnheader', { name: 'الدور' })).toHaveCount(0)
 await expect(page.getByLabel('الدور على')).toHaveCount(0)
 // The figures that count customers by their date stay; the ones that read deals are not drawn.
 await expect(page.getByTestId('customers-figures').getByTestId('metric-tile')).toHaveCount(2)
 await expect(page.getByTestId('customers-figures')).not.toContainText('ر.س')
 // A link that asks for more is read as if it did not.
 await page.goto('/customers?turn=owing&seller=7&sort=-amount'); await hydrated(page)
 await expect(rows(page)).toHaveCount(3)
})

test('the filters sit in one row, the less used ones behind one button, and show as chips when set', async ({ page }) => {
 await open(page, '/customers')
 await expect(page.getByLabel('الدور على')).toBeVisible()
 await expect(page.getByTestId('customers-result-count')).toContainText('عملاء')
 await page.getByTestId('customers-active-link').click()
 await expect.poll(() => new URL(page.url()).searchParams.get('state')).toBe('active')
 const bar = page.locator('[data-slot="inline-filter-bar"] > div').first()
 expect((await bar.boundingBox())!.height).toBeLessThan(60)
 await page.goto('/customers?state=active&seller=7&app=pmo&ends=30'); await hydrated(page)
 await expect(page.locator('[data-slot="filter-popover-count"]')).toHaveText('4')
 await expect(page.locator('[data-slot="inline-filter-bar"]')).toContainText('المشاريع')
 await expect(page.locator('[data-slot="inline-filter-bar"]')).not.toContainText('pmo')
})

test('a figure opens the list it counts, and the filters live in the URL through refresh and back', async ({ page }) => {
 await open(page, '/customers')
 const figures = page.getByTestId('customers-figures')
 await expect(figures.getByTestId('metric-tile')).toHaveCount(4)
 await figures.locator('[data-slot="metric-link"]').nth(1).click()
 await expect.poll(() => new URL(page.url()).searchParams.get('turn')).toBe('owing')
 await expect(rows(page)).toHaveCount(1); await expect(rows(page).first()).toContainText('شركة بيتا')
 await page.reload(); await hydrated(page)
 await expect(rows(page)).toHaveCount(1)
 await page.goto('/customers?seller=7&app=pmo&sort=-amount'); await hydrated(page)
 await expect(rows(page)).toHaveCount(2)
 await page.goto('/customers?ends=7'); await hydrated(page)
 await expect(page.getByTestId('customers-result-count')).toBeVisible(); await expect(rows(page)).toHaveCount(0)
 await page.goBack(); await hydrated(page)
 expect(new URL(page.url()).searchParams.get('sort')).toBe('-amount')
})

test('the amount and the next date sort the list on the server', async ({ page }) => {
 await open(page, '/customers')
 await page.getByRole('button', { name: /المبلغ المتفق عليه/ }).click()
 await expect.poll(() => new URL(page.url()).searchParams.get('sort')).toBe('amount')
 await expect(rows(page).first()).toContainText('شركة بيتا')
 await page.getByRole('button', { name: /المبلغ المتفق عليه/ }).click()
 await expect.poll(() => new URL(page.url()).searchParams.get('sort')).toBe('-amount')
 await expect(rows(page).first()).toContainText('شركة ألفا')
})

test('on a phone the card starts with the company, status, turn and amount due', async ({ page }) => {
 await page.setViewportSize({ width: 390, height: 844 }); await open(page, '/customers')
 const card = mobileRows(page).filter({ hasText: 'شركة بيتا' })
 await expect(card).toBeVisible()
 const text = (await card.innerText()).replace(/\s+/g, ' ')
 for (const [a, b] of [['شركة بيتا', 'الدور على العميل'], ['الدور على العميل', 'المستحق']]) expect(text.indexOf(a!), `${a} before ${b}`).toBeLessThan(text.indexOf(b!))
 expect(await fitsWidth(page)).toBe(true)
})
