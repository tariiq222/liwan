import { expect, test } from '@playwright/test'
import { hydrated, login, open } from './commercial-helpers'

// The visible name and role show from 1100px (shell.css); 900px sits in the gap where only the avatar is drawn.
for (const [width, name] of [[390, 'الحساب Owner'], [900, 'الحساب Owner'], [1440, 'الحساب Owner مالك المنصة']] as const) {
  test(`the account button names the signed-in person at ${width}px`, async ({ page }) => {
    await login(page)
    await page.setViewportSize({ width, height: 900 })
    await open(page, '/customers')
    await hydrated(page)
    await expect(page.getByTestId('account-menu')).toHaveAccessibleName(name)
  })
}
