import { test, expect, type Page } from '@playwright/test'
import { CrmCallListSchema, CrmCallResultSchema, CrmOpportunityListSchema, CrmOpportunitySchema } from '@liwan/contracts'
import { MOCK_STACK_ONLY } from './support/mock-pages'

// Runs against the isolated synthetic stack (MODULE_UI_PREVIEW=1): the CRM mock keeps state, reset before each test.
test.skip(process.env.E2E_PROJECT_POPUPS !== '1', MOCK_STACK_ONLY)

async function login(page: Page) {
  await page.goto('/login')
  await expect(page.getByRole('button', { name: 'دخول', exact: true })).toBeEnabled()
  await page.getByLabel('اسم المستخدم').fill('admin')
  await page.getByLabel('كلمة المرور', { exact: true }).fill('admin')
  await page.getByRole('button', { name: 'دخول', exact: true }).click()
  await expect(page).not.toHaveURL(/\/login/)
}

test.beforeEach(async ({ page }) => {
  await login(page)
  const reset = await page.request.post('/api/v1/__mock/reset-crm', { data: {} })
  expect(reset.ok()).toBe(true)
})

test('list, due filter, no-answer call, then a sale', async ({ page }) => {
  await page.goto('/crm/opportunities')
  await expect(page.locator('main h1')).toHaveText('فرص')
  await expect(page.getByRole('link', { name: 'أحمد العتيبي' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'سارة القحطاني' })).toBeVisible()

  await page.getByTestId('crm-filter-due').click()
  await expect(page).toHaveURL(/due=1/)
  await expect(page.getByRole('link', { name: 'سارة القحطاني' })).toHaveCount(0)
  await page.getByRole('link', { name: 'أحمد العتيبي' }).click()

  await expect(page.locator('main h1')).toHaveText('أحمد العتيبي')
  await expect(page.getByTestId('crm-phone')).toHaveAttribute('href', 'tel:0501234567')
  await page.getByTestId('crm-call-form').getByRole('combobox').first().click()
  await page.getByRole('option', { name: 'لا يرد' }).click()
  await page.getByTestId('crm-call-submit').click()
  await expect(page.getByTestId('crm-recorded')).toContainText('الاتصال القادم')
  await expect(page.getByTestId('crm-next-call')).toBeVisible()
  await expect(page.getByTestId('crm-call-log')).toContainText('لا يرد')

  await page.getByTestId('crm-call-form').getByRole('combobox').first().click()
  await page.getByRole('option', { name: 'تم البيع' }).click()
  await page.getByTestId('crm-sale-form').getByRole('combobox').click()
  await page.getByRole('option', { name: /باقة متقدمة/ }).click()
  await expect(page.getByTestId('crm-sale-discount')).toHaveValue('0%')
  await page.getByTestId('crm-call-submit').click()
  await expect(page.locator('main h1').locator('..')).toContainText('تم البيع')
  await expect(page.getByTestId('crm-call-form')).toHaveCount(0)
})

test('the status filter finds won and lost opportunities, which the default list leaves out', async ({ page }) => {
  await page.goto('/crm/opportunities')
  await expect(page.getByRole('link', { name: 'أحمد العتيبي' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'ريم السبيعي' })).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'فهد الحربي' })).toHaveCount(0)
  await page.getByTestId('crm-filter-status').click()
  await page.getByRole('option', { name: 'خاسرة' }).click()
  await expect(page).toHaveURL(/status=lost/)
  await expect(page.getByRole('link', { name: 'ريم السبيعي' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'أحمد العتيبي' })).toHaveCount(0)
  await page.goto('/crm/opportunities?status=won')
  await expect(page.getByRole('link', { name: 'فهد الحربي' })).toBeVisible()
})

test('an unsent call draft asks before leaving and is dropped after it is recorded', async ({ page }) => {
  await page.goto('/crm/opportunities/1')
  const guard = page.getByTestId('unsaved-changes-dialog')
  await page.locator('#call-note').fill('ملاحظة لم تُرسل')
  await page.getByRole('link', { name: 'رجوع إلى القائمة' }).click()
  await expect(guard).toBeVisible()
  await guard.getByRole('button', { name: 'البقاء في الصفحة', exact: true }).click()
  await expect(page.locator('#call-note')).toHaveValue('ملاحظة لم تُرسل')
  await page.getByTestId('crm-call-form').getByRole('combobox').first().click()
  await page.getByRole('option', { name: 'لا يرد' }).click()
  await page.getByTestId('crm-call-submit').click()
  await expect(page.getByTestId('crm-recorded')).toBeVisible()
  await page.getByRole('link', { name: 'رجوع إلى القائمة' }).click()
  await expect(page).toHaveURL(/\/crm\/opportunities(\?|$)/)
  await expect(guard).toHaveCount(0)
})

