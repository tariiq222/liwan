import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

test.setTimeout(90_000)
async function open(page: Page, path: string) {
  await page.goto(path, { waitUntil: 'domcontentloaded' })
  await expect(page.getByTestId('global-search-trigger')).toBeEnabled({ timeout: 30_000 })
}

test.beforeEach(async ({ page }) => {
  expect((await page.request.post('/api/auth/login', { data: { login: process.env.E2E_ADMIN_LOGIN ?? 'admin', password: process.env.E2E_ADMIN_PASSWORD ?? 'admin' } })).status()).toBe(200)
})

// Branches open and close on their own button, without navigating, and each one keeps its own state.
test('HR areas open as independent branches without navigating on expansion', async ({ page }) => {
  await open(page, '/hr')
  const menu = page.getByTestId('application-navigation')
  await expect(menu.getByTestId('context-link-section-people')).toHaveAttribute('aria-expanded', 'true')
  await expect(menu.getByTestId('context-link-employees')).toHaveAttribute('href', '/hr')
  await menu.getByTestId('context-link-section-hiring').click()
  await expect(menu.getByTestId('context-link-section-hiring')).toHaveAttribute('aria-expanded', 'true')
  await expect(menu.getByTestId('context-link-section-people')).toHaveAttribute('aria-expanded', 'true')
  await expect(menu.getByTestId('context-link-recruitment-jobs')).toHaveAttribute('href', '/hr/recruitment/jobs')
  await expect(page).toHaveURL(/\/hr$/)
  await menu.getByTestId('context-link-section-people').click()
  await expect(menu.getByTestId('context-link-section-people')).toHaveAttribute('aria-expanded', 'false')
  await expect(menu.getByTestId('context-link-employees')).toHaveCount(0)
  await menu.getByTestId('context-link-section-time').click()
  await expect(menu.getByTestId('context-link-shifts')).toHaveAttribute('href', '/hr/shifts')
  await expect(menu.getByTestId('context-link-section-hiring')).toHaveAttribute('aria-expanded', 'true')
})

test('finance groups retain sales, purchase and report destinations', async ({ page }) => {
  await open(page, '/finance/sales/invoices')
  const menu = page.getByTestId('application-navigation')
  await expect(menu.getByTestId('context-link-finance-sales')).toHaveAttribute('aria-expanded', 'true')
  await expect(menu.getByTestId('context-link-sales-customers')).toHaveAttribute('href', '/finance/partners?kind=customer')
  await menu.getByTestId('context-link-finance-purchases').click()
  await expect(menu.getByTestId('context-link-finance-sales')).toHaveAttribute('aria-expanded', 'true')
  await expect(page).toHaveURL(/\/finance\/sales\/invoices$/)
  await expect(menu.getByTestId('context-link-purchases-vendors')).toHaveAttribute('href', '/finance/partners?kind=vendor')
  await menu.getByTestId('context-link-finance-reports').click()
  await expect(menu.getByTestId('context-link-report-vat')).toHaveAttribute('href', '/finance/reports/vat')
  await menu.getByTestId('context-link-sales-customers').click()
  await expect(page).toHaveURL(/\/finance\/partners\?kind=customer$/)
  await expect(menu.getByTestId('context-link-finance-sales')).toHaveAttribute('aria-expanded', 'true')
  await expect(menu.getByTestId('context-link-sales-customers')).toHaveAttribute('data-active', 'true')
  await expect(menu.getByTestId('context-link-finance-partners')).not.toHaveAttribute('data-active', 'true')
})

test('settings sidebar stays flat with domain links and instant settings search', async ({ page }) => {
  await open(page, '/settings/team/users')
  const menu = page.getByTestId('application-navigation')
  await expect(menu.getByTestId('settings-search')).toBeVisible()
  await expect(menu.locator('.liwan-side-branch')).toHaveCount(0)
  await expect(menu.locator('.liwan-side-body button[aria-expanded]:not([data-testid="navigation-app-block"])')).toHaveCount(0)
  await expect(menu.getByTestId('sidebar-settings-summary')).toHaveCount(0)
  await expect(menu.getByTestId('settings-branding-tab')).toHaveCount(0)
  const team = menu.getByTestId('context-link-settings-team')
  await expect(team).toHaveAttribute('href', '/settings/team')
  await expect(team).toHaveAttribute('data-active', 'true')
  await expect(team).toHaveAttribute('aria-current', 'page')
  const company = menu.getByTestId('context-link-settings-company')
  await expect(company).toHaveAttribute('href', '/settings/company')
  await company.click()
  await expect(page).toHaveURL(/\/settings\/company$/)
  await expect(company).toHaveAttribute('data-active', 'true')
  await expect(page.getByTestId('settings-tab-identity')).toHaveAttribute('aria-current', 'page')
  await expect(page.getByTestId('settings-tab-settings')).toBeVisible()
})

