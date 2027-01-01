import { expect, type Page, type Route } from '@playwright/test'
import { AdminUserDetailSchema, PermissionCatalogSchema, RoleDetailSchema, RoleListSchema, SeatUsageSchema } from '@liwan/contracts'
import { collectBrowserErrors, heading, MOCK_STACK_ONLY, trackRefusedRequests } from './support/mock-pages'
import { fitsWidth, login, open } from './support/tasmim6'
import { setSsrFixture, test } from './ssr-fixture'

test.skip(process.env.E2E_PROJECT_POPUPS !== '1', MOCK_STACK_ONLY)

// Invitation journeys parse their own fixtures with the contracts. Administrator reads
// reach both SSR and browser requests through a session-scoped mock fixture; browser
// routes retain the per-test mutation recording and public-page error scenarios.
const PASSWORD = 'twelve-chars!'
const COMPANY = { kind: 'company', id: 1, name: 'شركة المثال' } as const
const ROLE = { id: 3, key: 'employee', name: { ar: 'موظف', en: 'Employee' }, type: 'built_in', protected: false } as const
const ok = (body: unknown, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })
const refusal = (status: number, code: string, message = 'refused', field?: string) => ok({ code, message, ...(field ? { field } : {}) }, status)

let errors: string[]
let tolerate: (errors: string[]) => string[]

test.beforeEach(({ page }) => {
  errors = collectBrowserErrors(page)
  tolerate = trackRefusedRequests(page, '/api/v1/')
})

test.afterEach(async ({ page }) => {
  // Finish background /me route.fetch callbacks before Playwright disposes their responses.
  await page.unrouteAll({ behavior: 'wait' })
  expect(tolerate(errors), 'no page error and no console error').toEqual([])
})

function pendingUser(overrides: Record<string, unknown> = {}) {
  return AdminUserDetailSchema.parse({
    id: 21, name: 'سارة محمد', login: 'sara@example.com', mobile: null,
    invitation: { state: 'pending', delivery: 'sent', sent_at: '2026-11-06T10:00:00Z', expires_at: '2026-11-09T10:00:00Z' },
    employee: null, active: true, protected: false, read_only: false, seat_choice: 'auto', seat_priority: 0, version: 'u21-v1',
    assignments: [{ id: 211, role: ROLE, scope: COMPANY }],
    capabilities: [], allowed_actions: ['read', 'send_reset_link', 'disable', 'resend_invitation', 'edit_invitation', 'cancel_invitation'],
    ...overrides,
  })
}

/** The administrator routes this spec needs; `seats` is the answer of `/users/seats` and `user` the account the detail pages read. */
async function mockAdmin(page: Page, options: { seats?: unknown; user?: ReturnType<typeof pendingUser>; fullTenant?: boolean } = {}) {
  const calls: { method: string; path: string; body: unknown }[] = []
  const user = options.user ?? pendingUser()
  const reads: Record<string, unknown> = {
    '/users/seats': SeatUsageSchema.parse(options.seats ?? { used: 6, limit: 10, read_only: 0 }),
    '/roles': RoleListSchema.parse({ items: [{ ...ROLE, description: '', active: true, assignable: true, user_count: 2, version: 'r3' }], total: 1 }),
    '/roles/3': RoleDetailSchema.parse({ ...ROLE, description: '', active: true, assignable: true, user_count: 2, version: 'r3', permissions: [], closed_permissions: [], allowed_actions: ['read'] }),
    '/permissions': PermissionCatalogSchema.parse({ items: [], total: 0, version: 'p1' }),
    [`/users/${user.id}`]: user,
  }
  await setSsrFixture(page, { reads: Object.fromEntries(Object.entries(reads).map(([path, body]) => [`/api/v1/admin${path}`, body])) })
  await page.route('**/api/v1/admin/**', async (route: Route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname.replace('/api/v1/admin', '')
    const method = request.method()
    if (method !== 'GET') calls.push({ method, path, body: request.postDataJSON() })
    if (method === 'GET') {
      if (Object.hasOwn(reads, path)) return route.fulfill(ok(reads[path]))
      return route.fulfill(refusal(404, 'not_found'))
    }
    // A new account in a tenant at its user limit: the server's refusal names the limit, and the page words it from the locale.
    if (method === 'POST' && path === '/users' && options.fullTenant) {
      return route.fulfill(ok({ code: 'feature_not_included', message: 'this limit has been reached', details: { reason: 'limit', limit_key: 'users.limit' } }, 403))
    }
    if (method === 'POST' && path === '/users') return route.fulfill(ok(pendingUser({ id: 30, name: 'خالد', login: 'khalid@example.com' }), 201))
    if (path === `/users/${user.id}/invitation/cancel`) return route.fulfill(ok(pendingUser({ active: false, invitation: null, allowed_actions: ['read', 'reactivate'] })))
    return route.fulfill(ok(user))
  })
  return calls
}