test('the board lists the four stages and the stage filter survives back navigation', async ({ page }) => {
  await page.goto('/crm/opportunities?view=board')
  for (const id of [1, 2, 3, 4]) await expect(page.getByTestId(`crm-board-column-${id}`)).toBeVisible()
  await expect(page.getByTestId('crm-board-column-1')).toContainText('أحمد العتيبي')

  await page.goto('/crm/opportunities?stage_id=3')
  await expect(page.getByRole('link', { name: 'محمد الدوسري' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'أحمد العتيبي' })).toHaveCount(0)
  await page.getByRole('link', { name: 'محمد الدوسري' }).click()
  await expect(page.locator('main h1')).toHaveText('محمد الدوسري')
  await page.goBack()
  await expect(page).toHaveURL(/stage_id=3/)
  await expect(page.getByRole('link', { name: 'محمد الدوسري' })).toBeVisible()
})

test('board and mobile cards carry a call action beside the link, not inside it', async ({ page }) => {
  await page.goto('/crm/opportunities?view=board')
  const card = page.getByTestId('crm-board-card').filter({ hasText: 'أحمد العتيبي' })
  const call = page.getByRole('link', { name: 'اتصل بـ أحمد العتيبي' })
  await expect(call).toHaveAttribute('href', 'tel:0501234567')
  await expect(card.locator('a[href^="tel:"]')).toHaveCount(0)
  // Inline-end in a right-to-left page is the left edge of the card; the action never overlaps its text.
  const [cardBox, callBox] = [await card.boundingBox(), await call.boundingBox()]
  expect(callBox!.x + callBox!.width / 2).toBeLessThan(cardBox!.x + cardBox!.width / 2)
  // The move button is disabled until hydration; tab order inside the card is link, move, call.
  const move = page.getByRole('button', { name: 'نقل أحمد العتيبي' })
  await expect(move).toBeEnabled()
  await card.focus()
  await page.keyboard.press('Tab')
  await expect(move).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(call).toBeFocused()
  await call.evaluate(element => element.addEventListener('click', event => event.preventDefault()))
  await call.click()
  await expect(page).toHaveURL(/view=board/)

  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/crm/opportunities')
  const row = page.getByRole('listitem').filter({ hasText: 'سارة القحطاني' })
  await expect(row.getByRole('link', { name: /سارة القحطاني/ }).locator('a[href^="tel:"]')).toHaveCount(0)
  const mobileCall = row.getByRole('link', { name: 'اتصل بـ سارة القحطاني' })
  await expect(mobileCall).toHaveAttribute('href', 'tel:0507654321')
  await mobileCall.evaluate(element => element.addEventListener('click', event => event.preventDefault()))
  await mobileCall.click()
  await expect(page).toHaveURL(/\/crm\/opportunities$/)
})

test('lost closes inline after a confirmation and a manager reopens it', async ({ page }) => {
  await page.goto('/crm/opportunities/3')
  await page.getByTestId('row-actions-menu').click()
  await page.getByRole('menuitem', { name: 'إغلاق بالخسارة' }).click()
  await expect(page.getByTestId('inline-confirm')).toBeVisible()
  await page.getByRole('combobox', { name: /سبب الخسارة/ }).click()
  await page.getByRole('option', { name: 'غير مهتم' }).click()
  await page.getByTestId('inline-confirm-action').click()
  await expect(page.getByTestId('crm-reopen')).toBeVisible()
  await page.getByTestId('crm-reopen').click()
  await expect(page.getByTestId('crm-reopen')).toHaveCount(0)
  await expect(page.getByTestId('crm-call-form')).toBeVisible()
})

