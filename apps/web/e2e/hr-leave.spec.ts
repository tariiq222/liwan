import { test, expect, type Page } from '@playwright/test'
import { ACCEPTANCE_ORIGIN, fixtures, signIn } from './support/realOdooSession'

// Runs only on the isolated real-Odoo stack (deploy/ci/e2e-odoo.sh).
test.skip(process.env.E2E_REAL_ODOO !== '1', 'Explicit isolated real Odoo acceptance only')
test.beforeEach(async ({}, info) => { expect(new URL(String(info.project.use.baseURL)).origin).toBe(ACCEPTANCE_ORIGIN) })

// Every journey signs in through ./support/realOdooSession as one of the fixture's own accounts: `leave_staff` owns
// the employee and its 21-day balance, `hr_manager` decides, and `leave_config` holds only the leave policy.
test.describe.configure({ mode: 'serial' })

const iso = (day: Date) => `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, '0')}-${String(day.getDate()).padStart(2, '0')}`

// A Monday–Thursday of next month (a working day in both the Saudi Sunday–Thursday week and
// Odoo's default Monday–Friday calendar) that none of the employee's open or approved
// requests covers, so a rerun on a reused database does not hit hr_holidays' overlap refusal.
async function freeWorkingDay(page: Page) {
  const body = await (await page.request.get('/api/v1/hr/leave/requests?mine=1&limit=200')).json()
  const taken = new Set<string>()
  for (const item of body.items as Array<{ date_from: string; date_to: string; state: string }>) {
    if (item.state === 'refuse' || item.state === 'cancel') continue
    for (let d = new Date(`${item.date_from}T00:00:00`); iso(d) <= item.date_to; d.setDate(d.getDate() + 1)) taken.add(iso(d))
  }
  const day = new Date()
  day.setMonth(day.getMonth() + 1, 1)
  const month = day.getMonth()
  while (day.getMonth() === month && (day.getDay() === 0 || day.getDay() === 5 || day.getDay() === 6 || taken.has(iso(day)))) day.setDate(day.getDate() + 1)
  if (day.getMonth() !== month) throw new Error('no free working day next month')
  return day
}

// "الاثنين، 9 نوفمبر 2026": the calendar's accessible name of a day.
function calendarLabel(day: Date) {
  const weekday = new Intl.DateTimeFormat('ar', { weekday: 'long' }).format(day)
  const month = new Intl.DateTimeFormat('ar', { month: 'long' }).format(day)
  return `${weekday}، ${day.getDate()} ${month} ${day.getFullYear()}`
}

// The table row of one request, found through its record number cell.
function leaveRow(page: Page, id: number) {
  return page.getByRole('row').filter({ has: page.getByTestId(`hr-leave-row-${id}`) })
}

// The fixture's own balance row: its dedicated leave type, read for its own employee, so a journey never drifts to a
// stock Saudi type (or a persona's balance) that another configuration or journey changes. The API answers 403 when
// the caller is not the fixture employee and holds no leave-manage capability, so this also pins who is signed in.
async function fixtureBalance(page: Page) {
  const employee = fixtures().leave_employee
  const body = await (await page.request.get(`/api/v1/hr/leave/balances?employee_id=${employee}`)).json()
  const items = body.items as Array<{ leave_type: { id: number; name: string }; pending: number; remaining: number }>
  const mine = items.find(item => item.leave_type.id === fixtures().leave_type)
  expect(mine, 'the fixture grants a balance on its dedicated leave type').toBeTruthy()
  return mine!
}

// The remaining days of that one row.
async function annualRemaining(page: Page) {
  return (await fixtureBalance(page)).remaining
}

