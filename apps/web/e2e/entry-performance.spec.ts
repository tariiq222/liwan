import { expect, test, type Page, type Response } from '@playwright/test'
import { login } from './support/tasmim6'

function expectLocaleHint(html: string, locale: string) {
  const hints = (html.match(/<link\b[^>]*>/g) ?? []).filter(link => link.includes('/messages.json'))
  expect(hints).toHaveLength(1)
  expect(hints[0]).toMatch(/rel="preload"/)
  expect(hints[0]).toMatch(/as="fetch"/)
  expect(hints[0]).toMatch(/fetchpriority="low"/)
  expect(hints[0]).toMatch(/crossorigin="anonymous"/)
  expect(hints[0]).toMatch(new RegExp(`href="[^"]+/[^/]+/${locale}/messages\\.json"`))
}

async function expectDirectEntry(page: Page, response: Response | null, locale: string) {
  expect(response?.status()).toBe(200)
  expectLocaleHint(await response!.text(), locale)
  await expect(page.locator('html')).toHaveAttribute('dir', locale === 'ar' ? 'rtl' : 'ltr')
  await expect(page.getByTestId('account-menu')).toBeEnabled()
  const messages = await page.evaluate(() => performance.getEntriesByType('resource')
    .map(entry => entry.name).filter(url => new URL(url).pathname.endsWith('/messages.json')))
  expect(messages).toHaveLength(1)
  expect(new URL(messages[0]!).pathname).toMatch(new RegExp(`/${locale}/messages\\.json$`))
}

for (const savedLocale of [undefined, 'ar', 'en'] as const) {
  test(`tasks entry preloads and reuses ${savedLocale ?? 'default Arabic'} messages`, async ({ page, context, baseURL }) => {
    await login(page)
    if (savedLocale) await context.addCookies([{ name: 'liwan-locale', value: savedLocale, url: baseURL! }])
    const locale = savedLocale ?? 'ar'
    await expectDirectEntry(page, await page.goto('/tasks'), locale)

    const other = locale === 'ar' ? 'en' : 'ar'
    let navigations = 0
    page.on('request', request => {
      if (request.isNavigationRequest() && request.frame() === page.mainFrame()) navigations++
    })
    await page.getByTestId('account-menu').click()
    await page.getByTestId('user-menu-language').getByRole('button', { name: other === 'en' ? 'English' : 'العربية', exact: true }).click()
    await expect(page.locator('html')).toHaveAttribute('dir', other === 'ar' ? 'rtl' : 'ltr')
    expect(navigations).toBe(0)
    expect((await context.cookies()).find(cookie => cookie.name === 'liwan-locale')?.value).toBe(other)
    await expectDirectEntry(page, await page.reload(), other)
  })
}
