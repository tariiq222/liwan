import { expect, test, type Page } from '@playwright/test'
import {
  MessageTemplateListSchema,
  MessageTemplateSchema,
  MessageTemplateTestResultSchema,
} from '@liwan/contracts'
import { collectBrowserErrors, MOCK_STACK_ONLY, openPage as open, trackRefusedRequests } from './support/mock-pages'
import { login } from './support/tasmim6'

test.skip(process.env.E2E_PROJECT_POPUPS !== '1', MOCK_STACK_ONLY)

// End-to-end mocked flows for tenant message templates against message-templates-mock-routes.mjs:
// listing & app filtering on /settings/messaging, variable chip insertion & live preview, revisioned
// save & reload persistence, SMS UCS-2 vs GSM-7 segment counters, test email/SMS delivery, stale
// revision 409 conflict & reload recovery, inline reset to default, and 403 enforcement for readers.
const MESSAGING_PATH = '/settings/messaging'
const MESSAGING_TITLE = 'الرسائل والتواصل'
const TEMPLATE_KEY = 'finance.payment_reminder'
const EDITOR_PATH = `/settings/messaging/templates/${TEMPLATE_KEY}`
const EDITOR_TITLE = 'تذكير سداد فاتورة'

let errors: string[]

test.beforeEach(async ({ page }) => {
  await login(page)
  expect((await page.request.post('/api/v1/__mock/reset-message-templates', { data: {} })).status()).toBe(200)
  errors = collectBrowserErrors(page)
})

test.afterEach(() => {
  expect(errors, 'no page error and no console error').toEqual([])
})

const isAppStartError = (line: string) =>
  line === 'console: [NUXT_E1005]' || line.startsWith('console: [nuxt] error caught during app initialization')

// A hard load of a page the route middleware refuses with 403 makes Nuxt run that navigation again in the browser
// before mounting, logging one diagnostic error (`[NUXT_E1005]` in production builds). Drop at most one such line so
// any other console error, or a second one, still fails the test.
function withoutAppStartError(list: string[]): string[] {
  const at = list.findIndex(isAppStartError)
  return at < 0 ? list : list.filter((_, index) => index !== at)
}

const editorCard = (page: Page) => page.getByTestId('message-template-editor')
const saveBar = (page: Page) => page.getByTestId('settings-save-bar')
const saveButton = (page: Page) => page.getByTestId('settings-save-bar-save')