test('approved leave cancellation requires a manager decision, refusal permits resubmission, and balance changes once', async ({ page }) => {
  // One journey across eleven sign-ins and the pages of two roles: it needs more than the default 30s test budget.
  test.slow()
  await signIn(page, 'hr_manager')
  const policy = await (await page.request.get('/api/v1/hr/leave/settings')).json()
  if (policy.cancellation_policy !== 'manager_approval') expect((await page.request.patch('/api/v1/hr/leave/settings', { data: { cancellation_policy: 'manager_approval', revision: policy.revision } })).status()).toBe(200)
  await signIn(page, 'leave_staff')
  await page.goto('/account/leave')
  await expect(page.getByRole('heading', { level: 1, name: 'إجازاتي' })).toBeVisible()
  await expect(page.getByTestId('hr-leave-balances')).toBeVisible()
  // An employee sees no approver scopes and no grant action.
  await expect(page.getByTestId('hr-leave-scope-pending')).toHaveCount(0)
  await expect(page.getByTestId('hr-leave-allocate')).toHaveCount(0)
  const before = await annualRemaining(page)
  expect(before).toBeGreaterThan(0)

  // The create panel opens over the list from its own route.
  await expect(page.getByTestId('hr-leave-scope-mine').or(page.getByTestId('hr-leave-balances'))).toBeVisible()
  await page.waitForFunction(() => !document.querySelector('[data-testid="hr-leave-balances"] [aria-busy="true"]'))
  await expect(page.getByTestId('hr-leave-new')).not.toHaveAttribute('aria-disabled', 'true')
  await page.getByTestId('hr-leave-new').click()
  await expect(page).toHaveURL(/\/account\/leave\/new(?:\?|$)/)
  const panel = page.getByRole('dialog')
  await expect(panel.getByRole('heading', { name: 'طلب إجازة' })).toBeVisible()

  // Required-field validation stays in the panel.
  await panel.getByTestId('hr-leave-submit').click()
  await expect(panel.locator('[data-slot="error-summary"]')).toBeVisible()
  await expect(panel.locator('[data-slot="error"]').filter({ hasText: 'نوع الإجازة مطلوب.' })).toBeVisible()

  // Fill the form through the real controls: the type menu, then one day in next month's calendar.
  const annual = (await fixtureBalance(page)).leave_type
  await panel.getByTestId('hr-leave-type').click()
  await page.getByRole('option', { name: annual.name }).click()
  await panel.getByTestId('hr-leave-from').click()
  await page.getByRole('button', { name: 'الشهر المقبل' }).click()
  const day = await freeWorkingDay(page)
  await page.getByRole('button', { name: calendarLabel(day), exact: true }).click()
  await page.keyboard.press('Escape')
  // Picking the start fills the end with the same day; the request is one calendar day.
  await expect(panel.getByTestId('hr-leave-to')).not.toHaveText(/اختر تاريخ|Select a date/)
  await panel.getByLabel('ملاحظات').fill('E2E')
  const posted = page.waitForResponse(response => response.url().endsWith('/api/v1/hr/leave/requests') && response.request().method() === 'POST')
  await panel.getByTestId('hr-leave-submit').click()
  const createdResponse = await posted
  expect(createdResponse.status()).toBe(201)
  const leave = await createdResponse.json()
  expect(leave.state).toBe('confirm')
  expect(leave.date_from).toBe(iso(day))
  expect(leave.date_to).toBe(iso(day))
  expect(leave.number_of_days).toBe(1)
  // Saving closes the panel back to the list.
  await expect(page).toHaveURL(/\/account\/leave(?:\?|$)/)
  await expect(page.getByRole('dialog')).toHaveCount(0)

  await page.goto('/account/leave')
  const row = leaveRow(page, leave.id)
  await expect(row.getByTestId('hr-leave-state')).toHaveText('بانتظار الاعتماد')
  expect(await annualRemaining(page)).toBe(before - 1)
  await row.getByRole('link', { name: annual.name }).click()
  await expect(page).toHaveURL(new RegExp(`/account/leave/${leave.id}\\?returnTo=`))
  await page.reload()
  await expect(page.getByTestId('hr-leave-record-approve')).toHaveCount(0)
  expect((await page.request.get(`/api/v1/hr/leave/me/${leave.id}`)).status()).toBe(200)

  // The employee cannot approve through the API either.
  const forbidden = await page.request.post(`/api/v1/hr/leave/requests/${leave.id}/approve`, { data: { expected_state: 'confirm' } })
  expect(forbidden.status()).toBe(403)

  // An HR manager's Self-service remains their own list, even with a forged management scope.
  await signIn(page, 'hr_manager')
  await page.goto('/account/leave?scope=all&employee_id=999')
  await expect(page.getByTestId('hr-leave-scope-pending')).toHaveCount(0)
  await expect(page.getByTestId(`hr-leave-row-${leave.id}`)).toHaveCount(0)
  // The employee has no direct manager, so under the default approval mode HR gives both approvals from the pending queue.
  await signIn(page, 'hr_manager')
  await page.goto('/hr/leave?scope=pending')
  await expect(page.getByTestId('hr-leave-scope-pending')).toBeVisible()
  await expect(page.getByTestId('hr-leave-allocate')).toBeVisible()
  const pendingRow = leaveRow(page, leave.id)
  await expect(pendingRow).toBeVisible()
  await pendingRow.getByTestId('row-actions-menu').click()
  const first = page.waitForResponse(response => response.url().endsWith(`/api/v1/hr/leave/requests/${leave.id}/approve`))
  await page.getByRole('menuitem', { name: 'اعتماد' }).click()
  const firstAnswer = await first
  expect(firstAnswer.request().postDataJSON()).toEqual({ expected_state: 'confirm' })
  expect((await firstAnswer.json()).state).toBe('validate1')
  await expect(pendingRow.getByTestId('hr-leave-state')).toHaveText('بانتظار اعتماد الموارد البشرية')
  await pendingRow.getByTestId('row-actions-menu').click()
  const approved = page.waitForResponse(response => response.url().endsWith(`/api/v1/hr/leave/requests/${leave.id}/approve`))
  await page.getByRole('menuitem', { name: 'اعتماد' }).click()
  const secondAnswer = await approved
  expect(secondAnswer.request().postDataJSON()).toEqual({ expected_state: 'validate1' })
  expect(secondAnswer.status()).toBe(200)
  // Approved requests leave the pending queue once the list refetches; the full list shows them approved.
  await expect(page.getByRole('menu')).toHaveCount(0)
  await expect(page.getByTestId(`hr-leave-row-${leave.id}`)).toHaveCount(0)
  await page.goto('/hr/leave?scope=all')
  await expect(leaveRow(page, leave.id).getByTestId('hr-leave-state')).toHaveText('معتمدة')
  // The scope survives a refresh.
  await page.reload()
  await expect(page).toHaveURL(/scope=all/)

  // The employee submits a cancellation while the leave and balance stay approved.
  await signIn(page, 'leave_staff')
  await page.goto(`/account/leave/${leave.id}`)
  await page.getByTestId('hr-leave-record-request-cancellation').click()
  await page.getByTestId('hr-leave-confirm-reason').fill('Plans changed')
  await page.getByTestId('inline-confirm-action').click()
  await expect(page.getByText('بانتظار اعتماد الإلغاء', { exact: true })).toBeVisible()
  expect((await (await page.request.get(`/api/v1/hr/leave/me/${leave.id}`)).json()).state).toBe('validate')
  expect(await annualRemaining(page)).toBe(before - 1)

  // The manager's cancellation queue has an independent URL filter, retained on refresh and back.
  await signIn(page, 'hr_manager')
  await page.goto('/hr/leave?cancellation_state=pending')
  await page.reload()
  await leaveRow(page, leave.id).getByRole('link', { name: annual.name }).click()
  await expect(page).toHaveURL(/returnTo=.*cancellation_state/)
  await page.getByTestId('hr-leave-record-refuse-cancellation').click()
  await expect(page.getByTestId('inline-confirm-action')).toBeDisabled()
  await page.getByTestId('hr-leave-confirm-reason').fill('Team coverage required')
  await page.getByTestId('inline-confirm-action').click()
  await expect(page.getByText('طلب الإلغاء مرفوض', { exact: true })).toBeVisible()

  await signIn(page, 'leave_staff')
  await page.goto(`/account/leave/${leave.id}`)
  await expect(page.getByText('Team coverage required', { exact: true })).toBeVisible()
  await page.getByTestId('hr-leave-record-request-cancellation').click()
  await page.getByTestId('hr-leave-confirm-reason').fill('Resubmitted with new plans')
  await page.getByTestId('inline-confirm-action').click()
  await expect(page.getByText('بانتظار اعتماد الإلغاء', { exact: true })).toBeVisible()
  await expect(page.getByTestId('hr-leave-record-approve-cancellation')).toHaveCount(0)
  await signIn(page, 'hr_manager')
  await page.goto('/hr/leave?cancellation_state=pending')
  await leaveRow(page, leave.id).getByRole('link', { name: annual.name }).click()
  const cancelled = page.waitForResponse(response => response.url().endsWith(`/api/v1/hr/leave/requests/${leave.id}/cancellation/approve`))
  await page.getByTestId('hr-leave-record-approve-cancellation').click()
  await page.getByTestId('inline-confirm-action').click()
  expect((await cancelled).status()).toBe(200)
  await signIn(page, 'leave_staff')
  await page.goto('/account/leave')
  await expect(leaveRow(page, leave.id).getByTestId('hr-leave-state')).toHaveText('ملغاة')
  expect(await annualRemaining(page)).toBe(before)
})

