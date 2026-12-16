import { expect, test, type Page } from '@playwright/test'
import { login, fitsWidth } from './support/tasmim6'

test.setTimeout(90_000)
async function open(page: Page, path: string) {
  await page.goto(path)
  await expect(page.getByTestId('global-search-trigger')).toBeEnabled({ timeout: 30_000 })
}

// Run only against the isolated mock stack; this suite does not mutate business records.
test.describe('unified application navigation', () => {
  test.use({ viewport: { width: 1440, height: 900 } })
  test.beforeEach(async ({ page }) => {
    await login(page)
    await open(page, '/finance/sales/invoices')
  })

  test('the sidebar is in application mode: back row, the open application, its own links only', async ({ page }) => {
    const menu = page.getByTestId('application-navigation')
    await expect(menu).toHaveAttribute('data-mode', 'app')
    // No back row above the application block: «كل التطبيقات» sits in the footer, so the same link is not printed twice.
    await expect(menu.getByTestId('navigation-app-back')).toHaveCount(0)
    await expect(menu.getByTestId('footer-tool-apps')).toHaveAttribute('href', '/apps')
    await expect(menu.getByTestId('navigation-app-block')).toHaveText('المالية')
    // The pinned applications belong to the global mode; the organisation and the core icon row stay in both.
    await expect(menu.getByTestId('navigation-app-projects')).toHaveCount(0)
    await expect(menu.getByTestId('shell-org')).toBeVisible()
    await expect(menu.getByTestId('core-apps')).toBeVisible()
    await expect(menu.locator('[data-testid^="core-app-"][aria-current="page"]')).toHaveCount(0)
    await expect(menu.getByRole('link', { name: 'فواتير العملاء', exact: true })).toBeVisible()
    const initial = page.url()
    await menu.getByTestId('context-link-finance-sales').click()
    await expect(menu.getByTestId('context-link-sales-customers')).toHaveCount(0)
    await expect(menu.getByTestId('context-link-finance-purchases')).toBeVisible()
    expect(page.url()).toBe(initial)
    await menu.getByTestId('context-link-finance-sales').click()
    await expect(menu.getByTestId('context-link-sales-customers')).toBeVisible()
    expect(page.url()).toBe(initial)
    await menu.getByTestId('footer-tool-apps').click()
    await expect(page).toHaveURL(/\/apps$/)
    await expect(menu).toHaveAttribute('data-mode', 'global')
  })

  test('child destinations navigate and a refresh reopens the branch that owns the route', async ({ page }) => {
    const menu = page.getByTestId('application-navigation')
    await menu.getByTestId('context-link-sales-customers').click()
    await expect(page).toHaveURL(/\/finance\/partners\?kind=customer$/)
    await page.reload()
    await expect(page.getByTestId('global-search-trigger')).toBeEnabled()
    await expect(menu.getByTestId('submenu-finance-sales')).toBeVisible()
    const customers = menu.getByTestId('context-link-sales-customers')
    await expect(customers).toHaveAttribute('data-active', 'true')
    await expect(customers).toHaveAttribute('aria-current', 'page')
    await expect(customers).toHaveCSS('font-weight', '600')
    expect(await fitsWidth(page)).toBe(true)
  })

  test('the grouped app switcher mirrors the sidebar base and pinned order with aria-current and a check on the open app', async ({ page }) => {
    await open(page, '/')
    const menu = page.getByTestId('application-navigation')
    const globalOrder = await menu.locator('.liwan-side-body [data-testid^="navigation-app-"]').evaluateAll(els =>
      els.map(el => el.getAttribute('data-testid')),
    )
    expect(globalOrder.length).toBeGreaterThan(2)
    await menu.getByTestId('navigation-app-projects').click()
    await expect(page).toHaveURL(/\/projects/)
    await expect(menu).toHaveAttribute('data-mode', 'app')
    await menu.getByTestId('navigation-app-block').click()
    const switcher = page.getByRole('menu')
    await expect(switcher).toBeVisible()
    const baseGroup = switcher.getByRole('group', { name: 'تطبيقات المنصة' })
    const myGroup = switcher.getByRole('group', { name: 'تطبيقاتي' })
    await expect(baseGroup).toBeVisible()
    await expect(myGroup).toBeVisible()
    await expect(baseGroup.getByTestId('navigation-app-documents')).toBeVisible()
    const switcherOrder = await switcher.locator('[data-testid^="navigation-app-"]').evaluateAll(els =>
      els.map(el => el.getAttribute('data-testid')),
    )
    expect(switcherOrder).toEqual(globalOrder)
    expect(switcherOrder[0]).toBe('navigation-app-documents')
    const current = myGroup.getByTestId('navigation-app-projects')
    await expect(current).toHaveAttribute('aria-current', 'page')
    await expect(switcher.locator('[aria-current="page"]')).toHaveCount(1)
    await expect(current.locator('[data-slot="itemTrailing"] .iconify')).toBeVisible()
    await expect(switcher.locator('[data-testid^="navigation-app-"]:not([aria-current]) [data-slot="itemTrailing"] .iconify')).toHaveCount(0)
    await page.keyboard.press('Escape')
    await expect(switcher).toBeHidden()
  })
})

