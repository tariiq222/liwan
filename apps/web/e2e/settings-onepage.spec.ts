import { expect, test, type Page } from '@playwright/test'

// Settings domains use a flat 14-domain sidebar with SettingsSearch and 2–3 in-page tabs ending in Settings:
// tabs keep cards mounted across switches, direct #hash links activate their owning tab, and the scroll spy keeps
// the hash aligned with the visible card. Isolated mock stack (admin / admin).
async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('اسم المستخدم').fill('admin')
  await page.getByLabel('كلمة المرور', { exact: true }).fill('admin')
  await page.getByRole('button', { name: 'دخول', exact: true }).click()
  await expect(page).not.toHaveURL(/\/login/)
}

// The page is interactive once hydrated: a click before that is lost.
async function open(page: Page, path: string) {
  await page.goto(path)
  await expect(page.getByTestId('global-search-trigger')).toBeEnabled()
}
const cardTop = (page: Page, id: string) => page.evaluate((target) => document.getElementById(target)?.getBoundingClientRect().top ?? Number.NaN, id)

// After a failed bulk save the page opens the tab of the failing card, shows the card with its alert inside the
// viewport and moves focus into it, so the reader sees the error without hunting for the closed tab.
async function expectFailedCardShown(page: Page, tab: string, cardId: string, message: string) {
  await expect(page.getByTestId(`settings-tab-${tab}`)).toHaveAttribute('aria-current', 'page', { timeout: 15_000 })
  const card = page.locator(`#${cardId}`)
  await expect(card).toBeVisible()
  const alert = card.getByRole('alert')
  await expect(alert).toContainText(message)
  await expect.poll(async () => {
    const box = await alert.boundingBox()
    const height = page.viewportSize()!.height
    return box !== null && box.y >= 0 && box.y + box.height <= height
  }, { timeout: 15_000 }).toBe(true)
  await expect.poll(() => page.evaluate(id => document.getElementById(id)!.contains(document.activeElement), cardId), { timeout: 15_000 }).toBe(true)
}