test('an employee withdraws a request that is still waiting for a decision', async ({ page }) => {
  await signIn(page, 'leave_staff')
  const started = await fixtureBalance(page)
  const annual = started.leave_type
  const day = await freeWorkingDay(page)
  const created = await page.request.post('/api/v1/hr/leave/requests', {
    data: { leave_type_id: annual.id, date_from: iso(day), date_to: iso(day) },
  })
  expect(created.status()).toBe(201)
  const leave = await created.json()

  await page.goto('/account/leave')
  const row = leaveRow(page, leave.id)
  await expect(row.getByTestId('hr-leave-state')).toHaveText('بانتظار الاعتماد')
  await row.getByTestId('row-actions-menu').click()
  await page.getByRole('menuitem', { name: 'سحب الطلب' }).click()
  // Withdrawing deletes the request, so it asks first.
  const withdrawn = page.waitForResponse(response => new URL(response.url()).pathname.endsWith(`/api/v1/hr/leave/requests/${leave.id}/cancel`))
  await page.getByRole('button', { name: 'سحب الطلب' }).last().click()
  expect((await withdrawn).status()).toBe(200)
  // The request is gone and its day is no longer held against the balance.
  await expect(page.getByTestId(`hr-leave-row-${leave.id}`)).toHaveCount(0)
  const after = await fixtureBalance(page)
  expect(after.pending).toBe(started.pending)
  const gone = await page.request.get(`/api/v1/hr/leave/requests/${leave.id}`)
  expect(gone.status()).toBe(404)
})