const fieldFor = (page: Page, id: string) => page.locator(`#${id}`)

test.describe('the anonymous account-link pages', () => {
  test('join: the invitee sets a password and is sent to sign in', async ({ page }) => {
    await page.route('**/api/v1/public/account/token', route => route.fulfill(ok({ usable: true })))
    const accepted: unknown[] = []
    await page.route('**/api/v1/public/account/invitation/accept', (route) => { accepted.push(route.request().postDataJSON()); return route.fulfill(ok({ login: 'sara@example.com', read_only: false })) })
    await page.goto('/join?token=tok-abc')
    await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
    await expect(heading(page, 'قبول الدعوة')).toBeVisible()
    await expect(page).not.toHaveURL(/token=/)
    const submit = page.getByRole('button', { name: 'تفعيل الحساب', exact: true })
    await expect(fieldFor(page, 'mobile')).toHaveCount(0)
    await expect(submit).toBeEnabled()
    await submit.click()
    await expect(page.locator('[data-slot="error"]').filter({ hasText: '12 حرفًا على الأقل' })).toBeVisible()
    await expect(page.locator('[data-slot="error"]').filter({ hasText: 'تطابق كلمتي المرور' })).toBeVisible()
    expect(accepted).toEqual([])
    await fieldFor(page, 'password').fill(PASSWORD)
    await fieldFor(page, 'confirm').fill(`${PASSWORD}x`)
    await submit.click()
    await expect(page.locator('[data-slot="error"]').filter({ hasText: 'تطابق كلمتي المرور' })).toBeVisible()
    expect(accepted).toEqual([])
    await fieldFor(page, 'confirm').fill(PASSWORD)
    await submit.click()
    await expect(page.getByRole('status').filter({ hasText: 'تم تفعيل حسابك' })).toBeVisible()
    expect(accepted).toEqual([{ token: 'tok-abc', password: PASSWORD }])
    await expect(page.getByRole('link', { name: 'الانتقال إلى تسجيل الدخول' })).toHaveAttribute('href', '/login?login=sara@example.com')
  })

  test('join: a used, revoked or missing link says so and shows no form', async ({ page }) => {
    await page.route('**/api/v1/public/account/token', route => route.fulfill(ok({ usable: false })))
    await page.goto('/join?token=tok-old')
    await expect(page.getByRole('alert').filter({ hasText: 'انتهت صلاحية الدعوة أو استُخدمت' })).toBeVisible()
    await expect(fieldFor(page, 'password')).toHaveCount(0)
    await page.goto('/join')
    await expect(page.getByRole('alert').filter({ hasText: 'انتهت صلاحية الدعوة أو استُخدمت' })).toBeVisible()
  })

  test('join: an unavailable service keeps what was typed and the same button retries', async ({ page }) => {
    await page.route('**/api/v1/public/account/token', route => route.fulfill(ok({ usable: true })))
    const answers = [refusal(429, 'rate_limited'), ok({ login: 'sara@example.com', read_only: false })]
    await page.route('**/api/v1/public/account/invitation/accept', route => route.fulfill(answers.shift()!))
    await page.goto('/join?token=tok-abc')
    await fieldFor(page, 'password').fill(PASSWORD)
    await fieldFor(page, 'confirm').fill(PASSWORD)
    await page.getByRole('button', { name: 'تفعيل الحساب', exact: true }).click()
    await expect(page.getByRole('alert').filter({ hasText: 'الخدمة غير متاحة حاليًا' })).toBeVisible()
    await expect(fieldFor(page, 'password')).toHaveValue(PASSWORD)
    await page.getByRole('button', { name: 'إعادة المحاولة', exact: true }).click()
    await expect(page.getByRole('status').filter({ hasText: 'تم تفعيل حسابك' })).toBeVisible()
  })

  test('forgot-password: the sign-in page links to it and every email gets the same confirmation', async ({ page }) => {
    const asked: unknown[] = []
    await page.route('**/api/v1/public/account/password/forgot', (route) => { asked.push(route.request().postDataJSON()); return route.fulfill(ok({}, 202)) })
    await page.goto('/login')
    await page.getByRole('link', { name: 'نسيت كلمة المرور؟' }).click()
    await expect(page).toHaveURL(/\/forgot-password$/)
    await expect(heading(page, 'نسيت كلمة المرور؟')).toBeVisible()
    const send = page.getByRole('button', { name: 'إرسال الرابط', exact: true })
    await expect(send).toBeEnabled()
    await send.click()
    await expect(page.getByText('اكتب بريدًا إلكترونيًا صحيحًا.')).toBeVisible()
    expect(asked).toEqual([])
    await fieldFor(page, 'email').fill('sara@example.com')
    await send.click()
    const confirmation = page.getByRole('status').filter({ hasText: 'تحقق من بريدك' })
    await expect(confirmation).toBeVisible()
    await expect(page.getByTestId('forgot-submitted-email')).toContainText('sara@example.com')
    const first = await confirmation.textContent()
    await page.goto('/forgot-password')
    await fieldFor(page, 'email').fill('nobody@example.com')
    await page.getByRole('button', { name: 'إرسال الرابط', exact: true }).click()
    await expect(page.getByRole('status').filter({ hasText: 'تحقق من بريدك' })).toHaveText(first!)
    expect(asked).toEqual([{ email: 'sara@example.com' }, { email: 'nobody@example.com' }])
    expect(page.url()).not.toContain('nobody')
  })

  test('reset-password: a new password is saved with the token alone, and a dead link is refused', async ({ page }) => {
    const usable = { value: true }
    await page.route('**/api/v1/public/account/token', route => route.fulfill(ok({ usable: usable.value })))
    const resets: unknown[] = []
    await page.route('**/api/v1/public/account/password/reset', (route) => { resets.push(route.request().postDataJSON()); return route.fulfill(ok({ login: 'sara@example.com' })) })
    await page.goto('/reset-password?token=tok-reset')
    await expect(heading(page, 'كلمة مرور جديدة')).toBeVisible()
    await expect(page).not.toHaveURL(/token=/)
    await expect(fieldFor(page, 'mobile')).toHaveCount(0)
    await fieldFor(page, 'password').fill('short')
    await fieldFor(page, 'confirm').fill('short')
    const save = page.getByRole('button', { name: 'حفظ كلمة المرور', exact: true })
    await expect(save).toBeEnabled()
    await save.click()
    await expect(page.locator('[data-slot="error"]').filter({ hasText: '12 حرفًا على الأقل' })).toBeVisible()
    expect(resets).toEqual([])
    await fieldFor(page, 'password').fill(PASSWORD)
    await fieldFor(page, 'confirm').fill(PASSWORD)
    await save.click()
    await expect(page.getByRole('status').filter({ hasText: 'تم تغيير كلمة المرور' })).toBeVisible()
    expect(resets).toEqual([{ token: 'tok-reset', password: PASSWORD }])
    usable.value = false
    await page.goto('/reset-password?token=tok-reset')
    await expect(page.getByRole('alert').filter({ hasText: 'الرابط غير صالح أو انتهت صلاحيته' })).toBeVisible()
    await expect(page.getByTestId('reset-request-new')).toHaveAttribute('href', '/forgot-password')
  })

  test('the pages render in Arabic RTL, light and dark, and fit a phone', async ({ page }, testInfo) => {
    await page.route('**/api/v1/public/account/token', route => route.fulfill(ok({ usable: true })))
    await page.setViewportSize({ width: 390, height: 844 })
    for (const path of ['/join?token=tok-abc', '/forgot-password', '/reset-password?token=tok-reset']) {
      for (const scheme of ['light', 'dark'] as const) {
        await page.goto(path)
        await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
        await expect(page.locator('input').first()).toBeVisible()
        await page.evaluate(mode => document.documentElement.classList.toggle('dark', mode === 'dark'), scheme)
        expect(await fitsWidth(page)).toBe(true)
        await page.screenshot({ path: testInfo.outputPath(`${path.split('?')[0]!.slice(1)}-${scheme}.png`), fullPage: true })
      }
    }
  })
})