test.describe('unified mobile navigation', () => {
  test.use({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true })
  test('expanding a branch keeps the drawer open, selecting a child closes it', async ({ page }) => {
    await login(page); await open(page, '/finance/sales/invoices')
    await expect(page.getByTestId('application-navigation')).toBeHidden()
    await page.getByTestId('mobile-navigation-trigger').click()
    const drawer = page.locator('#mobile-navigation')
    await expect(drawer).toBeVisible()
    await expect(drawer.getByTestId('mobile-navigation-app-block')).toHaveCount(0)
    await expect(drawer.locator('.liwan-app-strip [aria-current]')).toHaveText('المالية')
    await expect(drawer.locator('.liwan-app-strip [aria-current]')).toHaveAttribute('aria-current', 'page')
    await expect(drawer.locator('.liwan-app-strip-heading')).toHaveText('المالية')
    await expect.poll(() => drawer.locator('.liwan-app-strip').evaluate(track => {
      const bounds = track.getBoundingClientRect()
      const tiles = [...track.querySelectorAll('a')]
      const visible = tiles.filter(tile => {
        const box = tile.getBoundingClientRect()
        return box.left >= bounds.left - 1 && box.right <= bounds.right + 1
      })
      return visible.length === Math.min(4, tiles.length) && visible.some(tile => tile.hasAttribute('aria-current'))
    })).toBe(true)
    expect(await drawer.locator('.liwan-app-strip a').count()).toBeGreaterThan(1)
    for (const link of await drawer.getByRole('link').all()) expect((await link.boundingBox())!.height).toBeGreaterThanOrEqual(44)
    expect(await drawer.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true)
    const customers = drawer.getByTestId('mobile-context-link-sales-customers')
    await expect(customers).toBeVisible()
    await drawer.getByTestId('mobile-context-link-finance-sales').click()
    await expect(customers).toHaveCount(0)
    await expect(drawer).toBeVisible()
    await drawer.getByTestId('mobile-context-link-finance-sales').click()
    await customers.click()
    await expect(page).toHaveURL(/\/finance\/partners\?kind=customer$/)
    await expect(drawer).toBeHidden()
    expect(await fitsWidth(page)).toBe(true)
  })

  test('the bottom tab bar replaces the sidebar and «المزيد» is lit on another application', async ({ page }) => {
    await login(page); await open(page, '/meetings')
    const bar = page.getByTestId('shell-tabbar')
    await expect(bar).toBeVisible()
    expect((await bar.boundingBox())!.height).toBeCloseTo(61.2, 0)
    await expect(page.getByTestId('mobile-navigation-trigger')).toHaveAttribute('data-active', 'true')
    await expect(bar.locator('a[data-active="true"]')).toHaveCount(0)
    for (const tab of await bar.locator('a, button').all()) expect((await tab.boundingBox())!.height).toBeGreaterThanOrEqual(44)
    await bar.getByRole('link', { name: 'يومي', exact: true }).click()
    await expect(page).toHaveURL(/\/$/)
    await expect(bar.getByRole('link', { name: 'يومي', exact: true })).toHaveAttribute('data-active', 'true')
    await expect(page.getByTestId('mobile-navigation-trigger')).not.toHaveAttribute('data-active', 'true')
  })
})

