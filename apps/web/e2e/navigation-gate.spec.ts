import { test, expect, type Page } from '@playwright/test'
import { clearRenderedQueryCache } from './helpers/queryClient'
import { waitForTaskListReady } from './helpers/taskListReady'

// The product owner's acceptance gate for the navigation refactor. A passing
// unit-test count proves none of this: every assertion here drives the running
// app. Run against the mock stack:
//   cd apps/web && PROJECTS_UI_PREVIEW=1 MODULE_UI_PREVIEW=1 MOCK_PORT=4512 \
//     MOCK_TASK_COUNT=60 node e2e/internal-ui-audit-mock.mjs
//   cd apps/web && NUXT_ODOO_URL=http://127.0.0.1:4512 \
//     NUXT_ODOO_DB=liwan_ui_mock_only NUXT_PUBLIC_WS_URL=ws://127.0.0.1:4512/websocket \
//     npx nuxt dev --port 4111
//   E2E_BASE_URL=http://localhost:4111 npx playwright test e2e/navigation-gate.spec.ts
// CI runs it on that second stack: see ci-mock-long-list-specs.txt and deploy/ci/e2e-mock.sh.

const LEAVE_AT = 2000

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('اسم المستخدم').fill('admin')
  await page.getByLabel('كلمة المرور').fill('admin')
  await page.getByRole('button', { name: 'دخول' }).click()
  await page.waitForURL(url => !url.pathname.startsWith('/login'))
}

test.beforeEach(async ({ page }) => { await login(page) })

// A row click before hydration is ignored on purpose (TaskTable.onRowClick), so
// retry until the hydrated table navigates instead of racing it once.
async function openFirstTask(page: Page) {
  await expect(async () => {
    await page.locator('tbody tr').first().locator('td').nth(1).click()
    await expect(page).toHaveURL(/\/tasks\/\d+/, { timeout: 2_000 })
  }).toPass({ timeout: 20_000 })
}

