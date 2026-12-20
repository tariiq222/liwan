import { expect, test } from '@playwright/test'
import { expectNoSecondH1, fitsWidth, hydrated, login, mobileRows, navigateClient, open, RESTRICTED_EMAIL, rows } from './commercial-helpers'

const DRAFT = '00000000-0000-4000-8000-000000000401'
const PUBLISHED = 'cat-1'

test.beforeEach(async ({ page }) => { await login(page) })

test('the releases timeline lists every import with its changes and opens the version record', async ({ page }) => {
  await open(page, '/catalog/releases'); await expectNoSecondH1(page)
  await expect(rows(page)).toHaveCount(3)
  await expect(page.locator('tbody [data-testid="catalog-row"]')).toHaveCount(3)
  await expect(page.locator('tbody [data-testid="catalog-row"]').first()).toHaveAttribute('href', `/catalog/releases/${DRAFT}`)
  await expect(rows(page).first()).toContainText('2026.12')
  await expect(page.locator('tbody [data-testid="catalog-legacy-draft"]')).toHaveCount(1)
  await expect(page.getByTestId('catalog-action')).toHaveCount(0)
  await page.setViewportSize({ width: 390, height: 844 }); await open(page, '/catalog/releases')
  await expect(mobileRows(page)).toHaveCount(3); await expect(page.locator('table')).toBeHidden(); expect(await fitsWidth(page)).toBe(true)
})

test('the releases table fits its card at 1440px, so the last change chip is never clipped', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await open(page, '/catalog/releases')
  const scroller = page.locator('.liwan-table-frame [data-slot="root"]')
  await expect(scroller).toBeVisible()
  // The table's own scroller, not the page: a positive overflow is the clipped inline-end edge the compact columns remove.
  await expect.poll(() => scroller.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
  const chips = page.getByTestId('catalog-diff-chips').first()
  await expect(chips).toBeVisible()
  const clipped = await chips.evaluate((el) => {
    const frame = el.closest('.liwan-table-frame')!.getBoundingClientRect()
    const chip = el.getBoundingClientRect()
    return chip.right > frame.right + 1 || chip.left < frame.left - 1
  })
  expect(clipped).toBe(false)
})

test('a version record is read-only: its applications and changes, with no approve or publish form', async ({ page }) => {
  await open(page, `/catalog/releases/${PUBLISHED}`); await expectNoSecondH1(page)
  await expect(page.locator('[data-template="record"]')).toHaveCount(1)
  await expect(page.getByTestId('catalog-app')).toHaveCount(4)
  await expect(page.getByTestId('catalog-sellable')).toHaveCount(4)
  await expect(page.getByTestId('catalog-changes')).toBeVisible()
  await expect(page.getByTestId('catalog-action')).toHaveCount(0)
  await expect(page.getByTestId('catalog-action-submit')).toHaveCount(0)
  await expect(page.getByTestId('catalog-release-form')).toHaveCount(0)
  await expect(page.getByTestId('catalog-next-step').getByRole('link')).toHaveAttribute('href', '/catalog/guide-prices')
})

test('a draft version record says a new import validates it and offers no action', async ({ page }) => {
  await open(page, `/catalog/releases/${DRAFT}`)
  await expect(page.getByTestId('catalog-legacy-draft')).toBeVisible()
  await expect(page.getByTestId('catalog-action')).toHaveCount(0)
  await expect(page.getByTestId('catalog-action-submit')).toHaveCount(0)
})

test('a read-only account sees the version record but no form to take a step', async ({ page }) => {
  await login(page, RESTRICTED_EMAIL)
  await open(page, `/catalog/releases/${DRAFT}`)
  await expect(page.getByTestId('catalog-legacy-draft')).toBeVisible()
  await expect(page.getByTestId('catalog-action-form')).toHaveCount(0)
})