test('nested HR navigation works in the mobile drawer', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await open(page, '/hr')
  await page.getByTestId('mobile-navigation-trigger').click()
  const menu = page.locator('#mobile-navigation')
  await menu.getByTestId('mobile-context-link-section-hiring').click()
  await expect(menu.getByTestId('mobile-context-link-recruitment')).toBeVisible()
  await expect(menu.getByTestId('mobile-context-link-section-people')).toHaveAttribute('aria-expanded', 'true')
  await expect(page).toHaveURL(/\/hr$/)
  await menu.getByTestId('mobile-context-link-recruitment').click()
  await expect(page).toHaveURL(/\/hr\/recruitment$/)
  await expect(menu).toBeHidden()
})

test('the sidebar is one full-height column, with no panel of its own for chat', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await open(page, '/chat?filter=channels')
  const menu = page.getByTestId('application-navigation')
  const box = (await menu.boundingBox())!
  expect(box.y).toBe(0)
  expect(box.height).toBe(900)
  await expect(menu).toHaveAttribute('data-mode', 'app')
  await expect(menu.getByTestId('context-link-chat')).toHaveAttribute('data-active', 'true')
})

for (const width of [360, 1440]) {
  for (const locale of ['ar', 'en']) {
    test(`flat settings navigation fits at ${width}px in ${locale}`, async ({ page, baseURL }) => {
      await page.setViewportSize({ width, height: 900 })
      await page.context().addCookies([{ name: 'liwan-locale', value: locale, url: baseURL! }])
      expect((await page.request.patch('/api/v1/me/appearance', { data: { mode: 'dark', font_size: 'large' } })).status()).toBe(200)
      try {
        await open(page, '/settings/team/users?status=stopped')
        await expect(page.locator('html')).toHaveAttribute('dir', locale === 'ar' ? 'rtl' : 'ltr')
        let menu = page.getByTestId('application-navigation')
        let prefix = ''
        if (width < 768) {
          await page.getByTestId('mobile-navigation-trigger').click()
          menu = page.locator('#mobile-navigation')
          prefix = 'mobile-'
        }
        await expect(menu.getByTestId('settings-search')).toBeVisible()
        await expect(menu.locator('.liwan-side-branch')).toHaveCount(0)
        const team = menu.getByTestId(`${prefix}context-link-settings-team`)
        await expect(team).toHaveAttribute('data-active', 'true')
        await expect(team).toHaveAttribute('aria-current', 'page')
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true)
        expect(await menu.locator('.liwan-side-body .liwan-side-row [data-slot="label"]').evaluateAll(labels => labels.every(label => {
          const text = label.getBoundingClientRect()
          const row = label.closest('.liwan-side-row')!.getBoundingClientRect()
          return text.left >= row.left - 1 && text.right <= row.right + 1
        }))).toBe(true)
      } finally {
        await page.request.patch('/api/v1/me/appearance', { data: { mode: 'light', font_size: 'small' } })
      }
    })
  }
}

test('between 768px and 1099px the sidebar is an icon-only 84px column, and the flat projects menu has no branch at all', async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 900 })
  await open(page, '/projects')
  const menu = page.getByTestId('application-navigation')
  expect((await menu.boundingBox())!.width).toBeCloseTo(75.6, 0)
  await expect(menu.getByTestId('context-link-projects')).toBeVisible()
  await expect(menu.locator('.liwan-side-branch')).toHaveCount(0)
  await expect(menu.getByTestId('navigation-app-block').locator('[data-slot="name"]')).toBeHidden()
  await expect(menu.getByTestId('context-link-project-dashboard')).toHaveAccessibleName('نظرة عامة')
})

test('meetings stay flat with direct links and documents without archive access stay direct', async ({ page }) => {
  for (const path of ['/meetings', '/documents']) {
    await open(page, path)
    const menu = page.getByTestId('application-navigation')
    // Only the list rows (`.liwan-side-body`): the application block above them is a switcher menu and the footer chevron
    // below them opens the named list, and both carry `aria-expanded` themselves.
    await expect(menu.locator('.liwan-side-body button[aria-expanded]:not([data-testid="navigation-app-block"])')).toHaveCount(0)
    if (path === '/documents') {
      // This mock identity may read/manage documents, but may not archive them.
      await expect(menu.getByTestId('context-link-documents')).toHaveAttribute('href', path)
      await expect(menu.getByTestId('context-link-documents')).toHaveAttribute('data-active', 'true')
      continue
    }
    await expect(menu.getByTestId('context-link-meetings')).toHaveAttribute('href', '/meetings')
    await expect(menu.getByTestId('context-link-meetings')).toHaveAttribute('data-active', 'true')
    await expect(menu.getByTestId('context-link-meeting-calendar')).toHaveAttribute('href', '/meetings/calendar')
    await expect(menu.getByTestId('context-link-meeting-followup')).toHaveAttribute('href', '/meetings/follow-up')
    await expect(menu.getByTestId('context-link-meeting-series')).toHaveAttribute('href', '/meetings/series')
  }
})
