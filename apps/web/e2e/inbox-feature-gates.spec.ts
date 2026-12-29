import { test, expect, type Page } from '@playwright/test'

// A tenant that switched a Customer Messages sub-feature off must not be offered an entry its server refuses. The mock
// closes the named key for the request through the `mock_feature_off` cookie (apps/web/e2e/mock-capabilities.mjs); the
// addon's own 403 `feature_not_included` refusals are covered by liwan_inbox's Odoo tests.
async function signIn(page: Page, featuresOff: string) {
  await page.goto('/login', { waitUntil: 'domcontentloaded' })
  await page.context().addCookies([{ name: 'mock_feature_off', value: featuresOff, url: new URL(page.url()).origin }])
  expect((await page.request.post('/api/auth/login', { data: { login: 'admin', password: 'admin' } })).status()).toBe(200)
}

async function open(page: Page, path: string) {
  await page.goto(path, { waitUntil: 'domcontentloaded' })
  await expect(page.getByTestId('global-search-trigger')).toBeEnabled({ timeout: 30_000 })
}

test('with the features on, the automation editor and templates entry are offered', async ({ page }) => {
  // The positive control: the absence assertions below are only meaningful when the entries exist with the features on.
  expect((await page.request.post('/api/auth/login', { data: { login: 'admin', password: 'admin' } })).status()).toBe(200)
  await open(page, '/inbox/rules?node=hours')
  await expect(page.getByTestId('inbox-board-panel')).toBeVisible()
  await open(page, '/settings/apps/inbox/channels/1')
  await expect(page.getByTestId('inbox-channel-templates')).toBeVisible()
})

test('automation off: its entries disappear and company hours stay for the other modules', async ({ page }) => {
  await signIn(page, 'inbox.automation')
  await open(page, '/settings/apps/inbox?tab=replies')
  // Company working hours are base data while campaigns or the team module reads them.
  await expect(page.getByTestId('inbox-working-hours-row')).toBeVisible()
  await expect(page.getByRole('link', { name: 'الرسائل الآلية' })).toHaveCount(0)
  await open(page, '/inbox')
  // The auto-reply board stays for the steps of the other modules.
  await expect(page.getByRole('link', { name: 'الرد الآلي', exact: true }).first()).toBeVisible()
  await open(page, '/inbox/rules?node=hours')
  await expect(page.getByTestId('inbox-board-panel')).toBeVisible()
})

test('automation, campaigns and team off: company hours are closed', async ({ page }) => {
  await signIn(page, 'inbox.automation,inbox.campaigns,inbox.team')
  await open(page, '/settings/apps/inbox?tab=replies')
  await expect(page.getByTestId('inbox-settings')).toBeVisible()
  await expect(page.getByTestId('inbox-working-hours-row')).toHaveCount(0)
  // The board stays open for its other steps and draws no working hours, so the link opens no editor.
  await open(page, '/inbox/rules?node=hours')
  await expect(page.getByTestId('inbox-board')).toBeVisible({ timeout: 30_000 })
  await expect(page.getByTestId('inbox-board-hours')).toHaveCount(0)
  await expect(page.getByTestId('inbox-board-panel')).toHaveCount(0)
})

test('WhatsApp off: no templates entry or tab', async ({ page }) => {
  await signIn(page, 'inbox.whatsapp')
  await open(page, '/settings/apps/inbox/channels/1')
  // The channel stays open for its name and department; its module being off, it offers no connection test.
  await expect(page.getByTestId('inbox-channel-edit-name')).toBeVisible()
  await expect(page.getByTestId('inbox-channel-test')).toHaveCount(0)
  await expect(page.getByTestId('inbox-channel-templates')).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'القوالب' })).toHaveCount(0)
})

test('forms off: the channel offers no forms entry', async ({ page }) => {
  await signIn(page, 'inbox.flows')
  await open(page, '/settings/apps/inbox/channels/1')
  await expect(page.getByTestId('inbox-channel-test')).toBeVisible()
  await expect(page.getByTestId('inbox-channel-flows')).toHaveCount(0)
})

