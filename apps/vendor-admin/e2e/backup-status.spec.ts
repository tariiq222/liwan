import { expect, test } from '@playwright/test'
import { fitsWidth, login, open, RESTRICTED_EMAIL } from './commercial-helpers'

test('the vendor sidebar opens the RTL backup console and workspace operations', async ({ page }) => {
  await login(page)
  await open(page, '/overview')
  await page.getByRole('link', { name: 'حالة النسخ الاحتياطي' }).click()
  await expect(page).toHaveURL(/\/backup-status$/)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('حالة النسخ الاحتياطي')
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  const table = page.getByRole('table', { name: 'حالة النسخ الاحتياطي' })
  await expect(table.getByText('قاعدة لوحة التحكم')).toBeVisible()
  await expect(table.getByRole('columnheader', { name: 'المراقبة المستقلة' })).toBeVisible()
  await expect(table.getByText('النسخة حديثة وفق الفحص')).toBeVisible()
  await expect(table.getByText('نسخة يدوية محلية')).toBeVisible()
  await expect(table.getByText('فشلت التجربة')).toBeVisible()
  await expect(table.getByRole('link', { name: 'مساحة النسخ التجريبية' })).toHaveAttribute('href', '/tenants/00000000-0000-4000-8000-0000000000ba?tab=operations')
  expect(await fitsWidth(page)).toBe(true)
})

test('a vendor reader sees incomplete workspace coverage without the control database on mobile', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await login(page, RESTRICTED_EMAIL)
  await open(page, '/backup-status')
  await expect(page.locator('li[data-shortcut-row]').getByText('التغطية غير مكتملة')).toBeVisible()
  await expect(page.locator('li[data-shortcut-row]').getByText('المصدر خارج تغطية المراقبة')).toBeVisible()
  await expect(page.getByText('قاعدة لوحة التحكم')).toHaveCount(0)
  expect(await fitsWidth(page)).toBe(true)
})