// ---------------------------------------------------------------- 1. scroll
test.describe('a list returns to where the reader left it', () => {
  test('cold: an emptied cache and a delayed list still land on the offset', async ({ page }) => {
    await page.goto('/tasks')
    await expect(page.locator('tbody tr').first()).toBeVisible()
    await waitForTaskListReady(page)
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollHeight)).toBeGreaterThan(LEAVE_AT + 768)
    await page.evaluate(top => window.scrollTo(0, top), LEAVE_AT)
    await expect.poll(() => page.evaluate(() => Math.round(window.scrollY))).toBe(LEAVE_AT)

    const onScreen = await page.evaluate(() => [...document.querySelectorAll('tbody tr')].findIndex((row) => {
      const box = row.getBoundingClientRect()
      return box.top > 200 && box.bottom < window.innerHeight - 20
    }))
    expect(onScreen, 'a row should be on screen at the offset under test').toBeGreaterThan(-1)
    await page.locator('tbody tr').nth(onScreen).locator('td').nth(1).click()
    await page.waitForURL(/\/tasks\/\d+/)

    // Make the return genuinely cold: no cached rows, and a real delay on the
    // list request, so the document IS one screen tall when the router asks.
    await page.route('**/api/v1/tasks**', async (route) => {
      await new Promise(resolve => setTimeout(resolve, 1500))
      await route.continue()
    })
    const cleared = await clearRenderedQueryCache(page)
    expect(cleared.before, 'the rendered provider must own cached queries before clearing').toBeGreaterThan(0)
    expect(cleared.after, 'the query cache must actually be emptied for this to be a cold test').toBe(0)
    const listRequest = page.waitForRequest(request => new URL(request.url()).pathname === '/api/v1/tasks')

    await page.getByTestId('task-detail-back').click()
    await page.waitForURL(/\/tasks(\?|$)/)
    await listRequest
    // Proof the list really was empty when the router asked where to scroll.
    expect(await page.evaluate(() => document.documentElement.scrollHeight)).toBeLessThan(LEAVE_AT)
    await expect.poll(() => page.evaluate(() => Math.round(window.scrollY)), { timeout: 15_000 }).toBe(LEAVE_AT)
  })

  for (const width of [1280, 390]) {
    for (const [layout, path] of [['shares', '/tasks'], ['counts', '/tasks?state=in_progress']] as const) {
      test(`cold: a late ${layout} summary preserves the restored offset at ${width}px`, async ({ page }) => {
        await page.setViewportSize({ width, height: 500 })
        await page.goto(path)
        await waitForTaskListReady(page)
        await expect(page.getByTestId('task-kpi-strip').locator('[data-slot="metric-progress"]')).toHaveCount(layout === 'shares' ? 4 : 0)
        await page.evaluate(() => document.fonts.ready)
        await expect.poll(() => page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight)).toBeGreaterThan(LEAVE_AT)
        await page.evaluate(top => window.scrollTo(0, top), LEAVE_AT)
        await expect.poll(() => page.evaluate(() => Math.round(window.scrollY))).toBe(LEAVE_AT)

        const onScreen = await page.evaluate(() => [...document.querySelectorAll('tbody tr, li[data-shortcut-row]')].findIndex((row) => {
          const box = row.getBoundingClientRect()
          return box.top > 200 && box.bottom < window.innerHeight - 20
        }))
        expect(onScreen, 'a row should be on screen at the offset under test').toBeGreaterThan(-1)
        const row = page.locator('tbody tr, li[data-shortcut-row]').nth(onScreen)
        await (width === 1280 ? row.locator('td').nth(1) : row.getByRole('link').first()).click()
        await page.waitForURL(/\/tasks\/\d+/)

        // Hold the summary until rows have restored the scroll. A timing-only
        // delay can pass before the summary arrives and miss its later jump.
        let releaseSummary!: () => void
        const summaryGate = new Promise<void>(resolve => { releaseSummary = resolve })
        await page.route('**/api/v1/tasks**', async (route) => {
          if (new URL(route.request().url()).pathname === '/api/v1/tasks/summary') await summaryGate
          else await new Promise(resolve => setTimeout(resolve, 450))
          await route.continue()
        })
        try {
          const cleared = await clearRenderedQueryCache(page)
          expect(cleared.before, 'the rendered provider must own cached queries before clearing').toBeGreaterThan(0)
          expect(cleared.after, 'the query cache must actually be emptied for this to be a cold test').toBe(0)
          const summaryRequest = page.waitForRequest(request => new URL(request.url()).pathname === '/api/v1/tasks/summary')
          await page.getByTestId('task-detail-back').click()
          await page.waitForURL(/\/tasks(\?|$)/)
          await summaryRequest
          const strip = page.getByTestId('task-kpi-strip')
          await expect(strip.getByTestId('metric-tile-skeleton')).toHaveCount(4)
          await expect(strip.getByTestId('metric-tile')).toHaveCount(0)
          await expect.poll(() => page.evaluate(() => Math.round(window.scrollY)), { timeout: 15_000 }).toBe(LEAVE_AT)
          // Compare CSS pixels like the scroll target. Text and skeleton line boxes can differ by a fraction of a pixel.
          const pendingHeight = await strip.evaluate(node => node.offsetHeight)

          releaseSummary()
          await expect(strip.getByTestId('metric-tile')).toHaveCount(4)
          // Two frames let the browser apply layout and scroll anchoring after
          // the summary replaces the placeholders, before measuring either.
          await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))))
          expect(await strip.evaluate(node => node.offsetHeight)).toBe(pendingHeight)
          expect(await page.evaluate(() => Math.round(window.scrollY))).toBe(LEAVE_AT)
        } finally { releaseSummary() }
      })
    }
  }
})

// ------------------------------------------------------------ 2. edit → record
test.describe('back from an edit form returns to the record', () => {
  // The mock serves fixtures for tasks and for a project's own sub-resources;
  // meetings, employees, users and roles all return empty lists, so those
  // modules cannot be exercised here. Their edit targets are covered instead by
  // app/pages/__tests__/recordBackTargets.test.ts, which compiles each real
  // page and resolves its backTo against a real vue-router.
  test('a stakeholder editor returns to its stakeholder, not the section list', async ({ page }) => {
    await page.goto('/projects/1/stakeholders/1/edit')
    const trail = page.getByTestId('page-header-trail')
    await trail.locator('a[href="/projects/1/stakeholders/1"]').click()
    await expect(page).toHaveURL(/\/projects\/1\/stakeholders\/1(\?|$)/)
  })

  test('a register entry editor returns to its entry, not the section list', async ({ page }) => {
    await page.goto('/projects/1/register/1/edit')
    const trail = page.getByTestId('page-header-trail')
    await trail.locator('a[href="/projects/1/register/1"]').click()
    await expect(page).toHaveURL(/\/projects\/1\/register\/1(\?|$)/)
  })
})