test.describe('the administrator screens', () => {
  test.beforeEach(async ({ page }) => { await login(page) })

  test('adding a user shows the seat, takes no password and confirms the address the invitation went to', async ({ page }, testInfo) => {
    const calls = await mockAdmin(page)
    await page.goto('/settings/team/users/new')
    await expect(page.locator('input[type="password"]')).toHaveCount(0)
    await fieldFor(page, 'name').fill('خالد')
    await fieldFor(page, 'login').fill('khalid@example.com')
    await page.screenshot({ path: testInfo.outputPath('add-user.png'), fullPage: true })
    await page.getByTestId('settings-user-next').click()
    await expect(page.getByTestId('seat-line')).toHaveText('هذا المستخدم رقم 7 من 10 في اشتراكك.')
    const send = page.getByRole('button', { name: 'إرسال الدعوة', exact: true })
    await expect(send).toBeDisabled()
    await page.getByRole('checkbox').first().check()
    await expect(send).toBeEnabled()
    await send.click()
    await expect(page.getByRole('status').filter({ hasText: 'أرسلنا دعوة إلى khalid@example.com' })).toBeVisible()
    expect(calls).toEqual([{ method: 'POST', path: '/users', body: { name: 'خالد', login: 'khalid@example.com', assignments: [{ role_id: expect.any(Number), scope: { kind: 'company', id: expect.any(Number) } }] } }])
  })

  test('at the seat limit the form warns but still sends, and a new account gets the server\'s refusal; without a limit it shows no seat line', async ({ page }) => {
    const calls = await mockAdmin(page, { seats: { used: 10, limit: 10, read_only: 0 }, fullTenant: true })
    await page.goto('/settings/team/users/new')
    await expect(page.getByRole('alert').filter({ hasText: 'وصل اشتراكك إلى الحد الأقصى' })).toBeVisible()
    await fieldFor(page, 'name').fill('خالد')
    await fieldFor(page, 'login').fill('khalid@example.com')
    await page.getByTestId('settings-user-next').click()
    await page.getByRole('checkbox').first().check()
    const send = page.getByRole('button', { name: 'إرسال الدعوة', exact: true })
    await expect(send).toBeEnabled()
    await send.click()
    await expect(page.getByRole('alert').filter({ hasText: 'بلغت الحد المسموح للمستخدمين في باقتك.' })).toBeVisible()
    expect(calls.map(call => `${call.method} ${call.path}`)).toEqual(['POST /users'])
    await page.unroute('**/api/v1/admin/**')
    await mockAdmin(page, { seats: { used: 3, limit: null, read_only: 0 } })
    await page.goto('/settings/team/users/new')
    await fieldFor(page, 'name').fill('خالد')
    await fieldFor(page, 'login').fill('khalid@example.com')
    await page.getByTestId('settings-user-next').click()
    await expect(page.getByRole('button', { name: 'إرسال الدعوة', exact: true })).toBeVisible()
    await expect(page.getByTestId('seat-line')).toHaveCount(0)
  })

  test('a pending user shows its state and can be resent, corrected and cancelled inline', async ({ page }, testInfo) => {
    const calls = await mockAdmin(page)
    await page.goto('/settings/team/users/21')
    await expect(page.getByText('بانتظار القبول').first()).toBeVisible()
    await page.screenshot({ path: testInfo.outputPath('pending-user.png'), fullPage: true })
    await page.getByRole('button', { name: 'إعادة إرسال الدعوة', exact: true }).click()
    await expect(page.getByRole('status').filter({ hasText: 'أعدنا إرسال الدعوة إلى sara@example.com' })).toBeVisible()
    await page.getByRole('button', { name: 'تعديل البريد الإلكتروني', exact: true }).click()
    await fieldFor(page, 'invitation-login').fill('sara.new@example.com')
    await page.getByRole('button', { name: 'حفظ وإرسال دعوة جديدة', exact: true }).click()
    await expect(page.getByRole('status').filter({ hasText: 'sara.new@example.com' })).toBeVisible()
    await page.getByRole('button', { name: 'إلغاء الدعوة', exact: true }).click()
    await expect(page.getByTestId('inline-confirm')).toBeVisible()
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await page.getByTestId('inline-confirm-action').click()
    await expect(page.getByRole('status').filter({ hasText: 'أُلغيت الدعوة' })).toBeVisible()
    expect(calls).toEqual([
      { method: 'POST', path: '/users/21/invitation/resend', body: { expected_version: 'u21-v1' } },
      { method: 'PATCH', path: '/users/21/invitation', body: { login: 'sara.new@example.com', expected_version: 'u21-v1' } },
      { method: 'POST', path: '/users/21/invitation/cancel', body: { expected_version: 'u21-v1' } },
    ])
  })

  test('an expired invitation and a mail that never arrived are named on the user page', async ({ page }) => {
    await mockAdmin(page, { user: pendingUser({ invitation: { state: 'expired', delivery: 'sent', sent_at: '2026-11-01T10:00:00Z', expires_at: '2026-11-04T10:00:00Z' } }) })
    await page.goto('/settings/team/users/21')
    await expect(page.getByText('انتهت الدعوة').first()).toBeVisible()
    await page.unroute('**/api/v1/admin/**')
    await mockAdmin(page, { user: pendingUser({ invitation: { state: 'pending', delivery: 'failed', sent_at: null, expires_at: '2026-11-09T10:00:00Z' } }) })
    await page.goto('/settings/team/users/21')
    await expect(page.getByText('لم تصل الدعوة').first()).toBeVisible()
  })

  test('security: a reset link replaces the password field and is confirmed inline', async ({ page }) => {
    const calls = await mockAdmin(page)
    await page.goto('/settings/team/users/21/security')
    await expect(page.locator('input[type="password"]')).toHaveCount(0)
    await page.getByRole('button', { name: 'إرسال رابط إعادة تعيين', exact: true }).click()
    await expect(page.getByTestId('inline-confirm')).toBeVisible()
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await page.getByTestId('inline-confirm-action').click()
    await expect(page.getByRole('status').filter({ hasText: 'أرسلنا رابط إعادة التعيين' })).toBeVisible()
    expect(calls).toEqual([{ method: 'POST', path: '/users/21/reset-link', body: { expected_version: 'u21-v1' } }])
  })
})