test('the grant panel is for leave managers only and grants a balance', async ({ page }) => {
  // An employee who opens the grant route directly gets the forbidden page, not the form.
  await signIn(page, 'leave_staff')
  await page.goto('/hr/leave/allocations/new')
  await expect(page.getByRole('heading', { level: 1, name: 'لا تملك صلاحية فتح هذه الصفحة' })).toBeVisible()
  await expect(page.getByTestId('hr-leave-allocation-form')).toHaveCount(0)

  await signIn(page, 'hr_manager')
  await page.goto('/hr/leave')
  await page.getByTestId('hr-leave-allocate').click()
  await expect(page).toHaveURL(/\/hr\/leave\/allocations\/new(?:\?|$)/)
  const panel = page.getByRole('dialog')
  await expect(panel.getByRole('heading', { name: 'منح رصيد' })).toBeVisible()
  await panel.getByTestId('hr-allocation-submit').click()
  await expect(panel.locator('[data-slot="error-summary"]')).toBeVisible()
  await expect(panel.locator('[data-slot="error"]').filter({ hasText: 'الموظف مطلوب.' })).toBeVisible()
  await panel.getByTestId('hr-allocation-employee').click()
  await page.getByRole('option', { name: 'سالم الموظف' }).click()
  // The grant names the fixture's own type: another type's allocation validation can need a second step, so the
  // first option of the menu is not a stable choice.
  const grantType = (await fixtureBalance(page)).leave_type
  await panel.getByTestId('hr-allocation-type').click()
  await page.getByRole('option', { name: grantType.name }).click()
  await panel.locator('#hr-allocation-days').fill('5')
  const granted = page.waitForResponse(response => response.url().endsWith('/api/v1/hr/leave/allocations') && response.request().method() === 'POST')
  await panel.getByTestId('hr-allocation-submit').click()
  const grantedResponse = await granted
  expect(grantedResponse.status()).toBe(201)
  expect((await grantedResponse.json()).state).toBe('validate')
  await expect(page).toHaveURL(/\/hr\/leave(?:\?|$)/)

  // Escape closes a reopened panel back to the list without saving.
  await page.getByTestId('hr-leave-allocate').click()
  await expect(page).toHaveURL(/\/hr\/leave\/allocations\/new/)
  // Escape closes the panel back to the list.
  await page.keyboard.press('Escape')
  await expect(page).toHaveURL(/\/hr\/leave(?:\?|$)/)
})