test('create panel adds an opportunity and a duplicate phone is refused', async ({ page }) => {
  await page.goto('/crm/opportunities/new')
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.locator('#contact-name').fill('منى الجهني')
  await page.locator('#contact-phone').fill('0501234567')
  await page.getByTestId('crm-opportunity-save').click()
  await expect(page.getByRole('dialog')).toContainText('لهذا الهاتف فرصة مفتوحة أخرى.')
  await page.locator('#contact-phone').fill('0577000111')
  await page.getByTestId('crm-opportunity-save').click()
  await expect(page).toHaveURL(/\/crm\/opportunities\/9/)
  await expect(page.locator('main h1')).toHaveText('منى الجهني')
})

test('the contact editor corrects the phone of a pending record and the phone link follows it', async ({ page }) => {
  await page.goto('/crm/opportunities/1')
  await expect(page.getByTestId('crm-phone')).toHaveAttribute('href', 'tel:0501234567')
  await page.getByTestId('crm-contact-edit').click()
  await expect(page.getByTestId('crm-contact-form')).toBeVisible()
  await page.getByTestId('crm-contact-phone').fill('0577000111')
  await page.getByTestId('crm-contact-save').click()
  await expect(page.getByTestId('crm-contact-form')).toHaveCount(0)
  await expect(page.getByTestId('crm-phone')).toHaveAttribute('href', 'tel:0577000111')
  await expect(page.getByTestId('crm-phone')).toContainText('0577000111')
  // The server keeps the corrected number: a reload shows the same value.
  await page.reload()
  await expect(page.getByTestId('crm-phone')).toHaveAttribute('href', 'tel:0577000111')
})

test('a closed record offers no contact editor', async ({ page }) => {
  await page.goto('/crm/opportunities/5')
  await expect(page.locator('main h1')).toHaveText('فهد الحربي')
  await expect(page.getByTestId('crm-contact-edit')).toHaveCount(0)
  await expect(page.getByTestId('crm-contact-form')).toHaveCount(0)
})

const OPPORTUNITY_WIDTHS = [390, 639, 640, 768, 1023, 1024, 1440]

for (const [locale, organizationLabel, tagsLabel] of [['ar', 'المنشأة', 'الوسوم'], ['en', 'Organization', 'Tags']] as const) {
  test(`visitor organization and tags stay visible on the opportunity route in ${locale}`, async ({ page, baseURL }) => {
    const { appearance } = await page.request.get('/api/v1/me').then(response => response.json())
    await page.context().addCookies([{ name: 'liwan-locale', value: locale, url: baseURL! }])
    try {
      await page.goto('/crm/opportunities/1?returnTo=%2Fcrm%2Fopportunities%3Fstage_id%3D1')
      await expect(page.locator('html')).toHaveAttribute('dir', locale === 'ar' ? 'rtl' : 'ltr')
      const organization = page.getByTestId('crm-company-name')
      const tags = page.getByTestId('crm-tags')
      for (const font_size of ['small', 'medium', 'large']) {
        for (const mode of ['light', 'dark']) {
          expect((await page.request.patch('/api/v1/me/appearance', { data: { mode, font_size } })).status()).toBe(200)
          await page.reload()
          await expect(page.locator('html')).toHaveAttribute('data-font-size', font_size)
          await page.evaluate(() => document.fonts.ready.then(() => undefined))
          await expect.poll(() => page.locator('html').evaluate(element => element.classList.contains('dark'))).toBe(mode === 'dark')
          for (const width of OPPORTUNITY_WIDTHS) {
            await page.setViewportSize({ width, height: 900 })
            await expect(organization).toContainText(organizationLabel)
            await expect(organization).toContainText('شركة آفاق')
            await expect(organization.locator('a')).toHaveCount(0)
            await expect(tags).toContainText(tagsLabel)
            await expect(tags).toContainText('طلب عرض سعر')
            await expect(tags).toContainText('Website')
            // The shell animates its sidebar margin across viewport breakpoints; assert the settled layout.
            await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
          }
        }
      }
      await page.reload()
      await expect(organization).toContainText('شركة آفاق')
      await expect(tags).toContainText('طلب عرض سعر')
      await page.getByRole('link', { name: locale === 'ar' ? 'رجوع إلى القائمة' : 'Back to the list' }).click()
      await expect(page).toHaveURL(/\/crm\/opportunities\?stage_id=1$/)
    } finally {
      expect((await page.request.patch('/api/v1/me/appearance', { data: appearance })).status()).toBe(200)
    }
  })

  test(`empty visitor organization and tags leave no labels in ${locale}`, async ({ page, baseURL }) => {
    const { appearance } = await page.request.get('/api/v1/me').then(response => response.json())
    await page.context().addCookies([{ name: 'liwan-locale', value: locale, url: baseURL! }])
    try {
      await page.goto('/crm/opportunities/2')
      await expect(page.locator('main h1')).toHaveText('سارة القحطاني')
      for (const font_size of ['small', 'medium', 'large']) {
        expect((await page.request.patch('/api/v1/me/appearance', { data: { font_size } })).status()).toBe(200)
        await page.reload()
        await expect(page.locator('html')).toHaveAttribute('data-font-size', font_size)
        await page.evaluate(() => document.fonts.ready.then(() => undefined))
        for (const width of OPPORTUNITY_WIDTHS) {
          await page.setViewportSize({ width, height: 900 })
          await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
        }
      }
      await expect(page.getByTestId('crm-company-name')).toHaveCount(0)
      await expect(page.getByTestId('crm-tags')).toHaveCount(0)
      const details = page.locator('[data-slot="properties-panel"]')
      await expect(details).not.toContainText(organizationLabel)
      await expect(details).not.toContainText(tagsLabel)
    } finally {
      expect((await page.request.patch('/api/v1/me/appearance', { data: appearance })).status()).toBe(200)
    }
  })
}

