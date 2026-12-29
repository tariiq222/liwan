import { expect, test, type Page } from '@playwright/test'
import { login, fitsWidth } from './support/tasmim6'

test.setTimeout(90_000)
async function open(page: Page, path: string) {
  await page.goto(path)
  await expect(page.getByTestId('global-search-trigger')).toBeEnabled({ timeout: 30_000 })
}

// The core free applications as one icon row under the organisation, in the order the owner asked for (DESIGN.md §3).
const CORE = [
  { id: 'home', route: /\/$/, name: 'يومي' },
  { id: 'tasks', route: /\/work$/, name: 'أعمالي' },
  { id: 'chat', route: /\/chat$/, name: 'المحادثات' },
] as const

test.describe('core apps icon row', () => {
  test.use({ viewport: { width: 1440, height: 900 } })
  test.beforeEach(async ({ page }) => { await login(page) })

  test('lists the three core applications in order under the organisation, each named by its label', async ({ page }) => {
    await open(page, '/apps')
    const menu = page.getByTestId('application-navigation')
    const row = menu.getByTestId('core-apps')
    await expect(row).toBeVisible()
    await expect(row.locator('a')).toHaveCount(CORE.length)
    const ids = await row.locator('a').evaluateAll(links => links.map(link => link.getAttribute('data-testid')))
    expect(ids).toEqual(CORE.map(item => `core-app-${item.id}`))
    for (const item of CORE) await expect(row.getByTestId(`core-app-${item.id}`)).toHaveAccessibleName(new RegExp(`^${item.name}`))
    // The row sits under the organisation card, and no tile wraps: all three share one line.
    const org = (await menu.getByTestId('shell-org').boundingBox())!
    const tops = await row.locator('a').evaluateAll(links => links.map(link => Math.round(link.getBoundingClientRect().top)))
    expect(new Set(tops).size).toBe(1)
    expect(tops[0]!).toBeGreaterThan(org.y + org.height)
    const box = (await row.boundingBox())!
    expect(box.width).toBeLessThanOrEqual(238)
  })

  test('the list «تطبيقاتي» excludes the core applications and Liwan AI while carrying meetings as a regular application and the base ones in their own section', async ({ page }) => {
    await open(page, '/apps')
    const menu = page.getByTestId('application-navigation')
    const lists = menu.locator('.liwan-side-body')
    await expect(menu.getByTestId('core-app-meetings')).toHaveCount(0)
    for (const id of ['home', 'tasks', 'chat', 'ai']) await expect(lists.getByTestId(`navigation-app-${id}`)).toHaveCount(0)
    // Documents (and operations with its capability) lead the applications area in their own labelled section, above «تطبيقاتي».
    const base = lists.getByRole('group', { name: 'تطبيقات المنصة' })
    await expect(base.getByTestId('navigation-app-documents')).toBeVisible()
    await expect(base.getByTestId('navigation-app-meetings')).toHaveCount(0)
    expect((await base.boundingBox())!.y).toBeLessThan((await lists.getByTestId('navigation-app-projects').boundingBox())!.y)
    await expect(lists.getByTestId('navigation-app-meetings')).toBeVisible()
    await expect(lists.getByTestId('navigation-app-projects')).toBeVisible()
    // The all-applications page offers no pin for a core or base application, while meetings is pinnable (Liwan AI has the header button and the tab bar).
    for (const card of await page.getByTestId('launcher-row').all()) {
      const app = await card.getAttribute('data-app')
      if (['ai', 'tasks', 'chat', 'documents', 'operations'].includes(app!)) await expect(card.getByTestId('launcher-pin')).toHaveCount(0)
      if (app === 'meetings') await expect(card.getByTestId('launcher-pin')).toHaveCount(1)
    }
  })

  for (const item of CORE) {
    test(`${item.id}: a click opens its own full page, not the slide-over, and lights the tile`, async ({ page }) => {
      await open(page, '/apps')
      const menu = page.getByTestId('application-navigation')
      await menu.getByTestId(`core-app-${item.id}`).click()
      await expect(page).toHaveURL(item.route)
      await expect(page.getByTestId('global-search-trigger')).toBeEnabled()
      await expect(menu.getByTestId(`core-app-${item.id}`)).toHaveAttribute('aria-current', 'page')
      await expect(menu.locator('[data-testid^="core-app-"][aria-current="page"]')).toHaveCount(1)
      await expect(page.locator('[data-testid^="slide-over-"]:visible')).toHaveCount(0)
    })
  }

  test('documents opens its full page from the base section and is current in the app switcher', async ({ page }) => {
    await open(page, '/apps')
    const menu = page.getByTestId('application-navigation')
    await expect(menu.getByTestId('core-app-documents')).toHaveCount(0)
    await menu.locator('.liwan-side-body').getByTestId('navigation-app-documents').click()
    await expect(page).toHaveURL(/\/documents$/)
    await expect(page.getByTestId('global-search-trigger')).toBeEnabled()
    await expect(menu).toHaveAttribute('data-mode', 'app')
    await expect(menu.getByTestId('context-link-documents')).toHaveAttribute('aria-current', 'page')
    await menu.getByTestId('navigation-app-block').click()
    const switcher = page.getByRole('menu')
    await expect(switcher.getByTestId('navigation-app-documents')).toHaveAttribute('aria-current', 'page')
    await expect(switcher.locator('[aria-current="page"]')).toHaveCount(1)
    await expect(menu.locator('[data-testid^="core-app-"][aria-current="page"]')).toHaveCount(0)
    await expect(page.locator('[data-testid^="slide-over-"]:visible')).toHaveCount(0)
  })

  test('the bar carries no application tool buttons: those pages open from the core row', async ({ page }) => {
    await open(page, '/projects')
    // The panels left the bar with the 2026-11-21 shell decision (DESIGN.md §3); the core row is the single way in.
    for (const gone of ['chat-tool', 'tasks-tool', 'meetings-tool']) await expect(page.getByTestId(gone)).toHaveCount(0)
    await page.getByTestId('application-navigation').getByTestId('core-app-chat').click()
    await expect(page).toHaveURL(/\/chat$/)
  })

  test('the expanded tiles name themselves with a visible caption under the icon, so a hover adds no tooltip', async ({ page }) => {
    await open(page, '/apps')
    const tile = page.getByTestId('application-navigation').getByTestId('core-app-chat')
    const caption = tile.locator('[data-slot="caption"]')
    await expect(caption).toHaveText('المحادثات')
    const iconBox = (await tile.locator('.iconify').boundingBox())!
    expect((await caption.boundingBox())!.y).toBeGreaterThanOrEqual(iconBox.y + iconBox.height)
    expect((await tile.boundingBox())!.height).toBeGreaterThanOrEqual(40)
    // The caption is at least 12px with 6px of padding on each side.
    expect(await caption.evaluate(node => parseFloat(getComputedStyle(node).fontSize))).toBeGreaterThanOrEqual(12)
    expect(await tile.evaluate(node => parseFloat(getComputedStyle(node).paddingInlineStart))).toBeGreaterThanOrEqual(6)
    // Badges straddle the top inline-end corner without reaching the neighbouring tile.
    const row = page.getByTestId('application-navigation').getByTestId('core-apps')
    expect(await row.locator('[data-slot="badge"]').evaluateAll(badges => badges.every(badge => {
      const dot = badge.getBoundingClientRect()
      const link = badge.closest('a')!
      const box = link.getBoundingClientRect()
      const end = getComputedStyle(link).direction === 'rtl' ? box.left : box.right
      const next = link.nextElementSibling?.getBoundingClientRect()
      return dot.top < box.top && dot.bottom > box.top && dot.left < end && dot.right > end
        && (!next || dot.left >= next.right || dot.right <= next.left)
    }))).toBe(true)
    await tile.hover()
    await page.waitForTimeout(500)
    await expect(page.locator('[role="tooltip"]')).toHaveCount(0)
  })

  test('the row stays in application mode, above the back row and the application menu, with the brand and the organisation', async ({ page }) => {
    await open(page, '/crm')
    const menu = page.getByTestId('application-navigation')
    await expect(menu).toHaveAttribute('data-mode', 'app')
    await expect(menu.locator('.liwan-side-brand')).toBeVisible()
    await expect(menu.getByTestId('shell-org')).toBeVisible()
    await expect(menu.getByTestId('core-apps')).toBeVisible()
    const rowBox = (await menu.getByTestId('core-apps').boundingBox())!
    const blockBox = (await menu.getByTestId('navigation-app-block').boundingBox())!
    // The order is organisation card, core row, application block: the back row that used to sit between them left the
    // top of the sidebar (the footer carries «كل التطبيقات»).
    expect(rowBox.y + rowBox.height).toBeLessThanOrEqual(blockBox.y)
    await expect(menu.getByTestId('navigation-app-back')).toHaveCount(0)
    // No tile is lit on an application that is not a core one.
    await expect(menu.locator('[data-testid^="core-app-"][aria-current="page"]')).toHaveCount(0)
    await menu.getByTestId('core-app-tasks').click()
    await expect(page).toHaveURL(/\/work$/)
    await expect(menu.getByTestId('shell-org')).toBeVisible()
  })

  test('the tile badge carries the count in its visible number and its accessible name', async ({ page }) => {
    await open(page, '/apps')
    const menu = page.getByTestId('application-navigation')
    const tile = menu.getByTestId('core-app-tasks')
    const label = await tile.getAttribute('aria-label')
    const count = label?.match(/\((\d+)\)/)?.[1]
    test.skip(!count, 'the mock has no open tasks for this user')
    await expect(tile.locator('[data-slot="badge"]')).toHaveText(count!)
    await expect(tile).toHaveAccessibleName(`أعمالي (${count})`)
  })

  test('the tiles fit the 264px column in a left-to-right interface too', async ({ page }) => {
    await open(page, '/apps')
    await page.evaluate(async () => { await (window as unknown as { useNuxtApp: () => { $i18n: { setLocale: (code: string) => Promise<void> } } }).useNuxtApp().$i18n.setLocale('en') })
    const row = page.getByTestId('application-navigation').getByTestId('core-apps')
    await expect(page.locator('html')).toHaveAttribute('dir', 'ltr')
    const tops = await row.locator('a').evaluateAll(links => links.map(link => Math.round(link.getBoundingClientRect().top)))
    expect(new Set(tops).size).toBe(1)
    expect((await row.boundingBox())!.x + (await row.boundingBox())!.width).toBeLessThanOrEqual(238)
    expect(await fitsWidth(page)).toBe(true)
  })

  test('from 768px to 1099px the row stands upright at the top of the icon strip', async ({ page }) => {
    await page.setViewportSize({ width: 900, height: 900 })
    await open(page, '/apps')
    const menu = page.getByTestId('application-navigation')
    expect((await menu.boundingBox())!.width).toBeCloseTo(75.6, 0)
    const lefts = await menu.getByTestId('core-apps').locator('a').evaluateAll(links => links.map(link => Math.round(link.getBoundingClientRect().left)))
    const tops = await menu.getByTestId('core-apps').locator('a').evaluateAll(links => links.map(link => Math.round(link.getBoundingClientRect().top)))
    expect(new Set(lefts).size).toBe(1)
    expect(tops).toEqual([...tops].sort((a, b) => a - b))
    expect(new Set(tops).size).toBe(CORE.length)
    // The brand mark stays above the strip and the pinned application rows follow it.
    expect((await menu.locator('.liwan-side-brand').boundingBox())!.y).toBeLessThan(tops[0]!)
    expect((await menu.getByTestId('navigation-app-projects').boundingBox())!.y).toBeGreaterThan(tops.at(-1)!)
    await expect(menu.getByTestId('core-app-chat').locator('[data-slot="caption"]')).toBeHidden()
    await menu.getByTestId('core-app-chat').hover()
    await expect(page.locator('[role="tooltip"]').filter({ hasText: 'المحادثات' })).toBeVisible()
    expect(await fitsWidth(page)).toBe(true)
  })

  test('on a phone the sidebar is not drawn and the drawer carries neither the brand nor the core row: the tab bar has them', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await open(page, '/apps')
    await expect(page.getByTestId('application-navigation')).toBeHidden()
    await expect(page.getByTestId('shell-tabbar').locator('a, button')).toHaveCount(5)
    await page.getByTestId('mobile-navigation-trigger').click()
    const drawer = page.locator('#mobile-navigation')
    await expect(drawer.getByTestId('mobile-application-navigation')).toBeVisible()
    await expect(drawer.getByTestId('mobile-core-apps')).toHaveCount(0)
    await expect(drawer.locator('.liwan-side-brand')).toHaveCount(0)
    for (const name of ['القائمة', 'تطبيقات المنصة', 'تطبيقاتي']) {
      await expect(drawer.getByRole('heading', { name, exact: true })).toBeVisible()
    }
  })
})

