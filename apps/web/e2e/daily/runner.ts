import { readFileSync } from 'node:fs'
import type { Browser, BrowserContext, Page, Route } from '@playwright/test'
import type { SeededAccount } from '../support/realOdooSession'

// Runs one case of the plan tools/daily_qa_cases.py built: a finite set of declarative steps over closed values. Nothing in
// the plan is evaluated as code or used as a selector expression, and the browser reaches the scratch stack only.

export type Step =
  | { do: 'goto' | 'path_is', path: string }
  | { do: 'click' | 'double_click', role: 'button' | 'link' | 'tab' | 'menuitem' | 'checkbox' | 'radio' | 'switch' | 'option' | 'combobox', name: string }
  | { do: 'fill', name: string, value: keyof typeof VALUES }
  | { do: 'press', key: string }
  | { do: 'see' | 'not_see', name: string }
  | { do: 'reload' | 'back' | 'new_tab' | 'switch_tab' | 'drop_next_write' | 'phone' | 'rendered' | 'fits' }

export interface QaCase {
  id: string
  area: string
  /** checked in, permanent, stored and awaiting a second clean run, or the model's of today */
  source: 'smoke' | 'regression' | 'pending' | 'ai'
  /** Further areas the same behaviour covers; it runs once. */
  also?: string[]
  requirement: string | null
  account: SeededAccount | 'anonymous'
  steps: Step[]
  /** Per page of the area, what this account gets there: `open`, `deny`, `locked` (the locked-application view), or the path it is sent to instead. */
  access: Record<string, string>
  fingerprint: string
}

export interface Harness {
  origin: string
  /** The stored session of an account that already signed in, if any. */
  session(account: SeededAccount): Awaited<ReturnType<BrowserContext['storageState']>> | undefined
  /** Leaves PAGE's context signed in as ACCOUNT, or throws. */
  signIn(context: BrowserContext, page: Page, account: SeededAccount): Promise<void>
  /** Synthetic pages for the runner's own test. */
  prepare?(context: BrowserContext): Promise<void>
  stepTimeout?: number
}

interface Attempt {
  /** error: a server or page error. unmet: the page failed an expectation. blocked: the case was not exercised. */
  status: 'ok' | 'error' | 'unmet' | 'blocked'
  reason: string
  path: string
  /** A case that may be stored saw its last expectation already met before it acted, so it proves nothing. */
  vacuous?: true
}

