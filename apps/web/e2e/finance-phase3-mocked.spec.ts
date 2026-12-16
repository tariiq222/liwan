import { expect, test, type Page } from '@playwright/test'
import { collectBrowserErrors, currentRoute, dialog, heading, MOCK_STACK_ONLY, openPage as open, row, trackRefusedRequests } from './support/mock-pages'
import { login } from './support/tasmim6'
import { FinanceAssetDetailSchema } from '@liwan/contracts'
import { financeAssetsPreviewData } from './finance-assets-ui-preview-data.mjs'

test.skip(process.env.E2E_PROJECT_POPUPS !== '1', MOCK_STACK_ONLY)

// Finance phase 3 (budgets, fixed assets, MIS reports) against the synthetic data of the finance preview modules.
let errors: string[]
let unexpectedErrors: (errors: string[]) => string[]

test.beforeEach(async ({ page }) => {
  await login(page)
  errors = collectBrowserErrors(page)
  unexpectedErrors = value => value
})

test.afterEach(() => {
  expect(unexpectedErrors(errors), 'no unexpected page or console errors').toEqual([])
})

// The unreviewed-statement notice of the income statement and the balance sheet.
const managementNotice = (page: Page) => page.getByTestId('finance-report-management-information')

// The amounts are formatted for the Arabic locale with the currency code after them; only the digits are asserted.
const amount = (digits: string) => new RegExp(digits.replace(/[.,]/g, '\\$&'))

// Opens the create panel from the list's create button; it carries the list location as returnTo, which closing restores.
async function createPanelReturnsToList(page: Page, { list, createTestId, panelTitle, listTitle }: { list: string; createTestId: string; panelTitle: string; listTitle: string }) {
  await open(page, list, listTitle)
  await page.getByTestId(createTestId).click()
  await expect(page).toHaveURL(/\/new\?returnTo=/)
  await expect(dialog(page).getByRole('heading', { name: panelTitle, exact: true })).toBeVisible()
  await dialog(page).getByRole('button', { name: 'إغلاق' }).click()
  await expect(dialog(page)).toHaveCount(0)
  expect(currentRoute(page)).toBe(list)
  await expect(heading(page, listTitle)).toBeVisible()
}

test.describe('budgets', () => {
  test('the list shows every mock budget and its state', async ({ page }) => {
    await open(page, '/finance/budgets', 'الميزانيات')
    await expect(row(page, /ميزانية 2026 التشغيلية.*6 بنود.*معتمدة/)).toBeVisible()
    await expect(row(page, /ميزانية فرع جدة 2027.*مسودة/)).toBeVisible()
    await expect(row(page, /ميزانية مشروع التوسع.*ملغاة/)).toBeVisible()
    await expect(page.getByText('عرض 6 من 6 ميزانيات')).toBeVisible()
  })

  test('the state filter in the URL narrows the list', async ({ page }) => {
    await open(page, '/finance/budgets?state=draft', 'الميزانيات')
    await expect(page.getByText('عرض 2 من ميزانيتين')).toBeVisible()
    await expect(row(page, /ميزانية التسويق 2027/)).toBeVisible()
    await expect(row(page, /ميزانية 2026 التشغيلية/)).toHaveCount(0)
  })

  test('a row opens the budget record, which also opens by direct link, with its variance and report link', async ({ page }) => {
    await open(page, '/finance/budgets', 'الميزانيات')
    await row(page, /ميزانية الربع الرابع 2026/).getByText('ميزانية الربع الرابع 2026').click()
    await expect(page).toHaveURL(/\/finance\/budgets\/2/)
    await expect(heading(page, 'ميزانية الربع الرابع 2026')).toBeVisible()
    await open(page, '/finance/budgets/1', 'ميزانية 2026 التشغيلية')
    await expect(row(page, /رواتب الموظفين.*مدين.*540,000\.00/)).toBeVisible()
    await expect(row(page, /الكهرباء والاتصالات.*36,000\.00.*41,200\.00.*-5,200\.00.*غير مناسب/)).toBeVisible()
    await expect(page.getByRole('link', { name: 'فتح التقرير' })).toHaveAttribute('href', '/finance/reports/budget-vs-actual?budget_id=1')
  })

  test('the create panel opens over the list and closing it returns to the filtered list', async ({ page }) => {
    await createPanelReturnsToList(page, { list: '/finance/budgets?state=draft', createTestId: 'finance-budget-new', panelTitle: 'ميزانية جديدة', listTitle: 'الميزانيات' })
    await expect(page.getByText('عرض 2 من ميزانيتين')).toBeVisible()
  })
})