test.describe('touch sidebar', () => {
  test.use({ viewport: { width: 1440, height: 900 }, hasTouch: true })

  test('core tiles and footer buttons have 44px touch targets', async ({ page }) => {
    await login(page)
    await open(page, '/apps')
    expect(await page.evaluate(() => matchMedia('(pointer: coarse)').matches)).toBe(true)
    const menu = page.getByTestId('application-navigation')
    for (const id of ['core-apps', 'footer-tools']) {
      const targets = menu.getByTestId(id).locator('a, button')
      await expect(targets).toHaveCount(3)
      for (const target of await targets.all()) {
        const box = (await target.boundingBox())!
        expect(Math.min(box.width, box.height)).toBeGreaterThanOrEqual(44)
      }
    }
  })
})

test.describe('sidebar footer', () => {
  test.use({ viewport: { width: 1440, height: 900 } })
  test.beforeEach(async ({ page }) => { await login(page) })

  test('the footer is three equal captioned buttons in a fixed order, below the lists, in both modes', async ({ page }) => {
    for (const path of ['/apps', '/crm']) {
      await open(page, path)
      const menu = page.getByTestId('application-navigation')
      const footer = menu.locator('.liwan-side-footer')
      await expect(footer.getByTestId('footer-tool-apps')).toHaveAttribute('href', '/apps')
      await expect(footer.getByTestId('footer-tool-settings')).toHaveAttribute('href', /^\/settings/)
      const ids = await footer.getByTestId('footer-tools').locator('a').evaluateAll(items => items.map(item => item.getAttribute('data-testid')))
      expect(ids).toEqual(['footer-tool-apps', 'footer-tool-settings', 'footer-tool-help'])
      for (const id of ids) await expect(footer.getByTestId(id!).locator('[data-slot="caption"]')).toBeVisible()
      // Every caption is one line: none is clipped or wrapped.
      for (const caption of await footer.locator('[data-slot="caption"]').all()) expect(await caption.evaluate(node => node.scrollWidth <= node.clientWidth && node.getBoundingClientRect().height < 20)).toBe(true)
      await expect(menu.getByTestId('footer-toggle')).toHaveCount(0)
      await expect(menu.getByTestId('footer-list')).toHaveCount(0)
      await expect(menu.getByTestId('account-menu')).toHaveCount(0)
      const apps = (await footer.getByTestId('footer-tool-apps').boundingBox())!
      const last = (await menu.locator('.liwan-side-body a').last().boundingBox())!
      expect(apps.y).toBeGreaterThan(last.y)
      const boxes = await footer.getByTestId('footer-tools').locator('a').evaluateAll(items => items.map(item => { const box = item.getBoundingClientRect(); return { top: Math.round(box.top), width: Math.round(box.width), height: box.height } }))
      expect(new Set(boxes.map(box => box.top)).size).toBe(1)
      expect(Math.max(...boxes.map(box => box.width)) - Math.min(...boxes.map(box => box.width))).toBeLessThanOrEqual(1)
      for (const box of boxes) expect(box.height).toBeGreaterThanOrEqual(40)
    }
  })

  test('the help button opens the help page and lights', async ({ page }) => {
    await open(page, '/apps')
    const menu = page.getByTestId('application-navigation')
    const help = menu.getByTestId('footer-tool-help')
    await expect(help).toHaveAccessibleName('مركز المساعدة')
    await expect(help.locator('[data-slot="caption"]')).toHaveText('المساعدة')
    await expect(menu.getByTestId('footer-tools')).toHaveAccessibleName('اختصارات عامة')
    await help.click()
    await expect(page).toHaveURL(/\/help$/)
    await expect(page.getByTestId('help-page')).toBeVisible()
    await expect(menu).toHaveAttribute('data-mode', 'global')
    await expect(help).toHaveAttribute('data-active', 'true')
  })

  test('the settings button enters the settings application menu and lights', async ({ page }) => {
    await open(page, '/apps')
    const menu = page.getByTestId('application-navigation')
    await menu.getByTestId('footer-tool-settings').click()
    await expect(page).toHaveURL(/\/settings/)
    await expect(menu).toHaveAttribute('data-mode', 'app')
    await expect(menu.getByTestId('navigation-app-block')).toBeVisible()
    await expect(menu.getByTestId('footer-tool-settings')).toHaveAttribute('data-active', 'true')
  })

  test('in the 84px strip the footer buttons keep their names, show them in a tooltip and drop the captions', async ({ page }) => {
    await page.setViewportSize({ width: 900, height: 900 })
    await open(page, '/apps')
    const menu = page.getByTestId('application-navigation')
    await expect(menu.getByTestId('footer-tool-apps')).toHaveAccessibleName('كل التطبيقات')
    await expect(menu.getByTestId('footer-tool-settings')).toHaveAccessibleName('الإعدادات')
    await expect(menu.getByTestId('footer-tool-settings').locator('[data-slot="caption"]')).toBeHidden()
    await menu.getByTestId('footer-tool-settings').hover()
    await expect(page.locator('[role="tooltip"]').filter({ hasText: 'الإعدادات' })).toBeVisible()
    expect(await fitsWidth(page)).toBe(true)
  })
})

