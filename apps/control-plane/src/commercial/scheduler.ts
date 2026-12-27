import type { Pool } from 'pg'
import type { Config } from '../config.js'
import { processFulfillmentOutbox } from './fulfillment.js'
import { claimOutbox, completeOutbox, releaseOutbox } from './outbox.js'
import { onFoundedWorkspaceDelivered, onSubscriptionActivated, sendInvitationOutbox, settleFailedInvitationOutbox } from './invitations.js'
import { runWorkspaceLookups } from './workspace-lookup.js'
import { reconcileUnknownAttempts } from './payments.js'
import { recoverInterrupted } from '../shared/subscription-reconcile.js'
import { generateRenewals, applyDunning } from './renewals.js'
import { chargeSavedCards } from './saved-card-charges.js'
import { expireTrials } from './trial-expiry.js'
import { processFreeBaseLocks } from './free-base-lock.js'
import { syncTenantStatus, type TenantStatusRunner } from './suspension.js'
import { returnOriginFromEnv, unusableReturnOrigin } from './return-origin.js'
import { sendTrialNotices } from './trial-notices.js'
import { sendWorkspaceDelayNotices } from './workspace-delay-notice.js'
import { purgeContactRequests, sendContactNotices } from '../public-site/contact-requests.js'
import { sendOverLimitNotices } from './over-limit-notices.js'
import { sendBillingNotices } from './billing-notices.js'
import { sendCancellationNotices } from './cancellation-notices.js'
import { expireDeletionCodes, markDueDeletions } from './tenant-deletion.js'
import { sendTenantDeletionNotices } from './tenant-deletion-notices.js'
import { queueLastCalls, runTenantDeletions, tenantDeletionMode } from './tenant-deletion-run.js'
import type { DeletionEffects } from './tenant-deletion-effects.js'
import { sendAdminLoginNotices } from './admin-login.js'
import { processRefundOutbox } from './settlements.js'
import { processTokenDeletions } from './payment-token-deletion.js'
import { recoverPaidFulfillment } from './paid-fulfillment-recovery.js'
import type { PaymentAdapter } from './payment-adapter.js'
import type { MailAdapter } from './mail-adapter.js'
import type { TelegramSender } from './telegram-adapter.js'
import { sendVendorAlerts } from './vendor-alerts.js'
import { existsSync } from 'node:fs'
import { join } from 'node:path'
import { loadSharedRuntimeConfig } from '../shared/runtime-config.js'
import { collectUsage, FRESH_MS, type UsageObserveRunner } from './usage-collector.js'
import { logText } from '../log-text.js'
import { beat, HEARTBEAT_INTERVAL_MS } from '../service-health.js'
import type { ReleaseAdmission } from '../shared/release-admission.js'

type Env = Record<string, string | undefined>
export type CommercialSchedulerOptions = {
  pool: Pool; config: Config; env: Env; clock?: () => number
  paymentAdapter?: PaymentAdapter; mailAdapter?: MailAdapter
  /** Owner alert channel; without it vendor alerts go by email only. */
  telegramSender?: TelegramSender
  subscriptionRunner?: Parameters<typeof recoverInterrupted>[1] extends infer O ? (O extends { runner?: infer R } ? R : never) : never
  usageRunner?: UsageObserveRunner
  /** Pushes a tenant's suspended or active status to Odoo; without it a suspension changes the control plane only. */
  tenantStatusRunner?: TenantStatusRunner
  /** Carries out the final deletion of a workspace (needs the shared runtime and the registry); without it a request waits at the end of its hold. The kill switch is `LIWAN_TENANT_DELETION_ENABLED=true`. */
  tenantDeletionEffects?: DeletionEffects
  /** Worker shutdown: stops the background usage run before its next target, and starts no further job or mail in a tick. */
  signal?: AbortSignal
  admission?: ReleaseAdmission
  log?: (message: string, err?: unknown) => void
}

/** A usage run may use 80% of the interval, so the next one starts on time and a tenant is revisited about every interval. */
export const usageBudgetMs = (intervalMs: number) => Math.floor(intervalMs * 0.8)

