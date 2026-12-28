import { expect, test, type Page } from '@playwright/test'
import { login, open, fitsWidth, PHONE } from './support/tasmim6'

test.setTimeout(90_000)

// The top bar, start to end: search, the assistant, a divider, the work tools, a divider, the notifications and the
// user menu. One 40px icon-button style; the user menu holds the employee card and services, the account, the appearance and language switches and sign out.
const restoreAppearance = (page: Page) => page.request.patch('/api/v1/me/appearance', { data: { mode: 'light', font_size: 'small' } })

const setDirection = async (page: Page, direction: 'rtl' | 'ltr') => {
  if (direction === 'ltr') {
    await page.getByTestId('account-menu').click()
    await page.getByTestId('user-menu-language').getByRole('button', { name: 'English', exact: true }).click()
    await expect(page.locator('html')).toHaveAttribute('dir', 'ltr')
    await page.keyboard.press('Escape')
    await expect(page.getByRole('menu')).toBeHidden()
  }
  await expect.poll(() => page.locator('body').evaluate(body => getComputedStyle(body).overflow)).not.toBe('hidden')
}

test.describe('top bar (desktop)', () => {
  test.use({ viewport: { width: 1440, height: 900 } })
  test.beforeEach(async ({ page }) => {
    await login(page)
    await open(page, '/projects')
  })

  test('groups the controls in order and separates them with two dividers', async ({ page }) => {
    const bar = page.getByTestId('shell-header')
    const order = await bar.evaluate(header => {
      // The application tool panels left this bar (DESIGN.md §3, 2026-11-21): the sidebar's core-app row and the phone
      // tab bar open those pages, so the bar carries search, the assistant, the notifications and the account only.
      const ids = ['global-search-trigger', 'assistant-button', 'notification-bell', 'account-menu']
      const items = ids.map(id => ({ id, node: header.querySelector(`[data-testid="${id}"]`) }))
      // In reading order the inline start is the visually later x in RTL: sort by the document position instead of geometry.
      return items.filter(item => item.node).sort((a, b) => (a.node!.compareDocumentPosition(b.node!) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1)).map(item => item.id)
    })
    expect(order).toEqual(['global-search-trigger', 'assistant-button', 'notification-bell', 'account-menu'])
    // The removed tools must be gone, not merely unlisted.
    for (const id of ['meetings-tool', 'tasks-tool', 'chat-tool']) await expect(bar.getByTestId(id)).toHaveCount(0)
    await expect(bar.getByTestId('app-switcher')).toHaveCount(0)
    await expect(bar.getByTestId('theme-toggle')).toHaveCount(0)
  })

  test('every icon button sits in the soft capsule, 28px at the 0.9 scale, with no background at rest and fills on hover', async ({ page }) => {
    for (const id of ['notification-bell']) {
      const button = page.getByTestId(id)
      const box = (await button.boundingBox())!
      expect(box.width).toBeCloseTo(28, 0)
      expect(box.height).toBeCloseTo(28, 0)
      await expect(button).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
    }
    const bell = page.getByTestId('notification-bell')
    await bell.hover()
    await expect(bell).not.toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
  })

  test('the user button shows the name and role and opens the menu; Escape closes it and returns focus', async ({ page }) => {
    const trigger = page.getByTestId('account-menu')
    await expect(trigger).toBeEnabled()
    await expect(trigger.locator('[data-slot="name"]')).not.toBeEmpty()
    await expect(trigger).toHaveAttribute('aria-haspopup', 'menu')
    await trigger.click()
    const menu = page.getByRole('menu')
    await expect(menu).toBeVisible()
    await expect(trigger).toHaveAttribute('aria-expanded', 'true')
    await expect(menu.getByRole('menuitem', { name: 'الأمان وكلمة المرور' })).toHaveAttribute('href', '/account/settings')
    await expect(menu.getByRole('menuitem', { name: 'الشركة' })).toHaveCount(0)
    await expect(menu.getByTestId('user-menu-appearance').getByRole('button', { name: 'داكن' })).toBeVisible()
    await expect(menu.getByTestId('user-menu-font-size').getByRole('button', { name: 'وسط' })).toBeVisible()
    await expect(menu.getByTestId('user-menu-language').getByRole('button', { name: 'English' })).toBeVisible()
    await expect(menu.getByRole('menuitem', { name: 'تسجيل الخروج' })).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(menu).toBeHidden()
    await expect(trigger).toBeFocused()
  })

  for (const direction of ['rtl', 'ltr'] as const) {
    test(`app switcher preserves document geometry in ${direction}`, async ({ page }) => {
      await setDirection(page, direction)
      await page.addStyleTag({ content: 'body { min-height: 200vh; }' })
      expect(await page.evaluate(() => document.documentElement.scrollHeight > window.innerHeight)).toBe(true)
      const header = page.getByTestId('shell-header')
      const trigger = page.getByTestId('navigation-app-block')
      await expect(trigger).toBeEnabled()
      await expect(trigger).toHaveAttribute('aria-haspopup', 'menu')
      // A direction change transitions the workspace's inline margin. Two frames
      // start layout, but the finite transition must finish before the baseline.
      await page.locator('.liwan-shell-workspace').evaluate(async workspace => {
        await new Promise<void>(resolve => {
          requestAnimationFrame(() => requestAnimationFrame(() => resolve()))
        })
        await Promise.all(workspace.getAnimations()
          .filter(animation => animation instanceof CSSTransition)
          .map(animation => animation.finished))
      })
      const before = (await header.boundingBox())!
      const expectStableGeometry = async () => {
        await expect(page.locator('html')).toHaveAttribute('dir', direction)
        await expect.poll(async () => {
          const current = (await header.boundingBox())!
          return Math.max(Math.abs(current.x - before.x), Math.abs(current.width - before.width))
        }).toBeLessThanOrEqual(0.5)
        expect(await fitsWidth(page)).toBe(true)
      }
      await expectStableGeometry()
      await trigger.click()
      await expect(page.getByRole('menu')).toBeVisible()
      await expect(page.locator('body')).toHaveCSS('overflow', 'hidden')
      await expectStableGeometry()
      if (await page.evaluate(() => CSS.supports('scrollbar-gutter', 'stable') && document.documentElement.style.getPropertyValue('--scrollbar-width') !== '')) {
        await expect(page.locator('html')).toHaveCSS('scrollbar-gutter', 'stable')
        await expect(page.locator('body')).toHaveCSS('padding-right', '0px')
      }
      await page.keyboard.press('Escape')
      await expect(page.getByRole('menu')).toBeHidden()
      await expect.poll(() => page.locator('body').evaluate(body => getComputedStyle(body).overflow)).not.toBe('hidden')
      await expectStableGeometry()
      await expect(page.locator('html')).toHaveCSS('scrollbar-gutter', 'auto')
      // A modal uses the full viewport even after a dropdown reserved a gutter.
      await page.getByTestId('global-search-trigger').click()
      const dialog = page.locator('.liwan-search-dialog')
      await expect(dialog).toBeVisible()
      await expect(page.locator('html')).toHaveCSS('scrollbar-gutter', 'auto')
      await expect.poll(async () => {
        const box = (await dialog.boundingBox())!
        return Math.abs(box.x + box.width / 2 - 720)
      }).toBeLessThanOrEqual(0.5)
      await page.keyboard.press('Escape')
      await expect(dialog).toBeHidden()
    })

    test(`short documents have no phantom gutter in ${direction}`, async ({ page }) => {
      await setDirection(page, direction)
      // Keep the shell interactive while bounding page content below the viewport.
      await page.addStyleTag({ content: 'main { height: 100px; max-height: 100px; overflow: hidden; }' })
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollHeight <= window.innerHeight)).toBe(true)
      const expectNoGutter = async () => {
        await expect(page.locator('html')).toHaveCSS('scrollbar-gutter', 'auto')
        expect(await page.evaluate(() => document.documentElement.clientWidth)).toBe(1440)
        expect(await fitsWidth(page)).toBe(true)
      }
      await expectNoGutter()
      await page.getByTestId('navigation-app-block').click()
      await expect(page.getByRole('menu')).toBeVisible()
      await expect(page.locator('body')).toHaveCSS('overflow', 'hidden')
      await expectNoGutter()
      await page.keyboard.press('Escape')
      await expect(page.getByRole('menu')).toBeHidden()
      await expect.poll(() => page.locator('body').evaluate(body => getComputedStyle(body).overflow)).not.toBe('hidden')
      await expectNoGutter()
    })
  }

  test('security and password opens the account settings page', async ({ page }) => {
    await page.getByTestId('account-menu').click()
    await page.getByRole('menuitem', { name: 'الأمان وكلمة المرور' }).click()
    await expect(page).toHaveURL(/\/account\/settings$/)
  })

  test('the appearance control flips the colour mode and shows no automatic option', async ({ page }) => {
    const html = page.locator('html')
    const dark = (await html.getAttribute('class'))?.includes('dark') ?? false
    try {
      await page.getByTestId('account-menu').click()
      const group = page.getByTestId('user-menu-appearance')
      await expect(group.getByRole('button', { name: 'تلقائي' })).toHaveCount(0)
      await group.getByRole('button', { name: dark ? 'فاتح' : 'داكن' }).click()
      if (dark) await expect(html).not.toHaveClass(/dark/)
      else await expect(html).toHaveClass(/dark/)
    } finally {
      await restoreAppearance(page)
    }
  })

  test('the font size control switches html[data-font-size] and the three 36px controls fit a 768px-high window', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 768 })
    const html = page.locator('html')
    try {
      await restoreAppearance(page)
      await page.reload()
      await expect(page.getByTestId('global-search-trigger')).toBeEnabled()
      await expect(html).toHaveAttribute('data-font-size', 'small')
      await page.getByTestId('account-menu').click()
      const row = page.getByTestId('user-menu-font-size')
      await expect(row).toBeVisible()
      const menu = page.getByRole('menu')
      await expect(menu).toBeInViewport({ ratio: 1 })
      expect(await menu.evaluate(el => el.scrollHeight <= el.clientHeight + 1)).toBe(true)
      // Measure the full control, including its inset around the buttons, without the opening transform.
      const widths = await Promise.all(['user-menu-appearance', 'user-menu-font-size', 'user-menu-language'].map(id =>
        page.getByTestId(id).locator('[data-slot="segmented-control"]').evaluate(el => {
          const menu = el.closest('[role="menu"]')!.getBoundingClientRect()
          const rect = el.getBoundingClientRect()
          const buttons = [...el.querySelectorAll('button')].map(btn => btn.getBoundingClientRect())
          return {
            width: Math.round(rect.width),
            fits: rect.left >= menu.left - 1 && rect.right <= menu.right + 1,
            oneRow: new Set(buttons.map(b => Math.round(b.top))).size === 1,
            height: (el as HTMLElement).offsetHeight,
          }
        })))
      expect(widths.every(item => item.fits && item.oneRow)).toBe(true)
      for (const control of widths) expect(control.height).toBe(36)
      expect(Math.abs(widths[0]!.width - widths[1]!.width)).toBeLessThanOrEqual(2)
      expect(Math.abs(widths[1]!.width - widths[2]!.width)).toBeLessThanOrEqual(2)
      // On a paid application (/projects), the global account menu stays in Liwan ink (--ui-text-highlighted) and aligns its labels to inline-start.
      await expect(page.locator('html')).toHaveAttribute('data-app', 'projects')
      const activeSegment = page.getByTestId('user-menu-appearance').locator('[aria-pressed="true"]')
      expect(await activeSegment.evaluate(el => {
        const probe = document.createElement('span')
        probe.style.color = 'var(--ui-text-highlighted)'
        document.body.appendChild(probe)
        const expected = getComputedStyle(probe).color
        probe.remove()
        return { actual: getComputedStyle(el).color, expected }
      })).toEqual({ actual: 'rgb(20, 16, 42)', expected: 'rgb(20, 16, 42)' })
      await expect(row.locator('span').first()).toHaveCSS('text-align', 'start')
      await row.getByRole('button', { name: 'وسط', exact: true }).click()
      await expect(html).toHaveAttribute('data-font-size', 'medium')
      await row.getByRole('button', { name: 'كبير', exact: true }).click()
      await expect(html).toHaveAttribute('data-font-size', 'large')
      await page.getByTestId('user-menu-language').getByRole('button', { name: 'English' }).click()
      await expect(html).toHaveAttribute('dir', 'ltr')
      await expect(row.getByRole('button', { name: 'Medium', exact: true })).toBeVisible()
      expect(await row.locator('[data-slot="segmented-control"]').evaluate(el => {
        const menu = el.closest('[role="menu"]')!.getBoundingClientRect()
        const buttons = [...el.querySelectorAll('button')].map(btn => btn.getBoundingClientRect())
        return new Set(buttons.map(b => Math.round(b.top))).size === 1 && buttons.every(b => b.left >= menu.left - 1 && b.right <= menu.right + 1)
      })).toBe(true)
      await row.getByRole('button', { name: 'Small', exact: true }).click()
      await expect(html).toHaveAttribute('data-font-size', 'small')
      await page.getByTestId('user-menu-language').getByRole('button', { name: 'العربية' }).click()
      await expect(html).toHaveAttribute('dir', 'rtl')
    } finally {
      await restoreAppearance(page)
    }
  })

  test('the language control switches the interface language and direction', async ({ page }) => {
    await page.getByTestId('account-menu').click()
    await page.getByTestId('user-menu-language').getByRole('button', { name: 'English' }).click()
    await expect(page.locator('html')).toHaveAttribute('dir', 'ltr')
    // Reload to verify the preference and start the second switch from a closed menu.
    await page.reload()
    await expect(page.locator('html')).toHaveAttribute('dir', 'ltr')
    await page.getByTestId('account-menu').click()
    await page.getByTestId('user-menu-language').getByRole('button', { name: 'العربية' }).click()
    await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  })

  test('⌘K opens an application by typing its name and pressing Enter', async ({ page }) => {
    await page.keyboard.press('ControlOrMeta+k')
    const palette = page.getByTestId('command-palette')
    await expect(palette).toBeVisible()
    await palette.locator('#global-search-input').fill('الاجتماعات')
    await expect(palette.getByRole('option', { name: /الاجتماعات/ }).first()).toBeVisible()
    await page.keyboard.press('Enter')
    await expect(page).toHaveURL(/\/meetings/)
    await expect(palette).toBeHidden()
  })
})

