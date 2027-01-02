import { appendFileSync, mkdirSync, readFileSync } from 'node:fs'
import { dirname } from 'node:path'
import { test, type BrowserContext } from '@playwright/test'
import { ACCEPTANCE_ORIGIN, signIn, type SeededAccount } from '../support/realOdooSession'
import { runCase, type Harness, type QaCase } from './runner'

const planPath = process.env.E2E_QA_PLAN
const resultsPath = process.env.E2E_QA_RESULTS
if (!planPath || !resultsPath) throw new Error('E2E_QA_PLAN and E2E_QA_RESULTS are required')
const plan = JSON.parse(readFileSync(planPath, 'utf8')) as { cases: QaCase[] }
mkdirSync(dirname(resultsPath), { recursive: true })

// One sign-in per account: a case reuses the session until something (a sign-out case) ends it.
const sessions = new Map<SeededAccount, Awaited<ReturnType<BrowserContext['storageState']>>>()

const harness: Harness = {
  origin: ACCEPTANCE_ORIGIN,
  session: account => sessions.get(account),
  async signIn(context, page, account) {
    if (sessions.has(account) && (await page.request.get('/api/v1/me')).status() === 200) return
    await signIn(page, account)
    sessions.set(account, await context.storageState())
  },
}

// The repository and its job logs are public: no screenshot is taken, and a case that fails or is blocked still passes
// here, so only the screened report says what happened to it.
for (const qaCase of plan.cases) {
  test(qaCase.id, async ({ browser }) => {
    test.setTimeout(10 * 60_000) // every browser call is bounded by the runner
    const { status, reason, path } = await runCase(browser, qaCase, harness)
    const { id, area, source, requirement, account, fingerprint } = qaCase
    appendFileSync(resultsPath, `${JSON.stringify({ id, area, source, requirement, account, fingerprint, status, reason, path })}\n`)
  })
}
