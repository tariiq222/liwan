import { test, expect, type Page } from '@playwright/test'

// The auto-reply board (/inbox/rules) on the shared mock: a step is edited in its docked panel, the address holds the open
// step, and a switched-off module takes its steps with it. The server rules are covered by liwan_inbox's Odoo tests.
async function open(page: Page, path: string) {
  await page.goto(path, { waitUntil: 'domcontentloaded' })
  await expect(page.getByTestId('inbox-board-channel')).toBeEnabled({ timeout: 30_000 })
}

/** The rule groups in the order they are drawn, which is the order they are tried. */
const ruleGroups = (page: Page) => page.locator('[data-node-id^="rule-"]').evaluateAll(nodes => nodes.map(node => node.getAttribute('data-node-id')))

test.beforeEach(async ({ page }) => {
  expect((await page.request.post('/api/auth/login', { data: { login: 'admin', password: 'admin' } })).status()).toBe(200)
  expect((await page.request.post('/api/v1/__mock/reset-inbox', { data: {} })).status()).toBe(200)
})

test('edits a rule in the panel and sees the group change', async ({ page }) => {
  await open(page, '/inbox/rules?node=rule-1.when')
  await page.getByTestId('inbox-rule-name').fill('حجز عاجل')
  await page.getByTestId('inbox-board-panel-save').click()
  await expect(page.getByTestId('inbox-board-rule-1')).toContainText('حجز عاجل')
})

test('reorders by the panel\'s move actions and keeps the order after reload', async ({ page }) => {
  await open(page, '/inbox/rules?node=rule-1.after')
  await expect.poll(() => ruleGroups(page)).toEqual(['rule-1', 'rule-2'])
  await page.getByTestId('inbox-rule-down').click()
  await expect.poll(() => ruleGroups(page)).toEqual(['rule-2', 'rule-1'])
  await page.reload()
  await expect.poll(() => ruleGroups(page)).toEqual(['rule-2', 'rule-1'])
})

test('runs the tester and lights the matched path', async ({ page }) => {
  await open(page, '/inbox/rules')
  await page.getByTestId('inbox-rule-test-text').fill('أريد حجز موعد')
  await page.getByTestId('inbox-rule-test-run').click()
  await expect(page.getByTestId('inbox-rule-test-rules')).toContainText('حجز موعد')
  await expect(page.locator('[data-node-id="rule-1"]')).toHaveAttribute('data-highlighted', 'true')
  await expect(page.locator('[data-node-id="rule-2"]')).toHaveAttribute('data-dimmed', 'true')
})

test('a direct link to ?node=hours opens the hours panel, and Back closes it', async ({ page }) => {
  await open(page, '/inbox/rules')
  await open(page, '/inbox/rules?node=hours')
  await expect(page.getByTestId('inbox-board-panel')).toBeVisible()
  await page.goBack()
  await expect(page).toHaveURL(/\/inbox\/rules$/)
  await expect(page.getByTestId('inbox-board-panel')).toHaveCount(0)
})

test('with inbox.automation off the board opens without rule groups, tester or message nodes', async ({ page }) => {
  await page.goto('/login', { waitUntil: 'domcontentloaded' })
  await page.context().addCookies([{ name: 'mock_feature_off', value: 'inbox.automation', url: new URL(page.url()).origin }])
  await open(page, '/inbox/rules')
  // The positive control: the board is drawn, with the steps of the other modules.
  await expect(page.getByTestId('inbox-board-general')).toBeVisible()
  await expect(page.locator('[data-node-id^="rule"]')).toHaveCount(0)
  await expect(page.getByTestId('inbox-rule-test')).toHaveCount(0)
  for (const message of ['welcome', 'away']) await expect(page.locator(`[data-flow-stop="${message}"]`)).toHaveCount(0)
  for (const step of ['alert', 'survey']) await expect(page.locator(`[data-node-id="${step}"]`)).toHaveCount(0)
})

test('at 390px the board is one column and the panel is full width', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await open(page, '/inbox/rules')
  await expect(page.locator('[data-node-id="rule-1"]')).toBeVisible()
  // One column: every step has the same centre line.
  await expect.poll(() => page.locator('[data-slot="flow-node"]').evaluateAll(nodes => new Set(nodes.map((node) => {
    const box = node.getBoundingClientRect()
    return Math.round((box.left + box.right) / 2)
  })).size)).toBe(1)
  await open(page, '/inbox/rules?node=hours')
  const panel = await page.locator('[data-slot="flow-panel"]').boundingBox()
  const stage = await page.locator('.liwan-flow-stage').boundingBox()
  expect(Math.abs(panel!.width - stage!.width)).toBeLessThanOrEqual(2)
})