test.describe('fixed assets', () => {
  const fixture = (id: number) => {
    const path = `/api/v1/finance/assets/${id}`
    return FinanceAssetDetailSchema.parse(financeAssetsPreviewData(path, new URL(`http://mock${path}`)))
  }

  test('the list shows every mock asset with its state and residual value', async ({ page }) => {
    await open(page, '/finance/assets', 'الأصول الثابتة')
    await expect(row(page, /AST-001.*لابتوبات الإدارة.*12,000\.00.*8,333\.37.*قيد التشغيل/)).toBeVisible()
    await expect(row(page, /AST-004.*كراسي مكتبية.*مسودة/)).toBeVisible()
    await expect(row(page, /AST-007.*طابعات الطابق الأول.*مستبعد/)).toBeVisible()
    await expect(page.getByText('عرض 8 من 8 أصول')).toBeVisible()
  })

  test('the state filter in the URL narrows the list', async ({ page }) => {
    await open(page, '/finance/assets?state=draft', 'الأصول الثابتة')
    await expect(row(page, /AST-004/)).toBeVisible()
    await expect(row(page, /AST-006/)).toBeVisible()
    await expect(row(page, /AST-001/)).toHaveCount(0)
  })

  test('a row opens the asset record, which also opens by direct link, with its depreciation board', async ({ page }) => {
    await open(page, '/finance/assets', 'الأصول الثابتة')
    await row(page, /AST-003/).getByText('طاولات الاجتماعات').click()
    await expect(page).toHaveURL(/\/finance\/assets\/3/)
    await expect(heading(page, 'طاولات الاجتماعات')).toBeVisible()
    await open(page, '/finance/assets/1', 'لابتوبات الإدارة')
    await expect(page.getByText('عشرة أجهزة لفريق الإدارة.')).toBeVisible()
    await expect(page.getByRole('table', { name: 'جدول الإهلاك' })).toBeVisible()
    await expect(row(page, /2025-11-01.*اقتناء.*12,000\.00/)).toBeVisible()
    await expect(row(page, /2025-12-01.*إهلاك.*333\.33.*MISC\/2025\/1002/)).toBeVisible()
  })

  test('the create panel opens over the list and closing it returns to the filtered list', async ({ page }) => {
    await createPanelReturnsToList(page, { list: '/finance/assets?state=draft', createTestId: 'finance-asset-new', panelTitle: 'أصل جديد', listTitle: 'الأصول الثابتة' })
    await expect(row(page, /AST-004/)).toBeVisible()
  })

  test('correction is a refreshable page and saves only changed estimates with a reason', async ({ page }) => {
    let asset = fixture(1)
    const requests: unknown[] = []
    await page.route('**/api/v1/finance/assets/1', route => route.fulfill({ json: asset }))
    await page.route('**/api/v1/finance/assets/1/correct', async route => {
      expect(route.request().headers()['idempotency-key']).toBeTruthy()
      const body = route.request().postDataJSON()
      requests.push(body)
      asset = { ...asset, name: body.name, salvage_value: body.salvage_value, method_number: body.method_number }
      await route.fulfill({ json: asset })
    })
    const list = '/finance/assets?state=open'
    await open(page, list, 'الأصول الثابتة')
    await row(page, /AST-001/).getByText(asset.name).click()
    await page.getByTestId('finance-asset-correct').click()
    await expect(page).toHaveURL(/\/finance\/assets\/1\/correct\?listOrigin=/)
    await page.reload()
    await expect(heading(page, 'تصحيح الأصل')).toBeVisible()
    await expect(dialog(page)).toHaveCount(0)
    const fixed = page.getByTestId('finance-asset-correct-fixed')
    await expect(fixed).toContainText('12,000.00')
    await expect(fixed.locator('input')).toHaveCount(0)
    const name = page.locator('#finance-asset-correct-name')
    await name.fill('أجهزة الإدارة - مصحح')
    await page.getByTestId('finance-asset-correct-form').getByRole('link', { name: 'إلغاء' }).click()
    const guard = page.getByTestId('unsaved-changes-dialog')
    await expect(guard).toBeVisible()
    await guard.getByRole('button', { name: 'البقاء في الصفحة' }).click()
    await expect(name).toHaveValue('أجهزة الإدارة - مصحح')
    await page.locator('#finance-asset-correct-salvage').fill('100')
    await page.locator('#finance-asset-correct-duration').fill('4')
    await page.getByTestId('finance-asset-correct-submit').click()
    await expect(page.getByText('أدخل سبب تغيير تقدير الإهلاك.')).toBeVisible()
    expect(requests).toEqual([])
    await page.locator('#finance-asset-correct-reason').fill('تحديث التقدير')
    await page.getByTestId('finance-asset-correct-submit').click()
    await expect(heading(page, 'أجهزة الإدارة - مصحح')).toBeVisible()
    expect(requests).toEqual([{ name: 'أجهزة الإدارة - مصحح', salvage_value: 100, method_number: 4, reason: 'تحديث التقدير' }])
    await expect(row(page, /2025-12-01.*إهلاك.*333\.33.*MISC\/2025\/1002/)).toBeVisible()
    await page.keyboard.press('Escape')
    await expect.poll(() => currentRoute(page)).toBe(list)
  })

  test('resets a running asset without posted depreciation using an inline confirmation', async ({ page }) => {
    let asset = fixture(8)
    const path = `/finance/assets/${asset.id}`
    // The initial SSR fetch reads the preview fixture. Intercept only the browser's mutation and follow-up fetch.
    await page.route(`**/api/v1${path}`, route => route.fulfill({ json: asset }))
    await page.route(`**/api/v1${path}/reset-to-draft`, async route => {
      expect(route.request().postDataJSON()).toEqual({})
      asset = { ...asset, state: 'draft', lines: asset.lines.filter(line => line.type === 'create').map(line => ({ ...line, posted: false })), allowed_actions: ['edit', 'validate', 'delete'] }
      await route.fulfill({ json: asset })
    })
    await open(page, path, asset.name)
    const reset = page.getByRole('button', { name: `إعادة إلى المسودة: إجراءات ${asset.name}` })
    await expect(reset).toBeEnabled()
    await expect(row(page, /2026-10-25.*إهلاك/)).toBeVisible()
    await reset.click()
    const confirm = page.getByTestId('finance-asset-reset-confirm')
    await expect(confirm).toBeVisible()
    await expect(dialog(page)).toHaveCount(0)
    await confirm.getByTestId('inline-confirm-action').click()
    await expect(page.getByTestId('finance-asset-state')).toContainText('مسودة')
    await expect(page.getByTestId('finance-asset-edit')).toBeEnabled()
    await expect(page.getByTestId('finance-asset-correct')).toHaveCount(0)
    await expect(row(page, /2026-10-25.*إهلاك/)).toHaveCount(0)
  })

  test('reverses only the latest posted line, showing a locked-date refusal inline', async ({ page }) => {
    let asset = fixture(2)
    const last = asset.lines.filter(line => line.type === 'depreciate' && line.posted).at(-1)!
    const path = `/api/v1/finance/assets/2/lines/${last.id}/reverse`
    unexpectedErrors = trackRefusedRequests(page, path)
    let tries = 0
    await page.route('**/api/v1/finance/assets/2', route => route.fulfill({ json: asset }))
    await page.route(`**${path}`, async route => {
      expect(route.request().headers()['idempotency-key']).toBeTruthy()
      expect(route.request().postDataJSON()).toEqual({ reason: 'عكس القيد' })
      if (++tries === 1) return route.fulfill({ status: 422, json: { code: 'period_locked', message: 'Locked', field: 'date' } })
      asset = { ...asset, state: 'open', lines: asset.lines.map(line => line.id === last.id ? { ...line, posted: false, entry: null } : line), allowed_actions: ['correct', 'dispose', 'reverse_last_depreciation'], blocked_actions: [{ action: 'reset_to_draft', reason: 'has_posted_depreciation' }] }
      await route.fulfill({ json: asset })
    })
    await open(page, '/finance/assets/2', asset.name)
    const trigger = page.getByTestId('finance-asset-reverse')
    await expect(trigger).toHaveCount(1)
    await expect(trigger.locator('xpath=ancestor::tr')).toContainText(last.date)
    await trigger.click()
    const confirm = page.getByTestId('finance-asset-reverse-confirm')
    await expect(dialog(page)).toHaveCount(0)
    await confirm.locator('#finance-asset-reverse-reason').fill('عكس القيد')
    await confirm.getByTestId('inline-confirm-action').click()
    await expect(confirm.getByText('الفترة المحاسبية مقفلة لهذا التاريخ.')).toBeVisible()
    await confirm.getByTestId('inline-confirm-action').click()
    await expect(confirm).toHaveCount(0)
    await expect(page.getByTestId('finance-asset-state')).toContainText('قيد التشغيل')
    await expect(row(page, new RegExp(last.date))).toContainText('غير مرحَّل')
    await expect(page.getByTestId('finance-blocked-notice')).toContainText('لا يمكن إعادة الأصل إلى المسودة ما دام له إهلاك مرحّل.')
    await expect(trigger.locator('xpath=ancestor::tr')).not.toContainText(last.date)
  })

  test('leaves the latest reversal disabled when the original period is locked', async ({ page }) => {
    await open(page, '/finance/assets/3', 'طاولات الاجتماعات')
    await expect(page.getByTestId('finance-asset-reverse')).toBeDisabled()
    await expect(page.getByTestId('finance-blocked-notice')).toContainText('الفترة المحاسبية لهذا المستند مقفلة.')
  })
})

