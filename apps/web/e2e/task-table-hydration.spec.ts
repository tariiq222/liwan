import { test, expect } from '@playwright/test'
import { login, DESKTOP, PHONE, rows, mobileRows } from './support/tasmim6'
import { waitForTaskListReady } from './helpers/taskListReady'

for (const viewport of [DESKTOP, PHONE]) {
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