test('WhatsApp off: the new channel form offers TikTok only, with no number field', async ({ page }) => {
  await signIn(page, 'inbox.whatsapp')
  await open(page, '/settings/apps/inbox/channels/new')
  await expect(page.getByTestId('inbox-tiktok-notice')).toBeVisible()
  await expect(page.getByTestId('inbox-channel-phone-id')).toHaveCount(0)
})

test('TikTok off: the new channel form offers WhatsApp only', async ({ page }) => {
  await signIn(page, 'inbox.tiktok')
  await open(page, '/settings/apps/inbox/channels/new')
  await expect(page.getByTestId('inbox-channel-phone-id')).toBeVisible()
  await expect(page.getByTestId('inbox-channel-kind')).toBeDisabled()
  await expect(page.getByTestId('inbox-tiktok-notice')).toHaveCount(0)
})

test('with WhatsApp on, the new channel form offers both kinds', async ({ page }) => {
  expect((await page.request.post('/api/auth/login', { data: { login: 'admin', password: 'admin' } })).status()).toBe(200)
  await open(page, '/settings/apps/inbox/channels/new')
  await expect(page.getByTestId('inbox-channel-phone-id')).toBeVisible()
})

test('campaigns off: no campaign navigation entry', async ({ page }) => {
  await signIn(page, 'inbox.campaigns')
  await open(page, '/inbox')
  await expect(page.getByTestId('inbox-list')).toBeVisible()
  await expect(page.getByRole('link', { name: 'الحملات' })).toHaveCount(0)
})

test('each WhatsApp number selects its provider and clears stale account identifiers', async ({ page }) => {
  expect((await page.request.post('/api/auth/login', { data: { login: 'admin', password: 'admin' } })).status()).toBe(200)
  await open(page, '/settings/apps/inbox/channels/new')
  const provider = page.getByTestId('inbox-channel-provider')
  const phone = page.getByTestId('inbox-channel-phone-id')
  const account = page.getByTestId('inbox-channel-connection')
  await expect(provider).toContainText('Meta')
  await expect(account).toContainText('متجر الورد')
  await phone.fill('1029384756')
  await provider.click()
  await page.getByRole('option', { name: 'Twilio' }).click()
  await expect(phone).toHaveValue('')
  await expect(account).toContainText('Twilio')
  await phone.fill('+966500000001')
  await page.getByTestId('inbox-channel-meta-connection').click()
  await page.getByRole('option', { name: 'متجر الورد' }).click()
  await page.getByTestId('inbox-channel-meta-phone-id').fill('1234567890')
  await provider.click()
  await page.getByRole('option', { name: /Meta/ }).click()
  await expect(phone).toHaveValue('')
  await expect(account).toContainText('متجر الورد')
  await expect(page.getByTestId('inbox-channel-meta-connection')).toHaveCount(0)
  await provider.click()
  await page.getByRole('option', { name: 'Twilio' }).click()
  await expect(page.getByTestId('inbox-channel-meta-phone-id')).toHaveCount(0)
  await page.getByTestId('inbox-channel-name').fill('واتساب المبيعات')
  await phone.fill('+966500000001')
  const sent = page.waitForRequest(request => request.method() === 'POST' && new URL(request.url()).pathname === '/api/v1/inbox/channels')
  await page.getByTestId('inbox-channel-submit').click()
  expect((await sent).postDataJSON()).toEqual({
    kind: 'whatsapp', name: 'واتساب المبيعات', connection_id: 3, phone_number_id: '+966500000001', department_id: null,
  })
  await expect(page.getByTestId('inbox-twilio-webhook')).toContainText('/api/v1/inbox/hooks/whatsapp')
  await page.reload()
  await expect(page.getByTestId('inbox-twilio-webhook')).toBeVisible()
  await open(page, '/settings/apps/inbox/channels/1')
  await expect(page.getByTestId('inbox-channel-test')).toBeVisible()
  await expect(page.getByTestId('inbox-twilio-webhook')).toHaveCount(0)
})
