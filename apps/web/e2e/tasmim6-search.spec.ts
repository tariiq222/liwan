import { expect, test } from '@playwright/test'
import { fitsWidth, loginAdmin, openShell } from './support/tasmim6d'

// Plan 6d: /search on SharedRecordPage (isolated mock stack).
test.describe('Plan 6d: the search page', () => {
  test.beforeEach(async ({ page }) => { await loginAdmin(page) })

  test.describe('desktop', () => {
    test.use({ viewport: { width: 1440, height: 900 } })

    test('is the record template: one h1, the unfocused input and a back link', async ({ page }) => {
      await openShell(page, '/search?returnTo=/projects')
      await expect(page.getByRole('heading', { level: 1 })).toHaveText('بحث')
      await expect(page.locator('[data-template="record"]')).toHaveCount(1)
      await expect(page.getByTestId('search-page')).toBeVisible()
      await expect(page.locator('#navigation-search')).not.toBeFocused()
      await expect(page.locator('[data-shortcut-search]')).toHaveCount(1)
      await expect(page.getByRole('link', { name: 'رجوع' }).first()).toHaveAttribute('href', /\/projects/)
    })

    test('a slash focuses the field', async ({ page }) => {
      await openShell(page, '/search')
      await page.keyboard.press('/')
      await expect(page.locator('#navigation-search')).toBeFocused()
    })

    test('typing filters the navigation group and keeps q in the URL', async ({ page }) => {
      await openShell(page, '/search')
      await page.locator('#navigation-search').fill('مشاريع')
      await expect(page).toHaveURL(/q=/)
      const group = page.getByRole('heading', { level: 2 }).first()
      await expect(group).toBeVisible()
      await expect(page.locator('main a[href^="/projects"]').first()).toBeVisible()
    })

    test('minimal project suggestions fold Arabic and paginate the matching fixture records', async ({ page }) => {
      const options = async (q: string, limit: number, offset: number) => {
        const query = new URLSearchParams({ minimal: '1', q, limit: String(limit), offset: String(offset), sort: 'name' })
        const response = await page.request.get(`/api/v1/projects?${query}`)
        expect(response.status()).toBe(200)
        return await response.json() as Array<{ id: number; name: string }>
      }
      const arabic = await options('الفا', 21, 0)
      expect(arabic).toEqual([{ id: 1, name: 'مشروع ألفا' }])
      expect(await options('أَلْفَا', 21, 0)).toEqual(arabic)
      const all = await options('مشروع', 21, 0)
      expect(all.length).toBeGreaterThanOrEqual(3)
      expect(await options('مشروع', 1, 1)).toEqual(all.slice(1, 2))
      expect(await options('مشروع', 1, all.length)).toEqual([])
    })

    test('a term nothing matches shows the shared empty state', async ({ page }) => {
      const response = await page.request.get('/api/v1/projects?minimal=1&q=zzzzqqqq&limit=21&offset=0&sort=name')
      expect(response.status()).toBe(200)
      expect(await response.json()).toEqual([])
      await openShell(page, '/search?q=zzzzqqqq')
      await expect(page.locator('[role="status"]', { hasText: 'لا نتائج' })).toBeVisible()
    })
  })

  test.describe('phone', () => {
    test.use({ viewport: { width: 390, height: 844 } })
    test('on a 390px phone the page fits the width', async ({ page }) => {
      await openShell(page, '/search?q=%D9%85')
      await expect(page.locator('#navigation-search')).toBeVisible()
      expect(await fitsWidth(page)).toBe(true)
    })
  })
})
