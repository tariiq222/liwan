import { expect, test, type Page } from '@playwright/test'

// A settings page is one page of cards: the sidebar sub-list scrolls to a card in place, follows the reader while
// scrolling, and a direct link with a hash lands on its card. Isolated mock stack (admin / admin).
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
const subListLink = (page: Page, id: string) => page.getByTestId('application-navigation').locator(`a[href="/settings/company#${id}"]`)

test.describe('settings page of cards', () => {
  test.beforeEach(async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 800 })
    await login(page)
  })

  test('a sub-list click scrolls to its card in place and rewrites the hash, then a second click does the same', async ({ page }) => {
    await open(page, '/settings/company')
    await expect(page.locator('#address')).toBeVisible()
    await page.evaluate(() => { (window as unknown as { __sameDocument: boolean }).__sameDocument = true })
    const header = await page.evaluate(() => Number.parseFloat(getComputedStyle(document.getElementById('address')!).scrollMarginTop))

    await subListLink(page, 'address').click()
    await expect.poll(() => new URL(page.url()).hash, { timeout: 15_000 }).toBe('#address')
    await expect.poll(async () => Math.abs((await cardTop(page, 'address')) - header), { timeout: 15_000 }).toBeLessThan(4)
    await expect(subListLink(page, 'address')).toHaveAttribute('aria-current', 'page')

    await subListLink(page, 'profile').click()
    await expect.poll(() => new URL(page.url()).hash, { timeout: 15_000 }).toBe('#profile')
    await expect.poll(async () => Math.abs((await cardTop(page, 'profile')) - header), { timeout: 15_000 }).toBeLessThan(4)
    await expect(subListLink(page, 'profile')).toHaveAttribute('aria-current', 'page')

    expect(await page.evaluate(() => (window as unknown as { __sameDocument?: boolean }).__sameDocument)).toBe(true)
  })

  test('keyboard activation of a sub-list link (Tab, then Enter) scrolls to the card too', async ({ page }) => {
    await open(page, '/settings/company')
    await expect(page.locator('#address')).toBeVisible()
    const header = await page.evaluate(() => Number.parseFloat(getComputedStyle(document.getElementById('address')!).scrollMarginTop))
    await subListLink(page, 'address').focus()
    await expect(subListLink(page, 'address')).toBeFocused()
    await page.keyboard.press('Enter')
    await expect.poll(() => new URL(page.url()).hash, { timeout: 15_000 }).toBe('#address')
    await expect.poll(async () => Math.abs((await cardTop(page, 'address')) - header), { timeout: 15_000 }).toBeLessThan(4)
    await expect(subListLink(page, 'address')).toHaveAttribute('aria-current', 'page')
  })

  test('scrolling moves the active sub-list item and the hash to the card being read', async ({ page }) => {
    await open(page, '/settings/company')
    await expect(page.locator('#branding')).toBeVisible()
    await expect(subListLink(page, 'profile')).toHaveAttribute('aria-current', 'page')
    await page.evaluate(() => window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' }))
    // At the end of the page the last, short card is the one being read although it never reaches the reading band.
    await expect(subListLink(page, 'branding')).toHaveAttribute('aria-current', 'page', { timeout: 15_000 })
    await expect(subListLink(page, 'profile')).not.toHaveAttribute('aria-current', 'page')
    await expect.poll(() => new URL(page.url()).hash, { timeout: 15_000 }).toBe('#branding')
    await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }))
    await expect(subListLink(page, 'profile')).toHaveAttribute('aria-current', 'page', { timeout: 15_000 })
  })

  test('a direct link with a hash lands on its card', async ({ page }) => {
    await open(page, '/settings/company#branding')
    await expect(page.locator('#branding')).toBeVisible()
    await expect.poll(async () => {
      const top = await cardTop(page, 'branding')
      return top > 0 && top < 800
    }, { timeout: 15_000 }).toBe(true)
    await expect(subListLink(page, 'branding')).toHaveAttribute('aria-current', 'page')
  })

  for (const width of [1440, 390]) {
    for (const locale of ['ar', 'en']) {
      test(`nested settings highlights fit at ${width}px in ${locale}`, async ({ page, baseURL }) => {
        await page.setViewportSize({ width, height: 844 })
        await page.context().addCookies([{ name: 'liwan-locale', value: locale, url: baseURL! }])
        await open(page, '/settings/company#profile')
        await expect(page.locator('html')).toHaveAttribute('dir', locale === 'ar' ? 'rtl' : 'ltr')
        if (width === 390) await page.getByTestId('mobile-navigation-trigger').click()
        const navigation = width === 390 ? page.locator('#mobile-navigation') : page.getByTestId('application-navigation')
        const active = navigation.locator('a[href="/settings/company#profile"]')
        await expect(active).toHaveAttribute('aria-current', 'page')
        // This mock identity cannot open meeting settings. Reproduce its long leaf label on the supported company branch.
        await active.locator('[data-slot="label"]').evaluate(label => { label.textContent = 'من يجدول الاجتماعات' })
        for (const row of [active, navigation.locator('a[href="/settings/company#address"]')]) {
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
    await expect(page.locator('[data-testid="application-navigation"] .liwan-side-branch a[aria-current="page"]')).toHaveCount(1)
  })

  test.describe('projects settings', () => {
    test('cold client navigation from the settings entry: the spy follows the cards that render after the data arrives', async ({ page }) => {
      await open(page, '/settings')
      // Projects settings groups its cards into tabs, so the sidebar lists a direct page link without part anchors.
      await page.getByTestId('settings-projects-tab').click()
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
    // The establishment tax card owns the registration; the profile card keeps only the number.
    const taxCard = page.getByTestId('company-tax')
    const profileCard = page.getByTestId('company-profile')
    // The option card is the click target; its radio is visually hidden inside the label.
    const choice = (name: string) => taxCard.getByTestId('company-tax-choice').locator('label').filter({ hasText: name })
    await expect(taxCard).toBeVisible()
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
    await choice('مسجّلة في ضريبة القيمة المضافة').click()
    await page.getByTestId('settings-save-bar-save').click()
    await expect(page.getByTestId('settings-save-bar')).toBeHidden()
    expect(bodies).toEqual([{ registered: true }])
    await number.fill('')
    await page.getByTestId('settings-save-bar-save').click()
    await expect(profileCard).toContainText('أدخل الرقم الضريبي')
    await expect(number).toHaveAttribute('aria-invalid', 'true')
  })

  test('on a 390px phone a sub-list tap in the drawer closes it and scrolls to the card', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await open(page, '/settings/company')
    await expect(page.locator('#address')).toBeVisible()
    await expect(page.getByTestId('mobile-navigation-trigger')).toBeEnabled()
    await page.getByTestId('mobile-navigation-trigger').click()
    const tap = page.locator('#mobile-navigation a[href="/settings/company#address"]')
    await expect(tap).toBeVisible()
    await tap.click()
    await expect(page.locator('#mobile-navigation')).toHaveCount(0)
    await expect.poll(() => new URL(page.url()).hash, { timeout: 15_000 }).toBe('#address')
    await expect.poll(async () => (await cardTop(page, 'address')) < 200, { timeout: 15_000 }).toBe(true)
  })
})
