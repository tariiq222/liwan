import { appendFileSync, mkdirSync, readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { test, type Browser, type BrowserContext, type Page } from '@playwright/test'
import { ACCEPTANCE_ORIGIN, signIn, type SeededAccount } from '../support/realOdooSession'

// Runs the plan tools/daily_qa.py built: a finite set of declarative steps over closed values. Nothing in the plan is
// evaluated as code or used as a selector expression, and the browser reaches the scratch stack only.

type Step =
  | { do: 'goto' | 'path_is', path: string }
  | { do: 'click' | 'double_click', role: 'button' | 'link' | 'tab' | 'menuitem' | 'checkbox' | 'radio' | 'switch' | 'option' | 'combobox', name: string }
  | { do: 'fill', name: string, value: keyof typeof VALUES }
  | { do: 'press', key: string }
  | { do: 'see' | 'not_see', name: string }
  | { do: 'reload' | 'back' | 'new_tab' | 'switch_tab' | 'drop_next_write' | 'phone' | 'rendered' | 'fits' }

interface QaCase {
  id: string
  area: string
  source: 'smoke' | 'ai'
  requirement: string | null
  account: SeededAccount | 'anonymous'
  steps: Step[]
  fingerprint: string
}

interface Attempt {
  /** error: a server or page error. unmet: an expectation failed. blocked: a step could not be performed. */
  status: 'ok' | 'error' | 'unmet' | 'blocked'
  reason: string
  path: string
  page: Page
}

const VALUES = {
  arabic: 'اختبار يومي',
  long: 'س'.repeat(600),
  empty: '',
  spaces: '   ',
  negative: '-1',
  huge: '999999999999999',
  past_date: '2000-01-01',
  future_date: '2099-12-31',
  markup: '<b>اختبار</b>',
  emoji: '✅ اختبار',
  bad_email: 'not-an-email',
  bad_phone: '000',
}
const STEP_TIMEOUT = 8_000
const LOCAL_HOSTS = ['localhost', '127.0.0.1']

// The titles of app/error.vue. A page this stack does not serve is coverage that did not happen, not a pass.
const errorTitles = (JSON.parse(readFileSync('i18n/locales/ar/common.json', 'utf8')) as {
  errors: Record<'pageNotFoundTitle' | 'pageUnavailableTitle' | 'pageErrorTitle', string>
}).errors

class PageUnavailable extends Error {}

const planPath = process.env.E2E_QA_PLAN
const resultsPath = process.env.E2E_QA_RESULTS
if (!planPath || !resultsPath) throw new Error('E2E_QA_PLAN and E2E_QA_RESULTS are required')
const plan = JSON.parse(readFileSync(planPath, 'utf8')) as { cases: QaCase[] }
mkdirSync(dirname(resultsPath), { recursive: true })

const isExpectation = (step: Step) => ['see', 'not_see', 'path_is', 'rendered', 'fits'].includes(step.do)

async function settle(page: Page) {
  await page.waitForLoadState('load')
  await page.waitForLoadState('networkidle', { timeout: STEP_TIMEOUT }).catch(() => undefined) // live pages never go idle
}

const showsTitle = (page: Page, title: string) => page.getByText(title, { exact: true }).isVisible().catch(() => false)

async function perform(page: Page, step: Step) {
  const options = { timeout: STEP_TIMEOUT }
  switch (step.do) {
    case 'goto': await page.goto(step.path); await settle(page); break
    case 'click': await page.getByRole(step.role, { name: step.name, exact: true }).first().click(options); await settle(page); break
    case 'double_click': await page.getByRole(step.role, { name: step.name, exact: true }).first().dblclick(options); await settle(page); break
    case 'fill': await page.getByLabel(step.name, { exact: true }).first().fill(VALUES[step.value], options); break
    case 'press': await page.keyboard.press(step.key); await settle(page); break
    case 'reload': await page.reload(); await settle(page); break
    case 'back': await page.goBack(); await settle(page); break
    case 'phone': await page.setViewportSize({ width: 390, height: 844 }); break
    case 'see': await page.getByText(step.name).filter({ visible: true }).first().waitFor(options); break
    case 'not_see': await page.getByText(step.name).filter({ visible: true }).first().waitFor({ state: 'hidden', ...options }); break
    case 'path_is': await page.waitForURL(url => url.pathname === step.path, options); break
    case 'rendered':
      await page.waitForFunction(() => document.body.innerText.trim().length > 0, undefined, options)
      if (await showsTitle(page, errorTitles.pageNotFoundTitle) || await showsTitle(page, errorTitles.pageUnavailableTitle)) throw new PageUnavailable()
      if (await showsTitle(page, errorTitles.pageErrorTitle)) throw new Error('error page')
      break
    case 'fits':
      if (!await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)) throw new Error('horizontal overflow')
      break
    default: throw new Error(`unknown step ${step.do}`)
  }
}