test.describe('sidebar modes and widths', () => {
  test.use({ viewport: { width: 1440, height: 900 } })
  test.beforeEach(async ({ page }) => { await login(page) })

  test('the day page shows the global mode: organisation, the core icons, the base and pinned applications and all applications', async ({ page }) => {
    await open(page, '/')
    const menu = page.getByTestId('application-navigation')
    await expect(menu).toHaveAttribute('data-mode', 'global')
    await expect(menu.getByTestId('shell-org')).toBeVisible()
    await expect(menu.getByTestId('core-app-home')).toHaveAttribute('aria-current', 'page')
    await expect(menu.getByTestId('navigation-app-home')).toHaveCount(0)
    await expect(menu.getByTestId('navigation-app-tasks')).toHaveCount(0)
    await expect(menu.getByTestId('navigation-app-projects')).toHaveAttribute('href', '/projects')
    await expect(menu.getByTestId('side-section-action')).toHaveAttribute('href', '/apps')
    await expect(menu.getByTestId('footer-tool-apps')).toHaveAttribute('href', '/apps')
    await expect(menu.getByTestId('navigation-app-block')).toHaveCount(0)
    // «كل التطبيقات», the settings and the support button close the sidebar in both modes as captioned buttons; the base applications lead the list; the account is in the top bar.
    await expect(menu.getByTestId('footer-tool-settings')).toBeVisible()
    await expect(menu.getByTestId('navigation-app-documents')).toHaveAttribute('href', '/documents')
    await expect(menu.getByTestId('footer-toggle')).toHaveCount(0)
    await expect(menu.getByTestId('account-menu')).toHaveCount(0)
    await menu.getByTestId('navigation-app-projects').click()
    await expect(page).toHaveURL(/\/projects/)
    await expect(menu).toHaveAttribute('data-mode', 'app')
  })

  test('the sidebar is a fixed 264px (0.9x -> 237.6px) column at the inline start', async ({ page }) => {
    await open(page, '/projects')
    const menu = page.getByTestId('application-navigation')
    const box = (await menu.boundingBox())!
    expect(box.width).toBeCloseTo(237.6, 0)
    expect(box.y).toBe(0)
    expect(box.height).toBe(900)
    expect(box.x + box.width).toBeCloseTo(1440, 0)
    await page.evaluate(() => window.scrollTo(0, 400))
    expect((await menu.boundingBox())!.y).toBe(0)
  })

  test('from 768px to 1099px the sidebar is an 84px (0.9x -> 75.6px) icon column that keeps accessible names', async ({ page }) => {
    await page.setViewportSize({ width: 900, height: 900 })
    await open(page, '/')
    const menu = page.getByTestId('application-navigation')
    expect((await menu.boundingBox())!.width).toBeCloseTo(75.6, 0)
    const projects = menu.getByTestId('navigation-app-projects')
    await expect(projects).toBeVisible()
    await expect(projects).toHaveAccessibleName('المشاريع')
    await expect(projects.locator('[data-slot="label"]')).toBeHidden()
    await expect(menu.getByTestId('shell-org')).toBeVisible()
    await expect(menu.getByTestId('shell-org').locator('[data-slot="name"]')).toBeHidden()
    expect(await fitsWidth(page)).toBe(true)
  })

  test('the icon-only strip names an item in a tooltip on hover and focus, and the expanded sidebar has none', async ({ page }) => {
    await page.setViewportSize({ width: 900, height: 900 })
    await open(page, '/')
    const menu = page.getByTestId('application-navigation')
    await menu.getByTestId('navigation-app-projects').hover()
    await expect(page.locator('[role="tooltip"]').filter({ hasText: 'المشاريع' })).toBeVisible()
    // The row's aria-label already names it, so the open tooltip must not add a second, described-by name.
    await page.waitForTimeout(200)
    await expect(menu.getByTestId('navigation-app-projects')).not.toHaveAttribute('aria-describedby', /.+/)
    await page.mouse.move(600, 500)
    await expect(page.locator('[role="tooltip"]')).toHaveCount(0)
    await menu.getByTestId('core-app-home').focus()
    await page.keyboard.press('Tab')
    await expect(page.locator('[role="tooltip"]')).toHaveCount(1)
    await page.keyboard.press('Escape')
    await expect(page.locator('[role="tooltip"]')).toHaveCount(0)
    await page.setViewportSize({ width: 1440, height: 900 })
    await menu.getByTestId('navigation-app-projects').hover()
    await page.waitForTimeout(600)
    await expect(page.locator('[role="tooltip"]')).toHaveCount(0)
  })

  test('under 768px there is no sidebar column and no sidebar-owned width', async ({ page }) => {
    await page.setViewportSize({ width: 767, height: 900 })
    await open(page, '/')
    await expect(page.getByTestId('application-navigation')).toBeHidden()
    await expect(page.getByTestId('shell-tabbar')).toBeVisible()
    expect(await fitsWidth(page)).toBe(true)
  })
})