test.describe('vertical room', () => {
  test('at 1280x800 the fixed chrome leaves all four HR groups above the footer', async ({ page }) => {
    await login(page)
    await page.setViewportSize({ width: 1280, height: 800 })
    await open(page, '/hr')
    const menu = page.getByTestId('application-navigation')
    const last = (await menu.getByRole('button', { name: 'الرواتب والتأمينات' }).boundingBox())!
    expect(last.y + last.height).toBeLessThanOrEqual((await menu.locator('.liwan-side-footer').boundingBox())!.y)
    await expect(menu.locator('.liwan-side-body')).not.toHaveAttribute('data-hidden-after', 'true')
  })
})

test.describe('icon strip axis', () => {
  test('in the 84px strip the logo, the tiles, the section icons and the footer icons share one vertical axis', async ({ page }) => {
    await login(page)
    await page.setViewportSize({ width: 1024, height: 768 })
    await open(page, '/hr')
    const menu = page.getByTestId('application-navigation')
    const centres = await menu.evaluate(sidebar => {
      const middle = (node: Element) => { const box = node.getBoundingClientRect(); return box.x + box.width / 2 }
      const parts = [sidebar.querySelector('.liwan-side-brand'), ...sidebar.querySelectorAll('.liwan-core-app, .liwan-side-appblock > :first-child, .liwan-side-row [data-slot="icon"]')]
      return parts.filter((node): node is Element => !!node).map(middle)
    })
    expect(centres.length).toBeGreaterThan(8)
    expect(Math.max(...centres) - Math.min(...centres)).toBeLessThanOrEqual(1)
    // Each flyout arrow sits vertically centred beside its row's icon, clear of the icon and at least 4px from the strip's edge.
    const edge = (await menu.boundingBox())!
    const branchRows = await menu.locator('.liwan-side-row:has(.liwan-side-marker)').all()
    expect(branchRows.length).toBeGreaterThan(0)
    for (const row of branchRows) {
      const rowBox = (await row.boundingBox())!
      const iconBox = (await row.locator('.liwan-shell-icon').boundingBox())!
      const box = (await row.locator('.liwan-side-marker').boundingBox())!
      expect(Math.min(box.x - edge.x, edge.x + edge.width - (box.x + box.width))).toBeGreaterThanOrEqual(4)
      expect(Math.abs((box.y + box.height / 2) - (rowBox.y + rowBox.height / 2))).toBeLessThanOrEqual(2)
      expect(box.x + box.width <= iconBox.x || box.x >= iconBox.x + iconBox.width).toBe(true)
    }
  })
})

test.describe('overflow cues', () => {
  test('in the 84px strip a list with rows past the bottom edge shows the fade and the chevron, and loses them at the end', async ({ page }) => {
    await login(page)
    await page.setViewportSize({ width: 1024, height: 600 })
    await open(page, '/apps')
    const body = page.getByTestId('application-navigation').locator('.liwan-side-body')
    await expect(body).toHaveAttribute('data-hidden-after', 'true')
    const cue = page.getByTestId('application-navigation').locator('.liwan-side-more[data-edge="after"]')
    await expect(cue).toBeVisible()
    // The cue has its own strip below the list: it never overlaps a row.
    expect((await cue.boundingBox())!.y).toBeGreaterThanOrEqual((await body.boundingBox())!.y + (await body.boundingBox())!.height - 1)
    await body.evaluate(element => { element.scrollTop = element.scrollHeight })
    await expect(body).not.toHaveAttribute('data-hidden-after', 'true')
    await expect(body).toHaveAttribute('data-hidden-before', 'true')
  })
})