/** A tenant sampled at the start of one run and at the end of the next is INTERVAL + BUDGET (1.8 x interval) apart;
 * that must stay inside the freshness window (500 s for 15 min), or a downgrade check can find no fresh sample. */
export const USAGE_MAX_INTERVAL_MS = Math.floor(FRESH_MS / 1.8)

const posInt = (v: string | undefined, d: number) => { const n = Number(v); return Number.isFinite(n) && n > 0 ? Math.floor(n) : d }

/** True while the shared runtime is owned by someone else: the runtime-gate directory exists, or a shared
 * provision/backup/restore job is claimed (state 'running'), whose effect refuses to release the gate beside another
 * effect container. A running `reconfigure` makes no such check and holds back its own tenant only (`tenantId`). A running `capture` holds
 * back nobody: like the scheduled backup it runs outside the shared runtime and its gate, beside whatever the tenant does.
 * Reads only; a read failure counts as busy. */
export function sharedRuntimeBusy(pool: Pool, config: Config, log?: (message: string, error?: unknown) => void): (tenantId?: string) => Promise<boolean> {
  return async tenantId => {
    if (config.sharedRuntimeConfigPath) {
      let stateDir: string
      // An unreadable runtime config still pauses collection, but it is logged as what it is.
      try { stateDir = loadSharedRuntimeConfig(config.sharedRuntimeConfigPath).stateDir }
      catch (error) { try { log?.('invalid shared runtime config; usage collection stays paused', error) } catch { /* never throw */ } return true }
      if (existsSync(join(stateDir, 'runtime-gate'))) return true
    }
    return ((await pool.query("SELECT 1 FROM shared_jobs WHERE state='running' AND payload->>'operation' IS DISTINCT FROM 'capture' AND (payload->>'operation' IS DISTINCT FROM 'reconfigure' OR control_tenant_id=$1) LIMIT 1", [tenantId ?? null])).rowCount ?? 0) > 0
  }
}