// The option card is the click target; its radio is visually hidden inside the label.
function leavePolicyChoice(page: Page, label: string) {
  return page.locator('#leave-cancellation-policy').locator('label').filter({ hasText: label })
}

test('company policies support direct employee and manager-only cancellation with a revision conflict in settings', async ({ page }) => {
  await signIn(page, 'hr_manager')
  const original = await (await page.request.get('/api/v1/hr/leave/settings')).json()
  try {
    for (const policy of ['direct_employee', 'manager_only']) {
      await signIn(page, 'hr_manager')
      const current = await (await page.request.get('/api/v1/hr/leave/settings')).json()
      const saved = await page.request.patch('/api/v1/hr/leave/settings', { data: { cancellation_policy: policy, revision: current.revision } })
      expect(saved.status()).toBe(200)
      await signIn(page, 'leave_staff')
      const kind = (await fixtureBalance(page)).leave_type
      const day = iso(await freeWorkingDay(page))
      const created = await page.request.post('/api/v1/hr/leave/requests', { data: { leave_type_id: kind.id, date_from: day, date_to: day } })
      expect(created.status()).toBe(201)
      const leave = await created.json()
      await signIn(page, 'hr_manager')
      for (const [seen, state] of [['confirm', 'validate1'], ['validate1', 'validate']]) {
        const decided = await page.request.post(`/api/v1/hr/leave/requests/${leave.id}/approve`, { data: { expected_state: seen } })
        expect(decided.status()).toBe(200)
        expect((await decided.json()).state).toBe(state)
      }
      await signIn(page, 'leave_staff')
      await page.goto(`/account/leave/${leave.id}`)
      await expect(page.getByTestId('hr-leave-record-request-cancellation')).toHaveCount(0)
      if (policy === 'manager_only') {
        await expect(page.getByTestId('hr-leave-record-cancel')).toHaveCount(0)
        await signIn(page, 'hr_manager')
        await page.goto(`/hr/leave/${leave.id}`)
        await expect(page.getByTestId('hr-leave-record-cancel')).toHaveText('إلغاء بقرار المدير')
      }
      await page.getByTestId('hr-leave-record-cancel').click()
      await page.getByTestId('hr-leave-confirm-reason').fill(`Policy ${policy}`)
      const cancelled = page.waitForResponse(response => new URL(response.url()).pathname.endsWith(`/api/v1/hr/leave/requests/${leave.id}/cancel`))
      await page.getByTestId('inline-confirm-action').click()
      const result = await (await cancelled).json()
      expect(result.state).toBe('cancel')
      if (policy === 'manager_only') {
        expect(result.cancellation.initiator.id).toBe(result.cancellation.reviewer.id)
      }
    }
    await signIn(page, 'hr_manager')
    const unrelated: string[] = []
    page.on('request', request => { if (/\/hr\/(?:payroll|leave\/types|employees|leave\/balances)/.test(request.url())) unrelated.push(request.url()) })
    await page.goto('/settings/apps/hr#leave')
    await expect(page.getByRole('heading', { name: 'سياسة إلغاء الإجازات' })).toBeVisible()
    const current = await (await page.request.get('/api/v1/hr/leave/settings')).json()
    expect((await page.request.patch('/api/v1/hr/leave/settings', { data: { cancellation_policy: 'direct_employee', revision: current.revision } })).status()).toBe(200)
    const managerApprovalChoice = leavePolicyChoice(page, 'الموظف يطلب والمدير يعتمد (الافتراضي)')
    await expect(managerApprovalChoice.locator('input[type="radio"]')).toBeEnabled()
    await managerApprovalChoice.click()
    await page.getByTestId('settings-save-bar-save').click()
    // The stale revision answers 409 `conflict`: the card keeps the draft, shows the shared settings-conflict sentence
    // (useSettingsForm.ts:35-38) and locks until the current values are loaded (SettingsCard.vue:83-85). Both the
    // message and the reload action are asserted inside `#leave-policy`, so neither can resolve to another card.
    const policyCard = page.locator('#leave-policy')
    await expect(policyCard.getByRole('alert')).toContainText('غيّر شخص آخر هذه الإعدادات بعد فتحك الصفحة. حمّل القيم الحالية ثم أعد تعديلك.')
    await policyCard.getByRole('button', { name: 'تحميل القيم الحالية', exact: true }).click()
    await expect(leavePolicyChoice(page, 'الموظف يلغي مباشرة').locator('input[type="radio"]')).toBeChecked()
    expect(unrelated).toEqual([])
  } finally {
    await signIn(page, 'hr_manager')
    const latest = await (await page.request.get('/api/v1/hr/leave/settings')).json()
    expect((await page.request.patch('/api/v1/hr/leave/settings', { data: { cancellation_policy: original.cancellation_policy, revision: latest.revision } })).status()).toBe(200)
  }
})