export interface Outcome {
  status: 'pass' | 'fail' | 'review' | 'flaky' | 'blocked'
  reason: string
  path: string
  vacuous?: true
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
// Bounds every browser call without its own timeout, so a hung page ends the case instead of the test run.
const CALL_TIMEOUT = 30_000
const LOCAL_HOSTS = ['localhost', '127.0.0.1']
const READ_METHODS = ['GET', 'HEAD', 'OPTIONS']
/** A step whose own failure says something about the page; any other step that cannot run leaves the case unexercised. */
const PAGE_STEPS = ['goto', 'reload', 'back', 'see', 'not_see', 'path_is', 'rendered', 'fits']
const ACTION_STEPS = ['click', 'double_click', 'fill', 'press']

// The titles of app/error.vue.
const errorTitles = (JSON.parse(readFileSync('i18n/locales/ar/common.json', 'utf8')) as {
  errors: Record<'pageForbiddenTitle' | 'pageNotFoundTitle' | 'pageUnavailableTitle', string>
}).errors

type PageState = 'open' | 'denied' | 'plan_closed' | 'section_disabled' | 'not_found' | 'error_page'

async function pageState(page: Page): Promise<PageState> {
  const shows = (testId: string) => page.getByTestId(testId).isVisible()
  const titled = (title: string) => page.getByText(title, { exact: true }).first().isVisible()
  if (await shows('locked-application')) return 'plan_closed'
  if (await shows('section-disabled')) return 'section_disabled'
  if (!await shows('app-error')) return 'open'
  if (await titled(errorTitles.pageForbiddenTitle)) return 'denied'
  if (await titled(errorTitles.pageUnavailableTitle)) return 'plan_closed'
  return await titled(errorTitles.pageNotFoundTitle) ? 'not_found' : 'error_page'
}

type Failure = Pick<Attempt, 'status' | 'reason'>

/** What is wrong with the page a `goto PATH` led to, given what the account is expected to get there. */
async function visitFailure(page: Page, qaCase: QaCase, path: string, timeout: number): Promise<Failure | null> {
  const expected = qaCase.access[path]
  if (!expected) return { status: 'blocked', reason: 'no_expectation' }
  await page.waitForFunction(() => document.body.innerText.trim().length > 0, undefined, { timeout })
  const at = new URL(page.url()).pathname
  if (qaCase.account !== 'anonymous' && at === '/login' && expected !== '/login') return { status: 'blocked', reason: 'signed_out' }
  const state = await pageState(page)
  // A page this stack does not serve is coverage that did not happen, unless the account is expected to see it locked.
  if (state === 'plan_closed' && expected === 'locked') return null
  if (state === 'plan_closed' || state === 'section_disabled') return { status: 'blocked', reason: state }
  if (state === 'not_found' || state === 'error_page') return { status: 'unmet', reason: state }
  if (state === 'denied') return expected === 'deny' ? null : { status: 'unmet', reason: 'unexpected_deny' }
  if (expected === 'deny' || expected === 'locked') return { status: 'unmet', reason: 'unexpected_access' }
  // A page may open on one of its own sub-pages (the first channel, for instance).
  const arrived = expected === 'open' ? at === path || at.startsWith(`${path}/`) : at === expected
  return arrived ? null : { status: 'unmet', reason: 'unexpected_redirect' }
}

async function settle(page: Page, timeout: number) {
  await page.waitForLoadState('load')
  await page.waitForLoadState('networkidle', { timeout }).catch(() => undefined) // live pages never go idle
}

/** Aborts the first request of PAGE that would change data; reads pass and do not use up the fault. */
async function dropNextWrite(page: Page, dropped: () => void) {
  let done = false
  // The handler stays until the context closes. Unrouting while another request is on its way makes Playwright send
  // that request to the network and still hand it to the next handler ("Route is already handled").
  const drop = async (route: Route) => {
    if (done || READ_METHODS.includes(route.request().method())) return route.fallback()
    done = true
    dropped()
    await route.abort()
  }
  await page.route('**/api/**', drop)
}

async function perform(page: Page, step: Step, timeout: number) {
  const options = { timeout }
  switch (step.do) {
    case 'goto': await page.goto(step.path); await settle(page, timeout); break
    case 'click': await page.getByRole(step.role, { name: step.name, exact: true }).first().click(options); await settle(page, timeout); break
    case 'double_click': await page.getByRole(step.role, { name: step.name, exact: true }).first().dblclick(options); await settle(page, timeout); break
    case 'fill': await page.getByLabel(step.name, { exact: true }).first().fill(VALUES[step.value], options); break
    case 'press': await page.keyboard.press(step.key); await settle(page, timeout); break
    case 'reload': await page.reload(); await settle(page, timeout); break
    case 'back': await page.goBack(); await settle(page, timeout); break
    case 'phone': await page.setViewportSize({ width: 390, height: 844 }); break
    case 'see': await page.getByText(step.name).filter({ visible: true }).first().waitFor(options); break
    case 'not_see': await page.getByText(step.name).filter({ visible: true }).first().waitFor({ state: 'hidden', ...options }); break
    case 'path_is': await page.waitForURL(url => url.pathname === step.path, options); break
    case 'rendered': break // the visit check of the preceding goto
    case 'fits':
      if (!await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)) throw new Error('horizontal overflow')
      break
    default: throw new Error(`unknown step ${step.do}`)
  }
}

/** Whether the positive expectation STEP is met right now, without waiting for it. */
async function holds(page: Page, step: Step) {
  if (step.do === 'see') return page.getByText(step.name).filter({ visible: true }).first().isVisible()
  return step.do === 'path_is' && new URL(page.url()).pathname === step.path
}

