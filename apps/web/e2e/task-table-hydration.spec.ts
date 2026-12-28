import { test, expect, type Page } from '@playwright/test'
import { login, DESKTOP, PHONE, rows, mobileRows } from './support/tasmim6'
import { waitForTaskListReady } from './helpers/taskListReady'

async function changeLanguage(page: Page, label: string, dir: 'ltr' | 'rtl') {
  await page.getByTestId('account-menu').click()
  await page.getByTestId('user-menu-language').getByText(label, { exact: true }).click()
  await expect(page.locator('html')).toHaveAttribute('dir', dir)
  await page.keyboard.press('Escape')
}

for (const viewport of [DESKTOP, PHONE]) {
  for (const outcome of ['success', 'failure'] as const) {
    test(`pending task transition retains its observer across a locale switch (${outcome}, ${viewport.width}px)`, async ({ page }) => {
      await page.setViewportSize(viewport)
      await login(page)
      await page.goto('/tasks')
      await waitForTaskListReady(page)
      const list = viewport.width < 768 ? mobileRows(page) : rows(page)
      const row = list.filter({ has: page.locator('a[href*="/tasks/101"]') }).first()
      const state = row.locator('button[aria-haspopup="menu"]')
      await expect(state).toBeEnabled()
      const original = await (await page.request.get('/api/v1/tasks/101')).json()
      let release!: () => void
      const paused = new Promise<void>(resolve => { release = resolve })
      let requests = 0
      await page.route('**/api/v1/tasks/101/transition', async route => {
        requests++
        await paused
        await route.fulfill({ status: outcome === 'success' ? 200 : 403, json: outcome === 'success'
          ? { ...original, state: 'waiting' }
          : { code: 'transition_forbidden', message: 'transition rejected' } })
      })
      try {
        await state.click()
        await page.getByRole('menuitem', { name: 'بانتظار', exact: true }).click()
        await expect.poll(() => requests).toBe(1)
        await expect(state).toBeDisabled()
        const trigger = await state.elementHandle()
        await changeLanguage(page, 'English', 'ltr')
        expect(await trigger!.evaluate(element => element.isConnected)).toBe(true)
        await expect(state).toBeDisabled()
        await state.click({ force: true })
        expect(requests).toBe(1)
        release()
        await expect(page.getByText(outcome === 'success' ? 'Status changed to Waiting' : 'This transition requires project manager permission', { exact: true })).toBeVisible()
        await expect(state).toBeEnabled()
      } finally { release() }
    })
  }

  test(`pending task priority retains its observer across a locale switch at ${viewport.width}px`, async ({ page }) => {
    await page.setViewportSize(viewport)
    await login(page)
    await page.goto('/tasks')
    await waitForTaskListReady(page)
    const list = viewport.width < 768 ? mobileRows(page) : rows(page)
    const row = list.filter({ has: page.locator('a[href*="/tasks/101"]') }).first()
    const priority = row.getByTestId('priority-badge')
    await expect(priority).toBeEnabled()
    const original = await priority.innerText()
    let release!: () => void
    const paused = new Promise<void>(resolve => { release = resolve })
    let requests = 0
    await page.route('**/api/v1/tasks/101', async route => {
      if (route.request().method() !== 'PATCH') return route.continue()
      requests++
      await paused
      await route.fulfill({ status: 422, json: { code: 'invalid', message: 'priority rejected' } })
    })
    try {
      await priority.click()
      await page.getByRole('option', { name: 'عاجلة', exact: true }).click()
      await expect.poll(() => requests).toBe(1)
      await expect(priority).toBeDisabled()
      const trigger = await priority.elementHandle()
      await changeLanguage(page, 'English', 'ltr')
      expect(await trigger!.evaluate(element => element.isConnected)).toBe(true)
      await expect(priority).toBeDisabled()
      await priority.click({ force: true })
      expect(requests).toBe(1)
      release()
      await expect(page.getByText('priority rejected', { exact: true })).toBeVisible()
      await expect(priority).toBeEnabled()
      // The rejected optimistic edit restores the original priority in the active locale.
      const labels: Record<string, string> = { عادية: 'Normal', مرتفعة: 'High', 'مرتفعة جدًا': 'Very high', عاجلة: 'Urgent' }
      await expect(priority).toHaveText(labels[original.trim()]!)
    } finally { release() }
  })

  test(`offscreen task controls use the active language after switching locale at ${viewport.width}px`, async ({ page }) => {
    await page.setViewportSize(viewport)
    await login(page)
    const warnings: string[] = []
    page.on('console', message => { if (/hydrat/i.test(message.text())) warnings.push(message.text()) })
    page.on('pageerror', error => warnings.push(error.message))
    const list = viewport.width < 768 ? mobileRows(page) : rows(page)

    // Each direction starts with cold SSR controls in the saved locale, so
    // switching before scrolling must never hydrate the old translated DOM.
    for (const language of [
      { label: 'English', dir: 'ltr', priority: /^(Normal|High|Very high|Urgent)$/, state: /^(In progress|Changes requested|Approved|Waiting|Done|Cancelled)$/ },
      { label: 'العربية', dir: 'rtl', priority: /^(عادية|مرتفعة|مرتفعة جدًا|عاجلة)$/, state: /^(قيد التنفيذ|تعديلات مطلوبة|معتمد|بانتظار|منجز|ملغى)$/ },
    ] as const) {
      await page.goto('/tasks')
      await waitForTaskListReady(page)
      await expect.poll(() => list.count()).toBeGreaterThanOrEqual(50)
      const count = await list.count()
      const firstLink = await list.first().getByRole('link').first().elementHandle()
      await expect(list.last().getByTestId('priority-badge')).toBeDisabled()
      await changeLanguage(page, language.label, language.dir)
      // The locale invalidates only the row controls, preserving the table and links.
      expect(await firstLink!.evaluate(element => element.isConnected)).toBe(true)
      await expect(list).toHaveCount(count)

      const priority = list.last().getByTestId('priority-badge')
      await priority.scrollIntoViewIfNeeded()
      await expect(priority).toBeEnabled()
      await expect(priority).toHaveText(language.priority)
      await expect(priority).toHaveAttribute('dir', language.dir)
      await priority.click()
      await expect(page.getByRole('listbox')).toBeVisible()
      await expect(page.getByRole('listbox')).toHaveAttribute('dir', language.dir)
      await page.keyboard.press('Escape')

      const state = list.last().locator('button[aria-haspopup="menu"]')
      await expect(state).toBeEnabled()
      await expect(state).toHaveText(language.state)
      await state.focus()
      await page.keyboard.press('Enter')
      await expect(page.getByRole('menu')).toBeVisible()
      await expect(page.getByRole('menu')).toHaveAttribute('dir', language.dir)
      await page.keyboard.press('Escape')
    }
    expect(warnings).toEqual([])
  })

  test(`task row controls hydrate near the reader and retain first-click navigation at ${viewport.width}px`, async ({ page }) => {
    await page.setViewportSize(viewport)
    await login(page)
    const warnings: string[] = []
    page.on('console', message => { if (/hydration.*(?:mismatch|error)/i.test(message.text())) warnings.push(message.text()) })
    const response = await page.goto('/tasks')
    const html = await response!.text()
    // Both CSS-selected SSR trees retain all real controls and their text.
    const serverControls = html.match(/data-testid="priority-badge"/g) ?? []
    await waitForTaskListReady(page)
    const list = viewport.width < 768 ? mobileRows(page) : rows(page)
    await expect.poll(() => list.count()).toBeGreaterThanOrEqual(50)
    const count = await list.count()
    expect(count).toBeGreaterThanOrEqual(50)
    expect(serverControls).toHaveLength(count * 2)
    const firstPriority = list.first().getByTestId('priority-badge')
    const lastPriority = list.last().getByTestId('priority-badge')
    await expect(firstPriority).toBeEnabled()
    // Offscreen SSR controls have not paid for their component setup yet.
    await expect(lastPriority).toBeDisabled()
    await firstPriority.focus()
    await page.keyboard.press('Tab')
    await expect(list.nth(1).getByRole('link').first()).toBeFocused()
    await firstPriority.click()
    await expect(page.getByRole('listbox')).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.getByRole('listbox')).toHaveCount(0)
    const state = list.first().locator('button[aria-haspopup="menu"]')
    await expect(state).toBeEnabled()
    await state.focus()
    await expect(state).toBeFocused()
    await page.keyboard.press('Enter')
    await expect(page.getByRole('menu')).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.getByRole('menu')).toHaveCount(0)
    await lastPriority.scrollIntoViewIfNeeded()
    await expect(lastPriority).toBeEnabled()
    await lastPriority.click()
    await expect(page.getByRole('listbox')).toBeVisible()
    await page.keyboard.press('Escape')
    await list.last().getByRole('link').first().click()
    await expect(page).toHaveURL(/\/tasks\/\d+/)
    await page.getByTestId('task-detail-back').click()
    await expect(page).toHaveURL(/\/tasks(?:\?|$)/)
    await expect(list).toHaveCount(count)
    await page.setViewportSize(viewport.width < 768 ? DESKTOP : PHONE)
    const resized = viewport.width < 768 ? rows(page) : mobileRows(page)
    await expect(resized).toHaveCount(count)
    await resized.last().getByTestId('priority-badge').scrollIntoViewIfNeeded()
    await expect(resized.last().getByTestId('priority-badge')).toBeEnabled()
    expect(warnings).toEqual([])
  })
}
