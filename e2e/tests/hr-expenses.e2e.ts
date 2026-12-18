import { test } from '@e2e-dev/web';
import { expect } from 'e2e';

/**
 * Expenses journey against the scratch Odoo stack (`npm run e2e:odoo`), in the order the money moves. The seeded
 * claimant (`staff1`, manager `pm`) files an out-of-pocket claim with a receipt, submits it, the manager approves
 * it, the expense officer posts the entry and records the payment. Then the officer issues a custody to the
 * claimant, who files a claim paid from it; after approval and posting the officer takes the rest back and closes
 * it. Accounts and policy come from tools/e2e_seed.py (manager approval, receipts optional, custody on). The tests
 * run in order and share the two records they create, so a rerun on the same database needs `E2E_ODOO_RESET=1`.
 * Arabic UI, exact steps only.
 */
const slow = { timeout: 30_000 };

let claimPath = '';
let custodyPath = '';
let custodyClaimPath = '';

test(
  'the claimant files an out-of-pocket claim with a receipt and submits it',
  { session: 'staff1', tags: ['journey', 'hr', 'hr-expenses'] },
  async ({ app, browser, screen }) => {
    test.skip(process.env.E2E_STACK !== 'odoo', 'needs the scratch Odoo stack (npm run e2e:odoo)');
    await app.open('/hr/expenses/new');
    await expect(screen.getByTestId('hr-expense-form'), slow).toBeVisible();
    await screen.getByLabel('الفئة').tap();
    await screen.getByRole('option').first().tap();
    await screen.getByTestId('hr-expense-line-0').getByRole('textbox', 'المبلغ (SAR) *').fill('120');
    await screen.getByTestId('hr-expense-line-0').getByRole('textbox', 'الوصف*').fill('سيارة أجرة إلى العميل');
    await screen.getByTestId('hr-expense-submit').tap();
    await expect(browser).toHaveURL(/\/hr\/expenses\/\d+/, slow);
    claimPath = await browser.evaluate(() => location.pathname);

    // The receipt belongs to the line and is uploaded from the claim page while it is a draft.
    await browser.locator('input[type=file]').first().setInputFiles('e2e/fixtures/expense-receipt.png');
    await expect(screen.getByText('expense-receipt.png'), slow).toBeVisible();

    await screen.getByTestId('hr-expense-submit').tap();
    await screen.getByTestId('hr-expense-confirm').getByRole('button', 'تقديم').tap();
    await expect(screen.getByTestId('hr-expense-state'), slow).toContainText('بانتظار القرار');
  },
);

test(
  'the manager approves the claim',
  { session: 'pm', tags: ['journey', 'hr', 'hr-expenses'] },
  async ({ app, screen }) => {
    test.skip(process.env.E2E_STACK !== 'odoo', 'needs the scratch Odoo stack (npm run e2e:odoo)');
    await app.open(claimPath);
    await screen.getByTestId('hr-expense-approve').tap();
    await screen.getByTestId('hr-expense-confirm').getByRole('button', 'اعتماد').tap();
    await expect(screen.getByTestId('hr-expense-state'), slow).toContainText('معتمدة');
  },
);

test(
  'the expense officer posts the claim and records its payment',
  { session: 'expense_officer', tags: ['journey', 'hr', 'hr-expenses'] },
  async ({ app, screen }) => {
    test.skip(process.env.E2E_STACK !== 'odoo', 'needs the scratch Odoo stack (npm run e2e:odoo)');
    await app.open(claimPath);

    // The preview shows the entry before anything is booked.
    await screen.getByTestId('hr-expense-post').tap();
    await expect(screen.getByTestId('hr-expense-posting-preview'), slow).toBeVisible();
    await screen.getByRole('button', 'ترحيل').last().tap();
    await expect(screen.getByTestId('hr-expense-state'), slow).toContainText('مرحّلة');

    await screen.getByTestId('hr-expense-pay').tap();
    await screen.getByTestId('hr-expense-journal').tap();
    await screen.getByRole('option').first().tap();
    await screen.getByTestId('hr-expense-journal-confirm').getByRole('button', 'تسجيل الدفع').tap();
    await expect(screen.getByTestId('hr-expense-state'), slow).toContainText('مدفوعة');
  },
);