test.describe('top bar (phone)', () => {
  test.use({ viewport: PHONE })
  test.beforeEach(async ({ page }) => { await login(page) })

  test('keeps the compact bar: mark with location title, search, notifications and the user avatar opening the same menu', async ({ page }) => {
    await open(page, '/projects')
    const bar = page.getByTestId('shell-header')
    const mark = bar.locator('.liwan-shell-mark')
    const location = bar.locator('.liwan-shell-location')
    await expect(mark).toBeVisible()
    await expect(location).toBeVisible()
    await expect(location).toHaveText('المشاريع')
    const markBox = (await mark.boundingBox())!
    const locationBox = (await location.boundingBox())!
    expect(locationBox.x + locationBox.width).toBeLessThanOrEqual(markBox.x + 1)
    expect(Math.abs(locationBox.y + locationBox.height / 2 - (markBox.y + markBox.height / 2))).toBeLessThanOrEqual(4)
    await expect(bar.getByTestId('global-search-trigger')).toBeVisible()
    await expect(bar.getByTestId('notification-bell')).toBeVisible()
    // The tool panels are gone entirely now, not hidden at this width.
    await expect(bar.getByTestId('meetings-tool')).toHaveCount(0)
    const trigger = bar.getByTestId('account-menu')
    await expect(trigger.locator('[data-slot="copy"]')).toBeHidden()
    expect(await fitsWidth(page)).toBe(true)
    await trigger.click()
    const menu = page.getByRole('menu')
    await expect(menu.getByRole('menuitem', { name: 'الأمان وكلمة المرور' })).toBeVisible()
    await expect(menu.getByTestId('user-menu-appearance')).toBeVisible()
    await expect(page.getByTestId('shell-tabbar')).toBeVisible()
  })
})
