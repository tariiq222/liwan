import { expect, test } from '@playwright/test'
import { expectNoSecondH1, fitsWidth, login, mobileRows, open, rows } from './commercial-helpers'
test.beforeEach(async ({ page }) => { await login(page) })

test('the operations list keeps source, keyboard navigation and the return target', async ({ page }) => {
 await open(page,'/operations?source=all'); await expectNoSecondH1(page); await expect(rows(page)).toHaveCount(3)
 await expect(page.getByTestId('operation-row').first()).toHaveAttribute('href',/source=shared/)
 await page.getByRole('heading',{level:1}).click(); await page.keyboard.press('j'); await page.keyboard.press('Enter')
 await expect(page).toHaveURL(/op-1.*source=shared/); await expectNoSecondH1(page)
 await expect(page.locator('form')).toHaveCount(0)
 let refreshCalls=0; page.on('request',r=>{if(r.url().includes('/api/vendor/v1/operations/op-1')) refreshCalls++})
 await page.getByRole('button',{name:'تحديث',exact:true}).click(); await expect.poll(()=>refreshCalls).toBeGreaterThan(0)
 await page.locator('[data-slot="page-header"] a').first().click(); await expect(page).toHaveURL(/source=all/)
 await open(page,'/operations/op-2?source=legacy'); await expect(page.locator('form')).toHaveCount(1)
})
test('the workspace filter is URL-backed and restarts at the first page; rows name the workspace', async ({ page }) => {
 await open(page,'/operations?page=2'); await expect(page.getByTestId('operation-target').first()).toContainText('نسخة')
 await expect(page.getByRole('region',{name:'البحث والفلاتر'})).toBeVisible(); await page.getByRole('button',{name:'نسخة العميل'}).click(); await page.getByPlaceholder('ابحث عن مساحة عمل').fill('بيتا'); await page.getByRole('option',{name:'نسخة بيتا'}).click()
 await expect.poll(()=>new URL(page.url()).searchParams.get('tenant_id')).toBe('tenant-2'); expect(new URL(page.url()).searchParams.has('page')).toBe(false)
 await expect(rows(page)).toHaveCount(1); await expect(page.getByTestId('operations-result-count')).toBeVisible()
})
test('a workspace filter opened from a link names the chosen workspace without searching', async ({ page }) => {
 await open(page,'/operations?tenant_id=tenant-2'); await expect(page.getByRole('button',{name:'نسخة العميل'})).toContainText('نسخة بيتا')
})
test('a workspace without a customer is operated from the list narrowed to it; an owned one is not', async ({ page }) => {
 await open(page,'/operations?tenant_id=tenant-unowned')
 await expect(page.locator('[data-slot="properties-panel"]').filter({ hasText: 'target-tenant-unowned' })).toBeVisible()
 await expect(page.getByTestId('operations-danger-zone')).toBeVisible()
 await expect(page.getByRole('button',{name:'تعطيل العمليات'})).toBeVisible()
 await open(page,'/operations?tenant_id=tenant-1'); await expect(page.getByTestId('unowned-workspace')).toHaveCount(0)
})
test('on a 390px phone operations fit without losing mobile rows', async ({ page }) => {
 await page.setViewportSize({width:390,height:844})
 await open(page,'/operations'); await expect(mobileRows(page)).not.toHaveCount(0); expect(await fitsWidth(page)).toBe(true)
})
