import { expect, test } from '@playwright/test'

// Plan 6d: /login on SharedStandalonePage (isolated mock stack; no shell, no session).
test.describe('Plan 6d: the sign-in page', () => {
  test.use({ viewport: { width: 1280, height: 800 } })

  test('is a split standalone page: one main, one h1, the brand half and the form half', async ({ page }) => {
    await page.goto('/login')
    await expect(page.locator('main')).toHaveCount(1)
    await expect(page.locator('[data-template="standalone-page"][data-variant="split"]')).toHaveCount(1)
    await expect(page.locator('[data-template="standalone-page"][data-variant="card"]')).toHaveCount(0)
    const brandHalf = page.locator('main [data-slot="brand-half"]')
    await expect(brandHalf).toHaveCount(1)
    await expect(brandHalf.getByTestId('auth-brand')).toBeVisible()
    await expect(page.getByRole('heading', { level: 1 })).toHaveCount(1)
    await expect(brandHalf.getByRole('heading', { level: 1 })).toHaveCount(0)
    await expect(page.locator('main form').getByLabel('اسم المستخدم')).toBeVisible()
    await expect(page.getByLabel('اسم المستخدم')).toBeVisible()
    await expect(page.getByLabel('كلمة المرور', { exact: true })).toBeVisible()
    await expect(page.getByRole('button', { name: 'دخول', exact: true })).toBeVisible()
    expect(await page.locator('.liwan-login-page, .liwan-login-card').count()).toBe(0)
  })

  test('the submit stays disabled until hydration and keeps a prefilled login', async ({ page }) => {
    await page.route('**/_nuxt/**', async (route) => { await new Promise(resolve => setTimeout(resolve, 600)); await route.continue() })
    await page.goto('/login', { waitUntil: 'commit' })
    await expect(page.getByRole('button', { name: 'دخول', exact: true })).toBeDisabled()
    await page.getByLabel('اسم المستخدم').fill('admin')
    await page.getByLabel('كلمة المرور', { exact: true }).fill('prefilled-secret')
    await expect(page.getByRole('button', { name: 'دخول', exact: true })).toBeEnabled({ timeout: 20_000 })
    await expect(page.getByLabel('اسم المستخدم')).toHaveValue('admin')
    await expect(page.getByLabel('كلمة المرور', { exact: true })).toHaveValue('prefilled-secret')
  })

  test('a wrong password shows the alert and keeps the form', async ({ page }) => {
    await page.goto('/login')
    await expect(page.getByRole('button', { name: 'دخول', exact: true })).toBeEnabled()
    await page.getByLabel('اسم المستخدم').fill('admin')
    await page.getByLabel('كلمة المرور', { exact: true }).fill('definitely-wrong')
    await page.route('**/api/auth/login', route => route.fulfill({ status: 401, contentType: 'application/json', body: '{"data":{"code":"invalid_credentials"}}' }))
    await page.getByRole('button', { name: 'دخول', exact: true }).click()
    await expect(page.getByRole('alert')).toBeVisible()
    await expect(page.getByLabel('اسم المستخدم')).toHaveValue('admin')
  })

  test('the second step auto-sends on a single channel, hides the 1-item selector, and shows translated code errors', async ({ page }) => {
    let loginCalls = 0
    let codeCalls = 0
    let verifyCalls = 0
    await page.route('**/api/auth/login', route => {
      loginCalls++
      return route.fulfill({ status: 200, contentType: 'application/json', body: '{"ok":false,"mfa":"code"}' })
    })
    await page.route('**/api/auth/channels', route => route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: '{"channels":["sms"],"sms_available":true,"has_mobile":true,"has_email":false}',
    }))
    await page.route('**/api/auth/code', route => {
      codeCalls++
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: '{"channel":"sms","destination":"***011","resend_after":60}',
      })
    })
    await page.route('**/api/auth/verify', route => {
      verifyCalls++
      return route.fulfill({ status: 401, contentType: 'application/json', body: '{"data":{"code":"invalid_code"}}' })
    })
    await page.goto('/login')
    await expect(page.getByRole('button', { name: 'دخول', exact: true })).toBeEnabled()
    await page.locator('#login').fill('admin')
    await page.locator('#password').fill('mock-secret')
    await page.getByRole('button', { name: 'دخول', exact: true }).click()
    // Single usable channel: hides the 1-item channel selector, auto-sends the code, focuses the input and enters cooldown.
    await expect(page.locator('#login-code')).toBeVisible()
    await expect(page.locator('#login-code')).toBeFocused()
    await expect(page.getByTestId('login-channel-sms')).toHaveCount(0)
    await expect(page.getByTestId('login-destination')).toContainText('***011')
    await expect(page.getByTestId('login-resend-wait')).toBeVisible()
    await expect(page.getByTestId('login-send')).toBeDisabled()
    expect(codeCalls).toBe(1)

    // Submitting before typing a full 6-digit code surfaces inline validation instead of pre-disabling the button.
    await page.getByRole('button', { name: 'تحقق', exact: true }).click()
    await expect(page.getByRole('alert')).toContainText('6 أرقام')
    expect(verifyCalls).toBe(0)

    await page.locator('#login-code').fill('123456')
    await page.getByRole('button', { name: 'تحقق', exact: true }).click()
    await expect(page.getByRole('alert')).toContainText('رمز التحقق غير صحيح')
    expect(loginCalls).toBe(1)
    expect(verifyCalls).toBe(1)
    await expect(page.getByRole('heading', { level: 1 })).toHaveCount(1)
  })

  test('on a 390px phone the split page fits the width', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await page.goto('/login')
    await expect(page.getByLabel('اسم المستخدم')).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  })
})