async function exercise(context: BrowserContext, qaCase: QaCase, harness: Harness): Promise<Attempt> {
  const timeout = harness.stepTimeout ?? STEP_TIMEOUT
  context.setDefaultTimeout(CALL_TIMEOUT)
  await context.route('**/*', route => LOCAL_HOSTS.includes(new URL(route.request().url()).hostname) ? route.continue() : route.abort())
  await harness.prepare?.(context)
  const errors: string[] = []
  // The product's own 503 under /api/ai/ means it had no assistant to talk to (a stack started without one, or one
  // that stopped answering), so the case was not exercised: never a pass, and not a product failure either.
  let assistantAbsent = false
  const watch = (page: Page) => {
    page.on('pageerror', () => errors.push('page_error'))
    page.on('response', (response) => {
      if (response.status() === 503 && new URL(response.url()).pathname.startsWith('/api/ai/')) assistantAbsent = true
      else if (response.status() >= 500) errors.push(`http_${response.status()}`)
    })
  }
  context.on('page', watch)
  const tabs = [await context.newPage()]
  let active = 0
  let path = '/'
  let faults = 0
  let dropped = 0
  const storable = qaCase.source === 'ai' || qaCase.source === 'pending'
  let vacuous: boolean | undefined
  const end = (status: Attempt['status'], reason: string): Attempt => {
    const error = errors[0]
    if (error) return { status: 'error', reason: error, path }
    if (assistantAbsent) return { status: 'blocked', reason: 'assistant_not_running', path }
    // A write fault that never hit a write tested nothing, whatever the later steps saw.
    if (dropped < faults) return { status: 'blocked', reason: 'no_write_dropped', path }
    return { status, reason, path, ...(vacuous && { vacuous }) }
  }
  if (qaCase.account !== 'anonymous') {
    try {
      await harness.signIn(context, tabs[0]!, qaCase.account)
    }
    catch {
      return end('blocked', 'auth_failed')
    }
  }
  for (const step of qaCase.steps) {
    const page = tabs[active]!
    if (step.do === 'goto') path = step.path
    try {
      if (storable && vacuous === undefined && ACTION_STEPS.includes(step.do)) vacuous = await holds(page, qaCase.steps.at(-1)!)
      if (step.do === 'new_tab') {
        const tab = await context.newPage()
        await tab.goto(page.url())
        await settle(tab, timeout)
        active = tabs.push(tab) - 1
      }
      else if (step.do === 'switch_tab') {
        active = (active + 1) % tabs.length
        await tabs[active]!.bringToFront()
      }
      else if (step.do === 'drop_next_write') {
        faults += 1
        await dropNextWrite(page, () => { dropped += 1 })
      }
      else {
        await perform(page, step, timeout)
        if (step.do === 'goto') {
          const failure = await visitFailure(page, qaCase, step.path, timeout)
          if (failure) return end(failure.status, failure.reason)
        }
      }
    }
    catch {
      // The message may carry page content; only the kind of step is kept.
      return end(PAGE_STEPS.includes(step.do) ? 'unmet' : 'blocked', `step_${step.do}`)
    }
  }
  // A later click or reload may land on a broken page that no step looks at.
  const state = await pageState(tabs[active]!)
  return state === 'not_found' || state === 'error_page' ? end('unmet', state) : end('ok', 'ok')
}

async function attempt(browser: Browser, qaCase: QaCase, harness: Harness): Promise<Attempt> {
  const storageState = qaCase.account === 'anonymous' ? undefined : harness.session(qaCase.account)
  const context = await browser.newContext({ baseURL: harness.origin, locale: 'ar-SA', extraHTTPHeaders: { origin: harness.origin }, storageState })
  try {
    return await exercise(context, qaCase, harness)
  }
  finally {
    await context.close()
  }
}

/**
 * Runs a case, and once more when the page failed it. A checked-in or permanent case failing twice is confirmed. A
 * model's expectation can be wrong, so its case, and one still awaiting promotion, is confirmed only by a repeated server
 * or page error, or by a repeated contradiction of the checked-in access expectations. A permanent case proved that its
 * steps can be done, so a step it can no longer do is a failure of the page too.
 */
export async function runCase(browser: Browser, qaCase: QaCase, harness: Harness): Promise<Outcome> {
  try {
    const unexercised = (run: Attempt) => run.status === 'blocked'
      && !(qaCase.source === 'regression' && run.reason.startsWith('step_'))
    const first = await attempt(browser, qaCase, harness)
    if (first.status === 'ok') return { ...first, status: 'pass' }
    if (unexercised(first)) return { ...first, status: 'blocked' }
    const second = await attempt(browser, qaCase, harness)
    if (unexercised(second)) return { ...second, status: 'blocked' }
    if (second.status === 'ok') return { ...first, status: 'flaky' }
    const both = [first, second]
    const confirmed = qaCase.source === 'smoke' || qaCase.source === 'regression' || both.every(run => run.status === 'error')
      || both.every(run => run.reason.startsWith('unexpected_'))
    return { ...first, status: confirmed ? 'fail' : 'review' }
  }
  catch {
    return { status: 'blocked', reason: 'exception', path: '/' }
  }
}
