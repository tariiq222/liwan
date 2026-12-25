import { expect, test } from '@playwright/test'
import { collectBrowserErrors, MOCK_STACK_ONLY } from './support/mock-pages'
import { login, open } from './support/tasmim6'

test.skip(process.env.E2E_PROJECT_POPUPS !== '1', MOCK_STACK_ONLY)

// The finance screens PR #8 added, each opened in Arabic (RTL) and English (LTR) against the synthetic finance data: the page
// shows its h1, raises no page or console error and keeps the direction of its language. Issue #19 asks for this proof;
// docs/verification/2026-10-31-finance-pr8.md records what was run.
const SCREENS: { screen: string; path: string; testId?: string }[] = [
  { screen: 'ledger settings: accounts', path: '/settings/apps/finance/accounts' },
  { screen: 'ledger settings: asset files', path: '/settings/apps/finance/asset-profiles' },
  { screen: 'payments list', path: '/finance/payments' },
  { screen: 'payment create (standalone)', path: '/finance/payments/new' },
  { screen: 'bank statements', path: '/finance/bank/statements' },
  { screen: 'bank statement create', path: '/finance/bank/statements/new' },
  { screen: 'bank statement import', path: '/finance/bank/statements/new?kind=import', testId: 'finance-bank-import-form' },
  { screen: 'bank statement lines (auto-match, undo, correct, delete)', path: '/finance/bank/statements/1' },
  { screen: 'asset record (disposal)', path: '/finance/assets/1' },
  { screen: 'cash-flow report', path: '/finance/reports/cash-flow' },
  { screen: 'VAT report', path: '/finance/reports/vat' },
  { screen: 'zakat base', path: '/finance/reports/zakat-base' },
  { screen: 'budget record (cost-center split)', path: '/finance/budgets/1' },
  { screen: 'ZATCA work queue', path: '/settings/apps/finance?tab=compliance#zatca' },
]

for (const locale of ['ar', 'en'] as const) {
  test.describe(`PR #8 finance screens in ${locale}`, () => {
    let errors: string[]

    test.beforeEach(async ({ page, baseURL }) => {
      await login(page)
      await page.context().addCookies([{ name: 'liwan-locale', value: locale, url: baseURL! }])
      errors = collectBrowserErrors(page)
    })

    test.afterEach(() => {
      expect(errors, 'no page error and no console error').toEqual([])
    })

    test('ZATCA work queue shows the manual retry count of a document that was retried', async ({ page }) => {
      await open(page, '/settings/apps/finance?tab=compliance#zatca')
      const retries = page.getByTestId('finance-zatca-work-retries-301')
      await expect(retries).toBeVisible()
      await expect(retries).toContainText('2')
      await expect(page.getByTestId('finance-zatca-work-retries-300')).toHaveCount(0)
    })

    test('ZATCA environment switch needs the exact name and, for production, the responsibility acknowledgement', async ({ page }) => {
      await open(page, '/settings/apps/finance?tab=compliance#zatca')
      const zatca = page.locator('#zatca')
      await zatca.getByTestId('finance-zatca-mode-open').click()
      const review = zatca.getByTestId('finance-zatca-mode-review')
      await expect(review).toBeDisabled()
      await zatca.getByRole('radio').last().check()
      await expect(page.getByTestId('finance-zatca-responsibility')).toBeVisible()
      await page.getByPlaceholder('PRODUCTION').fill('PRODUCTION')
      await expect(review).toBeDisabled()
      await page.getByTestId('finance-zatca-acknowledge').click()
      // The mock status reports test documents, so the responsibility acknowledgement alone is not enough.
      await expect(page.getByTestId('finance-zatca-test-documents-count')).toBeVisible()
      await expect(review).toBeDisabled()
      await page.getByTestId('finance-zatca-test-documents-acknowledge').click()
      await expect(review).toBeEnabled()
    })

    for (const { screen, path, testId } of SCREENS) {
      test(`${screen} opens`, async ({ page }) => {
        await open(page, path)
        await expect(page.getByRole('heading', { level: 1 }).first()).toBeVisible()
        if (testId) await expect(page.getByTestId(testId)).toBeVisible()
        await expect(page.locator('html')).toHaveAttribute('dir', locale === 'ar' ? 'rtl' : 'ltr')
      })
    }
  })
}