test.describe('settings page of cards', () => {
  test.beforeEach(async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 800 })
    await login(page)
  })

  test('tabs switch company sections in place without full reload and the flat sidebar keeps no nested branches', async ({ page }) => {
    await open(page, '/settings/company')
    const navigation = page.getByTestId('application-navigation')
    await expect(navigation.locator('.liwan-side-branch')).toHaveCount(0)
    await expect(navigation.locator('a[href*="/settings/company#"]')).toHaveCount(0)
    await expect(navigation.getByTestId('context-link-settings-company')).toHaveAttribute('aria-current', 'page')
    await expect(page.getByTestId('settings-tab-identity')).toHaveAttribute('aria-current', 'page')
    await expect(page.locator('#profile')).toBeVisible()
    await expect(page.locator('#address')).toBeVisible()
    await expect(page.locator('#contact')).toBeVisible()
    await expect(page.locator('#branding')).toBeHidden()
    await page.evaluate(() => { (window as unknown as { __sameDocument: boolean }).__sameDocument = true })

    await page.getByTestId('settings-tab-settings').click()
    await expect(page).toHaveURL(/tab=settings/)
    await expect(page.getByTestId('settings-tab-settings')).toHaveAttribute('aria-current', 'page')
    await expect(page.locator('#branding')).toBeVisible()
    await expect(page.locator('#profile')).toBeHidden()

    await page.getByTestId('settings-tab-identity').click()
    await expect(page).toHaveURL(/tab=identity/)
    await expect(page.getByTestId('settings-tab-identity')).toHaveAttribute('aria-current', 'page')
    await expect(page.locator('#profile')).toBeVisible()
    await expect(page.locator('#address')).toBeVisible()

    expect(await page.evaluate(() => (window as unknown as { __sameDocument?: boolean }).__sameDocument)).toBe(true)
  })

  test('keyboard activation of domain tabs and SettingsSearch navigates to the matching card', async ({ page }) => {
    await open(page, '/settings/company')
    const settingsTab = page.getByTestId('settings-tab-settings')
    await settingsTab.focus()
    await expect(settingsTab).toBeFocused()
    await page.keyboard.press('Enter')
    await expect(settingsTab).toHaveAttribute('aria-current', 'page')
    await expect(page.locator('#branding')).toBeVisible()

    const navigation = page.getByTestId('application-navigation')
    const searchInput = navigation.getByTestId('settings-search-input')
    await expect(searchInput).toBeEnabled()
    await searchInput.fill('العنوان الوطني')
    await expect(navigation.getByTestId('settings-search-result-part-company-address')).toBeVisible()
    await page.keyboard.press('Enter')
    await expect(page.getByTestId('settings-tab-identity')).toHaveAttribute('aria-current', 'page', { timeout: 15_000 })
    await expect(page.locator('#address')).toBeVisible()
    await expect.poll(() => new URL(page.url()).hash, { timeout: 15_000 }).toBe('#address')
  })

  test('scrolling moves the URL hash to the card being read inside the active tab', async ({ page }) => {
    await open(page, '/settings/company')
    await expect(page.locator('#contact')).toBeVisible()
    await expect(page.locator('#branding')).toBeHidden()
    await expect(page.getByTestId('application-navigation').getByTestId('context-link-settings-company')).toHaveAttribute('aria-current', 'page')
    await page.evaluate(() => window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' }))
    // At the end of the identity tab the last card (#contact) becomes active although it never reaches the reading band.
    await expect.poll(() => new URL(page.url()).hash, { timeout: 15_000 }).toBe('#contact')
    await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }))
    await expect.poll(() => new URL(page.url()).hash, { timeout: 15_000 }).toBe('#profile')
    await expect(page.getByTestId('application-navigation').getByTestId('context-link-settings-company')).toHaveAttribute('aria-current', 'page')
  })

  test('a direct link with a hash opens the owning tab and lands on its card', async ({ page }) => {
    await open(page, '/settings/company#branding')
    await expect(page.getByTestId('settings-tab-settings')).toHaveAttribute('aria-current', 'page')
    await expect(page.locator('#branding')).toBeVisible()
    await expect(page.locator('#profile')).toBeHidden()
    await expect.poll(async () => {
      const top = await cardTop(page, 'branding')
      return top > 0 && top < 800
    }, { timeout: 15_000 }).toBe(true)
    await expect(page.getByTestId('application-navigation').getByTestId('context-link-settings-company')).toHaveAttribute('aria-current', 'page')
  })

  for (const width of [1440, 390]) {
    for (const locale of ['ar', 'en']) {
      test(`flat settings domain highlights fit at ${width}px in ${locale}`, async ({ page, baseURL }) => {
        await page.setViewportSize({ width, height: 844 })
        await page.context().addCookies([{ name: 'liwan-locale', value: locale, url: baseURL! }])
        await open(page, '/settings/company#profile')
        await expect(page.locator('html')).toHaveAttribute('dir', locale === 'ar' ? 'rtl' : 'ltr')
        if (width === 390) await page.getByTestId('mobile-navigation-trigger').click()
        const navigation = width === 390 ? page.locator('#mobile-navigation') : page.getByTestId('application-navigation')
        const prefix = width === 390 ? 'mobile-' : ''
        await expect(navigation.locator('.liwan-side-branch')).toHaveCount(0)
        const active = navigation.getByTestId(`${prefix}context-link-settings-company`)
        await expect(active).toHaveAttribute('aria-current', 'page')
        // Verify a long domain label still stays cleanly inside the sidebar scroller without clipping the active ring.
        await active.locator('[data-slot="label"]').evaluate(label => { label.textContent = 'من يجدول الاجتماعات' })
        for (const row of [active, navigation.getByTestId(`${prefix}context-link-settings-team`)]) {
          await row.scrollIntoViewIfNeeded()
          await row.hover()
          const bounds = await row.evaluate(element => {
            const scroller = element.closest('.liwan-side-body')!
            const clip = scroller.getBoundingClientRect()
            const rect = element.getBoundingClientRect()
            return { start: rect.left - clip.left, end: clip.right - rect.right, overflow: scroller.scrollWidth - scroller.clientWidth }
          })
          // Four pixels protect both the active ring and its soft shadow from the scroll clip.
          expect(bounds.start).toBeGreaterThanOrEqual(3.5)
          expect(bounds.end).toBeGreaterThanOrEqual(3.5)
          expect(bounds.overflow).toBeLessThanOrEqual(1)
        }
        expect(await active.locator('[data-slot="label"]').evaluate(label => label.scrollWidth - label.clientWidth)).toBeLessThanOrEqual(1)
      })
    }
  }

  for (const width of [1440, 375]) {
    test(`the team previews are compact rows that never scroll sideways at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 800 })
      await open(page, '/settings/team')
      const rows = page.getByTestId('settings-preview-row')
      await expect(rows.first()).toBeVisible()
      expect(await page.locator('[data-slot="data-table"], table').count()).toBe(0)
      const overflow = await page.evaluate(() => {
        const cards = [...document.querySelectorAll('[data-testid$="-preview"]')]
        return { page: document.documentElement.scrollWidth > innerWidth, cards: cards.some(card => card.scrollWidth > card.clientWidth + 1) }
      })
      expect(overflow).toEqual({ page: false, cards: false })
    })
  }

  test('the team page previews its lists and links to the full ones', async ({ page }) => {
    await open(page, '/settings/team')
    await expect(page.getByTestId('team-users-preview')).toBeVisible()
    await page.getByTestId('team-users-preview').getByRole('link', { name: 'كل المستخدمين' }).click()
    await expect(page).toHaveURL(/\/settings\/team\/users$/)
    const nav = page.getByTestId('application-navigation')
    await expect(nav.locator('.liwan-side-branch')).toHaveCount(0)
    await expect(nav.getByTestId('context-link-settings-team')).toHaveAttribute('aria-current', 'page')
    await expect(nav.locator('.liwan-side-body a[aria-current="page"]')).toHaveCount(1)
  })

  test.describe('projects settings', () => {
    test('cold client navigation from the settings entry: the spy follows the cards that render after the data arrives', async ({ page }) => {
      await open(page, '/settings')
      // The flat 14-domain sidebar opens the work-projects domain directly without nested part anchors.
      await page.getByTestId('context-link-settings-work-projects').click()
      await expect(page).toHaveURL(/\/settings\/apps\/projects/)
      await expect(page.getByTestId('settings-tab-basics')).toHaveAttribute('aria-current', 'page')
      await expect(page.locator('[data-testid="application-navigation"] a[href*="/settings/apps/projects#"]')).toHaveCount(0)
      await expect(page.locator('#project-defaults')).toBeVisible({ timeout: 15_000 })
      await page.evaluate(() => window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' }))
      await expect.poll(() => new URL(page.url()).hash, { timeout: 15_000 }).toBe('#project-defaults')
    })

    test('a deep link with a hash after a cold navigation lands on its card', async ({ page }) => {
      await open(page, '/settings')
      // `#project-approval` sits on the governance tab, so a cold deep link must switch tabs and land on the card.
      await page.evaluate(() => (window as unknown as { useNuxtApp: () => { $router: { push: (to: string) => Promise<unknown> } } }).useNuxtApp().$router.push('/settings/apps/projects#project-approval'))
      await expect(page.getByTestId('settings-tab-governance')).toHaveAttribute('aria-current', 'page', { timeout: 15_000 })
      await expect(page.locator('#project-approval')).toBeVisible({ timeout: 15_000 })
      await expect.poll(async () => Math.abs((await cardTop(page, 'project-approval')) - 88), { timeout: 15_000 }).toBeLessThan(40)
      await expect.poll(() => new URL(page.url()).hash, { timeout: 15_000 }).toBe('#project-approval')
    })

    test('a failed save in a closed tab reopens it, shows and focuses the failing card, still saves the other card, and Revert clears the bar', async ({ page }) => {
      const patches: Array<Record<string, unknown>> = []
      await page.route('**/api/v1/settings/projects', async route => {
        if (route.request().method() !== 'PATCH') return route.continue()
        const body = route.request().postDataJSON() as Record<string, unknown>
        patches.push(body)
        if ('require_manager_on_create' in body) return route.fulfill({ status: 500, json: { code: 'internal', message: 'تعذّر حفظ إعدادات الإنشاء' } })
        return route.continue()
      })
      await open(page, '/settings/apps/projects')
      await page.getByRole('switch', { name: 'إلزام تعيين مدير للمشروع', exact: true }).click()
      await page.getByTestId('settings-tab-governance').click()
      await expect(page.getByTestId('settings-tab-governance')).toHaveAttribute('aria-current', 'page')
      await expect(page.locator('#project-creation')).toBeHidden()
      await page.getByTestId('settings-finance-readers').locator('button[aria-pressed="false"]').click()
      await expect(page.getByTestId('settings-save-bar')).toContainText('2')

      await page.getByTestId('settings-save-bar-save').click()

      await expectFailedCardShown(page, 'basics', 'project-creation', 'تعذّر حفظ إعدادات الإنشاء')
      expect(patches.some(body => !('require_manager_on_create' in body) && 'finance_readers' in body)).toBe(true)

      await page.getByTestId('settings-save-bar-revert').click()
      await expect(page.locator('#project-creation').getByRole('alert')).toHaveCount(0)
      await expect(page.getByTestId('settings-save-bar')).toBeHidden()
    })

    test('a card that differs from its part still reopens its tab: a failed shifts save on HR opens the first tab, and the payroll save goes through', async ({ page }) => {
      expect((await page.request.post('/api/v1/__mock/reset-payroll', { data: {} })).status()).toBe(200)
      const patches: string[] = []
      await page.route('**/api/v1/hr/**', async route => {
        if (route.request().method() !== 'PATCH') return route.continue()
        patches.push(new URL(route.request().url()).pathname)
        if (route.request().url().endsWith('/api/v1/hr/shifts/settings')) return route.fulfill({ status: 500, json: { code: 'internal', message: 'تعذّر حفظ إعدادات الجدول' } })
        return route.continue()
      })
      await open(page, '/settings/apps/hr?tab=leave')
      await page.locator('#shift-day-reference').click()
      await page.getByRole('option', { name: 'المنطقة الزمنية لكل مستخدم' }).click()
      await page.getByTestId('settings-tab-payroll').click()
      await expect(page.getByTestId('settings-tab-payroll')).toHaveAttribute('aria-current', 'page')
      await expect(page.locator('#shift-reference')).toBeHidden()
      await page.getByTestId('hr-payroll-divisor').click()
      await page.getByRole('option', { name: '31' }).click()

      await page.getByTestId('settings-save-bar-save').click()

      await expectFailedCardShown(page, 'leave', 'shift-reference', 'تعذّر حفظ إعدادات الجدول')
      expect(patches).toContain('/api/v1/hr/payroll/settings')
      await page.getByTestId('settings-save-bar-revert').click()
      await expect(page.locator('#shift-reference').getByRole('alert')).toHaveCount(0)
      await expect(page.getByTestId('settings-save-bar')).toBeHidden()
    })

    test('a round trip through the catalogs keeps the spy working', async ({ page }) => {
      // Two cards fit a tall desktop viewport without scrolling; use a 500px viewport so the tab scrolls to #catalogs.
      await page.setViewportSize({ width: 1440, height: 500 })
      await open(page, '/settings/apps/projects?tab=reminders')
      await expect(page.locator('#catalogs')).toBeVisible({ timeout: 15_000 })
      await page.getByTestId('catalog-types-link').click()
      await expect(page).toHaveURL(/\/catalogs\/types/)
      await page.goBack()
      await expect(page.getByTestId('settings-tab-reminders')).toHaveAttribute('aria-current', 'page', { timeout: 15_000 })
      await expect(page.locator('#catalogs')).toBeVisible({ timeout: 15_000 })
      await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }))
      await page.evaluate(() => window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' }))
      await expect.poll(() => new URL(page.url()).hash, { timeout: 15_000 }).toBe('#catalogs')
    })
  })

  test('a root can save its VAT number before registering and must keep it while registered', async ({ page }) => {
    await page.request.patch('/api/v1/admin/company/tax', { data: { registered: false, price_mode: 'included' } })
    await page.request.patch('/api/v1/admin/company', { data: { vat_registered: false, vat: null } })
    await open(page, '/settings/company')
    // The establishment tax card sits on the Settings tab and owns registration; the profile card on Identity keeps only the number.
    const taxCard = page.getByTestId('company-tax')
    const profileCard = page.getByTestId('company-profile')
    // The option card is the click target; its radio is visually hidden inside the label.
    const choice = (name: string) => taxCard.getByTestId('company-tax-choice').locator('label').filter({ hasText: name })
    await expect(profileCard).toBeVisible()
    await expect(page.getByTestId('company-vat-registered')).toHaveCount(0)
    const number = page.getByTestId('company-vat')
    await expect(number).toBeVisible()
    await expect(number).toHaveValue('')
    await expect(page.getByTestId('settings-saved-bar-save')).toBeDisabled()
    await expect(profileCard.getByTestId('settings-card-saved')).toBeVisible()
    await number.fill('300000000000003')
    await expect(page.getByTestId('settings-saved-bar')).toBeHidden()
    await expect(profileCard.getByTestId('settings-card-saved')).toBeHidden()
    await page.getByTestId('settings-save-bar-save').click()
    await expect(page.getByTestId('settings-save-bar')).toBeHidden()
    await expect(profileCard.getByTestId('settings-card-saved')).toBeVisible()
    const bodies: unknown[] = []
    page.on('request', request => {
      if (request.method() === 'PATCH' && request.url().endsWith('/api/v1/admin/company/tax')) bodies.push(request.postDataJSON())
    })
    await page.getByTestId('settings-tab-settings').click()
    await expect(taxCard).toBeVisible()
    await choice('مسجّلة في ضريبة القيمة المضافة').click()
    await page.getByTestId('settings-save-bar-save').click()
    await expect(page.getByTestId('settings-save-bar')).toBeHidden()
    expect(bodies).toEqual([{ registered: true }])
    await page.getByTestId('settings-tab-identity').click()
    await expect(number).toBeVisible()
    await number.fill('')
    await page.getByTestId('settings-save-bar-save').click()
    await expect(profileCard).toContainText('أدخل الرقم الضريبي')
    await expect(number).toHaveAttribute('aria-invalid', 'true')
  })

  test('on a 390px phone the mobile drawer and settings search navigate across domains', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await open(page, '/settings/company')
    await expect(page.locator('#address')).toBeVisible()
    await expect(page.getByTestId('mobile-navigation-trigger')).toBeEnabled()
    await page.getByTestId('mobile-navigation-trigger').click()
    const drawer = page.locator('#mobile-navigation')
    await expect(drawer.locator('.liwan-side-branch')).toHaveCount(0)
    await expect(drawer.locator('a[href*="#"]')).toHaveCount(0)
    const tap = drawer.getByTestId('mobile-context-link-settings-team')
    await expect(tap).toBeVisible()
    await tap.click()
    await expect(drawer).toHaveCount(0)
    await expect(page).toHaveURL(/\/settings\/team$/)
    const mobileNav = page.getByTestId('settings-mobile-nav')
    await expect(mobileNav).toBeVisible()
    await mobileNav.getByTestId('settings-mobile-search-trigger').click()
    const searchInput = mobileNav.getByTestId('settings-search-input')
    await expect(searchInput).toBeEnabled()
    await searchInput.fill('العنوان الوطني')
    await mobileNav.getByTestId('settings-search-result-part-company-address').click()
    await expect(page).toHaveURL(/\/settings\/company\?tab=identity#address$/)
    await expect(page.locator('#address')).toBeVisible()
    await expect.poll(async () => (await cardTop(page, 'address')) < 300, { timeout: 15_000 }).toBe(true)
  })
})