export function createCommercialScheduler(o: CommercialSchedulerOptions) {
  const { pool, config, env } = o
  const clock = o.clock ?? Date.now
  const log = o.log ?? ((m: string, e?: unknown) => console.error('[commercial-scheduler] %s %s', logText(m), logText(e ?? '')))
  const reconcileEvery = posInt(env.LIWAN_COMMERCIAL_RECONCILE_EVERY, 10)
  // Downgrade checks need a sample younger than 15 minutes (usage.ts): the interval defaults to 5 minutes and is capped at USAGE_MAX_INTERVAL_MS.
  const usageMs = Math.min(posInt(env.LIWAN_COMMERCIAL_USAGE_INTERVAL_SEC, 300) * 1000, USAGE_MAX_INTERVAL_MS)
  let nextUsage = 0
  let lockSkipLogged = false
  const USAGE_RETRY_MS = 30_000
  let usageRun: Promise<void> | undefined
  const billingMs = posInt(env.LIWAN_COMMERCIAL_BILLING_INTERVAL_SEC, 300) * 1000
  // Payment returns and invitation links both resolve one origin per customer (the tenant's own host in shared mode).
  const returnOrigin = returnOriginFromEnv(pool, env) ?? unusableReturnOrigin
  const telegram = o.telegramSender
  let ticks = 0
  let lastBilling: number | undefined
  const startedAt = new Date(clock())
  let lastBeat: number | undefined
  let jobCounts: Record<string, { runs: number; failures: number }> = {}
  let previousTickFailed: string[] = []
  const failedJobs = () => Object.keys(jobCounts).length === 0 ? previousTickFailed : Object.entries(jobCounts).filter(([, counts]) => counts.failures > 0).map(([name]) => name)
  /** The scheduler's beat, at most every 30 s on the process clock (the write itself is stamped by the database). It is taken at the start of
   * a tick and between its jobs, so a tick that runs long (many mails, retries across tenants) is never mistaken for a stopped scheduler;
   * `final` forces it when the failed job names changed, so the end of a tick is not hidden by the throttle. A worker that is stopping no longer vouches for itself. */
  let reportedFailed = ''
  const isStopping = () => o.signal?.aborted || o.admission?.check() === false
  const pulse = async (final = false) => {
    if (isStopping()) return
    const failed_jobs = failedJobs()
    const changed = final && failed_jobs.join() !== reportedFailed
    if (!changed && lastBeat !== undefined && clock() - lastBeat < HEARTBEAT_INTERVAL_MS) return
    lastBeat = clock()
    reportedFailed = failed_jobs.join()
    await beat(pool, 'commercial_scheduler', { startedAt, log, detail: { ticks, last_billing_at: lastBilling === undefined ? null : new Date(lastBilling).toISOString(), failed_jobs } })
  }
  // After the worker shutdown signal or release fence, no new job starts; a stop waits for the job in flight only.
  const job = async (name: string, fn: () => Promise<unknown>) => {
    if (isStopping()) return
    await pulse()
    if (isStopping()) return
    const counts = jobCounts[name] ??= { runs: 0, failures: 0 }
    counts.runs++
    try { await fn() } catch (e) { counts.failures++; try { log(`${name} failed`, e) } catch { /* never throw */ } }
  }

  return {
    /** Resolves when the background usage run in flight (if any) has ended. */
    async usageIdle(): Promise<void> { await usageRun },
    async tick(): Promise<void> {
      if (isStopping()) return
      ticks++
      jobCounts = {}
      const statusRunner = o.tenantStatusRunner
      // First in the tick, so a suspension never waits behind mails or a workspace deletion; shared runtime jobs (backup, restore) go first.
      if (statusRunner) await job('tenant-status', async () => {
        const { failed } = await syncTenantStatus(pool, { runner: statusRunner, log, busy: sharedRuntimeBusy(pool, config, log) })
        if (failed.length) throw new Error(`tenant_status_push_incomplete ${failed.length}`)
      })
      await job('paid-fulfillment-recovery', () => recoverPaidFulfillment(pool, new Date(clock())))
      await job('fulfillment', () => processFulfillmentOutbox(pool, { limit: 20, enrollment: { config }, signal: o.signal }))
      await job('invitation.issue', async () => {
        for (const row of await claimOutbox(pool, ['invitation.issue'], 20)) {
          if (o.signal?.aborted) { await releaseOutbox(pool, row.id); continue }
          try {
            // A paid order names its subscription; a founded workspace has none here and names its tenant.
            const payload = row.payload as { subscription_id: string } | { tenant_id: string }
            if ('tenant_id' in payload) await onFoundedWorkspaceDelivered(pool, payload.tenant_id)
            else await onSubscriptionActivated(pool, payload.subscription_id)
            await completeOutbox(pool, row.id)
          } catch (e) {
            log(`invitation.issue ${row.id} failed (attempt ${row.attempts + 1})`, e)
            await settleFailedInvitationOutbox(pool, row, e, 'issue_failed')
          }
        }
      })
      await job('tenant-deletion-due', async () => { await expireDeletionCodes(pool); await markDueDeletions(pool); await queueLastCalls(pool) })
      if (o.mailAdapter) {
        const mail = o.mailAdapter
        await job('invitation.send', () => sendInvitationOutbox(pool, { mail, returnOrigin, smtpHost: env.LIWAN_MAIL_SMTP_HOST, signal: o.signal, log }))
        await job('workspace-lookup', () => runWorkspaceLookups(pool, { key: config.key, mail, returnOrigin, signal: o.signal, log }))
        if (config.contactNotifyEmail) { const to = config.contactNotifyEmail; await job('contact-notices', () => sendContactNotices(pool, { mail, to, signal: o.signal, log })) }
        await job('workspace-delay-notices', () => sendWorkspaceDelayNotices(pool, { now: new Date(clock()), mail, signal: o.signal }))
        await job('trial-notices', () => sendTrialNotices(pool, { now: new Date(clock()), mail, returnOrigin, signal: o.signal }))
        await job('billing-notices', () => sendBillingNotices(pool, { now: new Date(clock()), mail, returnOrigin, chargeTarget: o.paymentAdapter ? { provider: o.paymentAdapter.provider, mode: o.paymentAdapter.mode } : undefined, signal: o.signal }))
        await job('cancellation-notices', () => sendCancellationNotices(pool, { now: new Date(clock()), mail, returnOrigin, signal: o.signal }))
        await job('tenant-deletion-notices', () => sendTenantDeletionNotices(pool, { mail, returnOrigin, signal: o.signal }))
        await job('over-limit-notices', () => sendOverLimitNotices(pool, { mail, returnOrigin, signal: o.signal }))
        await job('admin-login-notices', () => sendAdminLoginNotices(pool, { mail, returnOrigin, signal: o.signal }))
      }
      if (o.tenantDeletionEffects && config.tenantRegistryPath) {
        const effects = o.tenantDeletionEffects, registryPath = config.tenantRegistryPath
        await job('tenant-deletion-run', () => runTenantDeletions({ pool, config, effects, registryPath, enabled: tenantDeletionMode(env).enabled, paymentAdapter: o.paymentAdapter, signal: o.signal, log }))
      }
      await job('vendor-alerts', () => sendVendorAlerts(pool, { now: new Date(clock()), env, mail: o.mailAdapter, telegram, consoleOrigin: config.admin?.origin, signal: o.signal, log }))
      if (ticks % reconcileEvery === 0) {
        if (o.paymentAdapter) {
          const adapter = o.paymentAdapter
          await job('reconcile-payments', async () => {
            const results = await reconcileUnknownAttempts(pool, adapter, { clock })
            const failures: Record<string, number> = {}
            for (const result of results) {
              if (result.outcome !== 'accepted' && result.outcome !== 'ignored')
                failures[result.outcome] = (failures[result.outcome] ?? 0) + 1
            }
            if (Object.keys(failures).length) throw new Error(`payment_reconciliation_incomplete ${JSON.stringify(failures)}`)
          })
        }
        await job('contact-purge', () => purgeContactRequests(pool, new Date(clock())))
        await job('recover-interrupted', () => recoverInterrupted(pool, { runner: o.subscriptionRunner }))
      }
      const now = clock()
      // Usage collection talks to Odoo, so it runs in the background (single flight) and never holds a tick.
      if (o.usageRunner && !usageRun && now >= nextUsage && !isStopping()) {
        nextUsage = now + usageMs
        const runner = o.usageRunner
        usageRun = collectUsage(pool, { runner, signal: o.signal, budget_ms: usageBudgetMs(usageMs), busy: sharedRuntimeBusy(pool, config, log) }).then(r => {
          // Another worker is collecting: retry soon rather than a full interval later.
          if (r.locked || r.busy) { nextUsage = clock() + USAGE_RETRY_MS; if (!lockSkipLogged) { lockSkipLogged = true; try { log(r.busy ? 'usage paused: a shared runtime job is running' : 'usage skipped: another collector holds the lock') } catch { /* never throw */ } } }
          else lockSkipLogged = false
        }, e => { try { log('usage failed', e) } catch { /* never throw */ } }).finally(() => { usageRun = undefined })
      }
      if (lastBilling === undefined || now - lastBilling >= billingMs) {
        lastBilling = now
        await job('trial-expiry', () => expireTrials(pool, { now: new Date(now) }))
        const adapter = o.paymentAdapter
        await job('free-base-lock', () => processFreeBaseLocks(pool, { now: new Date(now), adapter }))
        await job('renewals', () => generateRenewals(pool, { now: new Date(now), returnOrigin }))
        if (adapter) await job('saved-card-charges', () => chargeSavedCards(pool, { now: new Date(now), adapter, returnOrigin }))
        await job('dunning', () => applyDunning(pool, { now: new Date(now) }))
        await job('refunds', () => processRefundOutbox(pool, o.paymentAdapter))
        await job('payment-tokens', () => processTokenDeletions(pool, o.paymentAdapter))
      }
      await pulse(true)
      previousTickFailed = failedJobs()
      console.debug(JSON.stringify({ event: 'commercial_scheduler_tick', tick: ticks, jobs: jobCounts }))
    },
  }
}