test('an imported note is shown on the record, read-only', async ({ page }) => {
  await page.goto('/crm/opportunities/1')
  const notes = page.getByTestId('crm-notes')
  await expect(notes).toContainText('اتصل بعد الظهر')
  await expect(notes).toContainText('يسأل عن التوصيل')
})

test('the stage select leaves out the sold stage and the mock refuses it like the server', async ({ page }) => {
  await page.goto('/crm/opportunities/3')
  await page.getByTestId('crm-stage-select').click()
  await expect(page.getByRole('option')).toHaveText(['جديد', 'تم التواصل', 'مهتم'])
  await page.keyboard.press('Escape')
  const refused = await page.request.patch('/api/v1/crm/opportunities/3', { data: { stage_id: 4 } })
  expect(refused.status()).toBe(422)
  expect(await refused.json()).toMatchObject({ field: 'stage_id' })
})

test('a conflict refreshes the page to the closed record', async ({ page }) => {
  await page.goto('/crm/opportunities/3')
  await expect(page.getByTestId('crm-call-form')).toBeVisible()
  // Another user closes it while this page is open.
  expect((await page.request.post('/api/v1/crm/opportunities/3/lost', { data: { lost_reason_id: 1 } })).ok()).toBe(true)
  await page.getByTestId('crm-call-form').getByRole('combobox').first().click()
  await page.getByRole('option', { name: 'لا يرد' }).click()
  await page.getByTestId('crm-call-submit').click()
  await expect(page.getByTestId('crm-call-form')).toHaveCount(0)
  await expect(page.getByTestId('crm-reopen')).toBeVisible()
  await expect(page.getByTestId('crm-failure')).toContainText('تغيّر هذا السجل أو أُغلق')
})

test('a losing outcome without a reason sends the reason with the call, which is logged', async ({ page }) => {
  await page.goto('/crm/opportunities/3')
  await page.getByTestId('crm-call-form').getByRole('combobox').first().click()
  await page.getByRole('option', { name: 'رقم خاطئ' }).click()
  await page.getByRole('combobox', { name: /سبب الخسارة/ }).click()
  await page.getByRole('option', { name: 'غير مهتم' }).click()
  await page.getByTestId('crm-call-submit').click()
  await expect(page.getByTestId('crm-reopen')).toBeVisible()
  await expect(page.getByTestId('crm-call-log')).toContainText('رقم خاطئ')
})

test('the call log pages: older calls load on request until the history is complete', async ({ page }) => {
  await page.goto('/crm/opportunities/8')
  const log = page.getByTestId('crm-call-log')
  await expect(log.getByRole('listitem')).toHaveCount(20)
  await expect(page.getByText('عرض 20 من 45')).toBeVisible()
  await expect(log).toContainText('محاولة رقم 45')
  const more = page.getByTestId('crm-call-log-more')
  await more.click()
  await expect(log.getByRole('listitem')).toHaveCount(40)
  await more.click()
  await expect(log.getByRole('listitem')).toHaveCount(45)
  await expect(log).toContainText('محاولة رقم 1')
  await expect(page.getByText('عرض 45 من 45')).toBeVisible()
  await expect(more).toHaveCount(0)
})