test.describe('reports', () => {
  test('the income statement renders its server totals and lines', async ({ page }) => {
    await open(page, '/finance/reports/profit-loss', 'قائمة الدخل')
    await expect(managementNotice(page)).toContainText('معلومات إدارية غير مراجعة')
    const kpis = page.getByTestId('finance-report-kpis')
    await expect(kpis).toContainText('الإيرادات')
    await expect(kpis).toContainText(amount('480,000.00'))
    await expect(kpis).toContainText(amount('270,000.00'))
    await expect(kpis).toContainText(amount('140,000.00'))
    await expect(row(page, /^الإيرادات.*480,000\.00/)).toBeVisible()
    await expect(row(page, /^تكلفة الإيرادات.*210,000\.00/)).toBeVisible()
    await expect(row(page, /^مجمل الربح.*270,000\.00/)).toBeVisible()
    await expect(row(page, /^الربح التشغيلي.*135,000\.00/)).toBeVisible()
    await expect(row(page, /^صافي الربح.*140,000\.00/)).toBeVisible()
  })

  test('the balance sheet renders its totals and balances to zero', async ({ page }) => {
    await open(page, '/finance/reports/balance-sheet?date_to=2026-06-30', 'الميزانية العمومية')
    await expect(managementNotice(page)).toContainText('معلومات إدارية غير مراجعة')
    await expect(page.getByText(/2026-06-30/).first()).toBeVisible()
    const kpis = page.getByTestId('finance-report-kpis')
    await expect(kpis).toContainText(amount('455,000.00'))
    await expect(kpis).toContainText(amount('142,000.00'))
    await expect(kpis).toContainText(amount('313,000.00'))
    await expect(row(page, /^إجمالي الأصول.*455,000\.00/)).toBeVisible()
    await expect(row(page, /^إجمالي الالتزامات.*142,000\.00/)).toBeVisible()
    await expect(row(page, /^إجمالي حقوق الملكية.*313,000\.00/)).toBeVisible()
    await expect(row(page, /^الفرق.*0\.00/)).toBeVisible()
  })

  test('the zakat base renders its base, rate, amount due and the review notice', async ({ page }) => {
    await open(page, '/finance/reports/zakat-base', 'وعاء الزكاة')
    const kpis = page.getByTestId('finance-report-kpis')
    await expect(kpis).toContainText(amount('327,000.00'))
    await expect(kpis).toContainText(amount('8,429.01'))
    await expect(kpis).toContainText(amount('2.58'))
    await expect(row(page, /^إجمالي الإضافات.*497,000\.00/)).toBeVisible()
    await expect(row(page, /^إجمالي الحسومات.*170,000\.00/)).toBeVisible()
    await expect(page.getByText('الحساب مبسّط ولا يغني عن مراجعة محاسب قانوني سعودي قبل الاعتماد عليه.')).toBeVisible()
    await expect(managementNotice(page)).toHaveCount(0)
  })

  test('the budget report asks for a budget, then renders its totals and variance lines', async ({ page }) => {
    await open(page, '/finance/reports/budget-vs-actual', 'الميزانية مقابل الفعلي')
    await expect(page.getByText('تُعرض المقارنة بعد اختيار الميزانية.')).toBeVisible()
    await open(page, '/finance/reports/budget-vs-actual?budget_id=1', 'الميزانية مقابل الفعلي')
    const kpis = page.getByTestId('finance-report-kpis')
    await expect(kpis).toContainText(amount('747,700.00'))
    await expect(kpis).toContainText(amount('2,352,000.00'))
    await expect(kpis).toContainText(amount('1,604,300.00'))
    await expect(row(page, /رواتب الموظفين.*540,000\.00.*495,000\.00.*45,000\.00.*مناسب/)).toBeVisible()
    await expect(row(page, /مبيعات المنتجات.*1,800,000\.00.*1,650,000\.00.*غير مناسب/)).toBeVisible()
  })
})