test.describe('top bar tools and slide-over panels', () => {
  test.use({ viewport: { width: 1440, height: 900 } })
  test.beforeEach(async ({ page }) => {
    await login(page)
    await open(page, '/projects')
  })

  test('the top bar is 68px (0.9x -> 61.2px) high, flat and carries the search field and the tools', async ({ page }) => {
    const bar = page.getByTestId('shell-header')
    expect((await bar.boundingBox())!.height).toBeCloseTo(61.2, 0)
    await expect(bar.getByTestId('global-search-trigger')).toBeVisible()
    await expect(bar.getByTestId('app-switcher')).toHaveCount(0)
    await expect(bar.getByTestId('theme-toggle')).toHaveCount(0)
    await expect(bar.getByTestId('account-menu')).toBeVisible()
    await expect(bar.getByTestId('notification-bell')).toBeVisible()
    await expect(bar.getByTestId('assistant-button')).toBeVisible()
    // The application tool panels left the bar (DESIGN.md §3, 2026-11-21): the sidebar's core-app row opens those pages
    // and carries their numbers, so a second button with the same icon and count read as two.
    for (const gone of ['chat-tool', 'tasks-tool', 'meetings-tool']) await expect(bar.getByTestId(gone)).toHaveCount(0)
    await expect(bar.locator('h1')).toHaveCount(0)
  })

  test('notifications: opens under the bar, closes with Escape and returns focus to its button', async ({ page }) => {
    const button = page.getByTestId('notification-bell')
    const slide = page.getByTestId('slide-over-notifications')
    await expect(button).toBeEnabled()
    await expect(button).toHaveAttribute('aria-expanded', 'false')
    await button.click()
    await expect(slide).toBeVisible()
    await expect(button).toHaveAttribute('aria-expanded', 'true')
    await expect(button).toHaveAttribute('aria-controls', 'slide-over-notifications')
    const box = (await slide.boundingBox())!
    expect(box.width).toBeCloseTo(342, 0)
    expect(box.y).toBeGreaterThanOrEqual(61)
    // Not a modal: the page behind keeps working.
    await expect(page.getByTestId('shell-main')).not.toHaveAttribute('inert')
    await expect(slide.getByTestId('slide-over-notifications-all')).toHaveAttribute('href', /^\/\w/)
    await page.keyboard.press('Escape')
    await expect(slide).toBeHidden()
    await expect(button).toBeFocused()
    await expect(button).toHaveAttribute('aria-expanded', 'false')
  })

  test('one panel at a time; a second click on the button, a click outside and the close button all close it', async ({ page }) => {
    const bell = page.getByTestId('notification-bell')
    const assistant = page.getByTestId('assistant-button')
    await bell.click()
    await expect(page.getByTestId('slide-over-notifications')).toBeVisible()
    await assistant.click()
    await expect(page.getByTestId('slide-over-assistant')).toBeVisible()
    await expect(page.getByTestId('slide-over-notifications')).toBeHidden()
    await assistant.click()
    await expect(page.getByTestId('slide-over-assistant')).toBeHidden()
    await bell.click()
    await page.getByTestId('shell-main').click({ position: { x: 20, y: 200 } })
    await expect(page.getByTestId('slide-over-notifications')).toBeHidden()
    await bell.click()
    await page.getByTestId('slide-over-notifications-close').click()
    await expect(page.getByTestId('slide-over-notifications')).toBeHidden()
    await expect(bell).toBeFocused()
  })

  test('a route change closes the open panel and leaves focus on the page', async ({ page }) => {
    await page.getByTestId('assistant-button').click()
    await expect(page.getByTestId('slide-over-assistant')).toBeVisible()
    await page.getByTestId('application-navigation').getByTestId('context-link-project-dashboard').click()
    await expect(page.getByTestId('slide-over-assistant')).toBeHidden()
    await expect(page.getByTestId('assistant-button')).not.toBeFocused()
  })

  test('the assistant panel opens from its button and keeps its content after closing', async ({ page }) => {
    const button = page.getByTestId('assistant-button')
    await button.click()
    const panel = page.getByTestId('slide-over-assistant')
    await expect(panel).toBeVisible()
    await expect(button).toHaveAttribute('aria-expanded', 'true')
    await page.keyboard.press('Escape')
    await expect(panel).toBeHidden()
    await expect(button).toBeFocused()
    // Mounted after the first open, only hidden.
    await expect(panel).toHaveCount(1)
  })
})