test.describe('the mobile step', () => {
  test.beforeEach(async ({ page }) => { await login(page) })

  test('a signed-in user without a verified number is held on the step until its code is confirmed, then returns where they were going', async ({ page }) => {
    let required = true
    let base: Record<string, unknown> = {}
    await page.route('**/api/v1/me', async (route) => {
      if (route.request().method() !== 'GET') return route.fallback()
      base = await (await route.fetch()).json()
      return route.fulfill(ok({ ...base, mobile: required ? null : '+966500000001', mobile_required: required }))
    })
    const sent: unknown[] = []
    await page.route('**/api/v1/me/mobile/code', async (route) => {
      sent.push(route.request().postDataJSON())
      // The server's own wait, not a local constant: a cooldown names `resend_after` and nothing went out.
      if (sent.length === 1) return route.fulfill(ok({ code: 'resend_cooldown', message: 'wait', details: { resend_after: 2 } }, 429))
      if (sent.length === 2) return route.fulfill(refusal(409, 'mobile_taken', 'taken', 'mobile'))
      return route.fulfill(ok({ ...base, mobile: '+966500000001', mobile_required: true }))
    })
    const verified: unknown[] = []
    await page.route('**/api/v1/me/mobile/verify', async (route) => {
      verified.push(route.request().postDataJSON())
      if (verified.length === 1) return route.fulfill(refusal(422, 'invalid_code', 'wrong', 'code'))
      required = false
      return route.fulfill(ok({ ...base, mobile: '+966500000001', mobile_required: false }))
    })
    await open(page, '/account')
    await page.evaluate(() => (window as unknown as { useNuxtApp: () => { $router: { push: (to: string) => Promise<unknown> } } }).useNuxtApp().$router.push('/projects'))
    await expect(page).toHaveURL(/\/account\/mobile\?next=\/projects$/)
    await expect(heading(page, 'أضف رقم جوالك')).toBeVisible()
    const send = page.getByRole('button', { name: 'أرسل الرمز', exact: true })
    await expect(page.getByRole('button', { name: 'تسجيل الخروج', exact: true })).toBeVisible()
    await expect(send).toBeEnabled()
    // Typing "+" does not flash a validation error before blur/submit; clicking submit surfaces it inline.
    await fieldFor(page, 'mobile').fill('+')
    await expect(page.getByText('اكتب رقم جوال صحيحًا')).toHaveCount(0)
    await send.click()
    await expect(page.getByText('اكتب رقم جوال صحيحًا')).toBeVisible()
    expect(sent).toEqual([])
    await fieldFor(page, 'mobile').fill('0500000001')
    await send.click()
    // The cooldown refused the send: the page repeats the server's wait and holds the button for it.
    await expect(page.getByRole('alert').filter({ hasText: /إعادة الإرسال بعد (?:ثانية واحدة|ثانيتين)/ })).toBeVisible()
    await expect(send).toBeDisabled()
    // The countdown is real and short here: the button frees itself when the server's wait has passed.
    await expect(send).toBeEnabled({ timeout: 8_000 })
    await send.click()
    await expect(page.getByText('رقم الجوال هذا مستخدم في حساب آخر.')).toBeVisible()
    await expect(send).toBeEnabled()
    await send.click()
    const confirm = page.getByRole('button', { name: 'تأكيد الرقم', exact: true })
    await expect(confirm).toBeEnabled()
    await confirm.click()
    await expect(page.getByText('أدخل الأرقام الستة الواردة في الرسالة.')).toBeVisible()
    expect(verified).toEqual([])
    await page.locator('#mobile-code').fill('111111')
    await confirm.click()
    await expect(page.getByText('الرمز غير صحيح. إن كانت صلاحيته انتهت أو حاولت كثيرًا فأرسل رمزًا جديدًا.')).toBeVisible()
    await page.locator('#mobile-code').fill('123 456')
    await confirm.click()
    await expect(page).toHaveURL(/\/projects/)
    expect(sent).toEqual([{ mobile: '+966500000001' }, { mobile: '+966500000001' }, { mobile: '+966500000001' }])
    expect(verified).toEqual([{ code: '111111' }, { code: '123456' }])
  })

  test('the step renders in Arabic RTL, light and dark, and fits a phone', async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 390, height: 844 })
    for (const scheme of ['light', 'dark'] as const) {
      await page.goto('/account/mobile')
      await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
      await expect(fieldFor(page, 'mobile')).toBeVisible()
      await page.evaluate(mode => document.documentElement.classList.toggle('dark', mode === 'dark'), scheme)
      expect(await fitsWidth(page)).toBe(true)
      await page.screenshot({ path: testInfo.outputPath(`account-mobile-${scheme}.png`), fullPage: true })
    }
  })
})
