import { expect, test } from '@playwright/test'

// Plan 6d: /invite/accept on SharedStandalonePage (public page; the accept call is fulfilled in the browser).
test.describe('Plan 6d: accepting an invitation', () => {
  test.use({ viewport: { width: 1280, height: 800 } })

  test('a missing token shows the invalid state and the sign-in routes', async ({ page }) => {
    await page.goto('/invite/accept')
    await expect(page.locator('main')).toHaveCount(1)
    await expect(page.locator('[data-template="standalone-page"][data-variant="split"]')).toHaveCount(1)
    await expect(page.locator('[data-template="standalone-page"][data-variant="card"]')).toHaveCount(0)
    await expect(page.locator('main [data-slot="brand-half"]')).toHaveCount(1)
    await expect(page.getByRole('heading', { level: 1 })).toHaveCount(1)
    await expect(page.getByRole('alert')).toBeVisible()
    await expect(page.getByRole('link', { name: 'تسجيل الدخول' })).toBeVisible()
    await expect(page.locator('#password')).toHaveCount(0)
  })

  test('an unusable token shows the invalid alert and no password form', async ({ page }) => {
    await page.route('**/api/invitations/check', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"usable":false}' }))
    await page.goto('/invite/accept#token=expired')
    await expect(page.getByRole('alert')).toBeVisible()
    await expect(page.getByRole('heading', { level: 1 })).toHaveCount(1)
    await expect(page.getByRole('alert')).not.toContainText('أرسل لي دعوة جديدة')
    await expect(page.locator('#password')).toHaveCount(0)
  })

  test('the form surfaces inline validation errors before accepting, then shows success with a sign-in link', async ({ page }) => {
    let acceptCalls = 0
    await page.route('**/api/invitations/check', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"usable":true}' }))
    await page.route('**/api/invitations/accept', route => {
      acceptCalls++
      return route.fulfill({ status: 200, contentType: 'application/json', body: '{"login":"sara"}' })
    })
    await page.goto('/invite/accept#token=abc')
    await page.waitForFunction(() => { const app = (window as unknown as { useNuxtApp?: () => { isHydrating: boolean } }).useNuxtApp; return typeof app === 'function' && !app().isHydrating })
    const submit = page.locator('form button[type="submit"]')
    await expect(submit).toBeEnabled({ timeout: 20_000 })
    await submit.click()
    await expect(page.locator('[data-slot="error"]').filter({ hasText: '12 حرفًا على الأقل' })).toBeVisible()
    await expect(page.locator('[data-slot="error"]').filter({ hasText: 'تطابق كلمتي المرور' })).toBeVisible()
    expect(acceptCalls).toBe(0)
    await page.locator('#password').fill('Short-1')
    await page.locator('#confirm').fill('Short-1')
    await submit.click()
    await expect(page.locator('[data-slot="error"]').filter({ hasText: '12 حرفًا على الأقل' })).toBeVisible()
    expect(acceptCalls).toBe(0)
    await page.locator('#password').fill('A-long-enough-secret-1')
    await page.locator('#confirm').fill('A-long-enough-secret-1')
    await submit.click()
    await expect(page.getByRole('status')).toBeVisible()
    expect(acceptCalls).toBe(1)
    await expect(page.getByRole('status')).toContainText('sara')
    await expect(page.getByRole('link').last()).toHaveAttribute('href', /\/login\?login=sara/)
  })

  test('reloading after the hash is stripped keeps the token via sessionStorage without flashing invalid', async ({ page }) => {
    await page.route('**/api/invitations/check', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"usable":true}' }))
    await page.goto('/invite/accept#token=abc-reload')
    await expect(page.locator('#password')).toBeVisible()
    await expect(page).not.toHaveURL(/#token=/)
    await page.reload()
    await expect(page.locator('#password')).toBeVisible()
    await expect(page.getByRole('alert')).toHaveCount(0)
  })

  test('an unavailable service shows its own alert', async ({ page }) => {
    await page.route('**/api/invitations/check', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"usable":true}' }))
    await page.route('**/api/invitations/accept', route => route.fulfill({ status: 503, contentType: 'application/json', body: '{}' }))
    await page.goto('/invite/accept#token=abc')
    await expect(page.locator('#password')).toBeVisible()
    await page.locator('#password').fill('A-long-enough-secret-1')
    await page.locator('#confirm').fill('A-long-enough-secret-1')
    await expect(page.locator('form button[type="submit"]')).toBeEnabled({ timeout: 20_000 })
    await page.locator('form button[type="submit"]').click()
    await expect(page.getByRole('alert')).toBeVisible()
  })

  test('on a 390px phone the page fits the width', async ({ page }) => {
    await page.route('**/api/invitations/check', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"usable":true}' }))
    await page.setViewportSize({ width: 390, height: 844 })
    await page.goto('/invite/accept#token=abc')
    await expect(page.locator('#password')).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  })
})