test('a leave-config-only user saves policy without unrelated HR reads on a phone', async ({ page }) => {
  await signIn(page, 'leave_config')
  const original = await (await page.request.get('/api/v1/hr/leave/settings')).json()
  const target = original.cancellation_policy === 'manager_only' ? { policy: 'direct_employee', label: 'الموظف يلغي مباشرة' } : { policy: 'manager_only', label: 'الإلغاء بقرار المدير فقط' }
  const unrelated: string[] = []
  page.on('request', request => { if (/\/hr\/(?:payroll|employees|leave\/(?:types|balances|requests))/.test(request.url())) unrelated.push(request.url()) })
  try {
    await page.setViewportSize({ width: 390, height: 844 })
    await page.goto('/settings/apps/hr#leave')
    await page.reload()
    await expect(page.getByRole('heading', { name: 'سياسة إلغاء الإجازات' })).toBeVisible()
    await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    await expect(page.locator('#payroll')).toHaveCount(0)
    await expect(page.locator('#shifts')).toHaveCount(0)
    const targetChoice = leavePolicyChoice(page, target.label)
    await expect(targetChoice.locator('input[type="radio"]')).toBeEnabled()
    await targetChoice.click()
    const saved = page.waitForResponse(response => response.url().endsWith('/api/v1/hr/leave/settings') && response.request().method() === 'PATCH')
    await page.getByTestId('settings-save-bar-save').click()
    expect((await saved).status()).toBe(200)
    await page.reload()
    await expect(leavePolicyChoice(page, target.label).locator('input[type="radio"]')).toBeChecked()
    expect(unrelated).toEqual([])
  } finally {
    const latest = await (await page.request.get('/api/v1/hr/leave/settings')).json()
    expect((await page.request.patch('/api/v1/hr/leave/settings', { data: { cancellation_policy: original.cancellation_policy, revision: latest.revision } })).status()).toBe(200)
  }
})
