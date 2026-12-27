import { expect, test, type Page } from '@playwright/test'

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('اسم المستخدم').fill('admin')
  await page.getByLabel('كلمة المرور', { exact: true }).fill('admin')
  await page.getByRole('button', { name: 'دخول', exact: true }).click()
  await expect(page).not.toHaveURL(/\/login/)
}

for (const width of [1440, 390]) {
  test(`settings keep controls usable and tables contained at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await login(page)
    await page.goto('/settings/company#branding')
    await expect(page).toHaveURL(/\/settings\/company#branding$/)
    await expect(page.getByTestId('settings-tab-settings')).toHaveAttribute('aria-current', 'page')
    await expect(page.getByTestId('branding-color')).toBeVisible()
    await expect(page.getByTestId('context-link-settings-company')).toBeAttached()
    await expect(page.locator('[data-testid="application-navigation"] .liwan-side-branch')).toHaveCount(0)
    await expect(page.locator('.liwan-settings-nav a[href="/settings/company#branding"]')).toHaveCount(0)
    if (width === 390) await expect(page.getByTestId('settings-mobile-nav')).toBeVisible()
    expect((await page.request.patch('/api/v1/me/appearance', { data: { mode: 'dark', font_size: 'large' } })).status()).toBe(200)
    try {
      const rolesResponse = await page.request.get('/api/v1/admin/roles')
      const roles = (await rolesResponse.json()).items
      const role = roles.find((item: { type: string }) => item.type === 'custom') ?? roles[0]
      const usersResponse = await page.request.get('/api/v1/admin/users')
      const user = (await usersResponse.json()).items[0]
      const paths = ['/settings/company#branding', '/settings/messaging', '/settings/apps/projects', '/settings/team/users', '/settings/team/roles', '/settings/team/access-log', '/settings/team/users/new', '/settings/team/roles/new', `/settings/team/users/${user.id}`, `/settings/team/users/${user.id}/access`, `/settings/team/users/${user.id}/security`, `/settings/team/roles/${role.id}`, `/settings/team/roles/${role.id}/edit`]
      const auditResponse = await page.request.get('/api/v1/admin/access-log?limit=1')
      const audit = (await auditResponse.json()).items[0]
      expect(audit).toBeTruthy()
      paths.push(`/settings/team/access-log/${audit.id}`)
      for (const path of paths) {
        await page.goto(path)
        await expect(page.getByTestId('settings-layout')).toBeVisible()
        // A create route shows its panel (its own title) over the list, so there can be two headings.
        await expect(page.locator('h1').first()).not.toBeEmpty()
        // A create route slides its panel in, which can widen the page for a moment: wait for it to settle.
        await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth), { message: `${path} must not scroll horizontally as a page` }).toBe(false)
        const filters = page.locator('.liwan-settings-filters')
        if (await filters.count()) {
          const controls = filters.locator('input, select')
          await expect(controls.first()).toBeVisible()
          for (const control of await controls.all()) {
            const box = await control.boundingBox()
            expect(box?.height).toBe(40)
            expect(box!.width).toBeGreaterThan(150)
            await expect(control).toHaveAccessibleName(/.+/)
          }
        }
      }
    } finally {
      await page.request.patch('/api/v1/me/appearance', { data: { mode: 'light', font_size: 'small' } })
    }
  })
}
