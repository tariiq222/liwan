import type { Pool } from 'pg'
import { requireInvoiceCutoff, type Config } from '../config.js'
import type { ReleaseAdmission } from '../shared/release-admission.js'
import { createSourceClient } from './client.js'
import { syncDelayedIssues } from './delayed-issues.js'
import { recoverDeliveries } from './delivery-recovery.js'
import { runEvaluatePass } from './evaluate-pass.js'
import { runFoundingPass } from './founding.js'
import type { FoundingContext } from './founding-state.js'
import { pruneIssues } from './issues.js'
import { runInvoicesPullPass } from './paid-invoices.js'
import { runPullPass, type PullResult } from './pull.js'
import { reportUsages } from './usage-report.js'
import { USAGE_REPORT_INTERVAL_MS, sendDueWritebacks } from './writeback.js'

// The background jobs of the billing source for the shared worker (README section 10). `tick()` never awaits the network: like the usage
// collector it starts a single-flight run for each job that is due, and the worker's maintenance pass goes on.

const EVALUATE_EVERY_MS = 30_000
const FOUNDING_EVERY_MS = 30_000
const RECOVER_EVERY_MS = 30_000
const WRITEBACKS_EVERY_MS = 15_000
const ISSUES_EVERY_MS = 60_000
/** A failing job is logged in full at most this often. */
const FAILURE_LOG_INTERVAL_MS = 60_000
const PULL_BACKOFF_CAP_MS = 60 * 60_000

export type ScheduledJob = {
  name: string
  periodMs: number
  /** May answer the delay until its next run (the pull backs off after a failure); otherwise `periodMs` after it ended. */
  run(): Promise<void | { nextInMs: number }>
}

/** The pull repeats every interval; each failed pass in a row doubles the wait, up to the longer of an hour and the interval. */
export function pullBackoffMs(intervalMs: number, consecutiveFailures: number): number {
  return Math.min(Math.max(intervalMs, PULL_BACKOFF_CAP_MS), intervalMs * 2 ** Math.max(0, consecutiveFailures - 1))
}

/** Starts each due job at most once at a time. A job the release admission fences is not started; a job that throws is logged and runs again on its period. */
export function createJobScheduler(jobs: readonly ScheduledJob[], deps: { signal: AbortSignal; admission?: ReleaseAdmission; log: (message: string, error?: unknown) => void; now?: () => number }): { tick(): void; idle(): Promise<void> } {
  const now = deps.now ?? Date.now
  const state = jobs.map(job => ({ job, nextAt: 0, lastLoggedAt: -Infinity, running: undefined as Promise<void> | undefined }))
  return {
    tick() {
      for (const entry of state) {
        if (entry.running || now() < entry.nextAt || deps.signal.aborted) continue
        const work = async () => {
          let delayMs = entry.job.periodMs
          try { delayMs = (await entry.job.run())?.nextInMs ?? delayMs } catch (error) {
            if (now() - entry.lastLoggedAt >= FAILURE_LOG_INTERVAL_MS) { entry.lastLoggedAt = now(); deps.log(`billing source job ${entry.job.name} failed`, error) }
          }
          entry.nextAt = now() + delayMs
        }
        const started = deps.admission ? deps.admission.dispatch(work) : work()
        if (started) entry.running = started.finally(() => { entry.running = undefined })
      }
    },
    async idle() { await Promise.allSettled(state.map(entry => entry.running)) },
  }
}

export function createBillingSourceRunner(options: { pool: Pool; config: Config; signal: AbortSignal; admission?: ReleaseAdmission; log: (message: string, error?: unknown) => void }): { tick(): void; idle(): Promise<void> } {
  const { pool, signal, log } = options
  const settings = options.config.billingSource
  if (!settings) throw new Error('billing_source_not_configured')
  if (!settings.key) throw new Error('LIWAN_BILLING_SOURCE_KEY is required by the shared worker when LIWAN_BILLING_SOURCE_MAPPING is set')
  const invoicesFrom = requireInvoiceCutoff(settings)
  const client = createSourceClient({ sourceUrl: settings.sourceUrl, key: settings.key, signal })
  const ctx: FoundingContext = { mapping: settings.mapping, now: () => new Date(), supportAccount: options.config.founding?.supportAccount }
  /** Each feed is a job of its own: a failing one backs off without delaying the other. */
  const pullJob = (name: string, runPass: () => Promise<PullResult>): ScheduledJob => ({ name, periodMs: settings.pullIntervalMs, run: async () => {
    const result = await runPass()
    return result.state === 'failed' ? { nextInMs: pullBackoffMs(settings.pullIntervalMs, result.consecutiveFailures) } : undefined
  } })
  const jobs: ScheduledJob[] = [
    // First: it records whether founding is on before the pull stores a new subscription.
    { name: 'founding', periodMs: FOUNDING_EVERY_MS, run: () => runFoundingPass(pool, { client, config: options.config, signal, log }) },
    pullJob('pull', () => runPullPass(pool, { client, ctx, pullIntervalMs: settings.pullIntervalMs, signal, log })),
    pullJob('pull-invoices', () => runInvoicesPullPass(pool, { client, ctx: { ...ctx, invoicesFrom }, signal, log })),
    { name: 'evaluate-pass', periodMs: EVALUATE_EVERY_MS, run: async () => { await runEvaluatePass(pool, { ctx, signal, log }) } },
    { name: 'recover-deliveries', periodMs: RECOVER_EVERY_MS, run: () => recoverDeliveries(pool, ctx.now()) },
    { name: 'writebacks', periodMs: WRITEBACKS_EVERY_MS, run: async () => { await sendDueWritebacks(pool, { client, signal, log }) } },
    { name: 'usage-report', periodMs: USAGE_REPORT_INTERVAL_MS, run: async () => { await reportUsages(pool, settings.mapping, { signal }) } },
    { name: 'issues', periodMs: ISSUES_EVERY_MS, run: async () => {
      await syncDelayedIssues(pool, { alertAfterMs: settings.alertAfterMs, now: ctx.now() })
      await pruneIssues(pool, ctx.now())
    } },
  ]
  return createJobScheduler(jobs, { signal, admission: options.admission, log })
}