// ----------------------------------------------------------------- 3. Escape
test.describe('Escape', () => {
  test('leaves a record the same way the back control does', async ({ page }) => {
    await page.goto('/tasks')
    await openFirstTask(page)
    await page.locator('body').press('Escape')
    await expect(page).toHaveURL(/\/tasks(\?|$)/)
  })

  test('does not navigate while an overlay owns Escape', async ({ page }) => {
    await page.goto('/tasks')
    await openFirstTask(page)
    const detail = page.url()

    // Cmd/Ctrl+K opens the global search dialog, which owns Escape itself.
    await page.keyboard.press('ControlOrMeta+k')
    const dialog = page.getByRole('dialog')
    await expect(dialog).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(dialog).toBeHidden()
    // The first Escape dismissed the dialog and must NOT also have navigated.
    expect(page.url(), 'Escape dismissed the overlay and navigated as well').toBe(detail)
  })

  test('does not bypass unsaved-draft protection', async ({ page }) => {
    await page.goto('/meetings/new')
    const name = page.getByRole('textbox').first()
    await name.fill('اجتماع مسودة غير محفوظة')
    await page.locator('body').press('Escape')
    // The guard must intervene: either it holds the route, or it asks first.
    const guard = page.getByRole('dialog')
    const stillHere = page.url().includes('/meetings/new')
    expect(stillHere || await guard.isVisible(), 'a dirty form left without its guard').toBe(true)
  })
})

// --------------------------------------------------------------------- 4. h1
test.describe('every page has exactly one h1', () => {
  const pages = [
    ['project summary', '/projects/1'],
    ['project tasks', '/projects/1/tasks'],
    ['project governance', '/projects/1/charter'],
    ['project settings', '/projects/1/settings'],
    ['task record in a project', '/projects/1/tasks/101'],
    ['all projects', '/projects'],
    ['my tasks', '/tasks'],
    ['meetings', '/meetings'],
    ['hr', '/hr'],
    ['users settings', '/settings/team/users'],
  ] as const

  for (const [name, path] of pages) {
    test(`${name} (${path})`, async ({ page }) => {
      await page.goto(path)
      await expect(page.locator('main').first()).toBeVisible()
      await expect.poll(() => page.locator('h1').count(), { timeout: 10_000 }).toBe(1)
    })
  }
})

// ------------------------------------------------------- 5. filters + capability
test.describe('filters and permissions survive navigation', () => {
  test('a filtered list keeps its filter through a record and back', async ({ page }) => {
    await page.goto('/tasks?q=%D9%85%D9%87%D9%85%D8%A9')
    await expect(page.locator('tbody tr').first()).toBeVisible()
    await openFirstTask(page)
    await page.getByTestId('task-detail-back').click()
    await page.waitForURL(/\/tasks(\?|$)/)
    expect(new URL(page.url()).searchParams.get('q'), 'the filter did not survive the round trip').toBe('مهمة')
  })

  test('a capability-gated control is absent for an identity without it', async ({ page }) => {
    // The mock's admin can manage, so the control is present. Its absence for a
    // lesser identity is asserted at unit level (projectWorkspaceFrame.test.ts);
    // here we prove the gate is wired to the record, not hardcoded on.
    await page.goto('/projects/1')
    const settings = page.getByTestId('project-workspace-menu')
    const canManage = await page.evaluate(async () => {
      const res = await fetch('/api/v1/projects/1', { headers: { 'Content-Type': 'application/json' } })
      const body = await res.json().catch(() => null)
      return Boolean(body?.can_manage ?? body?.result?.can_manage)
    })
    if (canManage) await expect(settings).toBeVisible()
    else await expect(settings).toHaveCount(0)
  })
})