// One sign-in per account: a case reuses the session until something (a sign-out case) ends it.
const sessions = new Map<SeededAccount, Awaited<ReturnType<BrowserContext['storageState']>>>()

async function signedIn(context: BrowserContext, page: Page, account: SeededAccount) {
  if (sessions.has(account) && (await page.request.get('/api/v1/me')).status() === 200) return
  await signIn(page, account)
  sessions.set(account, await context.storageState())
}

async function attempt(browser: Browser, qaCase: QaCase): Promise<Attempt> {
  const storageState = qaCase.account === 'anonymous' ? undefined : sessions.get(qaCase.account)
  const context = await browser.newContext({ baseURL: ACCEPTANCE_ORIGIN, locale: 'ar-SA', extraHTTPHeaders: { origin: ACCEPTANCE_ORIGIN }, storageState })
  await context.route('**/*', route => LOCAL_HOSTS.includes(new URL(route.request().url()).hostname) ? route.continue() : route.abort())
  const errors: string[] = []
  const watch = (page: Page) => {
    page.on('pageerror', () => errors.push('page_error'))
    page.on('response', (response) => { if (response.status() >= 500) errors.push(`http_${response.status()}`) })
  }
  context.on('page', watch)
  const tabs = [await context.newPage()]
  let active = 0
  let path = '/'
  const end = (status: Attempt['status'], reason: string): Attempt => {
    const error = errors[0]
    return { status: error ? 'error' : status, reason: error ?? reason, path, page: tabs[active]! }
  }
  if (qaCase.account !== 'anonymous') await signedIn(context, tabs[0]!, qaCase.account)
  for (const step of qaCase.steps) {
    const page = tabs[active]!
    if (step.do === 'goto') path = step.path
    try {
      if (step.do === 'new_tab') {
        const tab = await context.newPage()
        await tab.goto(page.url())
        await settle(tab)
        active = tabs.push(tab) - 1
      }
      else if (step.do === 'switch_tab') {
        active = (active + 1) % tabs.length
        await tabs[active]!.bringToFront()
      }
      else if (step.do === 'drop_next_write') {
        await page.route('**/api/**', route => route.request().method() === 'GET' ? route.fallback() : route.abort(), { times: 1 })
      }
      else {
        await perform(page, step)
      }
    }
    catch (error) {
      if (error instanceof PageUnavailable) return end('blocked', 'page_unavailable')
      // The message may carry page content; only the kind of step is kept.
      return end(isExpectation(step) ? 'unmet' : 'blocked', `step_${step.do}`)
    }
  }
  return end('ok', 'ok')
}

for (const qaCase of plan.cases) {
  test(qaCase.id, async ({ browser }) => {
    const record = (status: string, reason: string, path: string) => {
      const { id, area, source, requirement, account, fingerprint } = qaCase
      appendFileSync(resultsPath, `${JSON.stringify({ id, area, source, requirement, account, fingerprint, status, reason, path })}\n`)
    }
    let first: Attempt
    try {
      first = await attempt(browser, qaCase)
    }
    catch {
      record('blocked', 'sign_in', '/login')
      return
    }
    if (first.status === 'ok' || first.status === 'blocked') {
      record(first.status === 'ok' ? 'pass' : 'blocked', first.reason, first.path)
      await first.page.context().close()
      return
    }
    await first.page.context().close()
    const second = await attempt(browser, qaCase)
    // A model's expectation can be wrong, so only a server or page error, or a checked-in case, confirms a failure.
    const confirmed = second.status === first.status && (second.status === 'error' || qaCase.source === 'smoke')
    const status = confirmed ? 'fail' : second.status === first.status ? 'review' : 'flaky'
    if (confirmed && process.env.E2E_QA_SHOTS && !['anonymous', 'no_roles', 'reader'].includes(qaCase.account) && !['access', 'onboarding'].includes(qaCase.area)) {
      await second.page.screenshot({ path: join(process.env.E2E_QA_SHOTS, `${qaCase.id}.png`), mask: [second.page.locator('input')] })
    }
    record(status, first.reason, first.path)
    await second.page.context().close()
  })
}