test.describe('message templates settings', () => {
  test('lists templates on /settings/messaging, filters by app, and opens the template editor', async ({ page }) => {
    await open(page, MESSAGING_PATH, MESSAGING_TITLE)

    const list = MessageTemplateListSchema.parse(await (await page.request.get('/api/v1/settings/message-templates')).json())
    expect(list.total).toBeGreaterThanOrEqual(3)

    const card = page.getByTestId('message-templates-list')
    await expect(card).toBeVisible()
    await expect(page.getByTestId('message-template-row-finance.payment_reminder')).toBeVisible()
    await expect(page.getByTestId('message-template-row-subscriptions.payment_overdue')).toBeVisible()
    await expect(page.getByTestId('message-template-row-sales.quotation')).toBeVisible()

    // Filter to finance only.
    await page.getByTestId('message-templates-filter-finance').click()
    await expect(page.getByTestId('message-template-row-finance.payment_reminder')).toBeVisible()
    await expect(page.getByTestId('message-template-row-subscriptions.payment_overdue')).toHaveCount(0)
    await expect(page.getByTestId('message-template-row-sales.quotation')).toHaveCount(0)

    // Filter back to all apps.
    await page.getByTestId('message-templates-filter-all').click()
    await expect(page.getByTestId('message-template-row-subscriptions.payment_overdue')).toBeVisible()

    // Click finance.payment_reminder to open its live editor page.
    await page.getByTestId('message-template-row-finance.payment_reminder').click()
    await expect(page).toHaveURL(new RegExp(`/settings/messaging/templates/${TEMPLATE_KEY}$`))
    await expect(page.getByRole('heading', { level: 1, name: EDITOR_TITLE, exact: true })).toBeVisible()
    await expect(editorCard(page)).toBeVisible()
  })

  test('inserts variable chips with instant live preview and persists saved customizations across reload', async ({ page }) => {
    await open(page, EDITOR_PATH, EDITOR_TITLE)

    const subjectInput = page.getByTestId('template-subject-input')
    const bodyInput = page.getByTestId('template-body-input')
    const previewSubject = page.getByTestId('template-preview-subject')
    const previewBody = page.getByTestId('template-preview-body')

    await expect(editorCard(page)).toContainText('افتراضي')
    await expect(page.getByTestId('template-reset-section')).toHaveCount(0)

    // Edit subject and focus body, then click the amount chip to insert {{amount}}.
    await subjectInput.fill('إشعار مخصّص للفاتورة {{invoice_ref}}')
    await expect(previewSubject).toHaveText('إشعار مخصّص للفاتورة INV-2026-0042')

    await bodyInput.fill('السادة {{customer_name}}، المبلغ المستحق: ')
    await page.getByTestId('template-var-amount').click()
    await expect(bodyInput).toHaveValue('السادة {{customer_name}}، المبلغ المستحق: {{amount}}')
    await expect(previewBody).toContainText('السادة شركة النخيل للتجارة، المبلغ المستحق: 4,500 ر.س')

    // Save through SharedSettingsSaveBar and verify PATCH sends revision 0 with only changed fields.
    const patches: unknown[] = []
    page.on('request', (request) => {
      if (request.method() === 'PATCH' && request.url().includes(`/api/v1/settings/message-templates/${TEMPLATE_KEY}`)) {
        patches.push(request.postDataJSON())
      }
    })
    await expect(saveBar(page)).toBeVisible()
    await saveButton(page).click()
    await expect(saveBar(page)).toBeHidden()
    expect(patches).toEqual([
      {
        revision: 0,
        subject_ar: 'إشعار مخصّص للفاتورة {{invoice_ref}}',
        body_ar: 'السادة {{customer_name}}، المبلغ المستحق: {{amount}}',
      },
    ])

    // Reload and verify customized values, customized badge, and reset section persist.
    await page.reload()
    await expect(page.getByRole('heading', { level: 1, name: EDITOR_TITLE, exact: true })).toBeVisible()
    await expect(subjectInput).toHaveValue('إشعار مخصّص للفاتورة {{invoice_ref}}')
    await expect(bodyInput).toHaveValue('السادة {{customer_name}}، المبلغ المستحق: {{amount}}')
    await expect(editorCard(page)).toContainText('مخصّص')
    await expect(page.getByTestId('template-reset-section')).toBeVisible()

    const saved = MessageTemplateSchema.parse(
      await (await page.request.get(`/api/v1/settings/message-templates/${TEMPLATE_KEY}`)).json(),
    )
    expect(saved.is_customized).toBe(true)
    expect(saved.revision).toBe(1)
  })

  test('updates live UCS-2 and GSM-7 SMS segment counters and shows inline confirmation for test email and SMS', async ({ page }) => {
    await open(page, EDITOR_PATH, EDITOR_TITLE)

    // Switch to SMS channel.
    await page.getByTestId('template-channel-sms').click()
    await expect(page.getByTestId('template-manual-sms-hint')).toBeVisible()

    const smsInput = page.getByTestId('template-sms-input')
    const smsMetrics = page.getByTestId('template-sms-metrics')

    // Arabic SMS (> 70 chars) shows UCS-2 and multi-segment warning.
    await expect(smsMetrics).toContainText('Unicode (UCS-2)')
    await smsInput.fill('السادة {{customer_name}}، نرجو التكرم بسداد الفاتورة {{invoice_ref}} بمبلغ {{amount}} قبل {{due_date}}.')
    await expect(smsMetrics).toContainText('Unicode (UCS-2)')
    await expect(smsMetrics).toContainText('2 جزء')
    await expect(smsMetrics).toContainText('ستُرسل هذه الرسالة على 2 أجزاء')

    // Switch to English ASCII SMS -> GSM-7 encoding; > 160 chars becomes 2 segments.
    await page.getByTestId('template-lang-en').click()
    await smsInput.fill('Reminder for {{invoice_ref}}: {{amount}}.')
    await expect(smsMetrics).toContainText('GSM-7')
    await expect(smsMetrics).toContainText('1 جزء')
    await expect(smsMetrics).toContainText('160 لكل جزء')

    await smsInput.fill(`${'Reminder '.repeat(20)}for {{invoice_ref}}`)
    await expect(smsMetrics).toContainText('GSM-7')
    await expect(smsMetrics).toContainText('2 جزء')
    await expect(smsMetrics).toContainText('153 لكل جزء')

    // Send test email (validates response schema + shows inline confirmation).
    const testResults: unknown[] = []
    page.on('response', async (response) => {
      if (response.request().method() === 'POST' && response.url().endsWith(`/api/v1/settings/message-templates/${TEMPLATE_KEY}/test`)) {
        testResults.push(MessageTemplateTestResultSchema.parse(await response.json()))
      }
    })

    await page.getByTestId('template-test-send-email').click()
    await expect(page.getByTestId('template-test-feedback')).toContainText('أُرسلت رسالة البريد التجريبية إلى بريدك.')

    // Send test SMS -> inline confirmation shown.
    await page.getByTestId('template-test-phone').fill('+966500000001')
    await page.getByTestId('template-test-send-sms').click()
    await expect(page.getByTestId('template-test-feedback')).toContainText('أُرسلت الرسالة النصية التجريبية.')

    await expect.poll(() => testResults.length).toBe(2)
    expect(testResults[0]).toEqual({ channel: 'email', mail_id: 901, state: 'outgoing' })
    expect(testResults[1]).toMatchObject({ channel: 'sms', message_id: 902, state: 'queued', segments: 2 })
  })

  test('locks the editor on a stale revision 409 conflict and reloads the current server values', async ({ page }) => {
    await open(page, EDITOR_PATH, EDITOR_TITLE)

    // Another session saves revision 0 first -> server advances to revision 1.
    const concurrent = await page.request.patch(`/api/v1/settings/message-templates/${TEMPLATE_KEY}`, {
      data: { revision: 0, subject_ar: 'عنوان محدّث من جلسة أخرى {{invoice_ref}}' },
    })
    expect(concurrent.status()).toBe(200)

    const withoutRefusals = trackRefusedRequests(page, `/api/v1/settings/message-templates/${TEMPLATE_KEY}`)
    const subjectInput = page.getByTestId('template-subject-input')
    await subjectInput.fill('تعديل على نسخة قديمة {{invoice_ref}}')
    await saveButton(page).click()

    await expect(editorCard(page).getByRole('alert')).toContainText('غيّر شخص آخر هذه الإعدادات')
    await expect(subjectInput).toBeDisabled()
    await expect(saveBar(page)).toBeVisible()

    // Reloading current server values unlocks the card and populates the concurrent edit.
    await editorCard(page).getByRole('button', { name: 'تحميل القيم الحالية' }).click()
    await expect(subjectInput).toHaveValue('عنوان محدّث من جلسة أخرى {{invoice_ref}}')
    await expect(subjectInput).toBeEnabled()
    await expect(saveBar(page)).toBeHidden()
    await expect(editorCard(page).getByRole('alert')).toHaveCount(0)

    errors = withoutRefusals(errors)
  })

  test('restores default values via inline reset confirmation without a modal and hides the reset panel', async ({ page }) => {
    // Seed a customized revision first.
    const customize = await page.request.patch(`/api/v1/settings/message-templates/${TEMPLATE_KEY}`, {
      data: { revision: 0, subject_ar: 'عنوان مخصّص مؤقت {{invoice_ref}}' },
    })
    expect(customize.status()).toBe(200)

    await open(page, EDITOR_PATH, EDITOR_TITLE)
    const subjectInput = page.getByTestId('template-subject-input')
    await expect(subjectInput).toHaveValue('عنوان مخصّص مؤقت {{invoice_ref}}')
    await expect(editorCard(page)).toContainText('مخصّص')
    await expect(page.getByTestId('template-reset-section')).toBeVisible()

    // Trigger inline confirmation (must NOT open a modal dialog).
    await page.getByTestId('template-reset-trigger').click()
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await expect(page.getByTestId('inline-confirm')).toBeVisible()
    await expect(page.getByTestId('template-reset-trigger')).toBeDisabled()
    await expect(page.getByTestId('inline-confirm-action')).toBeVisible()

    // Cancel keeps the customized value.
    await page.getByTestId('inline-confirm-cancel').click()
    await expect(page.getByTestId('inline-confirm')).toHaveCount(0)
    await expect(page.getByTestId('template-reset-trigger')).toBeEnabled()
    await expect(subjectInput).toHaveValue('عنوان مخصّص مؤقت {{invoice_ref}}')

    // Confirm restores defaults and hides the reset section.
    await page.getByTestId('template-reset-trigger').click()
    await page.getByTestId('inline-confirm-action').click()
    await expect(subjectInput).toHaveValue('تذكير سداد الفاتورة {{invoice_ref}}')
    await expect(editorCard(page)).toContainText('افتراضي')
    await expect(page.getByTestId('template-reset-section')).toHaveCount(0)

    await page.reload()
    await expect(subjectInput).toHaveValue('تذكير سداد الفاتورة {{invoice_ref}}')
    await expect(page.getByTestId('template-reset-section')).toHaveCount(0)
  })

  test('denies a reader without mail.templates.manage on the editor route and returns 403 from the API', async ({ page }) => {
    await page.goto('/login')
    await page.context().addCookies([{ name: 'mock_caps', value: 'reader', url: new URL(page.url()).origin }])

    const withoutRefusals = trackRefusedRequests(page, EDITOR_PATH)
    await page.goto(EDITOR_PATH)
    await expect.poll(() => errors.some(isAppStartError)).toBe(true)
    await expect(page.getByText('لا تملك صلاحية فتح هذه الصفحة')).toBeVisible()
    await expect(editorCard(page)).toHaveCount(0)

    expect((await page.request.get('/api/v1/settings/message-templates')).status()).toBe(403)
    expect((await page.request.get(`/api/v1/settings/message-templates/${TEMPLATE_KEY}`)).status()).toBe(403)

    errors = withoutAppStartError(withoutRefusals(errors))
  })
})