test('an unknown or malformed record id shows the not-found state, not a skeleton', async ({ page }) => {
  for (const path of ['/crm/opportunities/999', '/crm/opportunities/abc']) {
    await page.goto(path)
    await expect(page.locator('[data-slot="not-found-state"]'), path).toBeVisible()
  }
})

test('the details name the package with the company term, price included', async ({ page }) => {
  await page.goto('/crm/opportunities/5')
  const details = page.locator('[data-slot="properties-panel"]')
  await expect(details).toContainText('سعر باقة')
  await expect(details).toContainText('120')
  await expect(details).toContainText('108')
})

test('the mock answers in the contract shapes and refuses like the server', async ({ page }) => {
  const api = page.request
  const list = CrmOpportunityListSchema.parse(await (await api.get('/api/v1/crm/opportunities')).json())
  expect(list.total).toBe(6) // the open ones; the status filter reaches the won and lost
  expect(CrmOpportunityListSchema.parse(await (await api.get('/api/v1/crm/opportunities?status=all')).json()).total).toBe(8)
  expect(CrmOpportunitySchema.parse(await (await api.get('/api/v1/crm/opportunities/6')).json()).status).toBe('lost')
  expect(CrmCallListSchema.parse(await (await api.get('/api/v1/crm/opportunities/1/calls')).json()).total).toBe(1)

  const followed = await api.post('/api/v1/crm/opportunities/3/calls', { data: { outcome_id: 1 } })
  expect(CrmCallResultSchema.parse(await followed.json()).opportunity.next_call_at).not.toBeNull()
  expect((await api.post('/api/v1/crm/opportunities/3/won', { data: { package_id: 1, final_price: 60 } })).status()).toBe(403)
  const mismatch = await api.post('/api/v1/crm/opportunities/3/won', { data: { package_id: 1, final_price: 108, discount_percent: 5 } })
  expect(await mismatch.json()).toMatchObject({ field: 'discount_percent' })
  const sold = await api.post('/api/v1/crm/opportunities/3/calls', { data: { outcome_id: 3, package_id: 1, final_price: 108 } })
  expect(CrmCallResultSchema.parse(await sold.json()).opportunity).toMatchObject({ status: 'won', discount_percent: 10 })
  expect((await api.post('/api/v1/crm/opportunities/3/calls', { data: { outcome_id: 1 } })).status()).toBe(409)
  const taken = await api.post('/api/v1/crm/opportunities', { data: { contact_name: 'x', phone: '0501234567' } })
  expect(await taken.json()).toMatchObject({ field: 'phone', details: { reason: 'duplicate_phone' } })
})

test('recording a call without an outcome shows the required message instead of sending', async ({ page }) => {
  await page.goto('/crm/opportunities')
  await page.getByRole('link', { name: 'أحمد العتيبي' }).click()
  await expect(page.locator('main h1')).toHaveText('أحمد العتيبي')
  const callsBefore = await page.request.get('/api/v1/crm/opportunities/1/calls').then(r => r.json())
  await page.getByTestId('crm-call-submit').click()
  await expect(page.getByText('اختر نتيجة الاتصال')).toBeVisible()
  const callsAfter = await page.request.get('/api/v1/crm/opportunities/1/calls').then(r => r.json())
  expect(callsAfter.total).toBe(callsBefore.total)
})

test('an export the server refuses as too large shows the narrow-the-filters message', async ({ page, baseURL }) => {
  await page.context().addCookies([{ name: 'mock_export', value: 'too_large', url: baseURL! }])
  await page.goto('/crm/opportunities')
  await page.getByTestId('crm-export-csv').click()
  await expect(page.locator('[data-slot="title"]').filter({ hasText: /النتائج أكثر من .* صف\. ضيّق التصفية ثم صدّر من جديد\./ })).toBeVisible()
  await expect(page.getByText('تعذّر تصدير الفرص')).toHaveCount(0)
})