test(
  'the officer issues a custody to the claimant',
  { session: 'expense_officer', tags: ['journey', 'hr', 'hr-expenses'] },
  async ({ app, browser, screen }) => {
    test.skip(process.env.E2E_STACK !== 'odoo', 'needs the scratch Odoo stack (npm run e2e:odoo)');
    await app.open('/hr/custody/new');
    await screen.getByTestId('hr-custody-employee').tap();
    await screen.getByPlaceholder('ابحث عن موظف بالاسم').fill('يوسف');
    await screen.getByRole('option', 'يوسف المالكي').tap();
    await screen.getByRole('textbox', 'المبلغ (SAR) *').fill('500');
    await screen.getByTestId('hr-custody-purpose').fill('زيارات ميدانية');
    await screen.getByTestId('hr-custody-submit').tap();
    await expect(browser).toHaveURL(/\/hr\/custody\/\d+/, slow);
    custodyPath = await browser.evaluate(() => location.pathname);

    await screen.getByTestId('hr-custody-issue').tap();
    await screen.getByTestId('hr-expense-journal').tap();
    await screen.getByRole('option').first().tap();
    await screen.getByTestId('hr-expense-journal-confirm').getByRole('button', 'صرف').tap();
    await expect(screen.getByTestId('hr-custody-state'), slow).toContainText('صادرة');
  },
);

test(
  'the claimant files a claim paid from the custody',
  { session: 'staff1', tags: ['journey', 'hr', 'hr-expenses'] },
  async ({ app, browser, screen }) => {
    test.skip(process.env.E2E_STACK !== 'odoo', 'needs the scratch Odoo stack (npm run e2e:odoo)');
    await app.open('/hr/expenses/new');
    await screen.getByTestId('hr-expense-funding').tap();
    await screen.getByRole('option', 'من العهدة').tap();
    await screen.getByTestId('hr-expense-custody').tap();
    await screen.getByRole('option').first().tap();
    await screen.getByLabel('الفئة').tap();
    await screen.getByRole('option').first().tap();
    await screen.getByTestId('hr-expense-line-0').getByRole('textbox', 'المبلغ (SAR) *').fill('200');
    await screen.getByTestId('hr-expense-line-0').getByRole('textbox', 'الوصف*').fill('وقود لزيارة ميدانية');
    await screen.getByTestId('hr-expense-submit').tap();
    await expect(browser).toHaveURL(/\/hr\/expenses\/\d+/, slow);
    custodyClaimPath = await browser.evaluate(() => location.pathname);
    await screen.getByTestId('hr-expense-submit').tap();
    await screen.getByTestId('hr-expense-confirm').getByRole('button', 'تقديم').tap();
    await expect(screen.getByTestId('hr-expense-state'), slow).toContainText('بانتظار القرار');
  },
);

test(
  'the manager approves and the officer posts the custody claim',
  { session: 'pm', tags: ['journey', 'hr', 'hr-expenses'] },
  async ({ app, screen }) => {
    test.skip(process.env.E2E_STACK !== 'odoo', 'needs the scratch Odoo stack (npm run e2e:odoo)');
    await app.open(custodyClaimPath);
    await screen.getByTestId('hr-expense-approve').tap();
    await screen.getByTestId('hr-expense-confirm').getByRole('button', 'اعتماد').tap();
    await expect(screen.getByTestId('hr-expense-state'), slow).toContainText('معتمدة');
  },
);

test(
  'the officer posts the custody claim, takes the rest back and closes the custody',
  { session: 'expense_officer', tags: ['journey', 'hr', 'hr-expenses'] },
  async ({ app, screen }) => {
    test.skip(process.env.E2E_STACK !== 'odoo', 'needs the scratch Odoo stack (npm run e2e:odoo)');
    await app.open(custodyClaimPath);
    await screen.getByTestId('hr-expense-post').tap();
    await expect(screen.getByTestId('hr-expense-posting-preview'), slow).toBeVisible();
    await screen.getByRole('button', 'ترحيل').last().tap();
    await expect(screen.getByTestId('hr-expense-state'), slow).toContainText('مرحّلة');

    // 500 issued less 200 spent: the 300 left comes back, then the balance is zero and the custody closes.
    await app.open(custodyPath);
    await screen.getByTestId('hr-custody-return').tap();
    await screen.getByTestId('hr-expense-journal').tap();
    await screen.getByRole('option').first().tap();
    await screen.getByTestId('hr-expense-journal-confirm').getByRole('textbox', 'المبلغ (SAR) *').fill('300');
    await screen.getByTestId('hr-expense-journal-confirm').getByRole('button', 'تسجيل رد مبلغ').tap();
    await expect(screen.getByTestId('hr-custody-returns'), slow).toBeVisible();

    await screen.getByTestId('hr-custody-close').tap();
    await screen.getByTestId('hr-custody-confirm').getByRole('button', 'إقفال').tap();
    await expect(screen.getByTestId('hr-custody-state'), slow).toContainText('مقفلة');
  },
);
